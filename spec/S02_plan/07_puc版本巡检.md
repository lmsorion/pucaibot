# 应用管理 · PUC 版本巡检

共同约定见 [01_实施计划.md](01_实施计划.md) 第 6 节。

本篇按现网巡检页（`web/puc-version.html`、`web/puc-version.js`、`input/puc_version_api.py`、`puc_version/service.py`、`puc_version/scan.py`）重写。登录用户都可以查看和操作，不另设管理员限制。

## 目录

- [1. 参与服务与存储](#sec-services)
- [2. 功能列表](#sec-features)
- [3. 各功能实现逻辑](#sec-logic)
  - [V1 机器清单](#v1)
  - [V2 新增机器并立即巡检这一台](#v2)
  - [V3 修改机器信息](#v3)
  - [V4 删除机器](#v4)
  - [V5 SSH 设置](#v5)
  - [V6 全量刷新](#v6)
  - [V7 结果表](#v7)
- [4. 数据模型](#sec-model)
- [5. 接口](#sec-api)
- [6. 与现网的差异汇总](#sec-diff)

<a id="sec-services"></a>

## 1. 参与服务与存储

| 服务 | 职责 |
|------|------|
| pucaibot-web | 巡检页：上方 SSH 设置，左侧机器清单，右侧结果表 |
| has | HTTP 转 gRPC |
| wsas | 推送每台机器的扫描进度 |
| puc-version-server | 清单、SSH 参数、发起 SSH、写结果 |
| data-center | 读写 postgres。SSH 由 puc-version-server 自己发起 |

数据在 postgres schema `pucaibot_version`。SSH 口令只存这里，接口不返回明文。现网把清单和结果写在本机 JSON / txt；新环境改为 postgres，不再依赖 Pod 本地文件。

<a id="sec-features"></a>

## 2. 功能列表

| 编号 | 功能 | 现网入口 |
|------|------|----------|
| V1 | 机器清单，页内按 IP、版本、使用人、描述过滤 | `GET /api/puc-version/servers` |
| V2 | 新增机器；新增成功后立刻 SSH 这一台 | `POST /api/puc-version/servers` |
| V3 | 修改描述、使用人、截止日期、电话 | `PUT /api/puc-version/servers/{ip}` |
| V4 | 删除机器 | `DELETE /api/puc-version/servers/{ip}` |
| V5 | 查看和保存 SSH 参数，口令不明文回显 | `GET` / `PUT /api/puc-version/ssh` |
| V6 | 刷新全部机器的版本，扫描中轮询 | `POST` / `GET /api/puc-version/scan` |
| V7 | 结果表：版本、产品类型、版本文件、状态、错误；按 IP 或版本排序 | 含在 scan 状态里 |

<a id="sec-logic"></a>

## 3. 各功能实现逻辑

<a id="v1"></a>

### V1 机器清单

**前端**

页面加载拉取清单和最近一次扫描。搜索框一个，同时匹配 IP、版本、使用人、描述，只在浏览器里过滤，不重新请求。计数为「N 台服务器」；有关键字时为「可见数 / 总数」。

每行：IP（可点开复制）、描述、使用人、截止日期。没有描述且没有使用人时不显示截止日期。操作：编辑、删除。

**后端**

has → `puc_version.ListServers`。返回全部机器，按 IP 排序。字段：`ip`、`description`、`owner`、`phone`、`expires_at`。

同时清理已过截止日期的展示元数据：截止日期早于今天的机器，结果表里不再带出描述、使用人和电话，机器本身仍保留、仍会扫描。这与现网 `cleanup_expired_metadata` 一致。

<a id="v2"></a>

### V2 新增机器并立即巡检这一台

**前端**

表单：IP、服务器描述、使用人、电话、使用截止日期。IP 必填。提交后按钮置灰。成功后清空表单、刷新清单；若响应里带这一台的结果，立刻合并进结果表。

**后端**

has → `puc_version.AddServer`。

| 校验 | 结果 |
|------|------|
| IP 不是合法 IPv4 | 400 |
| 尚未配置 SSH 用户名 | 400「请先配置 SSH 用户名」 |
| IP 已存在 | 不新建，改为更新描述、使用人、截止日期、电话，并返回 `created=false`，不再为这一台单独扫描 |

新建成功后，puc-version-server 立刻按 V6 的单台步骤 SSH 这一台，把结果写入 `scan_results`，响应里带 `result`。SSH 失败不回滚机器记录，该台 `status=ERROR`，`error` 为原因。

<a id="v3"></a>

### V3 修改机器信息

**前端**

点编辑，行内展开描述、使用人、截止日期。IP 和电话不在这个表单里改。取消恢复原值。保存后刷新清单，并把新的描述、使用人、截止日期同步到结果表对应行，不必重扫。

**后端**

has → `puc_version.UpdateServer`。路径中的 IP 必须已存在，否则 404。只更新 `description`、`owner`、`expires_at`、`phone`（出现才更新）。不改 IP；要改地址则删除后新建。成功返回清单和受影响的结果行。

<a id="v4"></a>

### V4 删除机器

前端确认后删除，刷新清单。扫描进行中也允许删除清单项；正在扫的那一台会跑完，但下一次全量刷新不再包含它。

后端：`puc_version.DeleteServer`。IP 非法 400。不存在时也返回 200 和删除后的清单（与现网相同，删除是按 IP 过滤）。历史结果行保留，直到下一次全量刷新覆盖。

<a id="v5"></a>

### V5 SSH 设置

**前端**

展示用户名、端口、超时、远端包目录、PUC 目录正则。口令框为空表示不修改；勾选「清除口令」才清空。保存成功后提示「SSH 设置已保存」，不回显口令，只显示「已设置 / 未设置」。

**后端**

`GetSsh` 返回：

| 字段 | 默认 |
|------|------|
| `username` | 空 |
| `password_set` | 按是否已存口令 |
| `port` | 22，范围 1–65535 |
| `timeout_seconds` | 15，范围 1–120 |
| `remote_package_root` | `/home/dp/packages` |
| `puc_dir_regex` | `^PUC-[0-9]+$` |

`PutSsh` 只更新请求里出现的字段。`password` 为空字符串且没有 `clear_password` 时不改口令。正则保存前做编译检查，不合法 400。

<a id="v6"></a>

### V6 全量刷新

```mermaid
sequenceDiagram
  participant Web as pucaibot_web
  participant Has as has
  participant Ver as puc_version_server
  participant Ws as wsas
  Web->>Has: POST /api/v1/versions/scans
  Has->>Ver: StartScan
  Ver-->>Web: 202
  loop 每台机器
    Ver->>Ver: SSH 读取 Version.json
    Ver->>Ws: scan.progress
  end
  Ver->>Ws: scan.done
```

**前端**

点「刷新版本」。已有扫描在进行时按钮禁用，页面显示遮罩「正在刷新，开始时间 …」。收到每台 `scan.progress` 就更新结果表对应行。`scan.done` 后显示「上次完成 <时间>」。`/ws` 断开时每 1.5 秒轮询 `GET /api/v1/versions/scans/latest`，直到 `running=false`。

**后端**

has → `puc_version.StartScan`。

| 情况 | 返回 |
|------|------|
| 已有 `running` 扫描 | 409「正在刷新版本，请稍后」 |
| 未配置 SSH 用户名 | 400 |
| 清单为空 | 400 |

成功 202：`{ scan_id, status: "running", total }`。后台逐台执行，单台失败不中断其余机器。

单台步骤（与现网 `collect_server` 相同）：

1. SSH 连接：使用已存端口、用户名、口令，超时用 `timeout_seconds`。不使用本机密钥和 agent。
2. 在 `remote_package_root` 下找匹配 `puc_dir_regex` 的目录，读取其中的 `Version.json`。
3. 找不到目录时，改为在每个 `PUC-<数字>` 目录下找最新的 `Version_PUC_*.json`。
4. 从 JSON 取 `version`、`productType`。没有 `version` 则该台 `status=ERROR`。
5. 连接或读取失败：`status=ERROR`，`error` 为原因，`version` 为空。

全部机器都失败时，整次扫描仍记为完成，`error` 汇总在 `scan.done.message`，各行保留自己的错误。现网把文本结果再写一份 txt；新环境只存 postgres。

事件：

| type | payload |
|------|---------|
| `scan.progress` | `{ scan_id, ip, done, total, status, version, product_type, version_file, error }` |
| `scan.done` | `{ scan_id, status: "completed", finished_at, message }` |

puc-version-server 保持单副本。扫描状态在进程内，重启时把仍为 `running` 的扫描标成失败，提示重新刷新。

<a id="v7"></a>

### V7 结果表

**前端**

列：IP、版本、使用人、描述、版本文件、产品类型、状态、错误、截止日期。`status=OK` 为普通行，其余标红。表头点击 IP、版本切换升序或降序，只排当前可见行。搜索框与清单共用。无数据时显示「暂无版本数据」；整次扫描有 `error` 时表格区显示该错误。

**后端**

`GetScan`，`id=latest` 为最近一次。结果行字段：`ip`、`version`、`product_type`、`puc_dir`、`version_file`、`status`（`OK` 或 `ERROR`）、`error`，以及从清单合并来的 `description`、`owner`、`phone`、`expires_at`。过期机器的描述、使用人、电话按 V1 的规则置空。

<a id="sec-model"></a>

## 4. 数据模型

| 表 | 主要列 |
|----|--------|
| `servers` | ip（主键）、description、owner、phone、expires_at |
| `ssh_settings` | 单行：username、password、port、timeout_seconds、remote_package_root、puc_dir_regex |
| `scans` | id、status、started_at、finished_at、message |
| `scan_results` | scan_id、ip、version、product_type、puc_dir、version_file、status、error |

<a id="sec-api"></a>

## 5. 接口

| 功能 | 方法与路径 | 成功 | 主要错误 |
|------|------------|------|----------|
| V1 | `GET /api/v1/versions/servers` | `200 { items }` | — |
| V2 | `POST /api/v1/versions/servers` | `201 { created, item, result }` | 400 |
| V3 | `PATCH /api/v1/versions/servers/{ip}` | `200 { item }` | 400；404 |
| V4 | `DELETE /api/v1/versions/servers/{ip}` | `200 { ok }` | 400 |
| V5 | `GET /api/v1/versions/ssh` | `200` 设置对象，无口令 | — |
| V5 | `PUT /api/v1/versions/ssh` | `200` 同 GET | 400 |
| V6 | `POST /api/v1/versions/scans` | `202 { scan_id, status, total }` | 400；409 |
| V6 V7 | `GET /api/v1/versions/scans/{id}` | `200` 扫描对象加 `results` | 404 |

proto：`ListServers`、`AddServer`、`UpdateServer`、`DeleteServer`、`GetSsh`、`PutSsh`、`StartScan`、`GetScan`。骨架阶段未实现 501。`wsas.Publish` 真实。

<a id="sec-diff"></a>

## 6. 与现网的差异汇总

| 项 | 现网 | 新环境 |
|----|------|--------|
| 清单和结果 | 本机 JSON / txt | postgres |
| 刷新进度 | 每 1.5 秒轮询整表 | WebSocket 逐台推送，断线再轮询 |
| 新增机器 | 同步 SSH 完才返回 | 机器记录立即返回；这一台的结果随后推送。全量刷新仍是 202 |
| 口令 | 配置文件明文 | postgres，接口只返回 `password_set` |
