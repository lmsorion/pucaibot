# pucaibot

按 `spec/` 里的服务边界实现的新站点。浏览器只访问本进程的 HTTP，业务走 gRPC。当前数据在 database-gateway 的进程内存储里，操作号与设计文档一致，便于以后换成 postgres。

代码分四块：

| 路径 | 内容 |
|------|------|
| `src/pucaibot/api/` | 协议，只放 `.proto` |
| `src/pucaibot/pb/` | `gen_proto.py` 生成的桩，不入库。JSON 调用用 `call()` |
| `src/pucaibot/common/` | 手写的公共运行时：配置、错误、gRPC 连接 |
| `src/pucaibot/services/` | 各服务的业务实现 |

## 本地打开

在 `agent/pucaibot` 下：

```powershell
python -m pip install -e .
python scripts/gen_proto.py
$env:PYTHONPATH = "src"
$env:IAM_ORION_PASSWORD = "orion"
python -m pucaibot.site
```

浏览器打开 `http://127.0.0.1:8080/login.html`，账号 `orion` / `orion`。

已接通的页面：工作台、知识文档上传、工具包列表、外场镜像、版本巡检、笔记、建议、知识库对话、模拟工具、MCP 配置。未配置 `LLM_BASE_URL` 时，对话会说明模型未配置，并仍然完成检索。

## 网页样式

静态页没有构建步骤。样式按这个顺序加载：公共样式、左侧导航、跨页共用的部件、本页版面。

| 文件 | 放什么 |
|---|---|
| [css/app.css](web/static/css/app.css) | 颜色、字号、圆角、间距、层级这些变量，以及按钮、表单、卡片、表格、弹窗等组件 |
| [css/shell.css](web/static/css/shell.css) + [js/shell.js](web/static/js/shell.js) | 左侧导航。页面写 `<body class="app-shell" data-nav="页面id">`，`shell.js` 放在 body 里第一个 script |
| [css/conversation.css](web/static/css/conversation.css) | 对话页和外场助手共用的标题栏、消息、输入框 |
| [css/image-library.css](web/static/css/image-library.css) | 外场助手和镜像管理共用的筛选、标签芯片、镜像卡片、打包进度 |
| `css/<页面>.css` | 只写这一页的版面，不重写按钮、输入框的外观 |

颜色和尺寸都用变量，不要在页面里写死色值。主色是 `--accent`，文字是 `--text` / `--muted`，成功、警告、失败是 `--ok`、`--warn`、`--danger`，各自有 `-soft`、`-line` 的浅底和边框。间距用 `--page-gutter`、`--card-pad`，弹窗和菜单的前后关系用 `--layer-*`。

新内容优先用组件类：`.ui-page`、`.ui-panel`、`.ui-card-head`、`.ui-card-body`、`.ui-btn`（`.ui-btn-primary` / `.ui-btn-danger` / `.ui-btn-ghost`）、`.ui-badge`、`.ui-callout`、`.ui-table-scroll`、`.ui-overlay` + `.ui-dialog`。脚本里已经生成的旧类名（`.btn`、`.tag`、`.modal`、`.mask` 等）在 app.css 里用 `:where()` 对齐到同一套外观，特异度是 0，页面样式可以正常覆盖。

新增一个页面：复制现有页的 head 和 `<body class="app-shell" data-nav="新id">`，在 `js/shell.js` 的 `NAV` 里加一项（`id`、`label`、`href`、`icon`）。图标是 24 网格的描边路径，加在同文件的 `ICONS` 里，页面上也可以用空元素配 `data-icon="名字"`，外壳会填上。

版面上，工具栏允许换行，网格里会收缩的列用 `minmax(0, 1fr)`，长文件名允许断行，宽表格放进 `.ui-table-scroll` 里滚。弹窗用 `.ui-overlay` 盖住全屏，面板限制在可视高度内，内容多了在面板里滚。窄屏（约 900px 以下）导航收成顶部一条，点开会从左侧滑出。

## MRPS 模拟工具

“模拟工具”页提供 `mrpsproxy`。工具标签由管理员在标签库维护；新工具和空标签库不会自动添加标签。工具在全局配置中统一 REST 登录，MRPS 业务和配置共用会话，可完成呼叫、短信、登记记录查询、CSV 报表、录音回放下载，以及 20 个业务接口的单独测试。使用说明见 [mrpsproxy README](../sim/tools/mrpsproxy/README.md)。

本地 `python -m pucaibot.site` 会登记该工具，并默认使用同级 `sim/tools` 目录；已有 `SIM_TOOLS_JSON` 或 `SIM_TOOLS_DIR` 环境变量优先。使用自定义工具清单时，需添加 `id=mrpsproxy` 的条目。

集群部署时，`deploy/k8s/config/common.example.yaml` 的 `SIM_TOOLS_JSON` 已包含该工具。已有环境需将该条目合入实际 ConfigMap 并重启 sim-control，同时将 `sim/tools/mrpsproxy` 同步至 sim-worker 节点挂载的工具目录（默认 `/opt/sim/tools`），保留公共 `simkit.py`。仅加入工具目录不会自动更新 pucaibot 的页面清单。

## 测试

```text
python -m pytest tests -q
```

## 集群

`deploy/` 里是 10.161.42.169 的部署脚本和清单，命名空间 `pucaibot`，与现网 `aibot` 分开。顺序是 `install-buildkit.sh`、`build-images.sh`、`apply.sh`。页面在 `http://10.161.42.169:31488/login.html`，账号 `orion`，口令由本地 `deploy/k8s/config/common.yaml` 的 `IAM_ORION_PASSWORD` 设置。

配置页面与专用配置目录初始化、字段运行时限制和现网验证记录见 [spec/CONFIGURATION_VERIFICATION.md](spec/CONFIGURATION_VERIFICATION.md)。

MCP新增/编辑/重连与Milvus协议兼容修复、实际连接状态见 [spec/MCP_KNOWLEDGE_VERIFICATION.md](spec/MCP_KNOWLEDGE_VERIFICATION.md)。MCP须使用独立 docker/mcp.Dockerfile，deploy/build-images.sh 已包含。

## 部署配置

首次克隆后，先创建本机配置再执行 `deploy/apply.sh`：

```sh
cp deploy/k8s/config/common.example.yaml deploy/k8s/config/common.yaml
```

将所有 `CHANGE_ME_*` 占位值替换为实际配置；RabbitMQ 的密码与 `RABBITMQ_URL` 中的密码需一致。
`common.yaml`、运行时配置、缓存及生成的协议代码均已忽略，不会推送到 GitHub。
版本巡检 SSH 凭据使用 `PUC_VERSION_SSH_USER`、`PUC_VERSION_SSH_PASSWORD`，可由本机 ConfigMap 配置注入；源码不内置密码，已保存的业务 SSH 设置优先。
