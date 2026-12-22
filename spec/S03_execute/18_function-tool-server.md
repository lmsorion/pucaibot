# function-tool-server

随版本发布的内置能力工具。

## 功能职责

执行不访问业务服务的工具。清单写在代码里，页面不能增删。

## 实现功能

```text
services/function_tool/
  servicer.py
  registry.py      TOOLS 元组
  handlers.py      每个工具一个函数
```

首版登记（可执行，不是空列表）：

| name | risk | 作用 |
|------|------|------|
| `clock` | read | 返回当前 UTC 时间的 ISO 字符串 |
| `calc` | read | 只允许数字与 `+-*/().` 的四则运算，拒绝名字和函数调用 |

`start_sim_tool`、`pack_images`、`search_knowledge`、`search_onsite` 不在这里。

骨架阶段若需要「未实现」冒烟，`List` 仍返回上表，`Call` 对这两项是真实的。其余名字 `not_found`。

## 业务流程

`Call`：按名找 handler。参数用 JSON Schema 校验（`calc` 只有 `expression` 字符串，最长 200）。handler 抛 `invalid_argument` 或返回字符串。超时 5 秒。

## 系统依赖

| 方向 | 对象 | 用途 |
|------|------|------|
| 上游 | agent-server | List、Call |
| 下游 | 无 | 首版不访问外部系统 |

以后新增工具若要外部数据，只允许经 llm-gateway 或 data-center，并在本文件追加一行登记。

## 核心领域模型

```python
@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    risk: str
    parameters: dict
    handler: Callable[[dict], str]
```

## API 设计

```protobuf
service FunctionTool {
  rpc List(pucaibot.common.v1.Empty) returns (ToolList);
  rpc Call(CallRequest) returns (CallResponse);
}
message CallRequest { string name = 1; string arguments_json = 2; }
message CallResponse { string text = 1; }
```

`List` 不返回 handler。风险字段供 agent-server 决定是否确认；这两个工具都是 `read`。

## 数据存储设计

无。

## 消息/异步设计

无。`calc` 用 `ast` 遍历，只接受 `BinOp`、`UnaryOp`、常数，不用 `eval`。
