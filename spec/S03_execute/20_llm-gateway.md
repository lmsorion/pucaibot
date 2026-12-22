# llm-gateway

大模型的唯一出口。业务服务和 AI 服务都不持有模型地址和密钥。

## 功能职责

转发补全、向量和连通性探测。日志不记录密钥和完整提示词，只记录模型名、耗时和错误码。

## 实现功能

```text
services/llm_gateway/
  servicer.py
  openai_client.py    兼容现网 [llm] 的 HTTP 接口
  probe.py
```

配置来自 Secret，字段与现网 `config.toml` 的 `[llm]` 对齐：

| 变量 | 含义 |
|------|------|
| `LLM_BASE_URL` | 补全地址 |
| `LLM_API_KEY` | 密钥 |
| `LLM_CHAT_MODEL` | 对话模型 |
| `LLM_EMBED_MODEL` | 向量模型 |
| `LLM_VISION_MODEL` | 有图片时使用；空则仍用对话模型 |
| `LLM_TIMEOUT_SECONDS` | 默认 120 |

`Probe`：`GET {base}/models`，失败再发一条 `max_tokens=1` 的补全。两种都失败则 `{status:down, message}`，RPC 本身成功。这是骨架阶段的真实链路。

## 业务流程

`Complete`：

1. 请求里的 `model` 为空时用 `LLM_CHAT_MODEL`。消息含图片且配置了视觉模型则改用 `LLM_VISION_MODEL`。
2. HTTP 流式读取 SSE，每段 `delta` 写成 gRPC 流的一条。
3. 工具调用按上游的 `tool_calls` 聚合成一条 `tool_call` 事件再结束内容增量。
4. 上游 401/429/5xx 变成 `unavailable` 或 `bad_gateway`，消息不包含密钥。

`Embed`：一批最多 32 条文本。返回向量数组，维度必须一致，否则 `bad_gateway`。

## 系统依赖

| 方向 | 对象 | 用途 |
|------|------|------|
| 上游 | agent-server | Complete |
| 上游 | agent-session | 不直接调用；工作台经 agent.ProbeModel |
| 上游 | knowledge-server | 用途提示词，非流式 Complete |
| 上游 | memory-server | 摘要 |
| 上游 | rag-server | Embed |
| 下游 | `LLM_BASE_URL` | HTTP |

agent-session 的工作台不直连本服务，走 `agent.ProbeModel`。若实现时希望少一跳，仍保持这个方向，不改调用规则。

## 核心领域模型

```python
@dataclass
class ChatMessage:
    role: str          # system | user | assistant | tool
    text: str
    images: list[bytes]
    tool_call_id: str

@dataclass
class CompleteEvent:
    kind: str          # delta | tool_call | done
    text: str
    tool_name: str
    arguments_json: str
```

无会话状态。

## API 设计

```protobuf
service Llm {
  rpc Probe(pucaibot.common.v1.Empty) returns (ProbeResult);
  rpc Complete(CompleteRequest) returns (stream CompleteEvent);
  rpc Embed(EmbedRequest) returns (EmbedResponse);
}
message CompleteRequest {
  string model = 1;
  repeated ChatMessage messages = 2;
  repeated ToolSpec tools = 3;
  bool stream = 4;
}
message EmbedRequest { repeated string texts = 1; string model = 2; }
message EmbedResponse { repeated Vector vectors = 1; int32 dim = 2; }
message Vector { repeated float values = 1; }
message ProbeResult { string status = 1; string message = 2; }
```

`stream=false` 时仍用服务端流，但只发一条 `done` 前的完整 `delta`。knowledge 生成用途走 `stream=false`。

## 数据存储设计

无。密钥只在环境变量。

## 消息/异步设计

无队列。`Complete` 的流随上游转发。调用方取消时关闭上游 HTTP。
