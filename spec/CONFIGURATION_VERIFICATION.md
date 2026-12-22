# 配置页面核查与修复（2026-11-03）

部署环境：http://10.161.42.169:31490 ，Kubernetes namespace `pucaibot`。
最终镜像：`pucaibot/has:settings-20261103b`、`pucaibot/pucaibot-web:settings-20261103b`。

## 根因

原 GET `/api/config` 返回硬编码占位数据，LLM 始终显示未配置，PG 等状态则假正常。
原 POST `/api/config` 只返回成功，不保存，前端还会用空响应清空表单。
`/api/test/llm` 未实现，导致 Not Found；其他测试按钮仅显示未来提供。
实际模型配置完整，模型为 `kimi-k2.7-code-highspeed`。

## 修复行为

- 读取实际 TOML 与环境覆盖值，返回真实配置完整性状态；连接结果单独展示。
- 配置仅管理员可读写及测试；测试在工作线程运行，不阻塞 HTTP 事件循环。
- 取消编辑即自动保存，显式点击保存；加载失败禁止编辑，异常响应保留输入。
- 独立持久化目录 `/opt/pucaibot/config/config.toml`，目录 700、文件 600。
- 11 个现有文件消费者统一目录挂载；只有 HAS 可写，其余只读。原子替换后各服务读取新 inode。
- 保留未知字段、隐藏的访问凭据与嵌套表；空密码、掩码表示保留，公开响应不返回密钥。
- Redis、Jenkins 目前仅读部署环境；旧知识库开关/后端/目录/top_k、FTP 目录/缓存字段未被当前运行时使用，这些字段只读且不接受虚假保存。
- MCP 的 ListTools/Call 尚为 stub，页面改为已存服务器只读清单，不再显示永远连接中或承诺自动重连。
- Milvus Token/Database 可编辑；Token 脱敏、空值保留。修复 temperature=0 被改为0.2的问题。

## 现网验证结果

| 项目 | 结果 |
|---|---|
| LLM | 实际请求返回回答，通过 |
| PostgreSQL | SELECT 1、Schema 检查通过，未写业务数据 |
| Redis Cluster | PING 通过，未写数据 |
| FTP | 登录、NOOP、PWD 通过，未上传或删除文件 |
| Jenkins | API 地址可达；本次未提供用户工号密码，未验证具体账号/Folder权限 |
| Embedding | 返回正确向量，通过 |
| Milvus | Collection describe 和实际 entities/search 均 HTTP403，code65535，响应指向凭据/授权拒绝；不伪报成功 |
| 保存及读回 | 空变更保存语义完全一致；所有消费者均看到新文件 |
| 权限及错误 | 未登录401，普通用户读/写/测试403，畸形JSON400 |
| 服务健康 | 所有 pucaibot Deployment 就绪；公共NodePort提供新JS |

84 项相关回归通过，包含配置保留/密钥首次设置/原子写失败/环境覆盖/前端7项交互/现有站点及LLM重试。
本机固定51100测试端口不可绑定，使用临时动态端口运行原有集成fixture，测试逻辑不变。
界面验证使用 Node DOM 交互回归；本机浏览器自动化工具因Windows沙箱初始化失败未能连接。
现网API路由测试使用HAS容器内的隔离TestClient进程模拟身份；真实鉴权服务和用户账号未修改。
外部NodePort未登录401另行实测。服务端全部连接探测使用实际配置。

旧 `/opt/aibot/config.toml` 未修改；最后核对与独立副本语义一致。
回滚备份在 `/opt/pucaibot/releases/log-ai-20261102/settings-20261103/backup/`。
构建源码在同级 `settings-20261103b/`；未改 agent-server CPU诊断镜像，未重跑用户日志分析。

## 新环境初始化

部署 YAML 现要求节点预先存在专用配置目录及完整 config.toml，不自动创建空配置：

```sh
install -d -m 700 /opt/pucaibot/config
# 仅首次安装时，将已审核的完整配置复制到专用目录；勿覆盖现有文件。
install -m 600 /path/to/reviewed/config.toml /opt/pucaibot/config/config.toml
```

必须使用目录挂载，避免原子替换时单文件 bind mount 保留旧 inode。
所有配置消费者须使用同一文件。环境覆盖仍优先；HAS 与 owner 服务的覆盖变量须一致。
设置页状态仅表示配置齐全，实际可用性以连接测试结果为准。

## 后续修复

Milvus同凭据SDK已验证可用，新站已恢复旧SDK协议，连接与检索通过；MCP完整管理与真实运行时已接通。先前REST403和MCP只读状态已由后续版本修复，当前结果详见 MCP_KNOWLEDGE_VERIFICATION.md。
