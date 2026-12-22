# pucaibot-web

浏览器唯一入口。NodePort `31490` → 容器 `80`。

## 功能职责

托管静态页面，把 `/api/` 反代到 has，把 `/ws` 反代到 wsas。不保存服务端会话。

## 实现功能

目录：

```text
web/
  nginx.conf
  static/
    login.html  index.html  knowledge.html  tools.html
    onsite.html  puc-version.html  notes.html  suggestions.html
    knowledge-chat.html  onsite-chat.html  sim.html  mcp.html
    viewer.html
    js/api.js  js/nav.js
    css/app.css
```

`api.js` 是所有页面的唯一 HTTP 出口。页面不直接 `fetch`。

```javascript
const TOKEN_KEY = "pucaibot.token";

function apiFetch(url, opts = {}) { /* 加 Authorization；401 则清令牌并 location=/login.html */ }
function downloadFile(url) { /* apiFetch → Blob → a[download]，文件名取 Content-Disposition */ }
function authImage(img, url) { /* Blob URL 赋给 img.src，替换时 revoke */ }
function openAuthHtml(url) { /* 改写相对资源为 Blob URL，打开 viewer.html 的 sandbox iframe */ }
function connectWs(onEvent) { /* 建连后 立即发 {type:auth,token}；断线按 close code 决定重连或回登录 */ }
function startHeartbeat() { /* setInterval 60s POST /api/v1/auth/heartbeat */ }
```

`openAuthHtml` 并发上限 6，去掉 `<script>`，不插入 `<base>`。`Cache-Control` 由知识库预览响应给出，前端不另做缓存。

登录页成功后：`localStorage` 写令牌 → `startHeartbeat()` → `connectWs()` → 进入工作台。

## 业务流程

1. nginx 匹配 `/api/`、`/ws`，其余走 `try_files`。
2. `/ws` 的 `Upgrade` 头原样转发，读超时 3600 秒，避免把长连接切断。
3. 关闭码 `4401`、`4409`：停心跳、清令牌、跳登录。`4000`：用原令牌重连 `/ws`。

## 系统依赖

| 方向 | 对象 | 用途 |
|------|------|------|
| 上游 | 浏览器 | 页面与接口 |
| 下游 | `has:8080` | `/api/` |
| 下游 | `wsas:8081` | `/ws` |

无 gRPC。

## 核心领域模型

浏览器只存 `token` 字符串。用户资料每次从 `GET /api/v1/auth/me` 取，不单独缓存角色。

## API 设计

`nginx.conf` 要点：

```nginx
location /api/ {
  proxy_pass http://has:8080;
  client_max_body_size 0;
  proxy_request_buffering off;
  proxy_read_timeout 3600s;
}
location /ws {
  proxy_pass http://wsas:8081;
  proxy_http_version 1.1;
  proxy_set_header Upgrade $http_upgrade;
  proxy_set_header Connection "upgrade";
  proxy_read_timeout 3600s;
}
location /health { return 200 "ok"; }
```

`client_max_body_size 0` 是因为外场镜像最大 8 GB，大小校验在 onsite-server，不在 nginx 提前截断。知识库 100 MB 的限制同样在业务服务。

## 数据存储设计

无。静态文件打进 nginx 镜像。

## 消息/异步设计

页面是 wsas 的客户端。`connectWs` 按 `type` 分发：`knowledge.doc.status`、`pack.progress`、`pack.done`、`reindex.progress`、`reindex.done`、`scan.progress`、`scan.done`、`session.delta`、`session.citations`、`session.images`、`session.tool`、`session.confirm`、`session.done`、`sim.status`、`session.closed`、`auth.ok`。未识别的 type 只记控制台，不抛错。
