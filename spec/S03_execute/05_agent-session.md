# agent-session

会话、轮次、确认和业务类工具。HTTP 字段见 [10](../S02_plan/10_知识库对话.md)、[11](../S02_plan/11_外场助手对话.md)。

## 功能职责

保存会话，把一轮推理交给 agent-server，把流事件推到 wsas。业务类工具在用户确认后由本服务执行。不调用大模型。

## 实现功能

```text
services/agent_session/
  servicer.py
  service.py          会话 CRUD、StartTurn、Confirm
  runner.py           消费 agent.Run / Resume 的后台任务
  tools.py            业务工具分发
  attachments.py
  repo.py
  cleanup.py          未引用附件
```

```python
async def start_turn(user, session_id, text, image_ids, onsite_filter) -> Turn:
    # 校验后写两条轮次，create_task(runner.run)

async def run(turn_id: str) -> None:
    # 调 agent.Run，逐事件 publish，结束时 memory.Save
```

同一 `session_id` 一把 `asyncio.Lock`，避免两轮并行。锁只在本进程；服务单副本。

## 业务流程

`StartTurn`：

1. 会话存在、`agent` 匹配、拥有者是当前用户（超管可读他人会话，不能替他人开轮次）。
2. `text` 去空白后 1–8000 字。`image_ids` 最多 4，且都是本人未过期附件。
3. 已有 `status=running` 的助手轮次则 `conflict`。
4. 插入 user 轮次（`completed`）和 assistant 轮次（`running`）。标题为空时等本轮结束后取问题前 30 字。
5. 返回 202。`runner.run` 在后台执行。

`runner.run`：

1. 打开 `agent.Run` 服务端流。请求带 `agent`、`session_id`、`turn_id`、`text`、`image_ids`、外场 `filter`。
2. 按事件类型处理：

| 流事件 | 动作 |
|--------|------|
| `delta` | 追加到助手 `text`，`Publish session.delta` |
| `citations` | 写入轮次，`Publish session.citations` |
| `images` | 调 `onsite.GetImages(filenames)` 补项目、版本、下载地址，再 `Publish session.images` |
| `tool` | `Publish session.tool` |
| `confirm_request` | 写 `confirms` 行，状态 `waiting`，推送 `session.confirm`，**结束本次 Run 的读取** |
| `done` | 轮次改为 `completed` 或 `failed`，`memory.Save`，推送 `session.done` |

3. 流异常：轮次 `failed`，`message` 为下游错误原文，推送 `session.done`。

`Confirm`：

1. `confirm_id` 必须是该轮 `waiting` 的记录，否则 `not_found`；轮次已结束则 `conflict`。
2. `approve=false`：`agent.Resume(approve=false)`，由模型收尾。
3. `approve=true` 且 `kind=business`：`tools.dispatch` 执行，把文本结果放进 `Resume`。执行失败不返回 HTTP 错误，结果文本为错误说明，并推送 `session.tool status=failed`。
4. `approve=true` 且 `kind=capability`：只 `Resume(approve=true)`，agent-server 自己调用 mcp 或 function-tool。

等待确认超过 10 分钟：`cleanup` 把该确认当拒绝，`session.done status=cancelled`。

`CancelTurn`：置取消事件，取消到 agent-server 的流，已有文本保留，状态 `cancelled`。已结束则 `conflict`。取消对话不取消已经 `StartPack` 的打包任务。

`GetStatus`：`asyncio.gather` 调用 `data_center.GetStoreStatus` 与 `agent.ProbeModel`。单项异常变成 `{status:down, message}`，整个 RPC 仍成功。

## 系统依赖

| 方向 | 对象 | 用途 |
|------|------|------|
| 上游 | has | 会话、轮次、附件、工作台、MCP 页面 |
| 下游 | agent-server | `Run`、`Resume`、`ProbeModel` |
| 下游 | memory-server | 本轮成功后 `Save` |
| 下游 | mcp-server | 页面上的列表与保存 |
| 下游 | sim-control | `start_sim_tool` → `StartSession` |
| 下游 | onsite-server | `GetImages`、`pack_images` → `StartPack` |
| 下游 | data-center | 表与附件 FTP |
| 下游 | wsas | Publish |

不调用 rag-server。检索在 agent-server 内。

## 核心领域模型

```python
@dataclass
class Session:
    id: str
    agent: str          # knowledge | onsite
    owner_id: str
    title: str
    created_at: datetime
    updated_at: datetime

@dataclass
class Turn:
    id: str
    session_id: str
    role: str           # user | assistant
    text: str
    image_ids: list[str]
    citations: list[dict]
    status: str         # running | completed | failed | cancelled
    onsite_filter: dict

@dataclass
class Confirm:
    id: str
    turn_id: str
    tool: str
    kind: str           # business | capability
    arguments_json: str
    status: str         # waiting | approved | rejected | expired
```

