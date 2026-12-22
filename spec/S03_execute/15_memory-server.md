# memory-server

会话短期记忆和用户长期记忆。

## 功能职责

按会话读取近期问答，按用户和场景维护长期摘要。完整轮次仍在 agent-session。

## 实现功能

```text
services/memory/
  servicer.py
  service.py
  repo.py
```

两层：

| 层 | 键 | 内容 | 上限 |
|----|----|------|------|
| 短期 | Redis `memory-{session_id}` | 最近问答 JSON 数组 | 20 轮，超出时先让模型摘要再只留摘要加最近 6 轮 |
| 长期 | postgres `session_summaries` 之外的 `user_memories` | 该用户在 knowledge 或 onsite 下的稳定偏好 | 一条，最长 2000 字 |

`Load` 两者都返回。`Save` 追加短期，并在本轮成功时让 `llm.Complete` 更新长期摘要。取消和失败不调用 `Save`（由 agent-session 保证）。

## 业务流程

`Load`：Redis 没有键则短期为空，不报错。长期没有行则 `summary=""`。

`Save`：

1. 把 `{user, assistant}` 追加到 Redis 列表。
2. 超过 20 轮：取全部文本，`llm.Complete` 压成一段摘要，列表改成一条摘要加最近 6 轮。
3. 更新 `user_memories`。模型失败时保留旧长期摘要，短期追加仍然提交，并在响应里 `summary_updated=false`。

`DeleteSession` 不在本服务的 proto 里单独暴露。agent-session 删会话时调 data-center 删除 Redis 键。长期记忆按用户保留，不随会话删除。

## 系统依赖

| 方向 | 对象 | 用途 |
|------|------|------|
| 上游 | agent-server | Load |
| 上游 | agent-session | Save |
| 下游 | llm-gateway | 压缩短期、更新长期摘要 |
| 下游 | data-center | Redis 与 postgres |

## 核心领域模型

```python
@dataclass
class MemoryView:
    short_term: list[dict]   # {role, text}
    long_term: str

@dataclass
class UserMemory:
    user_id: str
    agent: str               # knowledge | onsite
    summary: str
    updated_at: datetime
```

## API 设计

```protobuf
service Memory {
  rpc Load(LoadRequest) returns (MemoryView);
  rpc Save(SaveRequest) returns (SaveResponse);
}
message LoadRequest {
  string session_id = 1;
  string user_id = 2;
  string agent = 3;
}
message SaveRequest {
  string session_id = 1;
  string user_id = 2;
  string agent = 3;
  string user_text = 4;
  string assistant_text = 5;
}
message SaveResponse { bool summary_updated = 1; }
```

`user_id` 以 metadata 的 `x-user-id` 为准，请求体里的值不一致则 `permission_denied`。

## 数据存储设计

schema `pucaibot_memory`：

```sql
CREATE TABLE user_memories (
  user_id TEXT NOT NULL,
  agent TEXT NOT NULL,
  summary TEXT NOT NULL DEFAULT '',
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (user_id, agent)
);
```

Redis 列表键 `memory-{session_id}`，TTL 7 天，每次 `Save` 刷新。元素是 JSON 字符串。

## 消息/异步设计

`Save` 同步等摘要模型，超时 30 秒。超时则 `summary_updated=false`，短期仍写入。
