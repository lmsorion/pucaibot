# data-center

业务数据和文件的唯一入口。不解析文件，不生成向量，不判断页面权限。

## 功能职责

把各服务的类型化读写转成 database-gateway 的操作号。不提供通用 SQL。

## 实现功能

```text
services/data_center/
  servicer.py
  service.py
  ops.py           操作号常量，与 database-gateway 共用一份
  ftp.py           分片写入的临时拼接
```

一个 RPC 对应 gateway 的一次 `Exec`（或一次流式 FTP）。本服务不把多次业务步骤合成事务，除非方法名以 `Txn` 结尾。需要原子的地方在下面单独列出。

## 业务流程

`Exec` 前检查 schema、表、集合名。命中拒绝名单则 `permission_denied`，不发给 gateway。

`GetStoreStatus`：调用 `database_gateway.CheckAll`，原样返回五项。单项失败仍返回，`status=down`。

`SearchChunkText`：只读 `pucaibot_knowledge.chunks`，`tsv @@ plainto_tsquery('simple', query)`，不足时再用 `text ILIKE`。只允许 rag-server 调用（metadata 不带用户时，用调用方证书做不到；约定 metadata `x-user-id` 为空且 `x-service=rag-server`）。has 不会把这个方法暴露成 HTTP。

FTP：`FtpPut` 客户端流，第一片带 `key`，其后为字节。服务端流式转给 gateway，不在 data-center 落盘。`FtpGet` 支持 `offset` 与 `length`。

## 系统依赖

| 方向 | 对象 | 用途 |
|------|------|------|
| 上游 | iam、agent-session、knowledge-server、onsite-server、puc-version-server、sim-control、note-server、suggestion-server、mcp-server、memory-server、rag-server | 见下表 |
| 下游 | database-gateway | 全部物理访问 |

禁止被 has 直接调用。禁止调用业务层和 AI 层。

## 核心领域模型

无业务实体。请求字段与各服务表列同名。操作号是字符串，例如 `iam.users.get_by_username`。

## API 设计

```protobuf
service DataCenter {
  rpc GetStoreStatus(pucaibot.common.v1.Empty) returns (StoreStatus);
  rpc Exec(ExecRequest) returns (ExecResponse);
  rpc FtpPut(stream FtpPutRequest) returns (FtpObject);
  rpc FtpGet(FtpGetRequest) returns (stream pucaibot.common.v1.ByteChunk);
  rpc FtpDelete(FtpKey) returns (pucaibot.common.v1.Empty);
  rpc SearchChunkText(ChunkQuery) returns (ChunkHits);
  rpc ReplaceVectors(ReplaceVectorsRequest) returns (Count);
  rpc SearchVectors(VectorQuery) returns (VectorHits);
  rpc DeleteVectors(DeleteVectorsRequest) returns (pucaibot.common.v1.Empty);
}
message ExecRequest {
  string op = 1;
  string payload_json = 2; // 对象，不是 SQL
  bool txn = 3;
}
message ExecResponse { string payload_json = 1; }
```

`op` 清单（执行时按此实现，调用方不准自造）：

| op | 调用方 | 作用 |
|----|--------|------|
| `iam.users.get_by_username` | iam | 登录 |
| `iam.users.insert` | iam | Jenkins 首次登录 |
| `iam.users.update_password` | iam | 改密 |
| `redis.hgetall` `redis.hset` `redis.del` `redis.expire` `redis.scan` `redis.setnx` | iam、memory | 令牌、记忆、清扫锁 |
| `agent.sessions.insert/list/get/delete` | agent-session | 会话 |
| `agent.turns.insert/update/list` | agent-session | 轮次 |
| `agent.confirms.insert/get/update` | agent-session | 确认 |
| `agent.attachments.insert/get/mark/sweep` | agent-session | 附件索引 |
| `agent.turns.fail_running` | agent-session | 启动时收口 |
| `knowledge.documents.list/get/find_by_filename/upsert/update/delete` | knowledge | 文档 |
| `knowledge.chunks.replace` | knowledge | 先删后插，`txn=true` |
| `knowledge.tags.list/create/delete` | knowledge | 标签 |
| `knowledge.document_tags.replace` | knowledge | 整篇标签替换 |
| `onsite.images.list/get/upsert/delete/filenames` | onsite | 镜像 |
| `onsite.catalog.get/apply` | onsite | 目录 |
| `onsite.packs.insert/update/get/sweep` | onsite | 打包任务 |
| `onsite.cleanup.insert` | onsite | 删除失败重试 |
| `version.servers.list/upsert/delete` | puc-version | 清单 |
| `version.ssh.get/put` | puc-version | SSH，含口令列 |
| `version.scans.insert/update/get` | puc-version | 扫描 |
| `version.results.upsert` | puc-version | 单台结果 |
| `sim.sessions.list/get/allocate/update` | sim-control | `allocate` 为 `txn=true`，占端口 |
| `note.personal.list/insert/update/delete` | note | 个人笔记 |
| `note.bot.list/get/insert/update/delete/ensure_system` | note | 机器人笔记 |
| `note.merges.upsert` | note | 合并记录 |
| `suggestion.list/insert/update/delete` | suggestion | 建议 |
| `mcp.servers.replace_all/list` | mcp | 整表替换与读取 |
| `mcp.settings.get/put` | mcp | 总开关 |
| `memory.user.get/upsert` | memory | 长期摘要 |
| `redis.list_append/list_get/list_set/del` | memory、agent-session | 短期记忆 |

未知 `op` 返回 `unimplemented`，并带上 `op` 名，避免静默写错表。

`ReplaceVectors` 的 `collection` 只允许 `pucaibot_chunks`、`pucaibot_onsite_images`。

## 数据存储设计

无本地库。连接串只出现在 database-gateway。

拒绝的名字：schema `puc_aibot`、`puc_aibot_onsite`；集合 `aibot_chunks`、`aibot_onsite`、`onsite_images`。

## 消息/异步设计

无。同步转发。FTP 流随客户端取消而取消，已写的半截对象由调用方删除。
