# Conversation Stream Handoff 设计

## 目标

让 `gpt-5.6-sol-wm` 这类采用 `stream_handoff` 的上游模型，通过现有 `/v1/responses` 与 `/v1/chat/completions` 接口返回实际文本，而不是 HTTP 200 的空响应。

## 根因

普通模型在首次 Conversation SSE 中直接输出 assistant 文本。该模型的首次 SSE 只返回 `resume_conversation_token`、`stream_handoff` 和 `[DONE]`，实际文本位于 `/backend-api/f/conversation/resume`。

当前 `OpenAIBackendAPI.stream_conversation()` 原样转发首次 SSE，`iter_conversation_payloads()` 遇到第一个 `[DONE]` 就结束。因此没有产生 `conversation.delta`，两个 OpenAI 兼容接口最终都合成空正文。

## 方案

只修改 `services/openai_backend_api.py` 的共用 Conversation 上游链路：

1. 消费首次 SSE 时记录 `resume_conversation_token`、`conversation_id` 和 `stream_handoff`。
2. 非 handoff 请求保持现有事件顺序和行为。
3. handoff 请求不转发首次 `[DONE]`；关闭首次响应后，向 `/backend-api/f/conversation/resume` 发起一次 POST：
   - Header：`X-Conduit-Token: <resume token>`
   - Body：`{"conversation_id": "<id>", "offset": 0}`
4. 将 resume SSE 原样接回现有解析链路，包括最后的 `[DONE]`。
5. handoff 缺少 token 或 conversation ID 时抛出明确错误，禁止继续生成伪成功空响应。

本次只允许一次 resume。已观测的 resume SSE 虽会重复携带 `stream_handoff` 元数据，但会在同一响应中继续返回最终文本；限制一次可以避免异常循环。若未来上游出现确需多跳的协议，再基于实际样本增加带上限的多跳支持。

## 边界

- 不修改 GateFlow；它的空响应保护逻辑正确。
- 不分别修改 Responses 与 Chat Completions；二者已经共用 `stream_conversation()`。
- 不新增 WebSocket 客户端或依赖；上游已经提供可用的 SSE resume endpoint。
- 不修改 Web Search、图片生成或模型目录行为。

## 错误处理

- resume token 或 conversation ID 缺失：抛出 `RuntimeError`，说明 handoff 元数据不完整。
- resume HTTP 非 2xx：复用 `ensure_ok()` 转为现有上游 HTTP 错误。
- resume 流读取异常：沿用现有异常传播和 API 错误封装。
- 普通非 handoff SSE：保持当前路径，不产生额外请求。

## 测试与验收

先编写失败回归测试，模拟：首次响应返回 token、handoff、`[DONE]`，resume 响应返回 assistant 文本和 `[DONE]`。断言：

- 发起一次 `/backend-api/f/conversation/resume` 请求；
- 请求携带正确 token、conversation ID 和 `offset: 0`；
- 最终事件流包含续流的 assistant 文本；
- 普通 SSE 不发起 resume 请求。

完成后运行相关单元测试，并用真实服务验证：

- `/v1/responses` 流式正文非空；
- `/v1/chat/completions` 非流式 `content` 非空且 `completion_tokens > 0`；
- `/v1/chat/completions` 流式产生非空 delta；
- GateFlow 使用 `gpt-5.6-sol-wm` 能显示回答。
