# tika

官方镜像，本仓库不写它的业务代码。HTTP `9998`。

## 功能职责

从 `.doc` 抽出 HTML 或纯文本，并解出内嵌图片。只被 knowledge-server 调用。

## 实现功能

镜像 `apache/tika`，端口 9998，内存上限 1Gi。不挂业务卷。

knowledge-server 的 `doc_legacy.py` 只使用：

| 请求 | 头 | 成功时 |
|------|----|--------|
| `PUT /tika` | `Accept: text/html` | 按 HTML 解析，并再 `PUT /unpack` 取图片 |
| `PUT /tika` | `Accept: text/plain` | 按 Markdown 分段 |
| `PUT /unpack` | — | zip 字节，内有嵌入图 |

超时 60 秒。空正文或 HTTP 非 200 视为这一步失败，进入下一步，不把 Tika 的错误页当正文。

## 业务流程

`.doc` 顺序在 knowledge-server，不在本镜像：

1. HTML。
2. 纯文本。
3. 本机 `soffice` 转 docx。

Tika 进程崩溃由 K8s 重启。knowledge-server 把连接失败当成第 1、2 步失败，继续 soffice。

## 系统依赖

| 方向 | 对象 | 用途 |
|------|------|------|
| 上游 | knowledge-server | `.doc` |
| 下游 | 无 | 进程内抽取 |

地址 `http://tika:9998`。不加入 gRPC。

## 核心领域模型

无。输入是文件字节，输出是文本或 zip。

## API 设计

不定义 proto。调用用 `httpx.AsyncClient`，body 为文件字节，不使用 multipart。

## 数据存储设计

无。

## 消息/异步设计

同步 HTTP。不排队。knowledge-server 同时最多 2 个 `.doc` 任务（与 soffice 信号量共用），避免把 1Gi 内存打满。
