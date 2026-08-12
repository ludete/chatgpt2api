from __future__ import annotations

import json
import unittest
from unittest import mock

import requests

from services.openai_backend_api import OpenAIBackendAPI
from services.protocol import openai_v1_models


AUTH_KEY = "chatgpt2api"
BASE_URL = "http://localhost:8000"


class ModelListTests(unittest.TestCase):
    def test_backend_logs_raw_and_filtered_model_responses(self):
        payload = {
            "models": [
                {"slug": "model-b", "title": "Model B", "created": 2},
                {"slug": "model-a", "title": "Model A", "created": 1},
                {"slug": "model-a", "title": "Duplicate"},
            ],
            "categories": ["reasoning"],
        }
        response = mock.Mock(status_code=200)
        response.json.return_value = payload
        backend = object.__new__(OpenAIBackendAPI)
        backend.access_token = "secret"
        backend.account = {"type": "Pro"}
        backend.base_url = "https://chatgpt.com"
        backend.session = mock.Mock()
        backend.session.get.return_value = response
        backend._bootstrap = mock.Mock()
        backend._headers = mock.Mock(return_value={})

        captured: list[dict[str, object]] = []
        with mock.patch("utils.log.logger.debug") as debug:
            result = backend.list_models(event_sink=captured.append)

        self.assertEqual([item["id"] for item in result["data"]], ["model-a", "model-b"])
        events = [call.args[0] for call in debug.call_args_list]
        self.assertEqual(captured, events)
        self.assertEqual(len(events), 2)
        self.assertEqual(events[0]["event"], "models_upstream_response")
        self.assertIs(events[0]["response"], payload)
        self.assertEqual(events[1], {
            "event": "models_backend_filtered",
            "context": "auth_models",
            "account_type": "Pro",
            "raw_model_count": 3,
            "filtered_model_count": 2,
            "response": result,
        })

    def test_public_model_log_is_forwarded_to_event_sink(self):
        captured: list[dict[str, object]] = []
        with (
            mock.patch.object(
                openai_v1_models.model_catalog_service,
                "list_models",
                return_value={"object": "list", "data": [{"id": "model-a"}]},
            ),
            mock.patch.object(openai_v1_models.account_service, "list_accounts", return_value=[]),
            mock.patch("utils.log.logger.debug") as debug,
        ):
            result = openai_v1_models.list_models(event_sink=captured.append)

        self.assertEqual(result["data"], [{"id": "model-a"}])
        expected = {
            "event": "models_public_response",
            "model_count": 1,
            "model_ids": ["model-a"],
        }
        debug.assert_called_once_with(expected)
        self.assertEqual(captured, [expected])

    def test_list_models_only_returns_image_models_backed_by_account_types(self):
        with (
            mock.patch.object(
                openai_v1_models.model_catalog_service,
                "list_models",
                return_value={"object": "list", "data": []},
            ),
            mock.patch.object(
                openai_v1_models.account_service,
                "list_accounts",
                return_value=[
                    {"access_token": "token-free", "type": "free"},
                    {"access_token": "token-web-team", "type": "Team", "source_type": "web"},
                    {"access_token": "token-codex-team", "type": "Team", "source_type": "codex"},
                ],
            ),
        ):
            result = openai_v1_models.list_models()

        ids = {item["id"] for item in result["data"]}
        self.assertIn("gpt-image-2", ids)
        self.assertIn("codex-gpt-image-2", ids)
        self.assertIn("team-codex-gpt-image-2", ids)
        self.assertNotIn("plus-codex-gpt-image-2", ids)
        self.assertNotIn("pro-codex-gpt-image-2", ids)

    def test_list_models_does_not_return_codex_models_for_web_plus_accounts(self):
        with (
            mock.patch.object(
                openai_v1_models.model_catalog_service,
                "list_models",
                return_value={"object": "list", "data": []},
            ),
            mock.patch.object(
                openai_v1_models.account_service,
                "list_accounts",
                return_value=[
                    {"access_token": "token-web-plus", "type": "Plus", "source_type": "web"},
                ],
            ),
        ):
            result = openai_v1_models.list_models()

        ids = {item["id"] for item in result["data"]}
        self.assertIn("gpt-image-2", ids)
        self.assertNotIn("codex-gpt-image-2", ids)
        self.assertNotIn("plus-codex-gpt-image-2", ids)

    def test_list_models_function(self):
        """测试直接调用服务层获取模型列表。"""
        result = openai_v1_models.list_models()
        print("function result:")
        print(json.dumps(result, ensure_ascii=False, indent=2))

    def test_list_models_http(self):
        """测试通过 HTTP 接口获取模型列表。"""
        response = requests.get(
            f"{BASE_URL}/v1/models",
            headers={"Authorization": f"Bearer {AUTH_KEY}"},
            timeout=30,
        )
        print("http status:")
        print(response.status_code)
        print("http result:")
        print(json.dumps(response.json(), ensure_ascii=False, indent=2))
