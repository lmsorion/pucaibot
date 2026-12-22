# note-server

个人笔记与机器人笔记。页面规则见 [08](../S02_plan/08_笔记.md)。

## 功能职责

保存两类笔记，把个人笔记合并进指定章节，并把机器人笔记发布成知识文档。不解析、不写向量。

## 实现功能

```text
services/note/
  servicer.py
  service.py
  merge.py        render_block、apply_chapter、rewrite_block
  publish.py
  chapters.py     从 Markdown 标题抽出章节
  seed.py         启动时补系统笔记
  repo.py
```

个人笔记正文必填。机器人笔记标题必填，正文可空。

## 业务流程

`UpdatePersonal`：

1. 仅作者或超管。
2. 保存标题和正文。
3. 若 `merge_status=merged`：`merge.rewrite_block` 在对应机器人笔记里按个人笔记 id 标记替换块。找不到标记则在原章节末尾追加。
4. 若该机器人笔记 `kb_doc_id` 非空：`publish.replace` 再次 `knowledge.CreateDocument(on_duplicate=replace)`。失败写入响应 `kb_reuploads[]`，不回滚笔记。

`DeletePersonal`：只删个人笔记行。不删机器人笔记里的块，不删知识文档。

`MergeBot`：

1. `personal_note_ids` 非空，`chapter` 非空，否则 `invalid_argument`。
2. 章节必须出现在 `chapters.parse(content_md)` 的标题列表里。
3. 每条生成一块：日期、作者显示名、标题、正文，以及 HTML 注释 `<!-- personal-note:{id} -->`。已有该标记则替换，否则追加到该章节最后一个标题之下、下一同级标题之前。
4. 个人笔记 `merge_status=merged`，写 `bot_note_merges`。不校验个人笔记作者。

`PublishToKnowledge`：

1. 正文去空白后为空则 `invalid_argument`。
2. 文件名：标题去掉路径字符 + `-` + 笔记 id + `.md`。
3. `knowledge.CreateDocument`，`kind=document`，`on_duplicate` 默认 `replace`，用途提示词原样，最长 300。
4. 成功后写 `kb_doc_id`、`kb_uploaded_at`。知识库返回的错误原样向上抛，笔记保留。
5. 入库进度由 knowledge-server 推送，本服务不等待 `ready`。

`DeleteBot`：作者或超管。`system_key` 非空则 `permission_denied`。不删已发布文档。

`seed.ensure`：没有 `system_key=code_background` 时插入标题「代码背景」和默认 Markdown。`locked` 由 `system_key` 非空推导，不单独存列。

## 系统依赖

| 方向 | 对象 | 用途 |
|------|------|------|
| 上游 | has | 笔记页 |
| 下游 | knowledge-server | `CreateDocument` |
| 下游 | data-center | 三张表 |

不调用 wsas。

## 核心领域模型

```python
@dataclass
class PersonalNote:
    id: str
    owner_id: str
    title: str
    content: str
    merge_status: str          # open | merged
    merged_bot_note_id: str
    merged_at: datetime | None

@dataclass
class BotNote:
    id: str
    title: str
    content_md: str
    system_key: str
    kb_doc_id: str
    kb_uploaded_at: datetime | None
    created_by: str
    updated_by: str
```

`chapters.parse`：只认行首 `# ` 与 `## `。列表接口返回章节标题，不返回全文。

## API 设计

```protobuf
service Note {
  rpc ListPersonal(ListPersonalRequest) returns (PersonalList);
  rpc CreatePersonal(PersonalInput) returns (PersonalNote);
  rpc UpdatePersonal(PersonalInput) returns (UpdatePersonalResponse);
  rpc DeletePersonal(IdRequest) returns (pucaibot.common.v1.Empty);
  rpc ListBot(pucaibot.common.v1.Empty) returns (BotList);
  rpc GetBot(IdRequest) returns (BotNote);
  rpc CreateBot(BotInput) returns (BotNote);
  rpc UpdateBot(BotInput) returns (BotNote);
  rpc DeleteBot(IdRequest) returns (pucaibot.common.v1.Empty);
  rpc MergeBot(MergeRequest) returns (MergeResponse);
  rpc PublishToKnowledge(PublishRequest) returns (PublishResponse);
}
message ListPersonalRequest { string q = 1; string merge_status = 2; string owner = 3; }
message UpdatePersonalResponse {
  PersonalNote item = 1;
  bool sync = 2;
  repeated string kb_reuploads = 3;
}
message MergeRequest {
  string bot_note_id = 1;
  repeated string personal_note_ids = 2;
  string chapter = 3;
}
message PublishRequest {
  string bot_note_id = 1;
  string purpose_prompt = 2;
  string on_duplicate = 3;
}
```

`ListPersonal`：非超管忽略 `owner`，强制 `owner_id=自己`。超管可按 `owner` 筛选。`can_edit`、`can_delete` 在组响应时计算。

## 数据存储设计

schema `pucaibot_note`：

```sql
CREATE TABLE personal_notes (
  id TEXT PRIMARY KEY,
  owner_id TEXT NOT NULL,
  title TEXT NOT NULL,
  content TEXT NOT NULL,
  merge_status TEXT NOT NULL DEFAULT 'open',
  merged_bot_note_id TEXT,
  merged_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE bot_notes (
  id TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  content_md TEXT NOT NULL DEFAULT '',
  system_key TEXT NOT NULL DEFAULT '',
  kb_doc_id TEXT NOT NULL DEFAULT '',
  kb_uploaded_at TIMESTAMPTZ,
  created_by TEXT NOT NULL,
  updated_by TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX bot_notes_system_key ON bot_notes (system_key) WHERE system_key <> '';
CREATE TABLE bot_note_merges (
  bot_note_id TEXT NOT NULL,
  personal_note_id TEXT NOT NULL,
  chapter TEXT NOT NULL,
  merged_by TEXT NOT NULL,
  merged_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (bot_note_id, personal_note_id)
);
```

## 消息/异步设计

无队列。发布和自动覆盖是同步的 `knowledge.CreateDocument`：知识库在校验通过后就返回，解析在 knowledge-server 后台进行。本服务不轮询文档状态。
