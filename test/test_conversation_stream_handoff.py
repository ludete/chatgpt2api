from __future__ import annotations

import json
import unittest

from services.openai_backend_api import OpenAIBackendAPI


class FakeResponse:
    def __init__(self, payloads: list[str]) -> None:
        self.payloads = payloads
        self.status_code = 200
        self.headers: dict[str, str] = {}
        self.text = ""
        self.closed = False

    def iter_lines(self):
        return iter(f"data: {payload}".encode() for payload in self.payloads)

    def close(self) -> None:
        self.closed = True


class FakeSession:
    def __init__(self, responses: list[FakeResponse]) -> None:
        self.responses = iter(responses)
        self.posts: list[tuple[str, dict]] = []
        self.headers: dict[str, str] = {}

    def post(self, url: str, **kwargs):
        self.posts.append((url, kwargs))
        return next(self.responses)

    def close(self) -> None:
        pass


def make_backend(responses: list[FakeResponse]) -> tuple[OpenAIBackendAPI, FakeSession]:
    backend = object.__new__(OpenAIBackendAPI)
    backend.base_url = "https://chatgpt.test"
    session = FakeSession(responses)
    backend.session = session
    backend._bootstrap = lambda: None
    backend._get_chat_requirements = lambda: object()
    backend._chat_target = lambda: ("/backend-api/conversation", "Asia/Shanghai")
    backend._conversation_payload = lambda *_args, **_kwargs: {"model": "test"}
    backend._conversation_headers = lambda *_args, **_kwargs: {"Initial": "header"}
    return backend, session


class ConversationStreamHandoffTests(unittest.TestCase):
    def test_resumes_handoff_stream_once(self) -> None:
        token_event = json.dumps({
            "type": "resume_conversation_token",
            "token": "resume-token",
            "conversation_id": "conversation-1",
        })
        handoff_event = json.dumps({"type": "stream_handoff"})
        delta_event = json.dumps({
            "p": "/message/content/parts/0",
            "o": "append",
            "v": "391",
        })
        first = FakeResponse([token_event, handoff_event, "[DONE]"])
        resumed = FakeResponse([delta_event, "[DONE]"])
        backend, session = make_backend([first, resumed])

        payloads = list(backend.stream_conversation(prompt="17 * 23"))

        self.assertEqual(payloads, [token_event, handoff_event, delta_event, "[DONE]"])
        self.assertEqual(len(session.posts), 2)
        resume_url, resume_request = session.posts[1]
        self.assertEqual(resume_url, "https://chatgpt.test/backend-api/f/conversation/resume")
        self.assertEqual(resume_request["headers"]["X-Conduit-Token"], "resume-token")
        self.assertEqual(resume_request["json"], {"conversation_id": "conversation-1", "offset": 0})
        self.assertTrue(resume_request["stream"])
        self.assertEqual(resume_request["timeout"], 300)
        self.assertTrue(first.closed)
        self.assertTrue(resumed.closed)

    def test_rejects_handoff_without_complete_metadata(self) -> None:
        handoff_event = json.dumps({"type": "stream_handoff"})
        backend, session = make_backend([FakeResponse([handoff_event, "[DONE]"])])

        with self.assertRaisesRegex(RuntimeError, "missing resume token or conversation ID"):
            list(backend.stream_conversation(prompt="hello"))

        self.assertEqual(len(session.posts), 1)

    def test_keeps_normal_stream_unchanged(self) -> None:
        delta_event = json.dumps({"v": "normal"})
        response = FakeResponse([delta_event, "[DONE]"])
        backend, session = make_backend([response])

        self.assertEqual(
            list(backend.stream_conversation(prompt="hello")),
            [delta_event, "[DONE]"],
        )
        self.assertEqual(len(session.posts), 1)
        self.assertTrue(response.closed)


if __name__ == "__main__":
    unittest.main()
