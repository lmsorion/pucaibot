# sim-control

模拟工具的配额、端口和会话登记。进程在 sim-worker。页面规则见 [12](../S02_plan/12_模拟工具.md)。

## 功能职责

决定能不能启动、用哪个端口、何时回收。不运行模拟进程。

## 实现功能

```text
services/sim_control/
  servicer.py
  service.py
  catalog.py      读 ConfigMap 工具清单
  ports.py        19200–19299
  reaper.py       每 15 秒
  repo.py
```

配置：

| 变量 | 默认 |
|------|------|
| `SIM_USER_LIMIT` | 3 |
| `SIM_CLUSTER_LIMIT` | 16 |
| `SIM_IDLE_SECONDS` | 600 |
| `SIM_PORT_START` / `SIM_PORT_END` | 19200 / 19299 |
| `PUBLIC_HOST` | 10.161.42.169 |
| `SIM_TOOLS_JSON` | ConfigMap，`[{id,name,summary,command}]` |

`ListTools` 在骨架阶段就是读这份 JSON，空数组也返回成功。

## 业务流程

`StartSession`（页面和 `start_sim_tool` 共用）：

1. `catalog.get(tool_id)` 不存在则 `not_found`。
2. 该用户 `running` 数 ≥ `SIM_USER_LIMIT`，或全集群 `running` 数 ≥ `SIM_CLUSTER_LIMIT`：`conflict`。
3. `ports.allocate()`：在范围内找不在 `sessions.port` 且 `status=running` 的端口。没有则 `conflict`。
4. 先插入会话 `status=starting`，占住端口。
5. `sim_worker.Spawn(tool_id, port, public_host, session_id)`。失败则把行改为 `stopped` 并返回 `bad_gateway`。
6. 更新为 `running`，`idle_deadline=now+IDLE`，`public_url=http://{PUBLIC_HOST}:{port}/`。
7. `Publish sim.status`。

`Heartbeat`：拥有者或超管。非 `running` 则 `conflict`。把 `idle_deadline` 往后推 `SIM_IDLE_SECONDS`。

`StopSession`：拥有者或超管。`sim_worker.Stop`，状态 `stopped`，推送。worker 失败仍把本地状态改为 `stopped` 并记日志，避免端口永久占用。

`reaper`：`status=running AND idle_deadline < now()` 走同一条 Stop，推送 `status=expired`。

`GetTool`：清单中的说明，加上 `knowledge.ListDocuments(sim_tool_id=id)` 的 `{id, filename, kind}`。

## 系统依赖

| 方向 | 对象 | 用途 |
|------|------|------|
| 上游 | has | 模拟工具页 |
| 上游 | agent-session | 确认后的 StartSession |
| 上游 | knowledge-server | 校验工具 id 时调 ListTools |
| 下游 | sim-worker | Spawn、Stop。地址是宿主机网络上的 `PUBLIC_HOST:18091`，不是 ClusterIP |
| 下游 | knowledge-server | ListDocuments |
| 下游 | data-center | 会话表 |
| 下游 | wsas | `sim.status` |

## 核心领域模型

```python
@dataclass
class Tool:
    id: str
    name: str
    summary: str
    command: list[str]   # 只交给 worker，ListTools 不返回 command

@dataclass
class SimSession:
    id: str
    tool_id: str
    owner_id: str
    owner_name: str
    status: str          # starting | running | stopped | expired
    port: int
    public_url: str
    idle_deadline: datetime
```

## API 设计

```protobuf
service SimControl {
  rpc ListTools(pucaibot.common.v1.Empty) returns (ToolList);
  rpc GetTool(IdRequest) returns (ToolDetail);
  rpc ListSessions(pucaibot.common.v1.Empty) returns (SessionList);
  rpc StartSession(StartSessionRequest) returns (SimSession);
  rpc Heartbeat(IdRequest) returns (SimSession);
  rpc StopSession(IdRequest) returns (pucaibot.common.v1.Empty);
}
message StartSessionRequest { string tool_id = 1; }
message SessionList {
  repeated SimSession items = 1;
  int32 mine = 2;
  int32 mine_limit = 3;
  int32 total = 4;
  int32 total_limit = 5;
}
```

`ListSessions`：`role!=admin` 时 SQL 加 `owner_id=当前用户`。

## 数据存储设计

schema `pucaibot_sim`：

```sql
CREATE TABLE sessions (
  id TEXT PRIMARY KEY,
  tool_id TEXT NOT NULL,
  owner_id TEXT NOT NULL,
  owner_name TEXT NOT NULL,
  status TEXT NOT NULL,
  port INT NOT NULL,
  public_url TEXT NOT NULL DEFAULT '',
  idle_deadline TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX sessions_running_port ON sessions (port) WHERE status IN ('starting', 'running');
```

工具清单不入库。

## 消息/异步设计

`reaper` 间隔 15 秒。分配端口与插入 `starting` 行必须在 data-center 的一个事务里完成（`SimAllocate`），避免两个请求拿到同一端口。推送 payload：`session_id`、`status`、`port`、`public_url`、`tool_id`。
