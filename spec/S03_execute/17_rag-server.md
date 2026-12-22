# rag-server

向量的写入、删除和检索。分块正文的权威副本在 knowledge-server。

## 功能职责

调用 llm-gateway 做 embedding，经 data-center 写入 Milvus 或 Qdrant。知识库向量未命中时，只读调用 `SearchChunkText`。

## 实现功能

```text
services/rag/
  servicer.py
  service.py
  embed.py         批量，每批 32 条
  collections.py   允许的集合与主键规则
```

允许的集合：

| 集合 | 后端 | 主键 | 写入方 |
|------|------|------|--------|
| `pucaibot_chunks` | Milvus | `<doc_id>:<ordinal>` | knowledge-server |
| `pucaibot_onsite_images` | Qdrant | `filename` | onsite-server |

其他集合名 `invalid_argument`。现网名 `aibot_chunks`、`aibot_onsite`、`onsite_images` 直接拒绝。

## 业务流程

`Index`：

1. 校验集合与条数。空列表表示清空该主键前缀下的向量后写 0 条，仍算成功。
2. 向量文本：知识库用 `section + "\n" + text`；外场用调用方传入的 `text`（说明拼接结果）。
3. `embed.batches` → `llm.Embed`。
4. `data_center.ReplaceVectors`。返回写入条数，必须等于请求条数，否则 `bad_gateway`。
5. 先删该 doc_id 或 filename 的旧点，再插入，两步由 data-center 顺序执行。失败时调用方重试整次 Index。

`UpsertVector`：只替换一个主键，用于用途块更新。

`Delete`：按 `doc_id` 前缀或 `filename` 删除。

`Search`：

1. 问题 `Embed` 一条。
2. 按集合查询，`top_k` 默认随请求，最大 20（外场对话默认 20，由调用方传入）。
3. 知识库：结果为空时 `data_center.SearchChunkText(query, top_k, kind)`，分数记 0，`source=lexical`。
4. 外场：稠密分数低于 `RAG_DENSE_MIN_SCORE`（默认 0.25）的丢弃。文件名和词法检索不在本服务，由 onsite-server 查自己的表。

检索不看 `audited`。

## 系统依赖

| 方向 | 对象 | 用途 |
|------|------|------|
| 上游 | knowledge-server | Index、UpsertVector、Delete、Search |
| 上游 | onsite-server | 同上 |
| 上游 | agent-server | Search |
| 下游 | llm-gateway | Embed |
| 下游 | data-center | ReplaceVectors、SearchVectors、DeleteVectors、SearchChunkText |

禁止调用 knowledge-server 与 onsite-server。

## 核心领域模型

```python
@dataclass
class VectorItem:
    pk: str
    doc_id: str
    ordinal: int
    filename: str
    kind: str
    section: str
    text: str          # 副本，Milvus 字段上限 16384 字符，写入前截断
    image_key: str

@dataclass
class Hit:
    pk: str
    score: float
    filename: str
    text: str
    source: str        # vector | lexical
```

## API 设计

```protobuf
service Rag {
  rpc Index(IndexRequest) returns (IndexResponse);
  rpc UpsertVector(IndexRequest) returns (IndexResponse);
  rpc Delete(DeleteRequest) returns (pucaibot.common.v1.Empty);
  rpc Search(SearchRequest) returns (SearchResponse);
}
message IndexRequest {
  string collection = 1;
  string doc_id = 2;     # 外场时为空，主键在 items[].pk
  repeated VectorItem items = 3;
}
message IndexResponse { int32 count = 1; }
message DeleteRequest { string collection = 1; string doc_id = 2; string filename = 3; }
message SearchRequest {
  string collection = 1;
  string query = 2;
  int32 top_k = 3;
  string kind = 4;
  string project = 5;
  string site_version = 6;
}
```

`Index` 是一元。一批 embedding 在服务内部循环，不使用客户端流。

## 数据存储设计

无 postgres。向量库物理连接在 database-gateway。Milvus 字段与 [04](../S02_plan/04_知识文档管理.md) 的向量表一致：`pk`、`doc_id`、`ordinal`、`filename`、`kind`、`section`、`text`、`image_key`、`vector`。维度取 `llm.Embed` 返回的长度，集合已存在但维度不同则 `bad_gateway`，不自动删现网或新建同名集合。

Qdrant payload：`filename`、`guid`、`text`、`project`、`site_version`。过滤字段由 Search 请求传入，在 Qdrant payload filter 中使用。

## 消息/异步设计

无。失败返回给业务服务的后台任务，由它把文档标为 `failed` 或把镜像标为 `index_status=failed`。
