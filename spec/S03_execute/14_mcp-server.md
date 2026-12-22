# mcp-server

外部 MCP 的配置、工具清单和调用。页面字段见 [13_MCP连接.md](../S02_plan/13_MCP连接.md)。

## 功能职责

保存服务器配置，维持连接，列出工具，执行 `Call`。不决定用户是否已经确认。

## 实现功能

```text
services/mcp/
  servicer.py
  service.py       PutServers、ListTools
  client.py        一个服务器一条会话
  risk.py          effective_risk(server, tool_name)
  repo.py
```

```python
class McpPool:
    async def reconnect_all(self, servers: list[Server]) -> list[ConnState]: ...
    async def call(self, server: str, tool: str, arguments: dict) -> str: ...
    def tools(self) -> list[Tool]: ...
```

传输二选一：`stdio`（`command` + `args`）或 `url`。实现使用官方 MCP Python SDK 的 stdio / streamable HTTP 客户端。保存后逐个重连，某个失败不回滚已写入的配置。

## 业务流程

`PutServers`：

1. 调用方应已是超管（agent-session 先拒绝）。这里再查 metadata，非 admin 则 `permission_denied`。
2. `name` 非空且唯一，否则 `invalid_argument`。
3. stdio 缺 `command`，或既没有 `command` 也没有 `url`：`invalid_argument`。
4. `risk` 只允许 `read`、`write_confirm_required`，默认后者。
5. 整表替换 `servers` 行。请求头里空字符串表示保留旧值（按 header 名合并），避免页面把掩码当成新密钥。
6. `reconnect_all`。返回项含 `connected`、`error`。

`ListTools`：只返回池里已连接会话缓存的工具，不在这次 RPC 里重新握手。

`Call`：按名找到会话，`tools/call`。超时 60 秒。把文本内容拼成一个字符串返回。连接已断则 `unavailable`。

`effective_risk`：`tool_risks[name]` 优先，否则服务器的 `risk`。

## 系统依赖

| 方向 | 对象 | 用途 |
|------|------|------|
| 上游 | agent-session | ListServers、PutServers、ListTools |
| 上游 | agent-server | ListTools、Call |
| 下游 | data-center | `pucaibot_mcp.servers` |
| 下游 | 配置里的命令或 URL | MCP 协议 |

## 核心领域模型

```python
@dataclass
class Server:
    name: str
    enabled: bool
    transport: str       # stdio | http
    command: str
    args: list[str]
    url: str
    headers: dict[str, str]
    risk: str
    tool_risks: dict[str, str]
    connected: bool
    error: str
```

`connected` 与 `error` 不入库，来自 `McpPool`。

## API 设计

```protobuf
service Mcp {
  rpc ListServers(pucaibot.common.v1.Empty) returns (ServerList);
  rpc PutServers(PutServersRequest) returns (ServerList);
  rpc ListTools(pucaibot.common.v1.Empty) returns (ToolList);
  rpc Call(CallRequest) returns (CallResponse);
}
message PutServersRequest {
  bool enabled = 1; // 总开关，false 时全部断开
  repeated ServerInput servers = 2;
}
message CallRequest {
  string server = 1;
  string name = 2;
  string arguments_json = 3;
}
message CallResponse { string text = 1; }
```

`ListServers` 的 header 只返回 `headers_set: repeated string`（名称），不返回值。`command` 对登录用户可见。

## 数据存储设计

schema `pucaibot_mcp`：

```sql
CREATE TABLE servers (
  name TEXT PRIMARY KEY,
  enabled BOOLEAN NOT NULL,
  transport TEXT NOT NULL,
  command TEXT NOT NULL DEFAULT '',
  args JSONB NOT NULL DEFAULT '[]',
  url TEXT NOT NULL DEFAULT '',
  headers JSONB NOT NULL DEFAULT '{}',
  risk TEXT NOT NULL,
  tool_risks JSONB NOT NULL DEFAULT '{}',
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE settings (
  id INT PRIMARY KEY DEFAULT 1 CHECK (id = 1),
  enabled BOOLEAN NOT NULL DEFAULT TRUE
);
```

`headers` 整段按应用层加密后存 bytea 的话会阻碍按名合并。本设计改为：值以 `enc:v1:` 前缀加 Secret 中的 `MCP_HEADER_KEY` 做 Fernet 加密后放进 JSON。列表接口解密只用于重连，不返回。

进程启动时 `repo.load` + `reconnect_all`。

## 消息/异步设计

无队列。`Call` 同步等待。重连在 `PutServers` 内顺序执行，一台超时不阻塞已经成功的连接状态回写。
