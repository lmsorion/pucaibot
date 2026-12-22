# AI 监控日志分析

作者：连茂森（AI）。

巡检页面打开机器性能监控，选择开始/结束时间（北京时间 UTC+8）、分析指标和日志文件，点击开始 AI 分析。
日志支持逐个多选（最多8份），可一键选择常用监控；提供最近10分钟、30分钟和1小时快捷范围。
所有文件按相同时间范围采集，默认跨度10分钟，可根据监控曲线最新样本填充；最大24小时。
不再使用原始起始行。采集识别多行日期头、vmstat行尾日期、pidstat时间继承；
.log.zst在目标服务器具备zstd命令时可流式读取，缺失解压工具会明确提示。
所选时间窗口流式完整采集，不再使用180KB/4000行快照上限。每块约48KiB；单文件上限64MiB、任务256MiB，超限或传输中断明确失败，不以部分数据开始分析。无匹配记录的文件单独提示。
每行保留原始行号映射，支持时间筛选后不连续原始行；报告引用仍使用快照行号。

## 架构

has 认证并采集只读日志快照，通过 Agent.Run(agent_type=monitor.analysis) 调用 agent-server。
agent-server 持久化任务并后台循环调用 llm-gateway，模型以 JSON 行动调用 Python/安装依赖。
每个执行步骤一个隔离 Kubernetes Job，同一任务的 /output 中间文件跨步骤复用。
代码、工具输出和报告保存在 PVC 的 tasks/<id>；环境在 environments/<hash>。
分析任务不在业务服务器或 agent-server 进程执行 Python。

安装 Job 不挂载业务日志，固定包源、固定版本、只接受 wheel。
环境完成后写 ready 和 resolved.json；后续任务发现并复用，不重复安装。
环境 key 包含基础镜像名及请求依赖；镜像必须使用不可变版本/摘要，不能覆盖同名 tag。
当前以持久化依赖目录固化环境，而非自动构建新镜像；常用包可加入 log-python.Dockerfile。
源码编译包、系统库和 Git/URL 依赖不支持。

## 部署

1. 执行现有 deploy/build-images.sh，新增构建 pucaibot/log-python:0.1.0。
2. 应用更新后的 deploy/k8s 清单。PVC log-analysis-data 需要可用默认 StorageClass；
   无动态存储时先配置 PV。当前单节点 ReadWriteOnce，扩容多节点需支持相应共享访问的存储。
3. agent-server 使用专用 ServiceAccount，只能 create/get Job。Python Pod 不带 Token。
4. LOG_ANALYSIS_IMAGE 默认 pucaibot/log-python:0.1.0；修改镜像版本时同步此变量。
5. LOG_ANALYSIS_PACKAGE_INDEX 可指向受控包源。当前安装网络策略允许公网 HTTPS 和集群 DNS；
   内部源应按实际地址调整策略，执行 Pod 完全禁网。必须验证 CNI 支持并执行 NetworkPolicy。
6. LLM 复用现有 llm-gateway 配置。未配置模型会显示分析失败。

## 限制与运行维护

每个 agent-server 最多两个任务，每任务 15 轮；执行 60 秒，Job 75 秒，安装 Job 180 秒。
任务总预算在轮次之间检查，单次调用可能使总耗时略超 10 分钟。
2Gi 内存、2 核，临时目录 512Mi。持久卷输出不受 ephemeral-storage 限额保护；
应为生产环境配置存储配额、监控和保留策略，不要无限保留任务。
Pod 结束 600 秒后由 TTL 回收。分析结果仍持久化。
重启后任务超过心跳期限标记 interrupted，可重新发起；当前不自动恢复运行中的模型循环。
报告要求引用有效快照行号，但仍需人工核对因果推断和实际数值；引用校验不是事实证明。
页面以纯文本展示报告。任务按用户归属校验。

## 验证

python -m pytest tests/test_log_analysis.py tests/test_puc_version.py tests/test_puc_version_schedule.py -q

本地测试覆盖工具循环、无执行拒绝完成、路径/用户隔离、依赖参数与缓存身份。
真实模型、多 Pod 存储权限、依赖下载安装和网络策略需要 Linux 集群验收。

