# wsas

WebSocket `8081`，gRPC `50051`。

## 功能职责

按 `user_id` 推送事件，按 iam 的指令关闭连接。不解释 payload。

## 实现功能

```text
services/wsas/
  main.py
  http.py        GET /ws
  servicer.py    Publish、Disconnect
  hub.py         ConnHub
  link.py        ping 循环
```

```python
@dataclass
class Conn:
    conn_id: str
    user_id: str
    ws: WebSocket
    pong: asyncio.Event

class ConnHub:
    def add(self, conn: Conn) -> None: ...
    def drop(self, conn_id: str) -> None: ...
    def get_by_user(self, user_id: str) -> Conn | None: ...
    async def send(self, user_id: str, frame: dict) -> bool: ...
    async def close(self, conn_id: str, reason: str) -> None: ...
```

`conn_id` 用 `uuid4`。同一 `user_id` 只留一条；`add` 前若已有连接，不在 wsas 里决定替换，等 iam 的 `Disconnect(replaced)`。

## 业务流程

建链：

1. `accept` 后启动 5 秒定时器。
2. 首帧必须是 `{"type":"auth","token":...}`，否则 close `4408`。
3. `iam.BindConnection(token, conn_id)`。失败 close `4401`。
4. `hub.add`，回复 `{"type":"auth.ok","user_id"}`。
5. 进入收包循环，只处理 pong；业务帧一律忽略。

`link.ping_loop` 每 60 秒：对每条已认证连接发 WebSocket ping，等 10 秒。然后 `iam.ReportLink(conn_id, alive)`。`ReportLink` 返回未实现时忽略，不断开。

`close` 的帧与关闭码：

| reason | 先发 session.closed | close code |
|--------|---------------------|------------|
| `expired` `logout` | 是 | 4401 |
| `replaced` | 是 | 4409 |
| `link_timeout` | 是 | 4000 |

## 系统依赖

| 方向 | 对象 | 用途 |
|------|------|------|
| 上游 | 浏览器 | `/ws` |
| 上游 | iam | `Disconnect` |
| 上游 | agent-session、knowledge-server、onsite-server、puc-version-server、sim-control | `Publish` |
| 下游 | iam | `BindConnection`、`ReportLink` |

## 核心领域模型

`Conn` 只在内存。事件帧固定：

```json
{ "type": "<事件名>", "user_id": "<目标用户>", "payload": { } }
```

`Publish` 不改 payload。

## API 设计

```protobuf
service Wsas {
  rpc Publish(PublishRequest) returns (pucaibot.common.v1.Empty);
  rpc Disconnect(DisconnectRequest) returns (pucaibot.common.v1.Empty);
}
message PublishRequest {
  string user_id = 1;
  string type = 2;
  string payload_json = 3; // 已是 JSON 对象文本
}
message DisconnectRequest {
  string conn_id = 1;
  string reason = 2; // expired | logout | replaced | link_timeout
}
```

`Publish`：用户不在线返回空成功，不报错。`payload_json` 非法时返回 `invalid_argument`，避免把坏帧推到浏览器。

## 数据存储设计

无。单副本。扩副本前不把连接放进 Redis。

## 消息/异步设计

`Publish` 在持有该连接的发送锁后 `send_json`。发送失败只记日志并 `hub.drop`，不通知调用方重试。不使用消息队列。