业务工具登记：

| tool | 执行函数 | 下游 |
|------|----------|------|
| `start_sim_tool` | `tools.start_sim` | `sim_control.StartSession(tool_id)`，用户取当前 metadata |
| `pack_images` | `tools.pack_images` | `onsite.StartPack(names=arguments.ids)` |

## API 设计

```protobuf
service AgentSession {
  rpc CreateSession(CreateSessionRequest) returns (Session);
  rpc ListSessions(ListSessionsRequest) returns (ListSessionsResponse);
  rpc GetSession(IdRequest) returns (SessionDetail);
  rpc DeleteSession(IdRequest) returns (pucaibot.common.v1.Empty);
  rpc UploadAttachment(stream UploadAttachmentRequest) returns (Attachment);
  rpc GetAttachment(IdRequest) returns (stream pucaibot.common.v1.ByteChunk);
  rpc StartTurn(StartTurnRequest) returns (TurnAccepted);
  rpc Confirm(ConfirmRequest) returns (TurnAccepted);
  rpc CancelTurn(CancelTurnRequest) returns (pucaibot.common.v1.Empty);
  rpc GetStatus(pucaibot.common.v1.Empty) returns (WorkbenchStatus);
  rpc ListMcpServers(pucaibot.common.v1.Empty) returns (McpServers);
  rpc PutMcpServers(McpServers) returns (McpServers);
  rpc ListMcpTools(pucaibot.common.v1.Empty) returns (McpTools);
}
message CreateSessionRequest { string agent = 1; string title = 2; }
message StartTurnRequest {
  string session_id = 1;
  string text = 2;
  repeated string image_ids = 3;
  string project = 4;       // 仅 onsite
  string site_version = 5;  // 仅 onsite
}
message TurnAccepted { string turn_id = 1; string status = 2; }
message ConfirmRequest { string session_id = 1; string confirm_id = 2; bool approve = 3; }
```

`PutMcpServers` 在本服务检查 `role=admin`，非超管 `permission_denied`，不把请求转到 mcp-server。列表接口原样转发。

`UploadAttachment` 第一条消息：`content_type`、`filename`。只允许 `image/png`、`image/jpeg`、`image/webp`，总大小 ≤ 10 MiB，超出 `too_large`。

## 数据存储设计

schema `pucaibot_agent`：

```sql
CREATE TABLE sessions (
  id TEXT PRIMARY KEY,
  agent TEXT NOT NULL CHECK (agent IN ('knowledge', 'onsite')),
  owner_id TEXT NOT NULL,
  title TEXT NOT NULL DEFAULT '',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX sessions_owner_agent_updated ON sessions (owner_id, agent, updated_at DESC);

CREATE TABLE turns (
  id TEXT PRIMARY KEY,
  session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
  role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
  text TEXT NOT NULL DEFAULT '',
  image_ids JSONB NOT NULL DEFAULT '[]',
  citations JSONB NOT NULL DEFAULT '[]',
  images JSONB NOT NULL DEFAULT '[]',
  status TEXT NOT NULL,
  onsite_filter JSONB NOT NULL DEFAULT '{}',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX turns_session ON turns (session_id, created_at);

CREATE TABLE confirms (
  id TEXT PRIMARY KEY,
  turn_id TEXT NOT NULL REFERENCES turns(id) ON DELETE CASCADE,
  tool TEXT NOT NULL,
  kind TEXT NOT NULL,
  arguments_json TEXT NOT NULL,
  summary TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE attachments (
  id TEXT PRIMARY KEY,
  owner_id TEXT NOT NULL,
  content_type TEXT NOT NULL,
  size_bytes BIGINT NOT NULL,
  ftp_key TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  referenced_at TIMESTAMPTZ
);
```

FTP 键：`chat-attachments/<owner_id>/<id>`。

删除会话时同时删轮次、确认、该会话短期记忆（`memory` 侧由 `DeleteSession` 调 data-center 删 `memory-{session_id}`），并删仅被本会话引用的附件。

## 消息/异步设计

`runner.run` 是 `asyncio.Task`，任务表 `dict[turn_id, Task]`。进程启动时把残留 `running` 轮次改为 `failed`，错误文案「服务重启，本轮中断」。确认超时扫描每 30 秒一次。附件清理每小时一次：`referenced_at IS NULL AND created_at < now()-24h`。事件只经 `wsas.Publish`，payload 必带 `agent`、`session_id`、`turn_id`。