## 2026-11-02 实际部署验收

目标：10.161.42.169，单节点 k8smaster-1，namespace pucaibot；页面端口 31490。

已发布镜像：
- agent-server: pucaibot/agent-server:log-ai-20261102-r3
- has: pucaibot/has:log-ai-20261102-r2
- web: pucaibot/pucaibot-web:log-ai-20261102-r2
- Python: pucaibot/log-python:log-ai-20261102

发布目录：/opt/pucaibot/releases/log-ai-20261102；其中 before-deployments.yaml 保存原部署配置。
仅更新上述三个 Deployment，未应用整套配置，未变更 aibot 命名空间。
集群没有默认 StorageClass，新增静态 local PV pucaibot-log-analysis-data，
目录 /opt/pucaibot/log-analysis-data，容量声明 20Gi，绑定节点 k8smaster-1，Retain。
注意 local PV 容量声明不是文件系统硬配额。

已验证：
- 三个 Deployment rollout 成功、Ready=1；PVC Bound。
- NodePort 登录页 HTTP 200，未认证分析接口 HTTP 401。
- Python Job 能读取只读输入、导出受限产物，无 ServiceAccount Token。
- Calico 禁网实测仍能连接 API Service；因此增加子进程 seccomp，
  在 x86_64/aarch64 上拒绝 socket/connect/io_uring 及 x32 ABI，未知架构失败关闭。
  新过滤实测网络创建/连接被拒绝，子进程及其后代继承限制。
- 模型代码的 /output、/tmp 使用各 128Mi 内存卷；前一步产物 /previous 只读。
  每步导出最多 256KiB 普通顶层文件，不向模型开放公共 PVC 写入。
- orjson==3.10.18 首次下载安装成功，同一环境第二次 reused=true，后续 Python 可导入。
- 真实 llm-gateway 模型已用明确标记的合成日志完成 Agent.Run → Python → 报告全链路。
  任务 87d8eabcaf06486e87d33d8f23e9f9fc completed，包含代码失败后修正和引用校验反馈。
- 真实服务器日志到模型的额外验收未执行：自动审批要求具体披露授权。

依赖缓存通过跨进程文件锁、独立 staging 和原子发布实现；失败后可重试，损坏缓存保留归档。
resolved.json 记录基础镜像与覆盖依赖的合并版本，environment.json 记录镜像及请求版本。
安装 Job 不挂业务日志，网络规则允许公网 HTTPS；建议以后换为专用包代理。
分析 Job 完成后 TTL 回收，任务/环境留存，应按使用量配置清理策略。


## 时间范围与选择交互更新（2026-11-02）

已发布 10.161.42.169:31490，namespace pucaibot：
- agent-server / web：log-ai-time-20261102
- has：log-ai-time-20261102-r2
- Python runtime 沿用 log-ai-20261102

发布目录 time-range；before-time-range-deployments.yaml 可用于回滚。
相关回归71通过；合成数据真实Agent验收任务d93e425acc7147cf9ce1335a87775af8完成，
确认范围外记录排除、多文件同一窗口、无匹配提示、指标选择和原始行号映射。
表单离屏渲染检查通过；线上JS和HTML已确认使用datetime-local和多选日志，不含旧起始行输入。
本次未读取或提交真实服务器日志给模型。


## 完整窗口流式采集修复（2026-11-02）

用户反馈十分钟窗口的全部文件被180KB/4000行限制截断，因此改为：
1. HTTP立即创建collecting任务，后台逐份采集；页面轮询显示采集进度。
2. wire_stream双跳SSH按NDJSON逐块转发，既不在HAS也不在中转机累积全文。
3. Agent.UploadAnalysisLog为客户端流式RPC，每帧128KiB以内，突破单消息大小限制。
4. 每文件必须收到done且字节/行数完全对应；所有选中文件完成或无匹配后才启动模型。
5. 原日志落在/input/log_N.log，原始行号另存log_N.lines，manifest仅保留小型元数据。
6. 模型在Python中流式统计文件，不直接将全文放入上下文。
7. 单文件64MiB、全任务256MiB、物理行64KiB，超过限制明确失败，要求缩小范围。

