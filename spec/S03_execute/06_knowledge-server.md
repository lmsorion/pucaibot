# knowledge-server

知识文档与工具包的属主。页面规则见 [04](../S02_plan/04_知识文档管理.md)、[06](../S02_plan/06_工具上传.md)。

## 功能职责

管元数据、分块文本、标签、审核、解析和预览。向量交给 rag-server。

## 实现功能

```text
services/knowledge/
  servicer.py
  service.py           CRUD、权限、后台入库入口
  ingest/
    pipeline.py        run(doc_id)
    docx.py  markdown.py  html.py  html_bundle.py  pdf.py  doc_legacy.py
    chunker.py         split(text, limit=1800)
    purpose.py         第 0 块与提示词生成
  preview.py
  repo.py
  cleanup.py
```

配置：`KNOWLEDGE_MAX_UPLOAD_MB=100`，`SOFFICE_TIMEOUT_SECONDS=120`，`SOFFICE_PARALLEL=2`。镜像额外安装 `libreoffice-writer-nogui`、`fonts-noto-cjk`，内存上限 1Gi。

## 业务流程

`CreateDocument` 在返回前同步校验，失败不写库：

| 项 | document | tool_package |
|----|----------|--------------|
| 后缀 | `.doc` `.docx` `.md` `.markdown` `.html` `.htm` `.pdf` `.zip` | 不限制后缀，但不解析正文 |
| 用途 | 去空白后 1–300 字 | 同左 |
| 重名 | 按文件名精确匹配，`replace` / `reject` / `keep` | 同左 |
| 别名 | 无 | `aliases` 字符串数组 |
| 大小 | ≤ `max_upload_mb` | 同左 |

`replace`：沿用最早一篇的 id，删掉其余同名行，清旧 FTP、分块和向量，保留 `sim_tool_ids` 与标签，`audited=false`。`reject`：`conflict`。`keep`：新 id。

通过后写 `status=processing`，写标签关系，返回文档对象。`pipeline.run` 在后台：

1. 文件落到临时目录。
2. 按格式解析成 `list[RawChunk]`（`section`、`text`、可选图片字节）。工具包跳过解析，只生成用途块。
3. `chunker.split`：超 1800 字时按空行、换行、句末标点、逗号拆，仍超长按字符切。后续块不重复挂同一张图。
4. 插入 ordinal 0：`section=文档用途`，文本 `文档用途提示词：<purpose>`。工具包文本为：

```text
【工具包】用途：<purpose_prompt>
常用称呼：<alias1>、<alias2>
文件：<filename>
```

`section` 为「工具用途」。

5. FTP 目录 `knowledge/<文件名>_<用途前 24 字>__<id 前 8 位>/` 或 `tools/` 同样规则。写入原文、`preview.html`、`media/`、`assets/`。
6. `repo.replace_chunks`：同一事务先删后插。
7. `rag.Index`。返回条数必须等于分块数，否则当失败。
8. `status=ready`，推送 `knowledge.doc.status`。
9. 任何异常：`status=failed`，`error` 为原因，推送事件，并尽力删本次 FTP 与向量。

`.doc` 在 `doc_legacy.py`：Tika `PUT /tika` Accept HTML → 失败则 Accept text/plain → 再失败则 `soffice --headless --convert-to docx`。信号量限制同时 2 个 soffice。

`GeneratePurpose`：抽出纯文本前若干字，`llm.Complete` 非流式，提示模型只输出用途，截断到 300 字。不写库。`RegeneratePurpose` 用已存原文走同一函数。

`UpdateDocument` 字段掩码：出现 `purpose_prompt` 才改第 0 块并 `rag.UpsertVector`；`tag_ids`、`sim_tool_ids` 只改关系。`sim_tool_ids` 每个都要在 `sim_control.ListTools` 中存在。

权限：`can_delete` 为超管，或上传者且 `audited=false`。`can_audit` 仅超管。标签的创建和删除仅超管。审核不参与检索过滤。

## 系统依赖

| 方向 | 对象 | 用途 |
|------|------|------|
| 上游 | has | 知识库页、工具上传页 |
| 上游 | note-server | `CreateDocument` |
| 上游 | sim-control | `ListDocuments(sim_tool_id)` |
| 下游 | tika:9998 | `.doc` |
| 下游 | rag-server | Index、UpsertVector、Delete、Search |
| 下游 | llm-gateway | 用途提示词 |
| 下游 | sim-control | 校验工具 id |
| 下游 | data-center | 表与 FTP |
| 下游 | wsas | `knowledge.doc.status` |

## 核心领域模型

```python
@dataclass
class Document:
    id: str
    filename: str
    kind: str            # document | tool_package
    format: str
    status: str          # processing | ready | failed
    error: str
    chunk_count: int
    purpose_prompt: str
    aliases: list[str]
    sim_tool_ids: list[str]
    ftp_dir: str
    source_key: str
    has_html_preview: bool
    bundle_assets: list[dict]
    uploaded_by_id: str
    audited: bool

@dataclass
class Chunk:
    document_id: str
    ordinal: int         # 0 为用途块
    section: str
    text: str            # ≤ 1800
    image_key: str
```

HTML 包在 `html_bundle.inspect` 中校验：恰好一个 html；去掉单层根目录；禁止 `..` 与绝对路径；资源后缀白名单；文件数 ≤ 400；解压合计 ≤ 80 MB；单文件 ≤ 30 MB；拒绝加密 zip。失败信息带具体路径。

## API 设计

