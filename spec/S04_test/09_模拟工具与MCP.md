# 模拟工具与 MCP

模拟工具见 [12_模拟工具.md](../S02_plan/12_模拟工具.md)，MCP 见 [13_MCP连接.md](../S02_plan/13_MCP连接.md)。

## 模拟工具

| 编号 | 套件 | 层级 | 前置 | 步骤 | 期望 |
|------|------|------|------|------|------|
| SM-01 | 骨架 | 接口 | 配置有一个 echo | `GET /sim/tools` | 200；含该 id、name、summary；不含 command |
| SM-02 | 业务 | 接口 | — | `POST /sessions`，tool_id 不存在 | 404 |
| SM-03 | 业务 | 链路 | 用户已有 3 个 running | 再启动 | 409；没有第 4 次 Spawn |
| SM-04 | 业务 | 链路 | 全集群 running 已有 16 个 | 另一用户启动 | 409 |
| SM-05 | 业务 | 链路 | 端口池被占满 | 启动 | 409 |
| SM-06 | 业务 | 链路 | 配额允许 | 启动 | 201；`port` 在 19200–19299；`public_url` 主机是 `10.161.42.169`；`sim.status=running` |
| SM-07 | 业务 | 单元 | 两个 StartSession 并发，只剩一个端口 | 同时调用 | 只有一个成功；`sim.sessions.allocate` 不会把同一 port 写给两行 |
| SM-08 | 业务 | 链路 | Spawn 返回错误 | 启动 | HTTP 502；会话不是 running，端口可再次分配 |
| SM-09 | 业务 | 接口 | 他人的 running 会话 | 普通用户心跳或停止 | 404 或 403；超管可以 |
| SM-10 | 业务 | 链路 | running | 心跳 | `idle_deadline` 约为现在加 600 秒 |
| SM-11 | 业务 | 单元 | `idle_deadline` 已过 | reaper 跑一次 | Stop 被调用；状态 `expired`；推送 `sim.status` |
| SM-12 | 业务 | 链路 | 页面启动与对话确认启动各一次 | 列会话 | 两条都计入该用户配额 |
| SM-13 | 业务 | 接口 | 工具 id 在配置中，知识库有关联文档 | `GET /tools/{id}` | `documents` 来自 `ListDocuments(sim_tool_id)` |
| SM-14 | 业务 | 单元 | worker 收到 port=18081 | Spawn | `invalid_argument`；不绑定该端口 |
| SM-15 | 业务 | 链路 | 普通用户列会话，超管列会话 | GET sessions | 普通用户只有自己的；超管看到全部；`quota` 数字与配置一致 |

## MCP

| 编号 | 套件 | 层级 | 前置 | 步骤 | 期望 |
|------|------|------|------|------|------|
| MC-01 | 业务 | 接口 | 普通用户 | `PUT /api/v1/mcp/servers` | 403；mcp-server 未被调用 |
| MC-02 | 业务 | 接口 | 超管 | 两条同名，或 stdio 缺少 command | 400；旧配置还在 |
| MC-03 | 业务 | 链路 | 一台 URL 不可达 | PUT 整表 | 200；该行 `connected=false` 且 `error` 非空；可达的那台 `connected=true`；配置已落库 |
| MC-04 | 业务 | 接口 | headers 里有 Authorization | GET servers | `headers_set` 只有名称；响应正文没有密钥值 |
| MC-05 | 业务 | 接口 | PUT 时某个 header 值为空 | 保存 | 该名称保留旧密钥，不把空字符串写进去 |
| MC-06 | 业务 | 单元 | 服务器 `risk=read`，`tool_risks.run=write_confirm_required` | `effective_risk` | `run` 需要确认；其它工具为 read |
| MC-07 | 业务 | 接口 | 无已连接服务器 | `GET /mcp/tools` | 200；`items=[]`；这次请求不重新握手 |
| MC-08 | 业务 | 链路 | 工具已连接 | agent-server 在用户同意后 `Call` | 返回文本；超时为 60 秒时错误是 unavailable，不会改挂到别的服务器 |
| MC-09 | 业务 | 单元 | 总开关 enabled=false | PUT | 池中连接全部断开；ListTools 为空 |
