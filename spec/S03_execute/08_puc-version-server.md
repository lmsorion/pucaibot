# puc-version-server

机器清单、SSH 参数和版本扫描。页面规则见 [07](../S02_plan/07_puc版本巡检.md)。登录用户都可操作。

## 功能职责

维护清单，SSH 读取 `Version.json`，保存结果并推送进度。不经其他业务服务访问目标机器。

## 实现功能

```text
services/puc_version/
  servicer.py
  service.py
  ssh_scan.py      collect_server(ip, settings) -> Result
  sweeper.py       启动时把残留 running 标失败
  repo.py
```

```python
async def collect_server(ip: str, settings: SshSettings) -> ScanResult:
    # asyncssh 连接
    # 在 remote_package_root 下列目录，正则 puc_dir_regex
    # 优先 Version.json，否则最新的 Version_PUC_*.json
```

默认：`port=22`，`timeout_seconds=15`，`remote_package_root=/home/dp/packages`，`puc_dir_regex=^PUC-[0-9]+$`。

## 业务流程

`AddServer`：校验 IP，写入 `servers`。若 SSH 用户名非空，立刻 `create_task(scan_one)`，HTTP 先返回机器行，`result` 可为空。扫描完推送 `scan.progress`，这次不写全量 `scans` 行，只更新该 IP 在最近一次扫描中的结果；还没有扫描时插入一条 `scope=single` 的扫描。

`StartScan`：已有 `status=running` 则 `conflict`。插入 `scans`，返回 202。后台按 `servers` 顺序逐台 `collect_server`。一台失败记 `ERROR` 并继续。每台结束推送 `scan.progress`，全部结束写 `finished_at` 并推送 `scan.done`。

`collect_server` 读到的 JSON 取 `version`、`product_type`。文件不存在或 SSH 失败：`status=ERROR`，`error` 为原因，版本字段空。

`GetScan(id=latest)` 取 `started_at` 最大的一行，带上 `scan_results`。合并清单时，若 `expires_at` 早于今天（服务端时区 Asia/Shanghai 的日期），响应里 `description`、`owner`、`phone` 置空，机器行仍在。

`PutSsh`：`password` 空且 `clear_password=false` 表示不改口令。`clear_password=true` 则把口令列写成空。响应永不包含口令，只含 `password_set: bool`。

## 系统依赖

| 方向 | 对象 | 用途 |
|------|------|------|
| 上游 | has | 巡检页 |
| 下游 | data-center | 四张表 |
| 下游 | wsas | `scan.progress`、`scan.done` |
| 下游 | 目标机 SSH | 读版本文件 |

## 核心领域模型

```python
@dataclass
class Server:
    ip: str
    description: str
    owner: str
    phone: str
    expires_at: date | None

@dataclass
class SshSettings:
    username: str
    password: str
    port: int
    timeout_seconds: int
    remote_package_root: str
    puc_dir_regex: str

@dataclass
class ScanResult:
    ip: str
    version: str
    product_type: str
    puc_dir: str
    version_file: str
    status: str     # OK | ERROR
    error: str
```

## API 设计

```protobuf
service PucVersion {
  rpc ListServers(pucaibot.common.v1.Empty) returns (ServerList);
  rpc AddServer(Server) returns (AddServerResponse);
  rpc UpdateServer(Server) returns (Server);
  rpc DeleteServer(IpRequest) returns (pucaibot.common.v1.Empty);
  rpc GetSsh(pucaibot.common.v1.Empty) returns (SshSettingsView);
  rpc PutSsh(PutSshRequest) returns (SshSettingsView);
  rpc StartScan(pucaibot.common.v1.Empty) returns (Scan);
  rpc GetScan(IdRequest) returns (ScanDetail);
}
message PutSshRequest {
  string username = 1;
  string password = 2;
  bool clear_password = 3;
  int32 port = 4;
  int32 timeout_seconds = 5;
  string remote_package_root = 6;
  string puc_dir_regex = 7;
}
message SshSettingsView {
  string username = 1;
  bool password_set = 2;
  int32 port = 3;
  int32 timeout_seconds = 4;
  string remote_package_root = 5;
  string puc_dir_regex = 6;
}
```

`AddServerResponse` 含 `server` 与可选 `result`。`ScanDetail.results` 是合并了清单字段之后的行。日志禁止打印 `password`。

## 数据存储设计

schema `pucaibot_version`：

```sql
CREATE TABLE servers (
  ip TEXT PRIMARY KEY,
  description TEXT NOT NULL DEFAULT '',
  owner TEXT NOT NULL DEFAULT '',
  phone TEXT NOT NULL DEFAULT '',
  expires_at DATE
);
CREATE TABLE ssh_settings (
  id INT PRIMARY KEY DEFAULT 1 CHECK (id = 1),
  username TEXT NOT NULL DEFAULT '',
  password TEXT NOT NULL DEFAULT '',
  port INT NOT NULL DEFAULT 22,
  timeout_seconds INT NOT NULL DEFAULT 15,
  remote_package_root TEXT NOT NULL DEFAULT '/home/dp/packages',
  puc_dir_regex TEXT NOT NULL DEFAULT '^PUC-[0-9]+$'
);
CREATE TABLE scans (
  id TEXT PRIMARY KEY,
  scope TEXT NOT NULL CHECK (scope IN ('full', 'single')),
  status TEXT NOT NULL,
  started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  finished_at TIMESTAMPTZ,
  message TEXT NOT NULL DEFAULT ''
);
CREATE TABLE scan_results (
  scan_id TEXT NOT NULL REFERENCES scans(id) ON DELETE CASCADE,
  ip TEXT NOT NULL,
  version TEXT NOT NULL DEFAULT '',
  product_type TEXT NOT NULL DEFAULT '',
  puc_dir TEXT NOT NULL DEFAULT '',
  version_file TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL,
  error TEXT NOT NULL DEFAULT '',
  PRIMARY KEY (scan_id, ip)
);
```

口令列经 data-center 读写。不在 Pod 本地写 JSON 或 txt。

## 消息/异步设计

全量扫描一个进程内只允许一个 Task。启动时：

```sql
UPDATE scans SET status='failed', message='服务重启', finished_at=now()
WHERE status='running';
```

`scan.progress` payload：`scan_id`、`ip`、`done`、`total`、`status`。`scan.done`：`scan_id`、`status`、`message`。推给发起扫描的用户。断线后页面用 `GetScan` 补齐。Deployment 副本数 1。
