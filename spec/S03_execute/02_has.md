# has

HTTP `8080`。没有自己的 proto。一条 HTTP 只发出一个业务 gRPC。

## 功能职责

读 `Authorization`，校验登录，按路由表填被调服务的请求，把 gRPC 状态写成 HTTP。不编排多步业务，不访问数据库。

## 实现功能

```text
services/has/
  main.py       FastAPI，挂载 router
  auth.py       bearer()、introspect()
  errors.py     grpc_to_http()
  routes.py     ROUTES 表与分发
  streams.py    multipart → 客户端流；服务端流 → StreamingResponse
```

`auth.bearer(request) -> str`：头必须匹配 `Bearer <token>`，否则 401，不调用 iam。

`introspect(token) -> User`：调用 `iam.Introspect`。心跳和登录不走这里。

路由项：

```python
@dataclass(frozen=True)
class Route:
    method: str
    path: str
    service: str          # stub 名
    rpc: str
    auth: str             # none | introspect | heartbeat
    body: str             # json | empty | multipart | stream_out
    agent: str = ""       # knowledge | onsite，仅对话路由
```

`streams.forward_upload(upload, stub_method, meta_message)`：先发元数据消息，再按 1 MiB 读 `UploadFile` 发 `FileChunk`。`forward_download` 把服务端流写成 `StreamingResponse`，透传 `Content-Type` 与 `Content-Disposition`。

## 业务流程

```text
请求
  → 匹配 ROUTES（未匹配 404）
  → auth=none：直接调用
  → auth=heartbeat：只把 token 交给 iam.Heartbeat
  → auth=introspect：Introspect 成功后把 User 写入 metadata
  → 按 body 组装请求并调用一次
  → 写 HTTP
```

对话路径在 has 内写死 `agent`，请求体里的同名字段丢掉。

未实现的 RPC：捕获 `UNIMPLEMENTED`，HTTP 501，正文 `{ error: { code: "unimplemented", message }, service, method }`。

## 系统依赖

| 方向 | 对象 | 用途 |
|------|------|------|
| 上游 | pucaibot-web | `/api/v1` |
| 下游 | iam | 登录与 Introspect |
| 下游 | agent-session | 工作台、对话、MCP 页面 |
| 下游 | knowledge-server | 文档与工具包 |
| 下游 | onsite-server | 镜像 |
| 下游 | puc-version-server | 巡检 |
| 下游 | sim-control | 模拟工具页 |
| 下游 | note-server | 笔记 |
| 下游 | suggestion-server | 建议 |

禁止调用 AI 层、data-center、llm-gateway、database-gateway。stub 在启动时按 ConfigMap 地址创建。

## 核心领域模型

只有 `Route` 和从 iam 得到的 `User`。无持久化对象。

## API 设计

路由表（执行时按此实现，不从配置加载）：

