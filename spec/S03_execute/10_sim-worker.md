# sim-worker

只被 sim-control 调用。宿主机网络，控制口 `18091`，业务端口 `19200–19299`。

## 功能职责

按指令启动和停止模拟进程。不做配额判断，不面向浏览器。

## 实现功能

```text
services/sim_worker/
  servicer.py
  procs.py         ProcTable
  launcher.py      按 tool_id 找命令并 subprocess
```

```python
class ProcTable:
    def spawn(self, session_id, tool_id, port, public_host) -> None: ...
    def stop(self, session_id) -> None: ...
    def poll(self) -> list[str]: ...   # 已退出的 session_id
```

工作目录 `/var/lib/pucaibot/sim/<session_id>`。命令来自与 sim-control 相同的 `SIM_TOOLS_JSON`，替换 `{port}`、`{public_host}`、`{workdir}`。未知 `tool_id` 返回 `not_found`。

Deployment：`hostNetwork: true`，`dnsPolicy: ClusterFirstWithHostNet`，`strategy: Recreate`，副本 1。控制面 gRPC 绑 `0.0.0.0:18091`。不要和现网 `18081`、`19100–19199` 重叠。

## 业务流程

`Spawn`：目录已存在则清空内容再启动。`subprocess.Popen`，stdout/stderr 落到该目录的 `worker.log`。端口在 2 秒内没有进入监听，杀掉进程并返回 `bad_gateway`。

`Stop`：先 `SIGTERM`，5 秒后 `SIGKILL`。进程已不在也返回成功。

worker 不主动回收空闲会话。`poll` 只供本进程健康检查打日志；权威状态在 sim-control。sim-control 的 reaper 发现 worker 上进程已没时，下一次 Stop 仍会成功。

## 系统依赖

| 方向 | 对象 | 用途 |
|------|------|------|
| 上游 | sim-control | Spawn、Stop。连接 `10.161.42.169:18091` |
| 下游 | 无 gRPC | 子进程监听分配到的宿主机端口 |

## 核心领域模型

```python
@dataclass
class Slot:
    session_id: str
    tool_id: str
    port: int
    pid: int
    workdir: str
    started_at: float
```

`Slot` 只在内存。重启后表为空，sim-control 上仍为 `running` 的行要由运维或下一次 Stop 收口；启动时 worker 不扫数据库。

## API 设计

```protobuf
service SimWorker {
  rpc Spawn(SpawnRequest) returns (pucaibot.common.v1.Empty);
  rpc Stop(StopRequest) returns (pucaibot.common.v1.Empty);
}
message SpawnRequest {
  string session_id = 1;
  string tool_id = 2;
  int32 port = 3;
  string public_host = 4;
}
message StopRequest { string session_id = 1; }
```

端口不在 19200–19299 则 `invalid_argument`，即使 sim-control 已经分配错也不绑定。

## 数据存储设计

无数据库。工作目录在 hostPath `/var/lib/pucaibot/sim`。`Stop` 不删除目录，便于看 `worker.log`。磁盘清理不在本服务。

## 消息/异步设计

无推送。子进程退出不回调 sim-control。sim-control 以心跳和 Stop 为准。
