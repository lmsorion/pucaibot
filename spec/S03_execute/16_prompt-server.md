# prompt-server

按 `agent` 渲染系统提示词。

## 功能职责

把模板、记忆摘要、工具清单和当前时间拼成一条系统提示词。不调用模型，不访问业务数据。

## 实现功能

```text
services/prompt/
  servicer.py
  service.py
  templates/
    knowledge.md
    onsite.md
```

模板是 Python `string.Template`，占位符只用 `$now`、`$memory`、`$tools`、`$filter`。缺失模板 `not_found`，不允许空字符串继续推理。

`knowledge.md` 要求：先检索再回答；引用必须来自工具结果；启动模拟工具必须等用户确认。<br>
`onsite.md` 要求：检索镜像说明；打包必须等用户确认；不要回答知识库文档问题。

## 业务流程

`Render`：

1. `agent` 只能是 `knowledge` 或 `onsite`。
2. 读对应文件。
3. `tools` 由调用方传入已格式化的工具说明（名称、参数、是否需要确认）。本服务不向 mcp-server 拉清单，避免 AI 层里再绕一圈。
4. 返回一条 `system` 文本。

## 系统依赖

| 方向 | 对象 | 用途 |
|------|------|------|
| 上游 | agent-server | Render |
| 下游 | 无 | 模板在镜像内 |

## 核心领域模型

```python
@dataclass
class RenderInput:
    agent: str
    now_iso: str
    memory: str
    tools: str
    filter_text: str
```

## API 设计

```protobuf
service Prompt {
  rpc Render(RenderRequest) returns (RenderResponse);
}
message RenderRequest {
  string agent = 1;
  string now_iso = 2;
  string memory = 3;
  string tools = 4;
  string filter_text = 5;
}
message RenderResponse { string system = 1; string template_version = 2; }
```

`template_version` 是文件内容的 SHA-256 前 12 位，写入 agent-server 日志，便于对照回答。

## 数据存储设计

无数据库。改模板必须发版。不把模板放进 postgres，避免和设计文档里「运行时只读」冲突。

## 消息/异步设计

无。
