# iam

账号、令牌、心跳和 WebSocket 保活。规则见 [02_登录.md](../S02_plan/02_登录.md)。

## 功能职责

签发和校验令牌。决定何时删除令牌、何时让 wsas 断开连接。不处理对话和文档。

## 实现功能

```text
services/iam/
  servicer.py
  service.py      Login、Introspect、Heartbeat、Sweeper
  passwords.py    hash_password / verify_password（bcrypt）
  jenkins.py      Jenkins 工号校验
  sweeper.py      每 60 秒扫 iam-*
  repo.py
```

配置：

| 变量 | 默认 | 含义 |
|------|------|------|
| `JENKINS_URL` `JENKINS_USER` `JENKINS_TOKEN` | 来自 Secret | 工号校验 |
| `IAM_ADMIN_USERNAMES` | `orion` | 本地超管名单，逗号分隔 |
| `IAM_JENKINS_ADMINS` | 空 | Jenkins 登录后赋 `admin` 的工号 |
| `IAM_SMOKE_TOKEN` | Secret | 骨架阶段 Introspect 额外接受的令牌 |

`passwords.hash_password` 用 bcrypt，cost 12。比较用 `hmac.compare_digest` 于令牌哈希，口令用 bcrypt 自带比较。

## 业务流程

`Login`：

1. `username`、`password` 去空白，空则 `invalid_argument`。
2. 用户名在本地超管名单：`repo.get_user`，校验口令，`auth_source=local`。
3. 否则 `jenkins.verify`。网络失败 `unavailable`；口令错 `unauthenticated`。本地无用户则 `repo.insert_user`，角色看 `IAM_JENKINS_ADMINS`。
4. `token = f"{user_id}.{base64url(os.urandom(32))}"`，Redis 只存随机段 SHA-256。
5. 若旧键有 `ws_conn_id`，先 `wsas.Disconnect(reason=replaced)`。
6. `HSET iam-{user_id}`：`missed=0`，`expire_at=now+60s`，`ws_conn_id=""`，`EXPIRE 600`。

`Introspect`：按点号拆 user_id，读 hash，哈希不一致或键不存在则 `unauthenticated`。不刷新 `expire_at`。冒烟令牌在真实用户逻辑之前短路返回配置中的用户，不写 Redis。

`Heartbeat`：同样校验后 `missed=0`，`expire_at=now+60s`，`last_heartbeat_at=now`。

`Sweeper.run_once`：

1. `SCAN iam-*`。
2. `now > expire_at` 则 `missed += 1`，`expire_at += 60s`。
3. `missed >= 3`：`DEL`，若有 `ws_conn_id` 则 `Disconnect(expired)`。

`BindConnection`：校验令牌；旧 `ws_conn_id` 不同则 `Disconnect(replaced)`；写入新 id，`ws_missed=0`。

`ReportLink`：`alive` 则 `ws_missed=0`，否则加 1。到 3 则清空 `ws_conn_id` 并 `Disconnect(link_timeout)`。不清令牌。

`Logout`：删键并 `Disconnect(logout)`。键已不存在也成功。

`ChangePassword`：`auth_source` 不是 local 则 `permission_denied`。新口令与确认不一致 `invalid_argument`。旧口令错 `unauthenticated`。更新后保留当前令牌。

## 系统依赖

| 方向 | 对象 | 用途 |
|------|------|------|
| 上游 | has | Login、Logout、Heartbeat、Introspect、GetMe、ChangePassword |
| 上游 | wsas | BindConnection、ReportLink |
| 下游 | wsas | Disconnect |
| 下游 | data-center | 用户表与 Redis |

## 核心领域模型

```python
@dataclass
class UserRow:
    id: str
    username: str
    display_name: str
    role: str          # admin | user
    password_hash: str # 仅本地账号非空
    auth_source: str   # local | jenkins
```

Redis hash `iam-{user_id}` 字段：`token_hash`、`role`、`username`、`display_name`、`expire_at`、`missed`、`ws_conn_id`、`ws_missed`、`login_at`、`last_heartbeat_at`。时间用 Unix 秒的十进制字符串。

## API 设计

```protobuf
service Iam {
  rpc Login(LoginRequest) returns (LoginResponse);
  rpc Logout(TokenRequest) returns (pucaibot.common.v1.Empty);
  rpc Introspect(TokenRequest) returns (pucaibot.common.v1.User);
  rpc Heartbeat(TokenRequest) returns (HeartbeatResponse);
  rpc GetMe(pucaibot.common.v1.Empty) returns (MeResponse);
  rpc ChangePassword(ChangePasswordRequest) returns (pucaibot.common.v1.Empty);
  rpc BindConnection(BindConnectionRequest) returns (pucaibot.common.v1.User);
  rpc ReportLink(ReportLinkRequest) returns (pucaibot.common.v1.Empty);
}
message TokenRequest { string token = 1; }
message LoginRequest { string username = 1; string password = 2; }
message LoginResponse {
  string token = 1;
  pucaibot.common.v1.User user = 2;
  string auth_source = 3;
  int32 heartbeat_seconds = 4; // 60
}
message HeartbeatResponse { int32 next_heartbeat_seconds = 1; }
message MeResponse { pucaibot.common.v1.User user = 1; bool ws_connected = 2; }
message ChangePasswordRequest {
  string old_password = 1;
  string new_password = 2;
  string new_password_confirm = 3;
}
message BindConnectionRequest { string token = 1; string conn_id = 2; }
message ReportLinkRequest { string conn_id = 1; bool alive = 2; }
```

`GetMe` 的用户来自 metadata，资料以 postgres 为准，`ws_connected` 看 Redis 的 `ws_conn_id` 是否非空。

## 数据存储设计

schema `pucaibot_iam`：

```sql
CREATE TABLE users (
  id TEXT PRIMARY KEY,
  username TEXT NOT NULL UNIQUE,
  display_name TEXT NOT NULL,
  role TEXT NOT NULL CHECK (role IN ('admin', 'user')),
  password_hash TEXT NOT NULL DEFAULT '',
  auth_source TEXT NOT NULL CHECK (auth_source IN ('local', 'jenkins')),
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
```

本地超管由 pg-init 之后的 iam 启动逻辑插入：用户名 `orion`，口令来自 Secret `IAM_ORION_PASSWORD`，已存在则不覆盖。

Redis 经 data-center，iam 不持有 Redis 客户端。每次 `HSET` 同时 `EXPIRE 600`。

## 消息/异步设计

`sweeper.py` 在 `main` 里 `asyncio.create_task`，间隔 60 秒。单副本。多副本时先 `RedisSetNX iam-sweeper-lock EX 50`，没拿到锁就跳过这一轮。`Disconnect` 失败只记日志，键已经删除的不再回滚。
