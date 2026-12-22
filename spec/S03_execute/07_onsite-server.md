# onsite-server

外场镜像的说明、目录、打包和导出。页面规则见 [05](../S02_plan/05_外场助手镜像管理.md)。身份是文件名，不是数字 id。

## 功能职责

保存说明和包文件，把检索文本交给 rag-server。打包在后台完成。

## 实现功能

```text
services/onsite/
  servicer.py
  service.py       上传、改说明、删除、检索入口
  catalog.py       选项与标签目录
  pack.py          PackJob
  export.py        xlsx
  names.py         文件名校验
  repo.py
```

```python
ARCHIVE_EXTS = (".tar.gz", ".tgz", ".zip", ".tar", ".iso")
MAX_BYTES = 8 * 1024 ** 3
PACK_SELECTED_MAX = 30
PACK_FILTER_MAX = 300
REQUIRED_TAG_KINDS = ("服务", "业务")
```

`names.safe(filename)`：去掉路径，拒绝 `<>:"|?*`、`..`、控制字符，长度 1–240。

## 业务流程

`CreateImage`：

1. 收齐说明后再收分片，边收边写临时文件，累计超过 8 GB 则删临时文件并 `too_large`。
2. 后缀不在白名单、项目或现场版本为空、标签「服务」「业务」缺值：`invalid_argument`，文案「请选择必填项：…」。
3. 同名且 `replace=false`：`conflict`。
4. `replace=true`：沿用原 guid；未传的说明字段保留。否则生成 20 位 `[0-9a-z]` guid。
5. 操作人写入标签「操作人」，值是当前用户 `display_name`，不采用请求体。
6. FTP 键 `onsite-images/<filename>`。覆盖时先删旧对象再写。
7. upsert `images`。
8. `index_text()` 拼接文件名、项目、现场版本、描述、标签、操作人，调 `rag.Index(collection=pucaibot_onsite_images, id=filename)`。向量失败时说明仍保留，`index_status=failed`。
9. 返回 201。

`UpdateImage`：文件必须已在表中，否则 `not_found`。必填项与新建相同。guid 和操作人标签不被表单覆盖。说明变化才重新 Index。

`StartPack`：

1. `names` 与筛选至少一种，否则 `invalid_argument`。
2. 勾选超过 30 个 `invalid_argument`。按筛选解析出的文件超过 300 个只取前 300。合计大小超过 8 GB `too_large`。
3. 插入 `pack_jobs`，`status=running`，返回 202。
4. `pack.run`：超过 30 个时每 30 个一个内层 zip，再打外层 zip。每完成一个文件 `Publish pack.progress`。结束 `Publish pack.done`。
5. 任务 `owner_id` 不是当前用户时，查询和下载都 `not_found`。

`Search` 三路，结果按文件名去重：

| 路 | 实现 |
|----|------|
| 向量 | `rag.Search`，集合 `pucaibot_onsite_images` |
| 文件名 | `images.filename ILIKE` |
| 词法 | `project`、`site_version`、`description`、`tags` 的 `ILIKE` |

`GetImages` 供 agent-session 按文件名批量取元数据，缺的名字放进 `missing`，不报错。

`Reindex`：按表全量重送 `rag.Index`。数量大时后台跑，推送 `reindex.progress` / `reindex.done`。小批量（实现阈值 50）可同步返回 `{indexed}`。

## 系统依赖

| 方向 | 对象 | 用途 |
|------|------|------|
| 上游 | has | 镜像页 |
| 上游 | agent-session | `GetImages`、确认后的 `StartPack` |
| 下游 | rag-server | Index、Delete、Search |
| 下游 | data-center | 表、FTP |
| 下游 | wsas | 打包与重建索引进度 |

## 核心领域模型

```python
@dataclass
class Image:
    filename: str          # 主键
    guid: str
    bytes: int
    project: str
    site_version: str
    description: str
    note: str
    op_time: datetime
    operator: str
    tags: dict[str, list[str]]
    ftp_key: str
    index_status: str      # indexed | failed | pending
    uploaded_by: str

@dataclass
class PackJob:
    id: str
    owner_id: str
    status: str            # running | completed | failed
    done: int
    total: int
    message: str
    file_path: str         # 本地卷上的 zip
    expires_at: datetime
```

保留标签类型名不能当自定义类型：项目、描述、现场版本、操作时间、操作人、文件名。「服务」「业务」不能删类型，可以删取值。删目录项不改已经写在镜像上的 `tags`。

