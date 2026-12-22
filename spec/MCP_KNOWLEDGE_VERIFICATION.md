# MCP 与知识库兼容修复（2026-11-03）

现网：10.161.42.169:31490，namespace pucaibot。六组件 has、mcp-server、agent-session、knowledge-server、rag-server、web 更新为 mcp-kb-20261103。

## 知识库

原新站 REST 对 Milvus describe/search 返回 HTTP403。已严格核对新旧站点的 URI、token、user、password、database、collection 六字段相同；同一 token、user:password 组合在旧站 pymilvus SDK 描述集合均成功；REST 在启用/禁用系统代理下均403。

不能将该403推断为Token失效。新站恢复与旧站相同的 pymilvus==3.0.1 gRPC SDK。连接测试读取集合结构并比对Embedding维度，实际检索同样使用SDK；每次独立连接、8秒请求超时、finally关闭，不创建集合、不插入向量。

现网已验证 Embedding+集合结构检查通过，真实 SDK search 返回1条命中(不打印文档内容)，原有知识库凭据未修改。

## MCP

- 管理页面恢复新增、编辑、删除、Cursor JSON导入、全局/单项开关、默认Lab、重连、工具列表与真实状态。
- 弹层“应用到配置”后，点击页面“保存配置”持久化。配置变化自动加载，仅重连变更连接；手动重连可指定Server。
- HTTP streamable/SSE/stdio使用官方mcp==1.28.1，长连接由同一owner task管理。握手、工具分页发现、心跳、退避重连、关闭连接真实运行。
- 配置保存在pucaibot独立目录。MCP只读挂载；HAS写入。公开URL中的凭据及Headers/env/敏感args脱敏；空值/掩码保留原值；明确删除Header/env键支持。
- Node22/npm/npx已加入独立mcp.Dockerfile镜像。npm缓存持久化到节点/opt/pucaibot/mcp-cache，容器/var/cache/pucaibot/mcp；stdio子进程不继承LLM/Redis等服务密钥。
- 状态与发现允许登录用户读取，配置修改、重连及显式工具调用仅限管理员。工具调用禁止gRPC/应用自动重试；超时不自动重放。
- agent-session/memory中的旧MCP stub已委托真实服务。构建脚本为MCP单独构建Node/SDK镜像，避免下次发布回退。

当前四个既有Server的真实结果：

| Server | 状态 |
|---|---|
| playwright | 已连接，25个工具 |
| remote-shell 10.168.9.26:8788 | TCP立即拒绝连接；未进入MCP握手 |
| lab-gateway 10.168.9.26:8787 | TCP立即拒绝连接；未进入MCP握手 |
| puc-deployment | HTTP401，现有Header认证未通过 |

前两项已用TCP、GET、initialize POST、SDK四种只读路径确认。未擅自修改远端服务/凭据，未执行这些远程Server的业务工具。

## 验证

146项相关回归通过，包括14项前端交互与30项MCP runtime/RPC/官方SDK合成HTTP/SSE/stdio握手/调用、Milvus SDK及原有站点功能。

现网HAS隔离TestClient进程模拟管理员，仅进程内替换IAM边界，不修改真实账号或鉴权服务。已验证：

1. 知识库真实连接与search成功；
2. 既有MCP状态和25项工具可经HAS读取；
3. 脱敏配置往返保存后所有原始值完全一致；
4. 创建临时只读stdio Server→持久化→握手→工具发现→合成echo调用→禁用→删除；finally恢复原配置并确认完全一致；
5. 普通用户对配置/重连/调用HTTP403；所有更新Deployment就绪，新JS由公共NodePort提供。

