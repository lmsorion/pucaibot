---
project: "puc-aibot 微服务重写"
current_stage: 4
started: 2026-10-19
---

# Spec 工作流跟踪

阶段按本次约定调整为：设计 → 规划 → 执行 → 测试。当前阶段未审核通过前，不创建下一阶段文件夹。

## 阶段进度

| 阶段 | 名称 | 状态 | 审批时间 | 备注 |
|------|------|------|---------|------|
| 0 | 项目启动 | approved | 2026-10-19 | 范围已在对话中确认 |
| 1 | 设计 | approved | 2026-10-19 | 单文件 01；用户指示进入规划 |
| 2 | 规划 | in_progress | | 功能文档 13 篇，总结未做；用户指示先写 S03 |
| 3 | 执行 | in_progress | | 服务设计 23 篇，总结未做；用户指示先写 S04 |
| 4 | 测试 | in_progress | | 用例文档 11 篇；本地站点 pytest 已通过 |

## 交付物

| 阶段 | 文件夹 | 工作文档数 | SUMMARY Status |
|------|--------|-----------|---------------|
| 1 | S01_design/ | 1 | —（单文件，无 SUMMARY） |
| 2 | S02_plan/ | 15 | 未生成（待用户要求总结） |
| 3 | S03_execute/ | 23 | 未生成（待用户要求总结） |
| 4 | S04_test/ | 11 | 未生成（待用户要求总结） |

## 决策日志

> 评审中做出的关键决策记录在此，格式：`[日期] 问题 → 决定`