已发布三个镜像均为log-ai-stream-20261102，沿用既有Python分析镜像。
备份：/opt/pucaibot/releases/log-ai-20261102/before-full-window-deployments.yaml。
相关回归107通过；真实集群用合成日志验收（任务141e928be33448e483182b7fbabcbe4a）：
5,414,400字节、6400行全部保留，覆盖17:34:44至17:44:44，truncated=false。
模型识别最后一行99.9%的峰值，并正确映射到原始6401行。
另有合成断流任务验收，确认failed且steps为空，没有拿部分文件调用模型。
旧截断任务是历史快照，不能自动补全，刷新页面后重新发起即可使用新流程。

## 进度停留与分析预算修复（2026-11-02）

故障定位仅查看状态与错误类型：用户任务6份文件均完整采集，之后15轮Python结束，
最终Analysis round limit reached。旧页面未持续轮询collecting阶段，显示停留在0/6。
未读取真实日志正文，未重新提交真实日志到模型。

已修复：
- 状态查询poll/latest具有15秒AbortController超时、断网自动重试和手动刷新入口。
- 后端按用户+机器恢复最近任务，不依赖浏览器sessionStorage存在。
- 页面显示模型/Python/依赖/报告阶段、轮次、耗时、执行次数与错误次数。
- 并发轮询使用sequence防止旧响应覆盖新完成结果。
- 分析20轮/900秒预算，最后3轮或剩余120秒只整理报告，不再反复探索。
- 有限证据明确标记partial，不把未校验结论显示为完整成功；无有效证据明确失败。
- 提示模型批量概览与统计、按表头解析、跳过重复header/注释，避免空集合和除零。
- 旧任务保留原状态，刷新后能恢复查看中文失败原因；需要重新发起才能使用新流程。

三个组件镜像均为log-ai-progress-20261102；before-progress-deployments.yaml保留回滚配置。
相关回归122通过。真实模型合成任务10e7a7b7e7804d0da0039635f621fd23：
第3/4轮按预留预算生成带有效引用的partial报告，15.8秒完成；latest RPC恢复相同任务状态。
生产服务预算仍为20轮/900秒，合成验收仅在独立进程临时缩小为4轮。

## 文件内容时间范围与原文浏览删除（2026-11-02）

按用户要求，AI文件列表普通.log及.log.zst均显示内容开始/结束时间。
不是从文件名或文件mtime推算日期；zst流式解压内容后识别。
正在采样的日志由/proc写入句柄或实际stat增长确认，仅展示开始时间，结束显示采集中。
活动文件只读取首个采样时间；归档文件流式解析完整内容时间，异步缓存。
目标机有533份日志，首批40份后台识别，通过加载更多日志继续，避免同时扫描全部归档。

删除下方原文文件侧栏、黑色文本框、分页、图表点击跳原文、/wire/text接口、
read_wire_slice/parse_wire_slice/collect_wire/旧tail解析与对应测试。
性能曲线保留悬停查看；相关原始日志浏览DOM/CSS/事件也已移除。

当前has/web镜像log-ai-ranges-20261102-r2；回滚配置before-file-ranges-deployments.yaml。
147项相关回归通过。真实元数据验收10.161.30.93：
- iostat_dxct_20261101_070310.log，内容开始2026-11-01 07:03:09，sampling=true，无结束时间。
- cggroup_20261102_134515.log.zst，内容2026-11-02 13:45:18至19:16:11，sampling=false。
上述验收仅返回内容时间元数据，未输出正文、未提交模型。
线上JS与后端路由检查确认原文浏览已删除。

## 20条分页与按时间自动匹配（2026-11-02）

用户要求取消手动选择：文件列表改为固定每页20条、上一页/下一页；
修改开始/结束时间后，按文件名后缀YYYYMMDD_HHMMSS近似定位相关页（350ms防抖）。
文件卡片为只读，可标记本次自动匹配；不再有勾选、常用选择、清空或加载更多。
日期窗口变化后定位，常规翻页/元数据轮询固定当前页，不会自动跳回。
分页状态不保存在服务共享状态，不同用户翻页互不影响。

