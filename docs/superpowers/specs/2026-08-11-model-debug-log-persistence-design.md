# `/v1/models` 调试日志持久化设计

## 背景

Commit `f472356b` 为模型目录增加了三类控制台 debug 事件：

- `models_upstream_response`：ChatGPT Web 返回的原始模型目录。
- `models_backend_filtered`：后端抽取、去重并转换后的模型列表。
- `models_public_response`：`/v1/models` 最终向客户端公开的模型列表。

这些事件目前由 `utils.log.logger` 写入控制台，不进入 `data/logs.jsonl`，因此“日志管理”无法查询。持久化数据将用于分析不同账号类型可访问的 Web 模型。

## 需求

1. 只有显式 `GET /v1/models` 请求可以持久化上述三类事件。
2. 只有配置启用 `debug` 时才持久化。
3. 聊天请求触发模型目录刷新时，debug 模式下继续输出控制台日志，但不写 `logs.jsonl`。
4. 保留 300 秒目录缓存。缓存命中时只产生 `models_public_response`；本次请求实际刷新目录时才产生 upstream 和 filtered 事件。
5. 保留 commit `f472356b` 事件中的上下文、账号类型、计数和响应内容。
6. 新记录使用 `type=call`，可以在现有“日志管理 → 调用日志”中查看。

## 方案选择

采用显式请求级事件收集器。

全局拦截 `logger.debug` 会把聊天模型路由触发的目录刷新一并持久化，违反触发范围。仅在 API 路由记录最终响应又无法获取各账号类型的原始 upstream 和 filtered 数据。请求级收集器可以沿调用链传递明确的持久化权限，同时保留现有控制台日志。

## 组件与职责

### API 入口

`api/ai.py` 在 `/v1/models` 完成身份校验后检查 debug 是否启用。启用时创建一个请求级收集器，并把收集函数传给协议层；关闭时传入 `None`。

API 层在请求结束时 flush 收集器。成功请求记录 `status=success`；异常请求仍保存已经捕获的事件，并标记 `status=failed`。API 返回格式和现有 502 错误转换保持不变。

### 请求级收集器

收集器负责：

- 使用锁保护内存事件列表，支持当前账号类型并发刷新。
- 复制并脱敏事件，避免后续对象修改或敏感字段直接落盘。
- 记录调用身份、`endpoint=/v1/models`、开始与结束时间、耗时和状态。
- 请求结束后按捕获顺序调用 `LogService.add()`，每个事件写成一条完整 JSONL 记录。

收集器只由显式 `/v1/models` 路由创建。其他调用路径没有收集器，因此无法持久化模型事件。

### 模型目录调用链

协议层、目录服务和 Web 后端方法增加可选 event sink，默认值为 `None`：

```text
GET /v1/models
  -> openai_v1_models.list_models(event_sink)
  -> ModelCatalogService.list_models(event_sink)
  -> refresh on cache miss
  -> OpenAIBackendAPI.list_models(event_sink)
```

`OpenAIBackendAPI.list_models()` 继续无条件调用现有 `logger.debug()`。当 sink 存在时，它把同一个已构造事件交给 sink。`openai_v1_models.list_models()` 对 `models_public_response` 使用相同方式。

`ModelCatalogService.route_for_model()` 不传 sink。聊天请求即使触发 `_ensure_catalog()` 和上游刷新，也只能产生原有控制台日志。

## 持久化格式

每个事件写成独立调用日志：

```json
{
  "id": "generated-id",
  "time": "2026-08-11 18:00:00",
  "type": "call",
  "summary": "模型目录调试：models_backend_filtered",
  "detail": {
    "key_id": "...",
    "key_name": "...",
    "role": "admin",
    "endpoint": "/v1/models",
    "started_at": "2026-08-11 17:59:58",
    "ended_at": "2026-08-11 18:00:00",
    "duration_ms": 2000,
    "status": "success",
    "event": "models_backend_filtered",
    "context": "auth_models",
    "account_type": "Pro",
    "raw_model_count": 20,
    "filtered_model_count": 20,
    "response": {
      "object": "list",
      "data": []
    }
  }
}
```

`models_upstream_response` 和 `models_public_response` 保留各自原有字段。持久化前复用控制台 logger 的递归脱敏规则。

## 缓存语义

- 缓存未命中：按匿名目录和账号类型记录各自的 upstream、filtered 事件，随后记录一条 public 事件。
- 缓存命中：不调用 Web 模型接口，只记录一条 public 事件。
- 账号签名变化或缓存过期：沿用当前刷新规则，记录本次实际发生的事件。

该功能不强制刷新，也不增加额外上游请求。

## 并发与文件写入

模型目录使用 `ThreadPoolExecutor` 并发抓取匿名目录和不同账号类型。工作线程只向加锁列表追加事件。API 请求结束后由单一线程写入 `logs.jsonl`，避免多个超长 JSON 文本并发追加造成行交错。

不同 HTTP 请求仍可能同时 flush。实现将为 `LogService` 增加进程内锁，追加、读取和删除都使用同一把锁。每条 JSONL 记录在一个临界区内完成序列化和追加，查询或删除也不会读到尚未完成的行。

## 错误处理

- debug 关闭：不创建收集器，不增加内存或文件写入。
- 单个账号类型失败：沿用目录服务现有降级行为；已成功捕获的事件照常持久化。
- 整体请求失败：flush 已捕获事件并标记 `status=failed`，随后维持现有 502 响应。
- 持久化失败：日志写入不能改变 `/v1/models` 的业务响应。收集器捕获写入异常并通过 `logger.error()` 输出精简错误事件，避免递归持久化。

## 测试

测试先于生产代码编写，并覆盖：

1. debug 关闭时，显式 `/v1/models` 不写模型事件。
2. debug 开启且缓存未命中时，持久化 upstream、filtered、public 三类事件。
3. debug 开启且缓存命中时，只新增 public 事件。
4. `route_for_model()` 触发刷新时不向持久化 sink 写入事件，控制台 debug 行为保持不变。
5. 多账号类型并发收集后，每一行 `logs.jsonl` 都是独立有效 JSON。
6. 持久化记录包含身份、端点、状态、耗时、原始事件字段和脱敏后的响应。
7. 持久化失败不改变 `/v1/models` 成功响应或现有 502 错误行为。

## 范围外事项

- 不记录同一账号类型下每一个账号的模型目录。当前服务只采用该类型中首个成功账号的目录，本次修改保留此语义。
- 不改变模型筛选、合并、路由和排序规则。
- 不修改日志管理页面布局或筛选选项。
- 不调整日志保留、轮转或压缩策略。