- [2026-10-19] 新环境运行时 → 单节点 Kubernetes + containerd，资源为 Deployment / Service / ConfigMap（部署位置后改为 42.169 现有集群，见下方）
- [2026-10-19] 与现网关系 → `agent/aibot` 继续服务 10.161.42.169；新实现放 `agent/pucaibot`，namespace `pucaibot`
- [2026-10-19] 本阶段代码深度 → 设计网元、接口与可部署骨架；业务逻辑在后续阶段从现有模块迁入
- [2026-10-19] 流程阶段 → 设计、规划、执行、测试
- [2026-10-19] 服务分层 → 接入层 / AI 应用能力层 / 业务逻辑层 / 数据接入适配层 / 数据层；层间主路径为 web → has、wsas → 业务逻辑层 → AI 能力层或数据接入适配层；层间使用 RPC
- [2026-10-19] 设计文档结构 → 合并为单文件 01；接入层拆为北向（web/has/wsas）与南向（llm-gateway/database-gateway）；以调用矩阵和四条关键链路表达规则；部署细节移到规划阶段
- [2026-10-19] RPC 框架 → gRPC
- [2026-10-19] 笔记与建议 → 新增业务服务 note-server、suggestion-server
- [2026-10-19] postgres / milvus / qdrant → 不部署，用现网已有连接配置；隔离对象：PG schema 前缀 `pucaibot_`，Milvus `pucaibot_chunks`，Qdrant `pucaibot_onsite_images`；redis、ftp 随新环境部署
- [2026-10-19] 设计阶段 → 通过，进入规划
- [2026-10-19] 部署位置 → 直接部署到 10.161.42.169 现有集群（AlmaLinux 9.6、K8s 1.26.12、containerd 1.6.27），namespace `pucaibot` 与现网 `aibot` 并存；NodePort 31490，sim-worker 用 18091 与 19200–19299
- [2026-10-19] gRPC 探针 → K8s 1.26 原生 grpc 探针可用，直接使用
- [2026-10-19] 镜像构建 → 在 42.169 上安装 buildkit（containerd worker，k8s.io），每个服务单独构建镜像
- [2026-10-19] 前后端契约 → 按功能重新定义 `/api/v1` 与 `/ws`；每个功能单独一篇，见 `S02_plan/02` 至 `13`
- [2026-10-19] 会话令牌 → 请求头 `X-Pucaibot-Token`；Redis 键 `iam-{userid}`，每用户一个令牌；HTTP 心跳 60 秒，iam 计数连续 3 次未收到即清除；登录后必须建 `/ws`，wsas 每 60 秒 ping 并上报 iam，连续 3 次无 pong 由 iam 断开连接但不清令牌
- [2026-10-20] 功能文档分组 → 应用管理：知识文档管理(04)、外场助手镜像管理(05)、工具上传(06)、PUC 版本巡检(07)、笔记(08)、建议(09)；AI 对话：知识库对话(10)、外场助手对话(11)；登录(02)、工作台状态(03) 为公共基础，模拟工具(12)、MCP 连接(13) 为支撑功能
- [2026-10-20] 对话拆分 → 知识库对话 `/api/v1/knowledge-chat`、外场助手对话 `/api/v1/onsite-chat`，has 按路径固定 agent；工具是否确认看风险等级，由谁执行看工具类型（能力类在 agent-server，业务类在 agent-session）
- [2026-10-20] 知识文档管理 → 按现网实现梳理 K1–K13；上传改为 202 + `/ws` 推送 `knowledge.doc.status`；文件经 gRPC 流分片（≤1MB）传输；FTP 不再写 meta.json
- [2026-10-20] 分块文本归属 → 归 knowledge-server（`pucaibot_knowledge.chunks`）；rag-server 只存 Milvus 向量，全文检索经 data-center 只读查询 `SearchChunkText`
- [2026-10-20] 令牌携带 → 所有 HTTP 请求统一用 `Authorization: Bearer <token>`，替代 `X-Pucaibot-Token`，不接受查询参数令牌；前端文件类资源用 `apiFetch` 取 Blob 显示，HTML 预览经 `viewer.html` 改写后放入 sandbox iframe
- [2026-10-20] `.doc` 解析 → Tika HTML → Tika 纯文本 → LibreOffice 转 docx；knowledge-server 镜像安装 LibreOffice
- [2026-10-20] 应用管理五篇按现网重写 → 外场镜像（文件名主键、必填项目/现场版本/服务/业务、异步打包）、工具上传（不解析正文）、版本巡检（新增即扫一台、WebSocket 逐台进度）、笔记（按章节合并、改个人笔记回写机器人笔记和知识库）、建议（全员可见，状态 pending/done）
- [2026-10-20] S03 服务设计 → 用户要求在规划总结前按服务写八节：功能职责、实现功能、业务流程、系统依赖（上游/下游）、核心领域模型、API、数据存储、消息/异步；页面字段仍以 S02 功能文档为准；Tika 为官方镜像，redis 与 ftp 不单列服务
- [2026-10-20] S03 写到可实现粒度 → 每服务补模块划分、proto 字段、错误码、建表 SQL 和关键函数步骤；data-center 用操作号而不是通用 SQL；公共约定在 00
- [2026-10-20] S04 测试用例 → 用户要求先写用例文档；骨架 501 与业务验收分成两套，业务按功能编号，边界与现网隔离单独成篇
- [2026-10-20] 按设计落地代码 → 本地站点 `python -m pucaibot.site`（HTTP 8080，账号 orion）；数据暂由 database-gateway 进程内存储承接；`deploy/k8s` 已生成，未在 42.169 安装 buildkit、未 apply
- [2026-10-21] 文件字节 → 新增 frs。准备走 web → has → 业务服务 → frs；传文件走 web → frs。正式入库仍经 database-gateway。方案见 `S02_plan/14_frs.plan.md`
- [2026-10-21] 镜像管理 → 单文件、打包、导出和上传改走 frs。知识文档和笔记还没改
- [2026-10-22] 知识入库与 AI 应用层 → 编码规范见 `S02_plan/15_知识入库与AI应用层.plan.md`。Agent 用可持久化状态机；用途预览走 agent；切块经 RabbitMQ 异步做。页面字段仍以 04 为准，文件字节仍以 14 为准
- [2026-10-22] 层级 → knowledge-server 是知识库逻辑应用层。Document Meta、RAG Orchestrator、Document Preprocess 都在 rag-server，三者构成 AI 应用层


---

*本文件由 spec-workflow Skill 管理，阶段状态变化时自动更新。*
