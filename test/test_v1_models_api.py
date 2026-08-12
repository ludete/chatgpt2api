from __future__ import annotations

import unittest
from unittest import mock

from fastapi import FastAPI
from fastapi.testclient import TestClient

import api.ai as ai_module


class V1ModelsApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.identity = {"id": "key-1", "name": "分析令牌", "role": "admin"}
        self.identity_patcher = mock.patch.object(
            ai_module,
            "require_identity",
            return_value=self.identity,
        )
        self.identity_patcher.start()
        self.addCleanup(self.identity_patcher.stop)
        app = FastAPI()
        app.include_router(ai_module.create_router())
        self.client = TestClient(app)

    def _assert_debug_persistence_imports_exist(self) -> None:
        self.assertTrue(hasattr(ai_module, "logger"), "api.ai does not import logger")
        self.assertTrue(
            hasattr(ai_module, "ModelDebugLogCollector"),
            "api.ai does not import ModelDebugLogCollector",
        )

    def test_debug_request_collects_and_flushes_model_events(self) -> None:
        self._assert_debug_persistence_imports_exist()
        collector = mock.Mock()

        def fake_list_models(event_sink=None):
            self.assertIs(event_sink, collector.capture)
            event_sink({
                "event": "models_public_response",
                "model_count": 1,
                "model_ids": ["model-a"],
            })
            return {"object": "list", "data": [{"id": "model-a"}]}

        with (
            mock.patch.object(ai_module.logger, "enabled", return_value=True),
            mock.patch.object(ai_module, "ModelDebugLogCollector", return_value=collector) as factory,
            mock.patch.object(ai_module.openai_v1_models, "list_models", side_effect=fake_list_models),
        ):
            response = self.client.get("/v1/models")

        self.assertEqual(response.status_code, 200)
        factory.assert_called_once_with(self.identity)
        collector.flush.assert_called_once_with(status="success")

    def test_non_debug_request_does_not_create_collector(self) -> None:
        self._assert_debug_persistence_imports_exist()
        received_sinks: list[object] = []

        def fake_list_models(event_sink=None):
            received_sinks.append(event_sink)
            return {"object": "list", "data": []}

        with (
            mock.patch.object(ai_module.logger, "enabled", return_value=False),
            mock.patch.object(ai_module, "ModelDebugLogCollector") as factory,
            mock.patch.object(ai_module.openai_v1_models, "list_models", side_effect=fake_list_models),
        ):
            response = self.client.get("/v1/models")

        self.assertEqual(response.status_code, 200)
        factory.assert_not_called()
        self.assertEqual(received_sinks, [None])

    def test_failed_debug_request_flushes_captured_events_as_failed(self) -> None:
        self._assert_debug_persistence_imports_exist()
        collector = mock.Mock()
        with (
            mock.patch.object(ai_module.logger, "enabled", return_value=True),
            mock.patch.object(ai_module, "ModelDebugLogCollector", return_value=collector),
            mock.patch.object(
                ai_module.openai_v1_models,
                "list_models",
                side_effect=RuntimeError("upstream failed"),
            ),
        ):
            response = self.client.get("/v1/models")

        self.assertEqual(response.status_code, 502)
        collector.flush.assert_called_once_with(status="failed")


if __name__ == "__main__":
    unittest.main()
