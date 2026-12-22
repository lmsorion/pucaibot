# database-gateway

postgres、Milvus、Qdrant、redis、ftp 的唯一连接方。

## 功能职责

执行 data-center 传来的操作号。拒绝现网 aibot 正在使用的 schema 和集合。不接受 SQL 文本。

## 实现功能

```text
services/database_gateway/
  servicer.py
  check.py          CheckAll
  pg.py             操作号 → 参数化 SQL
  milvus.py
  qdrant.py
  redis_store.py
  ftp_store.py
  allow.py          schema / collection 白名单
```

`pg.py` 是一张字典：`op -> (sql, param_names)`。SQL 写在本文件，不从请求进入。新增表访问必须改这里并加测试，防止调用方拼接语句。

连接在启动时创建池：postgres 池 10，redis 一连接，FTP 一连接，Milvus / Qdrant 各一个客户端。

## 业务流程

`Exec`：

1. `allow.op(op)` 未知则 `unimplemented`。
2. 从 payload 取参数，缺必填字段 `invalid_argument`。
3. SQL 只使用白名单 schema。语句里出现 `puc_aibot` 或 `puc_aibot_onsite` 的测试用例必须失败。
4. `txn=true` 时在一个事务里执行该 op 登记的多条 SQL（例如 `knowledge.chunks.replace`、`sim.sessions.allocate`）。
5. 返回 JSON 行或 `{count}`。

`CheckAll` 对五项各设 3 秒超时：

| 项 | 怎样算 up |
|----|-----------|
| postgres | `SELECT 1`，且 `pucaibot_iam` 等 10 个 schema 都存在 |
| redis | `PING` |
| milvus | 集合 `pucaibot_chunks` 存在 |
| qdrant | 集合 `pucaibot_onsite_images` 存在 |
| ftp | 列出根目录成功 |

缺 schema 或集合时该项 `down`，message 写明缺什么，不自动创建。创建由 pg-init Job 和单独的向量初始化脚本做。

## 系统依赖

| 方向 | 对象 | 用途 |
|------|------|------|
| 上游 | data-center | 唯一调用方 |
| 下游 | 现网 postgres、Milvus、Qdrant | 不部署 |
| 下游 | 本 namespace 的 redis、ftp | 新建 |

环境变量：`PG_DSN`、`REDIS_URL`、`MILVUS_ADDR`、`QDRANT_URL`、`FTP_HOST`、`FTP_USER`、`FTP_PASSWORD`、`FTP_ROOT`。由 `gen-secret.py` 从 `/opt/aibot/config.toml` 生成，并强制把库名换成 `pucaibot_*`，禁止把现网 schema 写进 Secret。

## 核心领域模型

允许的 schema：`pucaibot_iam`、`pucaibot_agent`、`pucaibot_knowledge`、`pucaibot_onsite`、`pucaibot_version`、`pucaibot_sim`、`pucaibot_note`、`pucaibot_suggestion`、`pucaibot_mcp`、`pucaibot_memory`。

允许的集合：`pucaibot_chunks`、`pucaibot_onsite_images`。

拒绝：`puc_aibot`、`puc_aibot_onsite`、`aibot_chunks`、`aibot_onsite`、`onsite_images`。

## API 设计

```protobuf
service DatabaseGateway {
  rpc CheckAll(pucaibot.common.v1.Empty) returns (StoreStatus);
  rpc Exec(ExecRequest) returns (ExecResponse);
  rpc FtpPut(stream FtpPutRequest) returns (FtpObject);
  rpc FtpGet(FtpGetRequest) returns (stream pucaibot.common.v1.ByteChunk);
  rpc FtpDelete(FtpKey) returns (pucaibot.common.v1.Empty);
  rpc ReplaceVectors(ReplaceVectorsRequest) returns (Count);
  rpc SearchVectors(VectorQuery) returns (VectorHits);
  rpc DeleteVectors(DeleteVectorsRequest) returns (pucaibot.common.v1.Empty);
}
```

消息与 data-center 的同名消息字段一致，避免两边各写一套。data-center 转发时不改 op 名。

`SearchVectors` 的过滤只接受 `kind`、`project`、`site_version`、`doc_id`、`filename`。其它键忽略并记日志。

## 数据存储设计

本服务不保存业务数据。pg-init Job 只执行 `CREATE SCHEMA IF NOT EXISTS`，表由各服务设计中的 SQL 放进 `deploy/k8s/jobs/pg-init.yaml` 的后续 ConfigMap。Job 失败则不启动依赖库的服务。

Redis 逻辑库 0，键前缀只有 `iam-`、`memory-`、`iam-sweeper-lock`。FTP 根下只有 `knowledge/`、`tools/`、`onsite-images/`、`chat-attachments/`。gateway 不拒绝其它前缀，但调用方不得使用现网目录名；评审时对照这四项。

## 消息/异步设计

无。连接失败不重试到别的库。池耗尽返回 `unavailable`。
