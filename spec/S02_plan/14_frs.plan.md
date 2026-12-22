# 文件传输服务 frs

上传和下载的文件字节不再经过 has。has 只传一次业务消息。业务服务做完判断后，浏览器直接跟 frs 传文件。镜像、知识文档、工具包、笔记附件都走这一套。

镜像管理的上传、单文件下载、打包和导出已按本方案改代码。知识文档、工具包和笔记附件还没改。

## 1. 边界

| 角色 | 做 | 不做 |
|------|----|------|
| web | 生成 guid；先请求 has；再用同一个 guid 直接访问 frs | 不把文件放进发往 has 的请求 |
| has | 校验登录，把 userid、guid、操作参数原样转给一个业务服务 | 不读、不写文件字节 |
| onsite-server / knowledge-server / note-server | 业务判断，定位 FTP 路径和文件名，写待处理票据，通知 frs | 不把文件流回 has |
| frs | 唯一对接 FTP 的文件读写方；生成临时文件；校验下载和上传请求；过期删除 | 不决定业务能不能下、不写正式库 |
| database-gateway | 正式入库 | 不再搬运上传、下载的文件字节 |
| iam | 校验登录 token，返回 userid | 不碰文件 |
| wsas | 把「这个 guid 的任务完成了」推给该用户 | 不传文件 |
| redis | 存票据：userid、guid、临时文件 id、待入库参数 | 不存文件内容 |

和原先「只有 database-gateway 能碰 FTP」不同的只有文件字节：FTP 读写改由 frs 做。正式记录仍然由业务服务经 database-gateway 入库。登录令牌仍然只由 iam 签发和校验。

当前会改道的文件：

- 外场镜像单文件下载、打包结果下载、镜像上传
- 知识文档上传、原文下载、预览和站点内资源
- 工具包上传（仍算知识文档的一种）
- 笔记里需要落地的附件

Excel 导出和打包 zip 不是 FTP 上现成的一个文件。业务服务先生成，把结果放到 FTP 的临时前缀，再把这个路径交给 frs。浏览器拿到的仍是临时文件 id。

## 2. 两个标识

一次操作一个 guid，由浏览器生成，准备阶段和直连 frs 阶段用同一个。

- 准备阶段放在 gRPC 消息体里。
- 直连 frs 时放在 HTTP 头 `X-Pucaibot-Guid`。
- 登录令牌仍是 `Authorization: Bearer <token>`，不放在查询参数里。

临时文件 id 只在下载准备成功后由 frs 生成。上传用 guid 找到票据，不再另发一个上传 id。

userid 以 has 从令牌里解析出的为准。浏览器传上来的 userid 不作数。

## 3. 下载

### 3.1 准备

```text
web → has → 业务服务 → frs
```

1. 浏览器把 guid 和操作参数交给 has。has 解析登录态，得到 userid，再做一次 gRPC。
2. 业务服务做原来的判断：有没有这文件、当前用户能不能下、打包是否已经完成。通过后得到 FTP 路径和下载时要用的文件名，调用 frs。
3. frs 从 FTP 取出文件，写成自己的临时文件，生成临时文件 id。redis 记下 userid、guid、临时文件 id、文件名、临时路径，过期时间 30 分钟。
4. 这条 RPC 返回后，浏览器拿到临时文件 id。

打包和导出要先把结果文件放到 FTP 临时前缀，准备调用才返回。打包过程中的进度仍可以由业务服务经 wsas 推送。进度不是文件。

### 3.2 取文件

```text
web → frs
```

浏览器用临时文件 id 向 frs 取文件。这一跳用 HTTP，不经 has，也不经业务服务。

frs 同时看三样：

1. `Authorization` 里的登录 token。交给 iam 做 Introspect。iam 里保存的是令牌随机段的 SHA-256，frs 不自己保存明文令牌，也不自己复写一套校验。
2. 头里的 `X-Pucaibot-Guid`。
3. redis 里该临时文件 id 的票据。

