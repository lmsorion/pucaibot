# agent-server

一轮对话的推理循环。不保存会话，不执行业务类工具。

## 功能职责

按 `agent` 检索、组装提示词、调用大模型，并在流里报告增量、引用和工具请求。能力类工具在本服务内执行。

## 实现功能

```text
services/agent/
  servicer.py          Run、Resume、ProbeModel
  loop.py              run_loop(ctx)
  tools.py             工具目录与风险
  events.py            流事件构造
```

```python
async def run_loop(ctx: RunContext, emit) -> None:
    messages = await build_messages(ctx)
    for _ in range(MAX_TOOL_ROUNDS):  # 8
        async for piece in llm.complete(messages):
            if piece.delta:
                emit(delta(piece.text))
            if piece.tool_call:
                await handle_tool(ctx, piece.tool_call, emit)
                break
        else:
            emit(done("completed"))
            return
    emit(done("failed", "工具轮次过多"))
```

`ProbeModel` 只转发 `llm.Probe`，供工作台使用。

## 业务流程

`build_messages`：

1. `prompt.Render(agent, now, memory_summary, tool_specs)`。
2. `memory.Load(session_id, user_id, agent)`，摘要放进系统提示词，近期问答追加为消息。
3. 图片字节由 agent-session 在调用 `Run` 前从 FTP 读出，放进 `images`。agent-server 不访问 FTP，也不调用 data-center。

`handle_tool`：

| 条件 | 行为 |
|------|------|
| 能力类且 `risk=read` | 直接执行，`emit tool running/ok`，把结果追加为 tool 消息 |
| 能力类且 `risk=write_confirm_required` | `emit confirm_request` 后 **return**，不保持 RPC |
| 业务类 | 一律 `emit confirm_request` 后 return |

`Resume`：agent-session 带来 `approve` 和可选 `tool_result`。拒绝则把「用户拒绝」写入消息再让模型收尾。同意且业务类：使用传入的 `tool_result`，本服务不再执行。同意且能力类：本服务调用 `mcp.Call` 或 `function_tool.Call`。

工具目录（代码常量，不是数据库）：

| 名称 | agent | kind | 执行 |
|------|-------|------|------|
| `search_knowledge` | knowledge | capability / read | `rag.Search` 集合 `pucaibot_chunks`，`top_k` 默认 4，最大 20 |
| `start_sim_tool` | knowledge | business | 只描述参数 `tool_id` |
| `search_onsite` | onsite | capability / read | `rag.Search` 集合 `pucaibot_onsite_images`，`top_k` 默认 20 |
| `pack_images` | onsite | business | 只描述参数 `ids` |
| `load_memory` | 两者 | capability / read | `memory.Load` |
| MCP、内置函数 | 两者 | capability | 风险取工具声明，MCP 默认 `write_confirm_required` |

`search_knowledge` 不按 `audited` 过滤。命中后 `emit citations`。`search_onsite` 命中后 `emit images`（只有文件名和分数），补全说明由 agent-session 调 `onsite.GetImages`。

## 系统依赖

| 方向 | 对象 | 用途 |
|------|------|------|
| 上游 | agent-session | Run、Resume、ProbeModel |
| 下游 | memory-server | Load |
| 下游 | prompt-server | Render |
| 下游 | rag-server | Search |
| 下游 | llm-gateway | Complete |
| 下游 | mcp-server | 已允许的 Call |
| 下游 | function-tool-server | 已允许的 Call |

禁止调用 knowledge-server、onsite-server、sim-control、wsas、data-center。

## 核心领域模型

```python
@dataclass
class RunContext:
    session_id: str
    turn_id: str
    agent: str
    user_id: str
    text: str
    images: list[tuple[str, bytes]]  # content_type, data
    project: str
    site_version: str
    messages: list[dict]

@dataclass
class ToolSpec:
    name: str
    kind: str          # capability | business
    risk: str          # read | write_confirm_required
    parameters: dict   # JSON Schema
```

确认 id 由本服务生成 uuid，放进 `confirm_request`。agent-session 原样入库。

## API 设计

```protobuf
service Agent {
  rpc Run(RunRequest) returns (stream AgentEvent);
  rpc Resume(ResumeRequest) returns (stream AgentEvent);
  rpc ProbeModel(pucaibot.common.v1.Empty) returns (ProbeResult);
}
message RunRequest {
  string session_id = 1;
  string turn_id = 2;
  string agent = 3;
  string text = 4;
  repeated ImagePart images = 5;
  string project = 6;
  string site_version = 7;
}
message ImagePart { string content_type = 1; bytes data = 2; }
message ResumeRequest {
  string session_id = 1;
  string turn_id = 2;
  string confirm_id = 3;
  bool approve = 4;
  string tool = 5;
  string tool_result = 6;
}
message AgentEvent {
  string kind = 1; // delta | citations | images | tool | confirm_request | done
  string json = 2;
}
message ProbeResult { string status = 1; string message = 2; }
```

`json` 的字段与 [10_知识库对话.md](../S02_plan/10_知识库对话.md) 的 `/ws` payload 对齐，便于 agent-session 原样转发。`confirm_request` 的 json 含 `confirm_id`、`tool`、`kind`、`summary`、`arguments`。

## 数据存储设计

无。`RunContext` 只活在一次 RPC 内。`Resume` 不依赖上一次 RPC 的内存：模型需要的历史由 `memory.Load` 和请求里的 `tool_result` 重建。因此确认等待期间 agent-server 不占连接。

为让 Resume 能接着写，agent-session 在 `Resume` 请求里带上本轮已有的助手文本和工具结果。`loop.py` 把它们放进 `messages` 后再调用模型。

## 消息/异步设计

无独立队列。调用方取消流时停止 `llm.Complete`。`MAX_TOOL_ROUNDS=8`。单次 `Complete` 超时 120 秒，由 llm-gateway 执行。