POST分析只提交机器、时间、指标、问题；后端重新匹配全部目录候选，与当前页无关。
匹配按文件类型分组，纳入窗口内新启动文件、窗口前最近分段以及更早仍采样的日志；
原文件/同起点zst去重，已知真实内容end可排除不相交文件。
文件名仅用于快速候选，不代替内容时间；最终仍流式按内容筛选。
最多自动匹配32份文件，超过明确要求缩小范围；完整文件及总量限制仍为64MiB/256MiB。

三个Deployment镜像均为log-ai-auto-files-20261102，备份before-auto-files-deployments.yaml。
167项相关回归通过。真实目录元数据验收10.161.30.93：533份、27页，第一页和第二页各20条且不重复。
2026-11-02 19:01:57窗口定位第1页，2026-10-28 11:05:00窗口定位第3页，均自动候选7份。
集群Agent可接受跨页20份合成文件集；prepare-only验收后结束，没有提交真实日志或调用模型。

## Markdown报告展示更新（2026-11-02）

用户反馈报告以Markdown原文显示。巡检页现在独立使用真实marked18.1.2和DOMPurify3.4.17，
官方npm发布包完整性sha512已校验，浏览器文件sha256及许可证保存在vendor/analysis-markdown。
不改其他聊天页面的占位库，不依赖浏览器访问CDN。

analysis-report.js负责标题/列表/GFM表格/引用/代码块渲染，HTML先转义再白名单净化；
禁用图片、SVG、表单、iframe、脚本、事件与内联样式，危险链接协议被移除。
报告与纯文本阶段/时间/错误/采集详情分离；采集详情默认折叠。
同一报告未变时不重写正文DOM，保留滚动与详情展开状态；库异常安全降级纯文本。
深色报告样式包括分级标题、表头、斑马纹、横向表格滚动和窄屏布局。

21项相关测试通过，其中真实Chromium DOM验证表格、代码块、恶意HTML、危险链接和降级行为；
已用合成报告渲染截图检查布局。仅更新web镜像log-ai-markdown-20261102，后台任务不受影响。
部署备份before-markdown-report-web.yaml；线上静态资源hash及报告集成检查通过。
已有报告刷新页面即可使用新展示，不需要重新分析。

## 七次脚本错误与Markdown漏载修复（2026-11-02）

只读取任务788010bedaa044689338383b9376ee86的错误类与执行元数据：
17次Python中7次失败，分别为2次SyntaxError、5次statistics.StatisticsError（空样本统计）。
这是分析脚本生成/解析错误，不是7次被监控主机故障；没有重新提交真实日志。

后端：
- Python ast.parse+compile预检，语法错误not_executed=true，不创建Pod。
- /code/analysis_tools.py可信工具safe_stats空结果missing=true且统计值None，不伪造0。
- 针对StatisticsError提示核对表头/匹配数并使用safe_stats，避免重复mean/median空列表。
- execution_errors分类新旧steps，历史任务仅按需补诊断，不改写原执行记录。

前端：
- 截图走了报告模块未加载时的纯文本fallback，正式解析库线上实测正常。
- ensureAnalysisReport按需补载正式marked、DOMPurify、报告模块和独立analysis-report.css。
- 资源使用绝对路径/版本；漏载恢复失败明确提示，不再静默降级。
- 依赖恢复后允许相同报告重新从纯文本转Markdown，保留后续阅读状态。
- 次数明确标为脚本检查/执行未通过，并区分语法预检与实际Pod执行，不作为主机故障数。

83项相关测试通过（包含真实浏览器模拟旧页面没有报告脚本并恢复标题/表格的回归）。
线上Chrome从http资源动态补载的合成报告验证成功，h1/table/badge均存在。
隔离Pod safe_stats合成空样本和正常数值测试通过；历史7次错误分类2+5正确。
Agent和web镜像均为log-ai-diagnostics-20261102；has未更新。
备份before-diagnostics-deployments.yaml。已有报告刷新页面后即可新样式展示，无需重跑。

## 每文件原文件下载（2026-11-02）

