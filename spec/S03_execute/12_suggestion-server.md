# suggestion-server

建议的收集与状态。页面规则见 [09](../S02_plan/09_建议.md)。

## 功能职责

保存建议，按角色计算能否改、能否改状态、能否删。不调用 AI，不推送。

## 实现功能

```text
services/suggestion/
  servicer.py
  service.py
  repo.py
```

```python
def permissions(user, row) -> tuple[bool, bool, bool]:
    done = row.status == "done"
    can_edit = (user.is_admin or user.id == row.user_id) and not done
    can_set_status = user.is_admin
    can_delete = user.is_admin
    return can_edit, can_set_status, can_delete
```

## 业务流程

`Create`：`content` 去空白后 1–4000 字，否则 `invalid_argument`。状态固定 `pending`。作者取 metadata。

`Update`：`content` 与 `status` 至少有一个（proto 用 optional）。先改正文：无 `can_edit` 则 `permission_denied`；`done` 时改正文同样拒绝。再改状态：仅超管，值只能是 `pending` 或 `done`。从 `done` 回到 `pending` 之后正文锁解除。

`List`：登录用户看全部，不分页。排序 `status='pending'` 在前，然后 `updated_at DESC`。

`Delete`：仅超管。

## 系统依赖

| 方向 | 对象 | 用途 |
|------|------|------|
| 上游 | has | 建议页 |
| 下游 | data-center | `suggestions` |

## 核心领域模型

```python
@dataclass
class Suggestion:
    id: int
    user_id: str
    username: str
    display_name: str
    content: str
    status: str       # pending | done
    created_at: datetime
    updated_at: datetime
```

`can_edit`、`can_set_status`、`can_delete` 不入库。

## API 设计

```protobuf
service Suggestion {
  rpc List(pucaibot.common.v1.Empty) returns (SuggestionList);
  rpc Create(ContentRequest) returns (Suggestion);
  rpc Update(UpdateRequest) returns (Suggestion);
  rpc Delete(IdRequest) returns (pucaibot.common.v1.Empty);
}
message UpdateRequest {
  int64 id = 1;
  optional string content = 2;
  optional string status = 3;
}
```

响应里的作者对象由 `user_id` 加冗余的 `username`、`display_name` 组成，避免再调 iam。

## 数据存储设计

schema `pucaibot_suggestion`：

```sql
CREATE TABLE suggestions (
  id BIGSERIAL PRIMARY KEY,
  user_id TEXT NOT NULL,
  username TEXT NOT NULL,
  display_name TEXT NOT NULL,
  content TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('pending', 'done')),
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
```

## 消息/异步设计

无。全部同步返回。
