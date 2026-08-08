from __future__ import annotations

import queue
import threading
import unittest
from unittest import mock

from services.openai_backend_api import OpenAIBackendAPI
from services.protocol import openai_v1_response


class WebSearchResultTests(unittest.TestCase):
    def test_extract_result_uses_latest_non_empty_text_message(self) -> None:
        backend = object.__new__(OpenAIBackendAPI)
        conversation = {
            "mapping": {
                "tool": {
                    "message": {
                        "id": "tool-message",
                        "author": {"role": "assistant"},
                        "create_time": 1,
                        "content": {"content_type": "code", "parts": ["search('OpenAI')"]},
                    },
                },
                "answer": {
                    "message": {
                        "id": "answer-message",
                        "author": {"role": "assistant"},
                        "create_time": 2,
                        "content": {"content_type": "text", "parts": ["OpenAI official site."]},
                        "metadata": {
                            "finish_details": {"type": "stop"},
                            "citations": [{"title": "OpenAI", "url": "https://openai.com/"}],
                        },
                    },
                },
                "recap": {
                    "message": {
                        "id": "recap-message",
                        "author": {"role": "assistant"},
                        "create_time": 3,
                        "content": {"content_type": "reasoning_recap", "parts": []},
                        "metadata": {"status": "finished_successfully"},
                    },
                },
            },
        }

        result = backend._extract_search_result("conversation-1", conversation)

        self.assertEqual(result["assistant_message_id"], "answer-message")
        self.assertEqual(result["answer"], "OpenAI official site.")
        self.assertEqual(result["status"], "stop")
        self.assertEqual(result["sources"][0]["url"], "https://openai.com/")

    def test_wait_result_treats_stop_as_complete(self) -> None:
        backend = object.__new__(OpenAIBackendAPI)
        result = {"answer": "done", "status": "stop", "sources": []}
        backend._get_search_conversation = mock.Mock(return_value={})
        backend._extract_search_result = mock.Mock(return_value=result)

        with mock.patch("services.openai_backend_api.time.sleep") as sleep:
            actual = backend._wait_search_result("conversation-1", 1, 0.01)

        self.assertEqual(actual, result)
        sleep.assert_not_called()

    def test_wait_result_does_not_return_empty_success_on_timeout(self) -> None:
        backend = object.__new__(OpenAIBackendAPI)
        backend._get_search_conversation = mock.Mock(return_value={})
        backend._extract_search_result = mock.Mock(return_value={
            "answer": "",
            "status": "finished_successfully",
            "sources": [],
        })

        with (
            mock.patch("services.openai_backend_api.time.time", side_effect=[0, 0, 2]),
            mock.patch("services.openai_backend_api.time.sleep"),
        ):
            with self.assertRaisesRegex(RuntimeError, "timed out waiting for search result"):
                backend._wait_search_result("conversation-1", 1, 0.01)


class WebSearchHeartbeatTests(unittest.TestCase):
    def test_responses_search_emits_heartbeat_while_search_is_blocked(self) -> None:
        release_search = threading.Event()
        events = openai_v1_response.stream_web_search_response({
            "model": "gpt-5-6-pro",
            "input": "latest OpenAI news",
            "tools": [{"type": "web_search"}],
            "stream": True,
        })
        initial_events = [next(events) for _ in range(4)]
        self.assertEqual(initial_events[-1]["type"], "response.web_search_call.searching")

        def blocked_search(_query: str) -> dict[str, object]:
            release_search.wait(timeout=1)
            return {"answer": "done", "sources": []}

        received: queue.Queue[dict[str, object]] = queue.Queue()
        with (
            mock.patch("services.protocol.openai_v1_response.run_web_search", side_effect=blocked_search),
            mock.patch.object(openai_v1_response, "WEB_SEARCH_HEARTBEAT_SECS", 0.01, create=True),
        ):
            reader = threading.Thread(target=lambda: received.put(next(events)), daemon=True)
            reader.start()
            try:
                try:
                    heartbeat = received.get(timeout=0.2)
                except queue.Empty:
                    self.fail("web search stream emitted no heartbeat while search was blocked")
                self.assertEqual(heartbeat["type"], "response.web_search_call.searching")
            finally:
                release_search.set()
                reader.join(timeout=1)

            remaining_events = list(events)

        self.assertIn("response.web_search_call.completed", [event["type"] for event in remaining_events])

    def test_responses_search_does_not_swallow_task_timeout_error(self) -> None:
        events = openai_v1_response.stream_web_search_response({
            "model": "gpt-5-6-pro",
            "input": "latest OpenAI news",
            "tools": [{"type": "web_search"}],
            "stream": True,
        })
        for _ in range(4):
            next(events)

        with (
            mock.patch(
                "services.protocol.openai_v1_response.run_web_search",
                side_effect=TimeoutError("upstream search timed out"),
            ),
            mock.patch.object(openai_v1_response, "WEB_SEARCH_HEARTBEAT_SECS", 0.01),
        ):
            with self.assertRaisesRegex(TimeoutError, "upstream search timed out"):
                next(events)


if __name__ == "__main__":
    unittest.main()