用户要求每个文件提供下载入口，文件卡片新增原生下载链接：
GET /api/puc-version/wire/download?ip=<registered-ip>&file=<safe-name>。
普通.log下载原文件，.log.zst保持原压缩字节，不做解压/时间过滤。
原生attachment下载，不在浏览器构建整份Blob；Content-Length明确，X-Accel-Buffering=no。
采集中日志固定为远端打开瞬间fstat大小，不跟随追加；下载不会无限等待采样结束。

wire_download通过二段SSH+目标SFTP流式转发，64KiB一块；目录/文件名/regular类型/
符号链接/normalize边界检查，提前EOF和非正常退出明确失败，不拼接错误字符串到二进制文件。
HTTP校验登录和机器清单，每个has进程限3路，取消握手/传输及错误均关闭资源并释放槽位。
错误映射400/404/429/502，未知服务器与未登录不连接SSH。
文件卡片链接在新标签处理错误，不跳走当前分析页面。

114项相关回归通过；下载底层新增29项专项测试通过。
线上目标10.161.30.93以小型文件验收，仅计算长度/哈希不输出正文：
- sar_B_20261003_091601.log：675字节完整。
- sar_B_20260527_094301.log.zst：1236字节完整，zstd文件头正确。
未登录HTTP401，线上下载链接及两个Deployment Ready均通过。
has/web镜像log-ai-downloads-20261102，备份before-downloads-deployments.yaml。

## 自主上传日志包与图标下载（2026-11-02）

服务器文件下载文字替换为带aria-label/title的SVG图标。
页面新增“服务器日志 / 上传日志包”切换，原服务器功能保持，外部来源无需加入服务器清单。
上传界面提供文件/来源/描述表单、上传进度、文件名/包内文件名/来源/描述搜索、20条分页、
包内日志时间列表、原包与成员图标下载、确认时间后AI分析及Markdown报告。

持久化：原包在HTTP202返回前经FRS.Stage流式落到已配置的aibot FTP，
前缀pucaibot/monitor-packages/<id>/original.bin；解压后的日志保存到files/<member-id>.log。
元数据存PostgreSQL puc_aibot.monitor_log_packages，包括文件名、来源、描述、sha256、状态、
成员时间与FTP键、last_analysis_id；所有接口按owner_id隔离，不把FTP键/owner返回浏览器。
生产配置存在而PG失败时明确报错，不会降级内存或SQLite。
本地未配置生产库时才用持久SQLite，便于单测；生产已确认走真实PG与FTP。
processing记录在服务重启后可由列表/详情查询触发恢复，从持久原包重新索引。

归档：支持ZIP/TAR/TAR.GZ/TGZ/TAR.ZST、LOG.GZ、LOG.ZST与单ZST，
包内支持多层目录的LOG/GZ/ZST；拒绝路径穿越、链接、特殊文件、加密ZIP、损坏/截断帧。
上传512MiB、解压工作量2GiB、单日志512MiB、最多256日志/4096成员；
ZIP中央目录、TAR PAX/GNU元数据、zstd窗口、单次处理时间均有界。
不会extractall到用户提供路径，不执行归档内容，不把整份文件读进内存。
格式不支持或归档异常在处理失败状态中明确显示，原包已保存时仍可下载。

分析：按包内实际内容时间选择相交日志，经FRS.Pull到临时目录，SHA256/长度复核，
复用现有时间分块→Agent.UploadAnalysisLog→隔离Python→报告链路。
最多32份相交文件、分析窗口24h，单快照64MiB/任务256MiB限制仍保留。
manifest保留原包内member_name，报告引用映射到原始日志行号。
数据库保存last_analysis_id供刷新或切换页面后恢复任务。

319项相关回归通过（归档41、repo31、FTP/API/分析集成、双视图/图标和既有服务器功能等）。
浏览器合成布局截图检查通过。
Linux已发布agent-server/has/web镜像log-ai-packages-20261102，
Python运行时新增固定zstandard==0.23.0二进制依赖；FRS沿用现有服务，已确认真实FTP启用。
回滚部署配置before-log-packages-deployments.yaml，新表与FTP数据不因页面回滚删除。

真实FTP/PG/模型端到端验收仅使用合成ZIP：
包3a34f4413968429eaf928570d0ee56f3，原ZIP和解压日志字节复核通过；
文件名/成员名/来源搜索与其他owner不可见验证通过。
AI任务94d10627f3b44f4faf5972fe9c9da161完成，3步执行，证据保留outside-node/memory_20261102_190000.log原行号。
未读取真实服务器日志或将其提交模型。未登录日志包库HTTP401，三个服务Ready=1。

