from __future__ import annotations

import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

from services.log_service import LogService

try:
    from services.model_debug_log import ModelDebugLogCollector
except ModuleNotFoundError:
    ModelDebugLogCollector = None  # type: ignore[assignment,misc]


class ModelDebugLogCollectorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.assertIsNotNone(ModelDebugLogCollector, "ModelDebugLogCollector is not implemented")
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.path = Path(self.temp_dir.name) / "logs.jsonl"
        self.service = LogService(self.path)
        self.now = 1000.0
        self.collector = ModelDebugLogCollector(  # type: ignore[misc,operator]
            {"id": "key-1", "name": "分析令牌", "role": "admin"},
            log_service=self.service,
            clock=lambda: self.now,
        )

    def test_flush_writes_sanitized_call_records(self) -> None:
        self.collector.capture({
            "event": "models_upstream_response",
            "context": "auth_models",
            "account_type": "Pro",
            "access_token": "abcdefghijklmnop",
            "response": {"models": [{"slug": "gpt-5-6-pro"}]},
        })
        self.now = 1001.25

        self.collector.flush(status="success")

        [record] = self.service.list(type="call")
        self.assertEqual(record["summary"], "模型目录调试：models_upstream_response")
        self.assertEqual(record["detail"]["endpoint"], "/v1/models")
        self.assertEqual(record["detail"]["duration_ms"], 1250)
        self.assertEqual(record["detail"]["access_token"], "abcdefghij...")
        self.assertEqual(record["detail"]["response"]["models"][0]["slug"], "gpt-5-6-pro")

    def test_concurrent_collectors_write_valid_json_lines(self) -> None:
        collectors = [
            ModelDebugLogCollector(  # type: ignore[misc,operator]
                {"id": f"key-{index}", "name": "分析令牌", "role": "admin"},
                log_service=self.service,
            )
            for index in range(8)
        ]
        for collector_index, collector in enumerate(collectors):
            for event_index in range(10):
                collector.capture({
                    "event": "models_backend_filtered",
                    "collector_index": collector_index,
                    "event_index": event_index,
                })

        with ThreadPoolExecutor(max_workers=8) as executor:
            list(executor.map(lambda collector: collector.flush(status="success"), collectors))

        lines = self.path.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 80)
        self.assertTrue(all(isinstance(json.loads(line), dict) for line in lines))

    def test_concurrent_capture_preserves_every_event(self) -> None:
        with ThreadPoolExecutor(max_workers=8) as executor:
            list(executor.map(
                lambda index: self.collector.capture({
                    "event": "models_backend_filtered",
                    "index": index,
                }),
                range(50),
            ))

        self.collector.flush(status="success")

        records = self.service.list(type="call", limit=100)
        self.assertEqual(len(records), 50)
        self.assertEqual({record["detail"]["index"] for record in records}, set(range(50)))

    def test_flush_failure_is_logged_and_not_raised(self) -> None:
        failing_service = mock.Mock()
        failing_service.add.side_effect = OSError("disk full")
        collector = ModelDebugLogCollector(  # type: ignore[misc,operator]
            {"id": "key-1", "name": "分析令牌", "role": "admin"},
            log_service=failing_service,
        )
        collector.capture({"event": "models_public_response", "model_count": 1})

        with mock.patch("utils.log.logger.error") as error:
            collector.flush(status="success")

        error.assert_called_once()
        self.assertEqual(error.call_args.args[0]["event"], "model_debug_log_persist_failed")


if __name__ == "__main__":
    unittest.main()
