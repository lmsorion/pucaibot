# 支撑功能 · MCP 连接

共同约定见 [01_实施计划.md](01_实施计划.md) 第 6 节。

管理员维护 MCP 服务列表，登录用户可以查看连接状态和已发现的工具。MCP 属于 AI 层，页面请求先进入 agent-session，再由它调用 mcp-server。对话里执行 MCP 工具不走本页的 HTTP，而是 agent-server 调 `mcp.Call`，见 [10_知识库对话.md](10_知识库对话.md) 与 [11_外场助手对话.md](11_外场助手对话.md)。

配置存在 postgres schema `pucaibot_mcp`（由 mcp-server 经 data-center 读写）。保存后 mcp-server 按新配置重连，不要求重启进程。密钥字段在响应里只显示是否已设置，不回显原文。

```mermaid
sequenceDiagram
  participant Web as pucaibot_web
  participant Has as has
  participant Sess as agent_session
  participant Mcp as mcp_server
  Web->>Has: PUT /api/v1/mcp/servers
  Has->>Sess: PutMcpServers
  Sess->>Mcp: PutServers
  Mcp->>Mcp: 保存并重连
  Mcp-->>Web: 各服务连接状态
```

一条 MCP 服务的请求字段：

| 字段 | 必填 | 说明 |
|------|------|------|
| `name` | 是 | 唯一名称 |
| `enabled` | 否 | 默认 true |
| `transport` | 二选一 | `stdio` 或留空改用 `url` |
| `command` | stdio 时必填 | 可执行文件 |
| `args` | 否 | 字符串数组 |
| `url` | URL 方式时必填 | 远程 MCP 地址 |
| `headers` | 否 | 字符串到字符串的映射，例如 Authorization |
| `risk` | 否 | 该服务下工具的默认风险等级：`read`（直接执行）或 `write_confirm_required`（默认，对话中先让用户确认） |
| `tool_risks` | 否 | 按工具名覆盖风险等级，如 `{ "run": "write_confirm_required" }` |

## GET /api/v1/mcp/servers

登录用户。has → `agent_session.ListMcpServers` → `mcp.ListServers`。

成功 `200`：

```json
{
  "enabled": true,
  "items": [
    {
      "name": "remote-shell",
      "transport": "stdio",
      "enabled": true,
      "connected": false,
      "error": "",
      "command": "python",
      "args": ["-m", "mcp_server_remote_shell"],
      "url": "",
      "headers_set": [],
      "risk": "write_confirm_required",
      "tool_risks": {}
    }
  ]
}
```

`headers_set` 只列出已配置的头名称，不含值。现网状态页对登录用户可见，所以非超管也返回 `command`；但属于密钥的头的值一律不返回。

骨架阶段：未实现，501，`service=agent-session`，`method=ListMcpServers`。

## PUT /api/v1/mcp/servers

仅超管。非超管 403，在 agent-session 内根据 metadata 的角色拒绝。

```json
{
  "enabled": true,
  "servers": []
}
```

`servers` 必须是数组。名称重复 400。stdio 缺 `command`、或既没有 `command` 也没有 `url`，返回 400。

has → `agent_session.PutMcpServers` → `mcp.PutServers`。mcp-server 先写入 data-center，再逐个重连。某个服务连不上不回滚配置，该项 `connected=false` 且 `error` 为原因，HTTP 仍是 200。

成功 `200`，正文与 GET 相同，并多一个 `"message": "配置已保存并已尝试重连"`。

骨架阶段：未实现，501，`method=PutMcpServers`。

## GET /api/v1/mcp/tools

登录用户。has → `agent_session.ListMcpTools` → `mcp.ListTools`。返回已连接服务上缓存的工具，不在这个查询里重新握手。

成功 `200`：

```json
{
  "items": [
    { "server": "remote-shell", "name": "run", "description": "…", "risk": "write_confirm_required" }
  ]
}
```

没有已连接服务时 `items` 为空数组，状态仍是 200。

骨架阶段：未实现，501，`method=ListMcpTools`。

## proto

| 方法 | 调用方 | 骨架 |
|------|--------|------|
| `agent_session.ListMcpServers` `PutMcpServers` `ListMcpTools` | has | 未实现 |
| `mcp.ListServers` `PutServers` `ListTools` | agent-session | 未实现 |
| `mcp.ListTools` `mcp.Call` | agent-server（对话中取工具清单与执行） | 未实现 |