```protobuf
service Knowledge {
  rpc ListDocuments(ListDocumentsRequest) returns (ListDocumentsResponse);
  rpc GetDocument(IdRequest) returns (Document);
  rpc CreateDocument(stream CreateDocumentRequest) returns (CreateDocumentResponse);
  rpc GeneratePurpose(stream FileOnly) returns (PurposeDraft);
  rpc RegeneratePurpose(IdRequest) returns (PurposeDraft);
  rpc UpdateDocument(UpdateDocumentRequest) returns (Document);
  rpc SetAudit(SetAuditRequest) returns (Document);
  rpc DeleteDocument(IdRequest) returns (pucaibot.common.v1.Empty);
  rpc GetPreview(IdRequest) returns (stream pucaibot.common.v1.ByteChunk);
  rpc GetSiteFile(SiteFileRequest) returns (stream pucaibot.common.v1.ByteChunk);
  rpc GetFile(IdRequest) returns (stream pucaibot.common.v1.ByteChunk);
  rpc GetMedia(MediaRequest) returns (stream pucaibot.common.v1.ByteChunk);
  rpc ListTags(pucaibot.common.v1.Empty) returns (TagList);
  rpc CreateTag(NameRequest) returns (Tag);
  rpc DeleteTag(IdRequest) returns (DeleteTagResponse);
  rpc Search(SearchRequest) returns (SearchResponse);
}
message CreateDocumentRequest {
  oneof part {
    CreateMeta meta = 1;
    pucaibot.common.v1.FileChunk chunk = 2;
  }
}
message CreateMeta {
  string filename = 1;
  string kind = 2;
  string purpose_prompt = 3;
  repeated string tag_ids = 4;
  string on_duplicate = 5; // replace | reject | keep
  repeated string aliases = 6;
}
message UpdateDocumentRequest {
  string id = 1;
  optional string purpose_prompt = 2;
  repeated string tag_ids = 3;
  bool tag_ids_set = 4;
  repeated string sim_tool_ids = 5;
  bool sim_tool_ids_set = 6;
  repeated string aliases = 7;
  bool aliases_set = 8;
}
message SearchRequest { string query = 1; int32 top_k = 2; string kind = 3; }
```

`GetSiteFile.path` 拒绝 `..`、绝对路径和空字节。预览与站点文件响应头 `Cache-Control: private, max-age=300`。

`Search` 调 `rag.Search(collection=pucaibot_chunks)`。向量为空时不再次查询；全文兜底只发生在 agent-server 的对话检索里（rag-server 自己调 `SearchChunkText`）。调试检索与对话检索共用 `rag.Search`。

## 数据存储设计

schema `pucaibot_knowledge`：

```sql
CREATE TABLE documents (
  id TEXT PRIMARY KEY,
  filename TEXT NOT NULL,
  kind TEXT NOT NULL CHECK (kind IN ('document', 'tool_package')),
  format TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL,
  error TEXT NOT NULL DEFAULT '',
  chunk_count INT NOT NULL DEFAULT 0,
  purpose_prompt TEXT NOT NULL,
  aliases JSONB NOT NULL DEFAULT '[]',
  sim_tool_ids JSONB NOT NULL DEFAULT '[]',
  ftp_dir TEXT NOT NULL DEFAULT '',
  source_key TEXT NOT NULL DEFAULT '',
  has_html_preview BOOLEAN NOT NULL DEFAULT FALSE,
  bundle_assets JSONB NOT NULL DEFAULT '[]',
  uploaded_by_id TEXT NOT NULL,
  uploaded_by_username TEXT NOT NULL,
  uploaded_by_display_name TEXT NOT NULL,
  uploaded_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  audited BOOLEAN NOT NULL DEFAULT FALSE,
  audited_at TIMESTAMPTZ,
  audited_by_id TEXT,
  audited_by_username TEXT
);
CREATE INDEX documents_filename ON documents (filename);
CREATE INDEX documents_kind_uploaded ON documents (kind, uploaded_at DESC);

CREATE TABLE tags (
  id BIGSERIAL PRIMARY KEY,
  name TEXT NOT NULL UNIQUE,
  created_by TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE document_tags (
  document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  tag_id BIGINT NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
  PRIMARY KEY (document_id, tag_id)
);
CREATE TABLE chunks (
  document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  ordinal INT NOT NULL,
  filename TEXT NOT NULL,
  kind TEXT NOT NULL,
  section TEXT NOT NULL DEFAULT '',
  text TEXT NOT NULL,
  image_key TEXT NOT NULL DEFAULT '',
  tsv tsvector GENERATED ALWAYS AS (to_tsvector('simple', section || ' ' || text)) STORED,
  PRIMARY KEY (document_id, ordinal)
);
CREATE INDEX chunks_tsv ON chunks USING GIN (tsv);
CREATE INDEX chunks_trgm ON chunks USING GIN (text gin_trgm_ops);

CREATE TABLE cleanup_jobs (
  id BIGSERIAL PRIMARY KEY,
  document_id TEXT NOT NULL,
  target TEXT NOT NULL CHECK (target IN ('ftp', 'vector')),
  ftp_dir TEXT NOT NULL DEFAULT '',
  attempts INT NOT NULL DEFAULT 0,
  last_error TEXT NOT NULL DEFAULT '',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
```

`zhparser` 不作为启动依赖。没有该扩展时用上面的 `simple` + `pg_trgm`。FTP 不写 `meta.json`。

## 消息/异步设计

`pipeline.run` 每个文档一个 Task，键为 `doc_id`。重启时：

```sql
UPDATE documents SET status='failed', error='服务重启，入库中断，请重新上传'
WHERE status='processing';
```

`cleanup.py` 每 10 分钟取 `attempts < 8` 的任务，分别调 `rag.Delete` 或 FTP 删除，成功则删任务行。推送 payload：`doc_id`、`filename`、`status`、`chunk_count`、`error`、`action`（`created` 或 `replaced`），只推给 `uploaded_by_id`。