## ZST窗口单位修复与原包恢复（2026-11-03）

用户上传监控.zip失败：Frame requires too much memory for decoding。
根因是ZstdDecompressor(max_window_size=64*1024)实际API按字节限制，
误把64MiB写成64KiB。生产同版zstandard0.23.0合成实验已复现并验证。
用户包内iotopatest_20261028_015615.log.zst帧头需要2,097,152字节（2MiB），是正常文件。

修复为MAX_ZSTD_WINDOW_BYTES=64*1024*1024，保留64MiB解码窗口硬上限；
帧头显式检查non-single Window_Descriptor和single Frame_Content_Size（含dict偏移与两字节+256规则），
超过上限提前给中文required/allowed错误，不做无上限解压。多帧/截断/ZIP/TAR安全限制保持。
归档50项在zstandard0.23.0和0.25.0均通过；相关整体回归140通过。

新增POST /api/monitor-packages/{id}/retry及失败且原包已保存时的“重新识别”按钮，
无需重新上传，从FTP原件恢复索引，维持owner校验和并发限制，不自动启动模型。
has/web镜像log-ai-zstd-fix-20261103；备份before-zstd-window-fix-deployments.yaml。

用户包a451d94847fb4b258330abd4b0809c7b已从FTP原件重新处理成功，status=ready，
10份日志全部range_status=ready，解压总日志533,858,806字节。
原包45,202,981字节保持，ZST成员成功解码为104,872,528字节，采样范围01:56:14至13:47:44。
索引/成员文件持久化完成，无需重新上传；last_analysis_id仍为空，未提交真实日志到模型。

## 日志包确认删除（2026-11-03）

用户要求可删除旧日志包。列表新增垃圾桶图标与包含包名的确认对话框；取消不发DELETE。
按唯一包ID+owner删除，不能按同名包误删。服务端要求confirm_filename一致。
正在保存/识别或存在该包任一collecting/queued/running分析任务时拒绝删除。
删除与重识别/分析启动使用同包锁，Agent按owner+source检查全部进行中任务。

DELETE /api/monitor-packages/{id}先标deleting，调用FRS.DeleteMonitorPackage。
FRS仅接受严格32hexID，枚举本包固定目录后核对所有对象，再逐项删除原件、
files/NNNN.log以及明确.uploading残留；未知目录、链接和权限问题拒绝，不递归强删。
FTP清理成功后才删数据库记录；中途失败保留delete_failed可重试，不谎报已删除。
FTP不支持MLSD时回退严格Unix LIST解析，550不能一律当作不存在。
浏览器删除当前包后关闭详情并清除本地包/任务选择；其他包不受影响。

相关回归140通过、2条Windows符号链接权限测试skip，FRS专用测试另32通过。
线上专门创建synthetic-delete-smoke.zip(ID8609fb3f7a6a423bbd224f0ee396a50c)验收，
仅此合成包的FTP原件/解压文件/目录和数据库记录删除成功，重复清理幂等成功。
确认用户两个监控.zip记录仍保留，未替用户选择或删除截图中的包。

FRS/Agent/HAS/Web镜像log-ai-delete-20261103；
备份before-package-delete-deployments.yaml；FRS先部署新专用RPC再部署入口。
原分析任务快照/历史报告不在本次包FTP删除范围内，不能借此删除其他任务数据。

## 模型瞬断重试与保存统计恢复报告（2026-11-03）

用户截图任务cd40d45f9a334c7bbfd14fa455e0f80f在第18轮模型调用中断，
已完成14次成功Python统计；原报告为旧版gRPC堆栈自动fallback，非被监控服务器故障。
只读取任务状态和错误元数据定位问题，未自动重发其真实日志/统计到模型。

网关post_chat对URLError/timeout/连接失败和HTTP429/502/503/504最多3次尝试，
1/2秒退避，Retry-After最多5秒，所有尝试共享原settings.timeout总预算。
401/403/400等不做HTTP重试；返回中文结构化错误，安全日志不记录凭据/请求/响应正文。