构建/备份目录 /opt/pucaibot/releases/log-ai-20261102/mcp-kb-20261103/，backup/*.json保留原Deployment。旧aibot配置和部署均未修改。

## 2026-11-03 后续连接恢复

用户截图确认为旧aibot站点(31488)：底部config_path=/etc/aibot/config.toml，旧容器无node/npx。新pucaibot站点为31490。

10.168.9.26为当前Windows本机，8787/8788无监听、对应程序未运行。使用既有 E:/AI/MCP/lab_gateway 可执行文件和原配置以隐藏后台进程启动，没有修改配置/监听权限/凭据。从pucaibot MCP容器完成真实重连后：remote-shell 4工具、lab-gateway 11工具；playwright维持25工具。

puc-deployment当前仍HTTP401。用本机Cursor同一已有配置向原endpoint握手也401，未调用业务工具。未替换为平台管理员Token、未修改认证逻辑。进一步的Token撤销状态指纹比对被自动审批拒绝(拟将Token SHA256指纹发送至部署机，被视为未经授权的凭据衍生数据传输)，未执行该动作，不通过其他路径绕过。需用户在部署平台获取有效用户MCP Token并在新站Authorization字段更新。

## 2026-11-03 MCP 编辑器体验与用户Token格式修复

用户截图URL明确为31488旧站，配置文件挂载readOnly=true；最近旧站POST /api/config连续500，配置mtime未更新。旧站与新站独立，不将旧站界面修改视为新站已更新。

新站31490编辑器已更新为mcp-editor-20261103：
- Header/env默认键值行，敏感值隐藏，可添加/删除/显示；高级JSON仍可用。
- 弹窗直接“保存并连接”，只提交mcp分组，保留其它配置卡尚未保存输入。
- 成功后使用返回掩码，失败保留输入；旧轮询结果按epoch丢弃，避免旧401覆盖新连接状态。
- 清晰区分文件已保存、连接中与连接失败，401给中文说明。
- 页首显示“PUC AI Bot · 微服务版”与当前location.host，提示与旧站配置独立；工具清单默认折叠。
- 对Authorization裸pucut_用户Token前后端自动补Bearer，其他认证scheme保留。Header大小写变化替换旧同名键，禁止重复Authorization。

仅输出格式布尔查明新站当前用户Token原为裸pucut_，未输出凭据。已备份权限600原配置后补Bearer；随后实际MCP连接容器直接initialize仍HTTP401，已排除运行时旧会话缓存。未查询Token指纹/撤销记录，未更换Token/绕过认证。

现网结果：playwright25、remote-shell4、lab-gateway11工具连接正常；puc-deployment当前Token被目标服务拒绝。已向用户询问Token生成平台的URL（明确不索要Token），用于判断是否跨环境。

162项相关回归通过，包含23项前端交互以及认证前缀、大小写Header、既有SDK/站点测试。现网仅MCP保存掩码往返保留全部配置，HAS/web部署就绪，新JS与HTML缓存版本mcp-editor-20261103c可从NodePort访问。

部署备份与源码：/opt/pucaibot/releases/log-ai-20261102/mcp-editor-20261103/。本次仅更新HAS/web，旧aibot未改。

## 2026-11-03 弹窗视口与保存确认修复

用户确认31490新站弹窗底部被裁切，保存结果在遮罩后不可见。只读核对新站文件已落盘，修复前最后mtime为20:12:36北京时间；MCP部署Server持续401属于连接失败，与文件保存无关。

本版mcp-receipt-20261103仅更新HAS/web：
- mask移到body直属，弹窗flex column，max-height按100dvh限高；header/footer不收缩，仅中间内容滚动。
- Header输入框min-width:0，窄屏无水平溢出；body打开modal时锁滚，保存按钮和状态区固定在弹窗内部。
- 保存后不自动关闭；绿色“保存成功，服务器已确认”+北京时间，单独一行显示连接中/成功/失败(含401)。用户点“完成”关闭，密钥仅保留返回掩码。
- 服务器GETconfig公开文件实际config_saved_at；POST成功新增save_confirmed=true与saved_at，写入失败不返回成功标记。前端必须拿到明确save_confirmed才显示保存成功。
- 重新打开显示服务器最近保存时间；编辑后变为“有未保存修改”；保存失败保留输入。

172项相关回归通过，含27项前端交互与6项真实mtime/保存确认用例。隔离Chromium5组实际DOM几何与PNG验证：1173x676、1366x768、375x667，以及桌面/窄屏各12Header压力；页面滚到底再open、保存后、内容滚底，按钮、保存确认、连接状态都inviewport且无水平溢出、无JS错误。合成截图与geometry.json在会话visualroot/modal-layout/，不含真实凭据。

现网部署后空变更验收：POST明确save_confirmed=true，GET读回时间相同，所有配置值保持不变；验收mtime20:27:28北京时间。新HTML/JS缓存版本mcp-receipt-20261103d由31490提供，HAS/web均Ready。playwright25/remote-shell4/lab-gateway11工具保持连接，puc-deployment仍401。

源码与回滚备份：/opt/pucaibot/releases/log-ai-20261102/mcp-receipt-20261103/，before-has.json、before-pucaibot-web.json。

## 2026-11-03 管理员按需明文核对已保存 MCP Token

用户明确要求明文显示以核对Token。已在新站部署mcp-reveal-20261103(HAS/web)，不再将“显示”仅实现为切换星号输入框类型。

管理员在编辑MCP的Headers/env行点击“显示”时，POST /api/mcp/secret/reveal仅查询指定Server/分组/键的持久化原值。Headers大小写不敏感并兼容旧header别名，env键严格区分大小写。普通GETconfig仍全部掩码；响应no-store/private、Pragma:no-cache，无日志/远端MCP调用/配置写入。普通用户403、未登录401。

前端读取后完整明文显示，点击隐藏恢复掩码；关闭、切换表单、保存重建行时清除已读取值。只查看不标记配置修改，提交仍用原掩码；用户实际编辑则保留修改。未保存新输入可直接显示/隐藏，无需请求。异步结果在关闭后丢弃，不能覆盖读取期间的新编辑。页面不写localStorage/sessionStorage。

206项相关回归通过(32项前端+单字段明文权限/边界测试+既有功能)。线上隔离TestClient仅输出布尔，已验证管理员返回值与同容器原始配置相同、响应仅一个value、禁止缓存、普通GET仍掩码、普通403/匿名401、全部配置原值未变化。未在命令输出中显示真实Token/指纹。

资产版本mcp-reveal-20261103e，两个Deployment均Ready。回滚与源码目录/opt/pucaibot/releases/log-ai-20261102/mcp-reveal-20261103/。

## 2026-11-03 站点入口端口调整

按用户明确请求，旧aibot外部NodePort 31488→31489，新pucaibot-web 31490→31488。
已先确认31489未占用，备份两项Service JSON，再以JSONPatch test+replace顺序调整；若第二步失败脚本会恢复旧端口。未改Pod、内部端口14888/80、targetPort、selector或任何凭据。

当前入口：
- 新站：http://10.161.42.169:31488/ （设置 /settings.html）
- 旧站：http://10.161.42.169:31489/

两个/login.html与/api/version实测HTTP200；31488/settings.js确含toggleMcpSecret与renderMcpModalReceipt，为最新新站资产。HAS/web均Ready。
本地部署清单旧packaging/k8s/aibot.yaml、新deploy/k8s/apps/pucaibot-web.yaml及新README已同步；YAML语义对比只改变两项nodePort。
备份/脚本发布目录：/opt/pucaibot/releases/log-ai-20261102/site-ports-20261103/。
