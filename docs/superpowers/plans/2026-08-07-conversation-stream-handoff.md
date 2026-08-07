# Conversation Stream Handoff Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Resume handoff-based ChatGPT Conversation SSE streams once so OpenAI-compatible chat and responses endpoints receive the assistant text.

**Architecture:** Keep both public APIs unchanged and patch their shared `OpenAIBackendAPI.stream_conversation()` upstream generator. It forwards normal SSE unchanged, but when the first stream announces `stream_handoff`, it suppresses only that stream's terminal marker and connects once to `/backend-api/f/conversation/resume` with the supplied conversation token.

**Tech Stack:** Python 3.13, `curl_cffi.requests`, standard-library `json` and `unittest`.

---

### Task 1: Resume a handed-off Conversation stream

**Files:**
- Create: `test/test_conversation_stream_handoff.py`
- Modify: `services/openai_backend_api.py:2558`

- [ ] **Step 1: Write the failing regression tests**

Create `test/test_conversation_stream_handoff.py` with lightweight fake responses and a fake session. Cover the observed handoff, an incomplete handoff, and the existing normal stream:

```python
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
```

- [ ] **Step 2: Run the focused tests and verify RED**

Run:

```bash
.venv/bin/python -m unittest test.test_conversation_stream_handoff -v
```

Expected: the handoff test fails because only the initial stream is consumed, and the incomplete-metadata test fails because no explicit error is raised. The normal-stream characterization test passes.

- [ ] **Step 3: Implement the minimum one-resume branch**

In `OpenAIBackendAPI.stream_conversation()`, parse only JSON objects needed to capture `resume_conversation_token` and `stream_handoff`. Forward all initial non-terminal events, keep the existing normal terminal event, then perform one resume request after the first response is closed:

```python
        resume_token = ""
        conversation_id = ""
        stream_handoff = False
        try:
            for event in iter_sse_payloads(response):
                if event == "[DONE]":
                    if not stream_handoff:
                        yield event
                    break
                yield event
                try:
                    event_data = json.loads(event)
                except (TypeError, ValueError):
                    continue
                if not isinstance(event_data, dict):
                    continue
                event_type = str(event_data.get("type") or "")
                if event_type == "resume_conversation_token":
                    resume_token = str(event_data.get("token") or "")
                    conversation_id = str(event_data.get("conversation_id") or "")
                elif event_type == "stream_handoff":
                    stream_handoff = True
        finally:
            response.close()

        if not stream_handoff:
            return
        if not resume_token or not conversation_id:
            raise RuntimeError("stream handoff missing resume token or conversation ID")

        resume_path = "/backend-api/f/conversation/resume"
        resumed_response = self.session.post(
            self.base_url + resume_path,
            headers=self._headers(resume_path, {
                "Accept": "text/event-stream",
                "Content-Type": "application/json",
                "X-Conduit-Token": resume_token,
            }),
            json={"conversation_id": conversation_id, "offset": 0},
            timeout=300,
            stream=True,
        )
        ensure_ok(resumed_response, resume_path)
        try:
            yield from iter_sse_payloads(resumed_response)
        finally:
            resumed_response.close()
```

- [ ] **Step 4: Run the focused tests and verify GREEN**

Run:

```bash
.venv/bin/python -m unittest test.test_conversation_stream_handoff -v
```

Expected: `Ran 3 tests ... OK`.

- [ ] **Step 5: Run protocol regressions**

Run:

```bash
.venv/bin/python -m unittest \
  test.test_conversation_stream_handoff \
  test.test_text_model_routing \
  test.test_v1_chat_completions \
  test.test_v1_responses -v
```

Expected: all tests pass with no errors or failures.

- [ ] **Step 6: Verify the real service chain**

Rebuild/restart only `chatgpt2api-local`, then call both `/v1/responses` and `/v1/chat/completions` for `gpt-5.6-sol-wm`, including one streaming Chat Completions request. Confirm each response contains a non-empty text delta/content and the container log has no upstream exception.

- [ ] **Step 7: Commit only the implementation artifacts**

```bash
git add docs/superpowers/plans/2026-08-07-conversation-stream-handoff.md \
  test/test_conversation_stream_handoff.py \
  services/openai_backend_api.py
git commit -m "fix: resume handed-off conversation streams"
```