Agent增加operation resume，所有者与同task并发校验；复用原taskid/steps/env，
只整理已有统计生成报告，3轮/180秒，不重采、不运行Python或安装依赖。
恢复上下文总量90Kchars，每步stdout最多8K，报告继续校验快照引用，缺证据可partial。
resume_available/friendly_error/recovery_attempt/recovery_log/report_only用于恢复和审阅。
历史gRPC自动fallback仅响应层清洗，不改磁盘原执行证据与合法诊断报告。

服务器与上传包界面提供“继续生成报告”；包API额外校验owner及任务来源，
与删除同包互斥、last_analysis_id保持可恢复，页面错误提示不再重复调试堆栈。

176项相关测试通过。四个组件llm-gateway/agent/has/web镜像log-ai-recovery-20261103，
备份before-model-recovery-deployments.yaml；部署前已确认用户新任务结束。
集群临时合成HTTP服务模拟2次503第3次成功，验证自动重试3次。
真实模型仅使用合成已保存统计恢复任务1a5ff4d9e73b4cba8a2435f18e6ea993完成，
原Python步骤仍1，恢复模型1轮完成、有效引用2条；没有重执行Python。
用户历史任务resume_available=true、14统计完整，需由用户点击继续，未自动恢复。

## CPU诊断从排名改为时序突变（2026-11-03）

用户指出稳定mpuc_rtlib占用不是重点，要求发现进程CPU激增和idle骤降。
本地只读复核用户指定原始日志2026-10-28 15:00:34—15:35:34：
- mpuc两个PID前后分段median40.0→38.95%、37.5→36.0%，40核通常单核100%口径下约整机1%，不能仅凭排名判异常。
- 15:16:17→15:16:23 idle69.6→26.4%，同现新观测rabbitmqctl1439%，下一采样恢复。
- prometheus同PID15:34:22→15:34:28 CPU3.7→396.4%；pucgis实际Top15:35:06→15:35:12 CPU155.6→506.9%。
- 后半段wa/blocked显著增加，不能把I/O等待误写成计算CPU满载。
- Top内部实际时间与脚本外层最大延迟87秒，实际采样缺口660/116/68秒，不能跨缺口算突变。

新增可信cpu_analysis.py，按相邻采样/前12样本median比对，基线至少3个样本，
进程缺失不填0、新PID高CPU单独标注，未证实核数不换算整机百分比。
输出idle骤降和同PID跳升事件、前后恢复、原行号、vmstat附近证据、采样漂移/缺口及基线范围。
按不同command保留可比PID突变，重复rabbit短任务不能挤掉prometheus/pucgis等事件。
摘要≤约20Kchars，原始完整日志继续留在/input；截简上下文不截原始采样数据。
CPU勾选时Agent固定先跑cpucheck隔离Python预分析，再调用模型解释；
提示词要求优先CPU突变时间线，不用常驻稳定进程代替异常、不凭时间同现直接归因断链。

124项相关回归通过，工具18项合成测试覆盖稳定40%、新PID不填0、缺口不比较、多命令保留等。
真实本地214个Top样本验证工具输出14960字符，保留6个idle突降和6类进程同PID突增，
包含prometheus/pucgis而未把mpuc列为突变。
本地证据汇总与复核报告在本会话visualization目录CPU突变复核.md及cpu-change-tool-real.json。

仅Agent镜像更新log-ai-cpu-changes-20261103，备份before-cpu-changes-agent.yaml。
集群模型链路只用合成task490d3e1250f64ef0bd35a56cd9817544：固定preanalysis作为第一步，
CPU5→500和idle80→20被识别，稳定40%进程未列突变；共2步Python后生成带时间线和证据报告。
用户原始日志未自动提交模型，旧报告保留；重新开始分析会应用新工具。

## 配置页面真实性与持久化修复（2026-11-03）

HAS/web 更新为 settings-20261103b；模型实际已配置，原设置页为空数据stub。配置独立目录挂载，84项回归及现网连接检查完成；Milvus真实403、MCP未接入不再误报成功。详见 CONFIGURATION_VERIFICATION.md。