| HTTP | RPC | auth | body |
|------|-----|------|------|
| `POST /api/v1/auth/login` | `iam.Login` | none | json |
| `POST /api/v1/auth/logout` | `iam.Logout` | introspect | empty |
| `POST /api/v1/auth/heartbeat` | `iam.Heartbeat` | heartbeat | empty |
| `GET /api/v1/auth/me` | `iam.GetMe` | introspect | empty |
| `POST /api/v1/auth/password` | `iam.ChangePassword` | introspect | json |
| `GET /api/v1/workbench/status` | `agent_session.GetStatus` | introspect | empty |
| `GET /api/v1/knowledge/documents` | `knowledge.ListDocuments` | introspect | empty |
| `GET /api/v1/knowledge/documents/{id}` | `knowledge.GetDocument` | introspect | empty |
| `POST /api/v1/knowledge/documents` | `knowledge.CreateDocument` | introspect | multipart |
| `PATCH /api/v1/knowledge/documents/{id}` | `knowledge.UpdateDocument` | introspect | json |
| `PUT /api/v1/knowledge/documents/{id}/audit` | `knowledge.SetAudit` | introspect | json |
| `DELETE /api/v1/knowledge/documents/{id}` | `knowledge.DeleteDocument` | introspect | empty |
| `POST /api/v1/knowledge/purpose-generations` | `knowledge.GeneratePurpose` | introspect | multipart |
| `POST /api/v1/knowledge/documents/{id}/purpose-generations` | `knowledge.RegeneratePurpose` | introspect | empty |
| `GET /api/v1/knowledge/documents/{id}/preview` | `knowledge.GetPreview` | introspect | stream_out |
| `GET /api/v1/knowledge/documents/{id}/site/{path}` | `knowledge.GetSiteFile` | introspect | stream_out |
| `GET /api/v1/knowledge/documents/{id}/file` | `knowledge.GetFile` | introspect | stream_out |
| `GET /api/v1/knowledge/media` | `knowledge.GetMedia` | introspect | stream_out |
| `GET/POST/DELETE /api/v1/knowledge/tags…` | `ListTags` `CreateTag` `DeleteTag` | introspect | json 或 empty |
| `POST /api/v1/knowledge/searches` | `knowledge.Search` | introspect | json |
| `GET /api/v1/tools/packages` | `knowledge.ListDocuments`（kind=tool_package） | introspect | empty |
| `POST /api/v1/tools/packages` | `knowledge.CreateDocument`（kind=tool_package） | introspect | multipart |
| `PATCH /api/v1/tools/packages/{id}` | `knowledge.UpdateDocument` | introspect | json |
| `GET /api/v1/tools/packages/{id}/file` | `knowledge.GetFile` | introspect | stream_out |
| `DELETE /api/v1/tools/packages/{id}` | `knowledge.DeleteDocument` | introspect | empty |
| `GET /api/v1/onsite/images` | `onsite.ListImages` | introspect | empty |
| `GET /api/v1/onsite/images/filenames` | `onsite.ListFilenames` | introspect | empty |
| `POST /api/v1/onsite/images` | `onsite.CreateImage` | introspect | multipart |
| `PATCH /api/v1/onsite/images` | `onsite.UpdateImage` | introspect | json |
| `POST /api/v1/onsite/catalog` | `onsite.UpdateCatalog` | introspect | json |
| `GET /api/v1/onsite/images/file` | `onsite.GetImageFile` | introspect | stream_out |
| `POST /api/v1/onsite/packs` | `onsite.StartPack` | introspect | json |
| `GET /api/v1/onsite/packs/{id}` | `onsite.GetPack` | introspect | empty |
| `GET /api/v1/onsite/packs/{id}/file` | `onsite.GetPackFile` | introspect | stream_out |
| `POST /api/v1/onsite/exports` | `onsite.Export` | introspect | stream_out |
| `DELETE /api/v1/onsite/images` | `onsite.DeleteImage` | introspect | empty |
| `POST /api/v1/onsite/images:batch-delete` | `onsite.DeleteImages` | introspect | json |
| `POST /api/v1/onsite/reindexes` | `onsite.Reindex` | introspect | empty |
| `POST /api/v1/onsite/searches` | `onsite.Search` | introspect | json |
| `GET/POST/PATCH/DELETE /api/v1/versions/…` | `puc_version` 同名方法 | introspect | 见 08 |
| `GET/POST/DELETE /api/v1/sim/…` | `sim_control` 同名方法 | introspect | 见 09 |
| `GET/POST/PATCH/DELETE /api/v1/notes/…` | `note` 同名方法 | introspect | 见 11 |
| `GET/POST/PATCH/DELETE /api/v1/suggestions` | `suggestion` 同名方法 | introspect | 见 12 |
| `/api/v1/knowledge-chat/…` | `agent_session.*`，agent=knowledge | introspect | 见 05 |
| `/api/v1/onsite-chat/…` | `agent_session.*`，agent=onsite | introspect | 见 05 |
| `GET/PUT /api/v1/mcp/servers`、`GET /api/v1/mcp/tools` | `agent_session.ListMcpServers` 等 | introspect | json |

JSON 与 proto 字段同名，使用 proto3 JSON（蛇形）。查询参数由 has 填进 request，不让前端传 proto 不认识的字段。

## 数据存储设计

无。

## 消息/异步设计

无。返回 202 的接口只是把业务服务的一元响应原样写出，has 不保存任务 id。