Introspect 得到的 userid 必须等于票据里的 userid，guid 必须等于票据里的 guid。对不上就拒绝，并删除这次响应，不把文件发出去。

大文件按 HTTP Range 断点续传。带了 `Range` 就返回 206 和 `Content-Range`；范围不合法返回 416。续传的每一次请求都要重新带 token 和 guid。不带 `Range` 时返回 200 和完整 `Content-Length`。

浏览器地址栏或普通链接跳转带不了这两个头。取文件由页面主动发请求，不能把临时文件 id 当成免登录地址。

### 3.3 临时文件

- 只留 30 分钟。redis 键的 TTL 是 1800 秒。
- frs 另有清理：临时目录里超过 30 分钟的文件删掉，避免 redis 键先没了、磁盘文件还在。
- 一个临时文件 id 只对应一份文件。过期后再用同一个 id 下载，按不存在处理，需要重新走准备。

## 4. 上传

### 4.1 申请

```text
web → has → 业务服务 → frs
```

1. 浏览器把 guid、文件名和操作参数交给 has。has 填入 userid，一次 gRPC 转到对应业务服务。
2. 业务服务做上传前的判断（重名、必填项、权限）。通过后，把文件名、guid、操作参数、待入库内容写入 redis，状态为「待上传」。
3. 业务服务通知 frs：这个 guid 可以接收文件，FTP 目标路径是什么。
4. 申请的 RPC 返回后，浏览器开始把文件直接传给 frs。此时正式库还没有这条记录。

### 4.2 传文件

```text
web → frs → FTP
```

和下载同一条直连方式：`Authorization` 加 `X-Pucaibot-Guid`。frs 用 guid 取出 redis 票据，再用 iam.Introspect 核对 userid。

核对通过后，frs 把字节写入票据里的 FTP 路径。传输未完成时不通知业务服务入库。同一 guid 上的续传覆盖这一次未完成的对象，不另开一份 FTP 文件。

### 4.3 入库

```text
frs → 业务服务 → database-gateway
```

FTP 写完后，frs 按票据里的服务名通知那个业务服务，并带上 guid。业务服务读出自己先前放进 redis 的待入库内容，确认状态仍是这一次申请，再经 database-gateway 写入正式库。入库失败则票据改为失败，不向前端报完成。

### 4.4 通知页面

```text
业务服务 → wsas → web
```

入库成功后，业务服务让 wsas 向该 userid 推一条消息，消息里带这个 guid。页面在收到该 guid 的完成消息之前保持等待，收到后再刷新列表。没收到完成消息，不把这次上传显示为成功。

## 5. redis 票据

键都带 TTL，过期即作废。

| 键 | 谁写 | 内容 |
|----|------|------|
| `frs:down:{file_id}` | frs | userid、guid、文件名、临时路径。TTL 1800 秒 |
| `frs:up:{guid}` | 业务服务创建，frs 更新传输状态 | userid、服务名、文件名、FTP 路径、待入库参数、状态。申请后 1800 秒；传输过程中 frs 续期，完成后删除 |

状态只使用：`pending`（待上传）、`stored`（已进 FTP）、`done`（已入库）、`failed`。

## 6. 服务形态

frs 是 `pucaibot` 里的一个新服务。

- 对业务服务：gRPC，只接收「准备下载」和「允许上传」两类调用，以及上传完成后回调业务服务的 gRPC。
- 对浏览器：HTTP。下载 `GET`，上传 `PUT` 或 `POST`。端口与 has 分开，由 web 反代到 frs，页面仍只访问原来的站点入口。
- 临时文件放在 frs 自己的磁盘目录，不放进业务服务容器的 `/tmp`。
- 集群内已有的 `REDIS_MODE`、`REDIS_ADDRS`、`REDIS_PASSWORD` 给 frs 和三个业务服务使用。iam 的令牌数据 frs 不直接改。

has 上现有的文件流接口（镜像下载、打包文件、文档下载和预览、带文件体的上传）在 frs 接通后去掉，改成上面的准备调用。
