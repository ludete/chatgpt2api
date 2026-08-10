from __future__ import annotations

import unittest
from unittest import mock

from services.openai_backend_api import OpenAIBackendAPI


class ThinkingEffortMappingTests(unittest.TestCase):
    def test_codex_efforts_map_to_web_efforts(self) -> None:
        cases = {
            "": "",
            "none": "",
            "auto": "",
            "minimal": "standard",
            "low": "standard",
            "medium": "standard",
            "standard": "standard",
            "high": "extended",
            "xhigh": "extended",
            "extended": "extended",
            "max": "max",
            "ultra": "max",
            "unknown": "",
        }
        for incoming, expected in cases.items():
            with self.subTest(incoming=incoming):
                self.assertEqual(OpenAIBackendAPI._normalize_thinking_effort(incoming), expected)

    def test_conversation_payload_emits_mapped_medium_effort(self) -> None:
        backend = object.__new__(OpenAIBackendAPI)
        backend._api_messages_to_conversation_messages = mock.Mock(return_value=[])

        payload = backend._conversation_payload([], "gpt-5-6-pro", "Asia/Shanghai", "medium")

        self.assertEqual(payload["thinking_effort"], "standard")

    def test_conversation_payload_omits_auto_and_unknown_efforts(self) -> None:
        backend = object.__new__(OpenAIBackendAPI)
        backend._api_messages_to_conversation_messages = mock.Mock(return_value=[])

        for effort in ("auto", "unknown"):
            with self.subTest(effort=effort):
                payload = backend._conversation_payload([], "gpt-5-6-pro", "Asia/Shanghai", effort)
                self.assertNotIn("thinking_effort", payload)


if __name__ == "__main__":
    unittest.main()