## API 设计

```protobuf
service Onsite {
  rpc ListImages(ListImagesRequest) returns (ListImagesResponse);
  rpc ListFilenames(ListImagesRequest) returns (FilenameList);
  rpc CreateImage(stream CreateImageRequest) returns (Image);
  rpc UpdateImage(UpdateImageRequest) returns (Image);
  rpc UpdateCatalog(CatalogOp) returns (Catalog);
  rpc GetImageFile(FileRequest) returns (stream pucaibot.common.v1.ByteChunk);
  rpc StartPack(StartPackRequest) returns (PackJob);
  rpc GetPack(IdRequest) returns (PackJob);
  rpc GetPackFile(IdRequest) returns (stream pucaibot.common.v1.ByteChunk);
  rpc Export(ListImagesRequest) returns (stream pucaibot.common.v1.ByteChunk);
  rpc DeleteImage(NameRequest) returns (pucaibot.common.v1.Empty);
  rpc DeleteImages(NamesRequest) returns (BatchDeleteResult);
  rpc Reindex(pucaibot.common.v1.Empty) returns (ReindexResult);
  rpc Search(SearchRequest) returns (SearchResponse);
  rpc GetImages(NamesRequest) returns (GetImagesResponse);
}
message CreateImageRequest {
  oneof part {
    ImageNote note = 1; // filename, project, site_version, description, note, op_time, tags, replace
    pucaibot.common.v1.FileChunk chunk = 2;
  }
}
message CatalogOp { string kind = 1; string field = 2; string value = 3; }
message StartPackRequest {
  repeated string names = 1;
  string project = 2;
  string site_version = 3;
  map<string, string> tags = 4;
}
message FileRequest { string name = 1; int64 range_start = 2; int64 range_end = 3; }
```

`GetImageFile` / `GetPackFile`：`range_end=0` 表示到文件尾。has 把 HTTP `Range` 填进这两个字段，响应 206 时由 has 写 `Content-Range`。

`Export` 列：文件名、项目、现场版本、描述、操作时间、操作人、各标签类型、guid。文件名 `onsite-images-<YYYYMMDD>.xlsx`。无命中时只输出表头。

## 数据存储设计

schema `pucaibot_onsite`：

```sql
CREATE TABLE images (
  filename TEXT PRIMARY KEY,
  guid TEXT NOT NULL,
  bytes BIGINT NOT NULL,
  project TEXT NOT NULL,
  site_version TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  note TEXT NOT NULL DEFAULT '',
  op_time TIMESTAMPTZ NOT NULL,
  operator TEXT NOT NULL,
  tags JSONB NOT NULL DEFAULT '{}',
  ftp_key TEXT NOT NULL,
  index_status TEXT NOT NULL,
  uploaded_by TEXT NOT NULL,
  uploaded_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE catalog_options (
  field TEXT NOT NULL,
  value TEXT NOT NULL,
  PRIMARY KEY (field, value)
);
CREATE TABLE catalog_tags (
  tag_type TEXT NOT NULL,
  value TEXT NOT NULL DEFAULT '',
  PRIMARY KEY (tag_type, value)
);
CREATE TABLE pack_jobs (
  id TEXT PRIMARY KEY,
  owner_id TEXT NOT NULL,
  status TEXT NOT NULL,
  done INT NOT NULL DEFAULT 0,
  total INT NOT NULL,
  message TEXT NOT NULL DEFAULT '',
  file_path TEXT NOT NULL DEFAULT '',
  expires_at TIMESTAMPTZ NOT NULL
);
CREATE TABLE cleanup_jobs (
  filename TEXT PRIMARY KEY,
  target TEXT NOT NULL,
  attempts INT NOT NULL DEFAULT 0,
  last_error TEXT NOT NULL DEFAULT ''
);
```

`catalog_tags.value=''` 表示类型本身存在。FTP 只放包，不写 `_options.json`。zip 在卷 `/var/lib/pucaibot/packs`。

## 消息/异步设计

`pack.run` 每任务一个 Task。每完成一个文件更新 `done` 并 `Publish`：

```json
{ "job_id", "done", "total", "filename", "status" }
```

结束事件 `pack.done`：`status` 为 `completed` 或 `failed`，`download_url` 为 `/api/v1/onsite/packs/{id}/file`。每 10 分钟删除 `expires_at < now()` 的任务文件和行。保留 24 小时。
