// Configuration is loaded before editing and saved only through the explicit Save button.
const FIELD_IDS = {
  'llm.endpoint':'llmEndpoint', 'llm.model':'llmModel', 'llm.api_key':'llmApiKey', 'llm.temperature':'llmTemp',
  'postgres.host':'pgHost', 'postgres.port':'pgPort', 'postgres.database':'pgDb', 'postgres.user':'pgUser', 'postgres.password':'pgPass', 'postgres.schema':'pgSchema',
  'redis.enabled':'redisEnabled', 'redis.addresses':'redisAddr', 'redis.password':'redisPass', 'redis.db':'redisDb',
  'knowledge.enabled':'ragEnabled', 'knowledge.backend':'ragBackend', 'knowledge.data_dir':'ragDataDir', 'knowledge.ftp_prefix':'ragFtpPrefix', 'knowledge.tools_ftp_prefix':'ragToolsFtpPrefix',
  'knowledge.embedding_endpoint':'ragEmbedEndpoint', 'knowledge.embedding_api_key':'ragEmbedKey', 'knowledge.embedding_model':'ragModel', 'knowledge.embedding_dim':'ragDim', 'knowledge.top_k':'ragTopK',
  'knowledge.milvus.uri':'ragMilvusUri', 'knowledge.milvus.collection':'ragMilvusCollection', 'knowledge.milvus.token':'ragMilvusToken', 'knowledge.milvus.database':'ragMilvusDatabase',
  'ftp.enabled':'ftpEnabled', 'ftp.host':'ftpHost', 'ftp.port':'ftpPort', 'ftp.user':'ftpUser', 'ftp.password':'ftpPass', 'ftp.base_path':'ftpBasePath', 'ftp.passive':'ftpPassive', 'ftp.cache_dir':'ftpCacheDir',
  'jenkins.enabled':'jenkinsEnabled', 'jenkins.url':'jenkinsUrl', 'jenkins.folder':'jenkinsFolder', 'jenkins.timeout_seconds':'jenkinsTimeout', 'jenkins.admin_users':'jenkinsAdmins'
};
const TEST_NAMES = ['llm', 'postgres', 'redis', 'knowledge', 'ftp', 'jenkins'];
let configLoaded = false;
let canEditConfig = false;
let managedFields = [];
let fieldNotes = {};
let runtimeNotes = [];
let dirty = false;
let nonMcpDirty = false;
let editRevision = 0;
let saveInFlight = false;
let lastConfigPath = '';
const $ = id => document.getElementById(id);

function setDot(containerId, textId, ok, warn, text) {
  const container = $(containerId);
  const dot = container && container.querySelector('.dot');
  if (dot) dot.className = 'dot ' + (ok ? 'ok' : warn ? 'warn' : 'off');
  if ($(textId)) $(textId).textContent = text;
}
function setValue(id, value) { if ($(id)) $(id).value = value == null ? '' : String(value); }
function setSelect(id, value) { setValue(id, value ? 'yes' : 'no'); }
function maskSecret(value) { return value ? '********' : ''; }
function setSecret(id, configured) {
  setValue(id, maskSecret(configured));
  if ($(id)) $(id).placeholder = configured ? '已配置，留空表示不修改' : '未配置';
}
function listText(value) { return Array.isArray(value) ? value.join(', ') : String(value || ''); }
function isManaged(path) { return managedFields.some(field => path === field || path.startsWith(field + '.')); }

function applyFieldAccess() {
  const editable = configLoaded && canEditConfig;
  Object.entries(FIELD_IDS).forEach(([path, id]) => {
    const element = $(id);
    if (!element) return;
    element.disabled = !editable || isManaged(path);
    element.title = fieldNotes[path] || (isManaged(path) ? '由部署环境管理或当前微服务尚未使用此字段，请在部署配置中修改' : !editable ? '配置未加载或当前账号无修改权限' : '');
  });
  if ($('saveBtn')) $('saveBtn').disabled = !editable || saveInFlight;
  document.querySelectorAll('.btn-test').forEach(btn => { btn.disabled = !editable || !!btn.dataset.testing; });
  applyMcpAccess();
  const managed = $('managedFieldsHint');
  if (managed) {
    managed.hidden = !managedFields.length && !runtimeNotes.length;
    managed.textContent = (managedFields.length ? '部分字段由部署环境管理，或当前微服务尚未使用，已设为只读；悬停可查看说明。' : '') + (runtimeNotes.length ? ' ' + runtimeNotes.join(' ') : '');
  }
}

function fill(cfg) {
  const user = cfg.agent_user || {};
  setValue('agentUsername', user.username || '');
  setValue('agentDisplay', user.display_name || user.username || '');
  setDot('stAgent', 'stAgentTxt', !!user.username, false, user.username ? '已登录：' + user.username : '未登录');
  const status = cfg.status || {};
  const llm = cfg.llm || {};
  setValue('llmEndpoint', llm.endpoint); setValue('llmModel', llm.model);
  setSecret('llmApiKey', llm.api_key_set); setValue('llmTemp', llm.temperature);
  setDot('stLlm', 'stLlmTxt', !!status.llm_ok, !status.llm_ok, status.llm_ok ? '已配置' : '配置不完整');
  const pg = cfg.postgres || {};
  setValue('pgHost', pg.host); setValue('pgPort', pg.port); setValue('pgDb', pg.database);
  setValue('pgUser', pg.user); setSecret('pgPass', pg.password_set); setValue('pgSchema', pg.schema || 'puc_aibot');
  setDot('stPg', 'stPgTxt', !!status.postgres_ok, false, status.postgres_ok ? '已配置' : '未配置');
  const redis = cfg.redis || {};
  setSelect('redisEnabled', redis.enabled); setValue('redisAddr', listText(redis.addresses));
  setSecret('redisPass', redis.password_set); setValue('redisDb', redis.db);
  setDot('stRedis', 'stRedisTxt', !!status.redis_ok, !!redis.enabled && !status.redis_ok, redis.enabled ? (status.redis_ok ? '已配置' : '配置不完整') : '未启用');
  const rag = cfg.knowledge || {}, milvus = rag.milvus || {};
  setSelect('ragEnabled', rag.enabled); setValue('ragBackend', rag.backend || 'postgres');
  setValue('ragDataDir', rag.data_dir); setValue('ragFtpPrefix', rag.ftp_prefix); setValue('ragToolsFtpPrefix', rag.tools_ftp_prefix);
  setValue('ragMilvusUri', milvus.uri); setValue('ragMilvusCollection', milvus.collection); setSecret('ragMilvusToken', milvus.token_set); setValue('ragMilvusDatabase', milvus.database || 'default');
  setValue('ragEmbedEndpoint', rag.embedding_endpoint); setSecret('ragEmbedKey', rag.embedding_api_key_set);
  setValue('ragModel', rag.embedding_model); setValue('ragDim', rag.embedding_dim); setValue('ragTopK', rag.top_k);
  updateRagBackendUi();
  setDot('stRag', 'stRagTxt', !!status.knowledge_ok, !!rag.enabled && !status.knowledge_ok, status.knowledge_ok ? '已配置' : '配置不完整');
  const ftp = cfg.ftp || {};
  setSelect('ftpEnabled', ftp.enabled); setValue('ftpHost', ftp.host); setValue('ftpPort', ftp.port);
  setValue('ftpUser', ftp.user); setSecret('ftpPass', ftp.password_set); setValue('ftpBasePath', ftp.base_path);
  setSelect('ftpPassive', ftp.passive !== false); setValue('ftpCacheDir', ftp.cache_dir);
  setDot('stFtp', 'stFtpTxt', !!status.ftp_ok, !!ftp.enabled && !status.ftp_ok, ftp.enabled ? (status.ftp_ok ? '已配置' : '配置不完整') : '未启用');
  const jenkins = cfg.jenkins || {};
  setSelect('jenkinsEnabled', jenkins.enabled); setValue('jenkinsUrl', jenkins.url); setValue('jenkinsFolder', jenkins.folder);
  setValue('jenkinsTimeout', jenkins.timeout_seconds); setValue('jenkinsAdmins', listText(jenkins.admin_users));
  setDot('stJenkins', 'stJenkinsTxt', !!status.jenkins_ok, !!jenkins.enabled && !status.jenkins_ok, jenkins.enabled ? (status.jenkins_ok ? '已配置' : '配置不完整') : '未启用');
  setMcpConfig(cfg.mcp || {});
}

function updateRagBackendUi() {
  const backend = $('ragBackend') ? $('ragBackend').value : 'postgres';
  document.querySelectorAll('.rag-milvus').forEach(el => { el.style.display = ''; });
  if ($('ragHint')) $('ragHint').textContent = backend === 'milvus'
    ? 'Milvus：文档元数据保存在 PostgreSQL；向量检索需要 Embedding API 与 Milvus URI。'
    : 'PostgreSQL：共享 PostgreSQL 全文检索。可选 Embedding 配置用于向量重排。';
}
function text(id) { return $(id) ? $(id).value.trim() : ''; }
function secret(id) { return $(id) ? $(id).value : ''; }
function number(id, fallback) {
  const value = text(id), parsed = value === '' ? fallback : Number(value);
  if (!Number.isFinite(parsed)) throw new Error('请填写有效数值：' + id);
  return parsed;
}
function yes(id) { return text(id) === 'yes'; }
function collect() {
  const result = {
    llm: {endpoint:text('llmEndpoint'), model:text('llmModel'), api_key:secret('llmApiKey'), temperature:number('llmTemp',0.2)},
    postgres: {host:text('pgHost'), port:number('pgPort',5432), database:text('pgDb'), user:text('pgUser'), password:secret('pgPass'), schema:text('pgSchema')},
    redis: {enabled:yes('redisEnabled'), addresses:text('redisAddr'), password:secret('redisPass'), db:number('redisDb',0)},
    knowledge: {enabled:yes('ragEnabled'), backend:text('ragBackend'), data_dir:text('ragDataDir'), ftp_prefix:text('ragFtpPrefix'), tools_ftp_prefix:text('ragToolsFtpPrefix'), embedding_endpoint:text('ragEmbedEndpoint'), embedding_api_key:secret('ragEmbedKey'), embedding_model:text('ragModel'), embedding_dim:number('ragDim',1024), top_k:number('ragTopK',4), milvus:{uri:text('ragMilvusUri'), collection:text('ragMilvusCollection'), token:secret('ragMilvusToken'), database:text('ragMilvusDatabase')}},
    ftp: {enabled:yes('ftpEnabled'), host:text('ftpHost'), port:number('ftpPort',21), user:text('ftpUser'), password:secret('ftpPass'), base_path:text('ftpBasePath'), passive:yes('ftpPassive'), cache_dir:text('ftpCacheDir')},
    jenkins: {enabled:yes('jenkinsEnabled'), url:text('jenkinsUrl'), folder:text('jenkinsFolder'), timeout_seconds:number('jenkinsTimeout',20), admin_users:text('jenkinsAdmins')},
    mcp: cloneMcp(mcpState)
  };
  // Environment values are displayed for diagnosis but cannot be written back to the file.
  managedFields.forEach(path => {
    const parts = path.split('.'); let parent = result;
    for (let i=0;i<parts.length-1;i++) parent = parent && parent[parts[i]];
    if (parent) delete parent[parts[parts.length-1]];
  });
  return result;
}
function updateMetadata(cfg) {
  canEditConfig = cfg.can_edit_config === true;
  if (cfg.config_saved_at) mcpConfigSavedAt = cfg.config_saved_at;
  managedFields = Array.isArray(cfg.managed_fields) ? cfg.managed_fields : [];
  fieldNotes = cfg.field_notes && typeof cfg.field_notes === 'object' ? cfg.field_notes : {};
  runtimeNotes = Array.isArray(cfg.runtime_notes) ? cfg.runtime_notes : [];
  lastConfigPath = cfg.config_path || lastConfigPath;
  if ($('configPathHint')) $('configPathHint').textContent = lastConfigPath ? '配置文件：' + lastConfigPath : '';
  applyFieldAccess();
  renderMcpList();
}
function initialHint() {
  return canEditConfig ? '修改后请点击「保存配置」。测试连接仅验证当前表单，不会自动保存。'
    : '当前账号没有修改权限，或配置文件未开放写入；配置仅供查看。';
}
async function readResponse(resp) {
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) throw new Error(typeof data.detail === 'string' ? data.detail : data.message || '请求失败（HTTP ' + resp.status + '）');
  return data;
}
async function loadConfig() {
  configLoaded = false; applyFieldAccess();
  try {
    const cfg = await readResponse(await fetch('/api/config', {credentials:'same-origin', cache:'no-store'}));
    if (!cfg.llm || !cfg.status) throw new Error('配置接口未返回完整配置');
    fill(cfg); configLoaded = true; dirty = false; nonMcpDirty = false; updateMetadata(cfg);
    if ($('banner')) $('banner').textContent = initialHint();
    return true;
  } catch (error) {
    configLoaded = false; canEditConfig = false; applyFieldAccess();
    if ($('banner')) $('banner').textContent = '无法读取配置：' + error.message + '。为避免覆盖原配置，已禁用编辑与保存。';
    return false;
  }
}
function markDirty(scope='general') {
  if (!configLoaded || !canEditConfig) return;
  dirty = true; editRevision += 1;
  if (scope !== 'mcp') nonMcpDirty = true;
  document.querySelectorAll('.test-msg').forEach(el => { el.textContent = ''; el.className = 'test-msg'; });
  if ($('banner')) $('banner').textContent = '有未保存的修改，请点击「保存配置」。';
}
async function saveConfig() {
  if (!configLoaded || !canEditConfig || saveInFlight) return false;
  let payload;
  try { payload = collect(); } catch (error) { $('banner').textContent = error.message; return false; }
  const revision = editRevision;
  saveInFlight = true; applyFieldAccess();
  try {
    const data = await readResponse(await fetch('/api/config', {method:'POST', credentials:'same-origin', headers:{'Content-Type':'application/json'}, body:JSON.stringify(payload)}));
    if (data.ok === false || !data.config || !data.config.llm || !data.config.status) throw new Error(data.message || '保存接口未返回完整配置，无法确认保存结果');
    if (revision === editRevision) { fill(data.config); dirty = false; nonMcpDirty = false; }
    else if (data.config.mcp) mcpSavedState = normalizeMcpState(data.config.mcp);
    updateMetadata(data.config);
    let message = data.message || '配置已保存';
    if (data.restart_required) message += ' · 相关服务重启后生效，本次保存不会重启服务。';
    if (revision !== editRevision) message += ' · 保存期间有新的修改，请再次保存。';
    $('banner').textContent = message;
    if (mcpRuntimeStarted) void refreshMcpRuntime();
    return true;
  } catch (error) {
    dirty = true;
    $('banner').textContent = '保存失败：' + error.message + '。当前输入已保留。';
    return false;
  } finally { saveInFlight = false; applyFieldAccess(); }
}
async function runTest(name, button) {
  if (!configLoaded || !canEditConfig || button.dataset.testing) return;
  const msg = $(name + 'TestMsg');
  if (!msg) return;
  button.dataset.testing = 'yes'; applyFieldAccess();
  msg.textContent = '测试中…'; msg.className = 'test-msg';
  try {
    const payload = collect();
    const data = await readResponse(await fetch('/api/test/' + name, {method:'POST', credentials:'same-origin', headers:{'Content-Type':'application/json'}, body:JSON.stringify(payload)}));
    msg.textContent = data.message || (data.ok ? '连接测试通过（未保存配置）' : '连接测试失败');
    msg.className = 'test-msg ' + (data.ok ? 'ok' : 'err');
  } catch (error) { msg.textContent = '测试失败：' + error.message; msg.className = 'test-msg err'; }
  finally { delete button.dataset.testing; applyFieldAccess(); }
}
function bindUi() {
  updateSiteIdentity(); bindMcpUi();
  Object.entries(FIELD_IDS).forEach(([path,id]) => {
    const element = $(id);
    if (!element) return;
    ['input','change'].forEach(event => element.addEventListener(event, () => { if (!element.disabled && !isManaged(path)) markDirty(); }));
  });
  if ($('ragBackend')) $('ragBackend').addEventListener('change', updateRagBackendUi);
  if ($('saveBtn')) $('saveBtn').addEventListener('click', saveConfig);
  document.querySelectorAll('.btn-test').forEach(button => {
    const name = button.dataset.test;
    if (TEST_NAMES.includes(name)) button.addEventListener('click', () => runTest(name, button));
  });
  window.addEventListener('beforeunload', event => {
    if (!dirty) return;
    event.preventDefault(); event.returnValue = '';
  });
}


// Configuration drafts and runtime status are intentionally separate.
let mcpState = {enabled:false, default_target_host:'', servers:[]};
let mcpSavedState = {enabled:false, default_target_host:'', servers:[]};
let mcpRuntime = {available:false, enabled:false, servers:Object.create(null), tools:Object.create(null), error:'', toolsError:''};
let mcpRuntimeStarted = false, mcpPollTimer = null, mcpRefreshPending = false, mcpRuntimeEpoch = 0;
let mcpEditIndex = -1, mcpEditMode = 'form', mcpLabServers = [];
let mcpModalSaving = false, mcpModalOpen = false;
let mcpModalReceipt = null, mcpModalTargets = [], mcpConfigSavedAt = "";
const mcpMapRows = {headers:[], env:[]}, mcpExpandedTools = new Set(), mcpReconnectPending = new Set();
const MCP_FORM_IDS = ['mcpFName','mcpFTransport','mcpFCommand','mcpFArgs','mcpFUrl','mcpHeaderAdd','mcpEnvAdd','mcpFEnabled','mcpFJson','mcpModalSave','mcpModeForm','mcpModeJson'];
function cloneMcp(value) { return JSON.parse(JSON.stringify(value)); }
function mcpEditable(path='mcp.servers') { return configLoaded && canEditConfig && !isManaged(path); }
function normalizeMcpTransport(value, url='') {
  const transport = String(value || (url ? 'http' : 'stdio')).toLowerCase().replace(/-/g,'_');
  if (['http','streamable_http','streamablehttp'].includes(transport)) return 'http';
  if (transport === 'sse') return String(url).replace(/\/+$/,'').endsWith('/mcp') ? 'http' : 'sse';
  if (transport === 'stdio') return 'stdio';
  throw new Error('不支持的 MCP Transport：' + transport);
}
function normalizeMcpMap(value, name) {
  if (value == null) return {};
  if (typeof value !== 'object' || Array.isArray(value)) throw new Error(name + ' 必须是 JSON 对象');
  return Object.fromEntries(Object.entries(value).map(([key,val]) => {
    if (typeof val !== 'string') throw new Error(name + ' 的值必须是字符串：' + key);
    return [key,String(val)];
  }));
}
function normalizeMcpServer(server) {
  if (!server || typeof server !== 'object' || Array.isArray(server)) throw new Error('Server 必须是 JSON 对象');
  if (server.args != null && (!Array.isArray(server.args) || server.args.some(arg => typeof arg !== 'string'))) throw new Error('Args 必须是字符串数组');
  if (server.enabled != null && typeof server.enabled !== 'boolean') throw new Error('enabled 必须是 true 或 false');
  const result = {name:String(server.name || '').trim(), transport:normalizeMcpTransport(server.transport,server.url),
    command:String(server.command || ''), args:[...(server.args || [])], url:String(server.url || ''),
    env:normalizeMcpMap(server.env,'env'), headers:normalizeMcpMap(server.headers || server.header,'headers'), enabled:server.enabled !== false};
  ['__remove_headers','__remove_env'].forEach(key => {
    if (server[key] != null) {
      if (!Array.isArray(server[key]) || server[key].some(value => typeof value !== 'string')) throw new Error(key + ' 必须是字符串数组');
      if (server[key].length) result[key]=[...new Set(server[key])];
    }
  });
  return result;
}
function normalizeMcpState(value) {
  return {enabled:!!value.enabled, default_target_host:String(value.default_target_host || ''),
    servers:(Array.isArray(value.servers) ? value.servers : []).map(normalizeMcpServer)};
}
function setMcpConfig(value) {
  mcpState = normalizeMcpState(value); mcpSavedState = cloneMcp(mcpState);
  if ($('mcpMaster')) $('mcpMaster').checked = mcpState.enabled;
  renderMcpLabSelect(); renderMcpList();
}
function mcpHasDraftChanges() { return JSON.stringify(mcpState) !== JSON.stringify(mcpSavedState); }
function mcpServerHasDraft(server) {
  const saved = mcpSavedState.servers.find(item => item.name === server.name);
  return mcpState.enabled !== mcpSavedState.enabled || !saved || JSON.stringify(saved) !== JSON.stringify(server);
}
function applyMcpAccess() {
  const editable = mcpEditable() && !saveInFlight;
  ['mcpAddBtn','mcpImportBtn','mcpEmptyAddBtn','mcpEmptyImportBtn',...MCP_FORM_IDS].forEach(id => { if ($(id)) $(id).disabled = !editable; });
  Object.values(mcpMapRows).flat().forEach(row => {
    [row.key,row.value,row.remove].forEach(input => { input.disabled=!editable; });
    row.reveal.disabled=!editable || !!row.revealPending;
  });
  ['mcpModalCancel','mcpModalClose'].forEach(id => { if ($(id)) $(id).disabled=mcpModalSaving; });
  if ($('mcpMaster')) $('mcpMaster').disabled = !mcpEditable('mcp.enabled') || mcpModalSaving;
  if ($('mcpDefaultTarget')) $('mcpDefaultTarget').disabled = !mcpEditable('mcp.default_target_host') || mcpModalSaving;
  ['mcpLabRefresh','mcpRefreshBtn'].forEach(id => { if ($(id)) $(id).disabled = !configLoaded || !canEditConfig; });
  if ($('mcpReconnectAll')) $('mcpReconnectAll').disabled = !editable || mcpHasDraftChanges() || !mcpSavedState.enabled || mcpReconnectPending.size>0;
  document.querySelectorAll('.mcp-action').forEach(button => { button.disabled = !editable || button.dataset.blocked === 'yes'; });
}
function showMcpError(message) {
  const el = $('mcpErrBanner');
  [el,$('mcpModalError')].filter(Boolean).forEach(target => { target.textContent=String(message || ''); target.style.display=message ? 'block' : 'none'; });
}
function mcpStatus(server) {
  if (mcpServerHasDraft(server)) return {dot:'warn', text:'未保存 · 点击「保存配置」后连接，当前连接仍使用已保存配置'};
  if (!mcpSavedState.enabled || !server.enabled) return {dot:'off', text:!mcpSavedState.enabled ? '已停用 · MCP 总开关关闭' : '已禁用'};
  if (!mcpRuntime.available) return {dot:'warn', text:mcpRuntime.error ? '状态获取失败 · ' + mcpRuntime.error : '状态待获取'};
  const runtime = mcpRuntime.servers[server.name];
  if (!runtime) return {dot:'warn', text:'尚未建立连接'};
  if (runtime.connected === true || runtime.status === 'connected') {
    const count = Number(runtime.tools_count ?? runtime.tool_count ?? (mcpRuntime.tools[server.name] || []).length);
    return {dot:'ok',text:'已连接 · ' + count + ' 个工具'};
  }
  if (runtime.error || runtime.status === 'error') {
    const message=String(runtime.error || '未知错误');
    return {dot:'warn',text:'连接失败 · '+(/HTTP\s*401|无效的?\s*Agent\s*Token/i.test(message) ? 'HTTP 401 · 服务拒绝当前 Token，请在部署平台获取有效的用户 MCP Token' : message.slice(0,500))};
  }
  if (runtime.status === 'connecting') return {dot:'warn',text:'正在连接'};
  if (runtime.status === 'disabled') return {dot:'off',text:'已停用'};
  return {dot:'warn',text:'未连接'};
}
function mcpButton(label, fn, blocked=false) {
  const button = document.createElement('button'); button.type='button'; button.className='btn mcp-action';
  button.textContent=label; button.dataset.blocked=blocked ? 'yes' : ''; button.disabled=!mcpEditable() || blocked;
  button.addEventListener('click',fn); return button;
}
function renderMcpList() {
  const list = $('mcpList'); if (!list) return;
  list.replaceChildren();
  mcpState.servers.forEach((server,index) => {
    const status = mcpStatus(server), row = document.createElement('div'); row.className='mcp-row';
    const dot = document.createElement('span'); dot.className='dot '+status.dot;
    const identity = document.createElement('div'); identity.className='id';
    const name = document.createElement('div'); name.className='name';
    const title = document.createElement('span'); title.textContent=server.name || '未命名 Server';
    const transport = document.createElement('span'); transport.className='pill '+server.transport; transport.textContent=server.transport;
    name.append(title,transport);
    const meta = document.createElement('div'); meta.className='meta'; meta.textContent=status.text;
    identity.append(name,meta);
    const actions = document.createElement('div'); actions.className='acts';
    actions.append(mcpButton('编辑',() => openMcpModal(index)),mcpButton('删除',() => deleteMcpServer(index)));
    const reconnect = mcpButton(mcpReconnectPending.has(server.name) || mcpReconnectPending.has('*') ? '连接中…' : '重连',() => reconnectMcp(server.name),mcpServerHasDraft(server) || !mcpSavedState.enabled || !server.enabled || mcpReconnectPending.has(server.name) || mcpReconnectPending.has('*'));
    reconnect.title='重新连接此已保存 Server；未保存的配置请先保存'; actions.append(reconnect);
    const toggle = document.createElement('label'); toggle.className='sw';
    const checkbox = document.createElement('input'); checkbox.type='checkbox'; checkbox.checked=server.enabled;
    checkbox.className='mcp-action'; checkbox.disabled=!mcpEditable(); checkbox.title='启用 '+server.name;
    checkbox.addEventListener('change',() => { if (!mcpEditable()) return; mcpState.servers[index].enabled=!!checkbox.checked; markDirty('mcp'); renderMcpList(); });
    toggle.append(checkbox,document.createElement('i')); actions.append(toggle);
    row.append(dot,identity,actions); list.append(row);
    if (status.dot === 'ok' && !mcpServerHasDraft(server)) {
      const tools=mcpRuntime.tools[server.name] || [];
      if (tools.length) {
        const box=document.createElement('details'); box.className='mcp-tools-row'; box.open=mcpExpandedTools.has(server.name);
        box.addEventListener('toggle',() => { if (box.open) mcpExpandedTools.add(server.name); else mcpExpandedTools.delete(server.name); });
        const caption=document.createElement('summary'); caption.className='mcp-tools-label'; caption.textContent='查看 '+tools.length+' 个工具';
        const tags=document.createElement('div'); tags.className='mcp-tools';
        tools.slice(0,100).forEach(tool => {
          const tag=document.createElement('span'); tag.className='mcp-tool'; tag.textContent=String(tool.name || '');
          tag.title=String(tool.description || '')+'\n'+JSON.stringify(tool.parameters || tool.inputSchema || {},null,2); tags.append(tag);
        });
        if (tools.length>100) { const more=document.createElement('span'); more.textContent='共 '+tools.length+' 个，展示前100个'; tags.append(more); }
        box.append(caption,tags); list.append(box);
      }
    }
  });
  if ($('mcpEmpty')) $('mcpEmpty').style.display=mcpState.servers.length ? 'none' : '';
  const active=mcpSavedState.servers.filter(server => server.enabled);
  const connected=active.filter(server => { const runtime=mcpRuntime.servers[server.name]; return runtime && (runtime.connected === true || runtime.status === 'connected'); }).length;
  let label='未启用', ok=false, warn=false;
  if (mcpHasDraftChanges()) { label='有未保存的 MCP 修改'; warn=true; }
  else if (mcpSavedState.enabled && !mcpRuntime.available) { label=mcpRuntime.error ? '状态获取失败' : '状态待获取'; warn=true; }
  else if (mcpSavedState.enabled) { label='已连接 '+connected+' / '+active.length+' 个 Server'; ok=active.length>0 && connected===active.length; warn=!ok; }
  setDot('stMcp','stMcpTxt',ok,warn,label);
  if ($('mcpRuntimeHint')) $('mcpRuntimeHint').textContent='状态来自实际 MCP 服务；修改后请保存，保存会自动重连。命令在 Linux MCP 容器中执行。' + (mcpRuntime.toolsError ? ' 工具列表读取失败：' + mcpRuntime.toolsError : '');
  applyMcpAccess();
}
function deleteMcpServer(index) {
  if (!mcpEditable() || !mcpState.servers[index]) return;
  if (typeof window.confirm === 'function' && !window.confirm('删除 '+mcpState.servers[index].name+'？保存配置后生效。')) return;
  mcpState.servers.splice(index,1); markDirty('mcp'); renderMcpList();
}
function parseMcpJsonBlob(value) {
  const parsed=JSON.parse(value || '{}');
  if (Array.isArray(parsed)) return parsed;
  if (!parsed || typeof parsed !== 'object') throw new Error('JSON 须为对象或数组');
  if (parsed.mcpServers && typeof parsed.mcpServers === 'object' && !Array.isArray(parsed.mcpServers)) return Object.entries(parsed.mcpServers).map(([name,server]) => ({...server,name}));
  if (Array.isArray(parsed.servers)) return parsed.servers;
  if (parsed.name || parsed.url || parsed.command) return [parsed];
  const entries=Object.entries(parsed);
  if (entries.length && entries.every(([,server]) => server && typeof server === 'object' && (server.url || server.command))) return entries.map(([name,server]) => ({...server,name}));
  throw new Error('未找到 MCP Server；可粘贴 Cursor mcpServers JSON');
}
function updateSiteIdentity() {
  const host=window.location?.host || '';
  if ($('siteHost')) $('siteHost').textContent=host || '当前地址';
  if ($('siteIdentity')) $('siteIdentity').title='当前站点：'+host+'；配置与旧版站点独立保存';
}
function setMcpKeyValues(field, values={}) {
  (mcpMapRows[field] || []).forEach(row => { row.value.value=''; row.revealedValue=null; });
  mcpMapRows[field]=[];
  const container=$(field==='headers' ? 'mcpHeaderRows' : 'mcpEnvRows');
  container?.replaceChildren();
  Object.entries(values).forEach(([key,value]) => addMcpKeyValue(field,key,value));
}
function addMcpKeyValue(field, key='', value='') {
  const container=$(field==='headers' ? 'mcpHeaderRows' : 'mcpEnvRows');
  if (!container || !mcpEditable() || mcpModalSaving) return;
  const element=document.createElement('div'); element.className='kv-row';
  const keyInput=document.createElement('input'); keyInput.value=key; keyInput.placeholder=field==='headers' ? 'Header 名称，如 Authorization' : '环境变量名称';
  keyInput.autocomplete='off'; keyInput.ariaLabel=field==='headers' ? 'Header 名称' : '环境变量名称';
  const valueInput=document.createElement('input'); valueInput.value=value; valueInput.type='password'; valueInput.autocomplete='new-password';
  valueInput.placeholder=field==='headers' ? '值，如 Bearer 用户Token' : '变量值'; valueInput.ariaLabel='值'; valueInput.spellcheck=false;
  const reveal=document.createElement('button'); reveal.type='button'; reveal.className='btn kv-visibility'; reveal.textContent='显示'; reveal.title='显示或隐藏当前输入';
  reveal.addEventListener('click',() => { void toggleMcpSecret(field,row); });
  const remove=document.createElement('button'); remove.type='button'; remove.className='x'; remove.textContent='×'; remove.title='删除此行'; remove.ariaLabel='删除此行';
  const row={element,key:keyInput,value:valueInput,reveal,remove,savedKey:key,savedMask:value,revealPending:false,revealedFromServer:false,revealedValue:null};
  [keyInput,valueInput].forEach(input => input.addEventListener('input',() => { row.revealedFromServer=false; row.revealedValue=null; markMcpModalEdited(); }));
  remove.addEventListener('click',() => { if (mcpModalSaving) return; mcpMapRows[field]=mcpMapRows[field].filter(item => item!==row); container.replaceChildren(...mcpMapRows[field].map(item => item.element)); row.value.value=''; row.revealedValue=null; markMcpModalEdited(); });
  element.append(keyInput,valueInput,reveal,remove); mcpMapRows[field].push(row); container.append(element);
  applyMcpAccess();
}
async function toggleMcpSecret(field,row) {
  if (!mcpModalOpen || !mcpEditable() || mcpModalSaving || row.revealPending) return;
  if (row.value.type==='text') {
    row.value.type='password'; row.reveal.textContent='显示';
    if (row.revealedFromServer && row.value.value===row.revealedValue) row.value.value=row.savedMask;
    row.revealedFromServer=false; row.revealedValue=null; return;
  }
  if (!/^[*●•]+$/.test(row.value.value)) {
    row.value.type='text'; row.reveal.textContent='隐藏'; return;
  }
  const server=mcpEditIndex>=0 ? mcpSavedState.servers.find(item => item.name===text('mcpFName')) : null;
  const key=row.key.value.trim();
  const sameKey=field==='headers' ? key.toLowerCase()===row.savedKey.toLowerCase() : key===row.savedKey;
  if (!server || !sameKey || !Object.hasOwn(server[field] || {},row.savedKey)) {
    showMcpError('该字段尚未保存或名称已修改，请填写真实值后再显示。'); return;
  }
  const original=row.value.value, name=server.name;
  row.revealPending=true; row.reveal.textContent='读取中'; row.reveal.disabled=true;
  try {
    const data=await readResponse(await fetch('/api/mcp/secret/reveal',{method:'POST',credentials:'same-origin',cache:'no-store',headers:{'Content-Type':'application/json'},body:JSON.stringify({server_name:name,field,key:row.savedKey})}));
    if (!mcpModalOpen || !mcpMapRows[field].includes(row) || row.value.value!==original || row.key.value.trim()!==key) return;
    if (data.ok!==true || typeof data.value!=='string') throw new Error('服务器未返回可显示的已保存值');
    row.revealedValue=data.value; row.revealedFromServer=true;
    row.value.value=data.value; row.value.type='text'; row.reveal.textContent='隐藏'; showMcpError('');
  } catch (error) {
    if (mcpModalOpen && mcpMapRows[field].includes(row)) showMcpError('无法显示已保存值，请重试或检查管理员登录状态。');
  } finally {
    row.revealPending=false;
    if (row.value.type!=='text') row.reveal.textContent='显示';
    applyMcpAccess();
  }
}

function readMcpKeyValues(field) {
  const entries=[],names=new Set();
  mcpMapRows[field].forEach(row => {
    const key=row.key.value.trim(); let value=row.value.value;
    if (row.revealedFromServer && value===row.revealedValue) value=row.savedMask;
    if (field==='headers' && key.toLowerCase()==='authorization' && /^pucut_[A-Za-z0-9_-]+$/.test(value.trim())) value='Bearer '+value.trim();
    if (!key && !value) return;
    if (!key) throw new Error(field==='headers' ? '请填写 Header 名称' : '请填写环境变量名称');
    const name=field==='headers' ? key.toLowerCase() : key;
    if (names.has(name)) throw new Error('重复的 '+(field==='headers' ? 'Header' : '环境变量')+'：'+key);
    names.add(name); entries.push([key,value]);
  });
  return Object.fromEntries(entries);
}
function readMcpForm() {
  let args;
  try { args=JSON.parse(text('mcpFArgs') || '[]'); }
  catch (_) { throw new Error('Args 必须是有效 JSON 字符串数组'); }
  return normalizeMcpServer({name:text('mcpFName'),transport:text('mcpFTransport'),command:text('mcpFCommand'),args,url:text('mcpFUrl'),headers:readMcpKeyValues('headers'),env:readMcpKeyValues('env'),enabled:!!$('mcpFEnabled').checked});
}
function setMcpEditMode(mode) {
  try {
    if (mode === 'json' && mcpEditMode === 'form') setValue('mcpFJson',JSON.stringify(readMcpForm(),null,2));
    if (mode === 'form' && mcpEditMode === 'json') {
      const items=parseMcpJsonBlob(text('mcpFJson'));
      if (items.length !== 1) throw new Error('批量导入请继续使用 JSON 模式');
      fillMcpForm(normalizeMcpServer(items[0]));
    }
    mcpEditMode=mode; $('mcpFormPane').style.display=mode==='form' ? '' : 'none'; $('mcpJsonPane').style.display=mode==='json' ? '' : 'none';
    $('mcpModeForm').className=mode==='form' ? 'on' : ''; $('mcpModeJson').className=mode==='json' ? 'on' : '';
    showMcpError('');
  } catch (error) { showMcpError(error.message); }
}
function fillMcpForm(server) {
  setValue('mcpFName',server.name); setValue('mcpFTransport',server.transport); setValue('mcpFCommand',server.command);
  setValue('mcpFArgs',JSON.stringify(server.args || [],null,2)); setValue('mcpFUrl',server.url);
  setMcpKeyValues('headers',server.headers || {}); setMcpKeyValues('env',server.env || {});
  $('mcpFEnabled').checked=server.enabled !== false; $('mcpFName').readOnly=mcpEditIndex>=0;
  $('mcpFName').title=mcpEditIndex>=0 ? '已有名称不能修改，需改名请新增 Server' : '';
  updateMcpTransportFields();
}
function openMcpModal(index=-1) {
  if (!mcpEditable() || saveInFlight) return;
  mcpEditIndex=Number.isInteger(index) ? index : -1;
  const server=mcpEditIndex>=0 ? cloneMcp(mcpState.servers[mcpEditIndex]) : normalizeMcpServer({name:'',transport:'http',enabled:true});
  $('mcpModalTitle').textContent=mcpEditIndex>=0 ? '编辑 MCP Server' : '添加 MCP Server';
  mcpEditMode='form'; fillMcpForm(server); setValue('mcpFJson',JSON.stringify(server,null,2)); setMcpEditMode('form');
  mcpModalOpen=true; mcpModalTargets=server.name ? [server.name] : [];
  mcpModalReceipt={state:mcpEditIndex>=0 ? 'stored' : 'dirty',at:mcpConfigSavedAt};
  if ($('mcpModalCancel')) $('mcpModalCancel').textContent='关闭';
  document.body?.classList?.add('modal-open');
  if ($('mcpModalBody')) $('mcpModalBody').scrollTop=0;
  $('mcpModal').style.display='flex'; $('mcpModal').setAttribute?.('aria-hidden','false'); showMcpError(''); applyMcpAccess(); renderMcpModalReceipt();
}
function openMcpImportModal() {
  if (!mcpEditable()) return;
  openMcpModal(); $('mcpModalTitle').textContent='导入 Cursor JSON';
  setMcpEditMode('json'); setValue('mcpFJson',JSON.stringify({mcpServers:{'new-server':{url:'http://host:8788/mcp',headers:{Authorization:'Bearer YOUR_TOKEN'}}}},null,2));
}
function closeMcpModal() {
  if (mcpModalSaving) return;
  mcpModalOpen=false; mcpModalReceipt=null; document.body?.classList?.remove('modal-open');
  if ($('mcpModal')) { $('mcpModal').style.display='none'; $('mcpModal').setAttribute?.('aria-hidden','true'); }
  ['mcpFJson','mcpFArgs','mcpFUrl','mcpFCommand'].forEach(id => setValue(id,''));
  setMcpKeyValues('headers'); setMcpKeyValues('env'); mcpEditIndex=-1;
}
function updateMcpTransportFields() {
  const stdio=text('mcpFTransport')==='stdio';
  document.querySelectorAll('.mcp-stdio').forEach(el => { el.style.display=stdio ? '' : 'none'; });
  document.querySelectorAll('.mcp-url').forEach(el => { el.style.display=stdio ? 'none' : ''; });
}
function buildMcpModalState() {
    const candidate=cloneMcp(mcpState);
    const imported=mcpEditMode==='json' ? parseMcpJsonBlob(text('mcpFJson')) : [readMcpForm()];
    const items=imported.map(server => {
      const previous=mcpState.servers.find(item => item.name===String(server.name || '').trim());
      if (previous && mcpEditMode==='form' && mcpEditIndex<0) throw new Error('Server 名称已存在，请编辑现有配置：'+previous.name);
      if (previous && mcpEditMode==='json') {
        const merged={...cloneMcp(previous),...server};
        if (!Object.hasOwn(server,'transport') && server.url && !previous.url) merged.transport='http';
        if (!Object.hasOwn(server,'transport') && server.command && !previous.command) merged.transport='stdio';
        if (Object.hasOwn(server,'headers') || Object.hasOwn(server,'header')) merged.headers={...previous.headers,...normalizeMcpMap(server.headers || server.header,'headers')};
        if (Object.hasOwn(server,'env')) merged.env={...previous.env,...normalizeMcpMap(server.env,'env')};
        return normalizeMcpServer(merged);
      }
      return normalizeMcpServer(server);
    });
    if (!items.length) throw new Error('未找到 MCP Server');
    const names=new Set();
    items.forEach(server => {
      if (!server.name) throw new Error('请填写 Server 名称');
      if (names.has(server.name)) throw new Error('重复名称：'+server.name); names.add(server.name);
      if (server.enabled && server.transport==='stdio' && !server.command.trim()) throw new Error(server.name+'：请填写 Command');
      if (server.enabled && server.transport!=='stdio') {
        const saved=mcpSavedState.servers.find(item => item.name===server.name);
        if (server.url==='********' && saved && saved.url===server.url) return;
        let url; try { url=new URL(server.url); } catch (_) { throw new Error(server.name+'：请填写有效 MCP URL'); }
        if (!['http:','https:'].includes(url.protocol)) throw new Error(server.name+'：URL 必须使用 HTTP/HTTPS');
      }
    });
    if (mcpEditIndex>=0 && (items.length!==1 || items[0].name!==mcpState.servers[mcpEditIndex].name)) throw new Error('已有 Server 不能改名，请新增 Server 后再删除旧配置');
    if (mcpEditIndex>=0) {
      const saved=mcpSavedState.servers.find(item => item.name===items[0].name);
      if (mcpEditMode==='form' && saved) {
        ['headers','env'].forEach(key => {
          const removed=Object.keys(saved[key] || {}).filter(name => !Object.hasOwn(items[0][key],name));
          if (removed.length) items[0]['__remove_'+key]=removed;
        });
      }
      candidate.servers[mcpEditIndex]=items[0];
    }
    else items.forEach(server => {
      const index=candidate.servers.findIndex(item => item.name===server.name);
      if (index>=0) candidate.servers[index]=server; else candidate.servers.push(server);
    });
    return candidate;
}
async function saveMcpModal() {
  if (!mcpEditable() || mcpModalSaving || saveInFlight) return false;
  let candidate;
  try { candidate=buildMcpModalState(); }
  catch (error) { showMcpError(error.message); return false; }
  const previous=cloneMcp(mcpSavedState);
  mcpModalSaving=true; saveInFlight=true; applyFieldAccess(); showMcpError('');
  mcpModalReceipt={state:'saving'}; renderMcpModalReceipt();
  if ($('mcpModalSave')) $('mcpModalSave').textContent='正在保存…';
  try {
    const data=await readResponse(await fetch('/api/config',{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json'},body:JSON.stringify({mcp:candidate})}));
    if (data.ok===false || data.save_confirmed!==true || !data.config?.mcp || !data.config?.status) throw new Error(data.message || '服务器未确认配置写入，无法确认保存结果');
    invalidateMcpRuntime(previous,candidate);
    setMcpConfig(data.config.mcp); updateMetadata(data.config);
    dirty=nonMcpDirty; editRevision+=1;
    const pending=!!data.mcp_reload_pending;
    const notice=pending ? 'MCP 配置已保存，连接服务暂不可达；恢复后将自动加载。' : 'MCP 配置已保存，正在核对连接状态…';
    if ($('banner')) $('banner').textContent=notice+(nonMcpDirty ? ' 其他设置仍有未保存的修改。' : '');
    mcpModalSaving=false;
    mcpModalReceipt={state:'saved',at:data.saved_at || data.config.config_saved_at || null};
    mcpModalTargets=mcpEditMode==='form' ? [text('mcpFName')] : candidate.servers.map(server => server.name);
    mcpConfigSavedAt=mcpModalReceipt.at || mcpConfigSavedAt;
    if (mcpEditMode==='form') {
      mcpEditIndex=mcpState.servers.findIndex(server => server.name===mcpModalTargets[0]);
      if (mcpEditIndex>=0) fillMcpForm(cloneMcp(mcpState.servers[mcpEditIndex]));
    } else setValue('mcpFJson',JSON.stringify(mcpState,null,2));
    if ($('mcpModalCancel')) $('mcpModalCancel').textContent='完成';
    renderMcpModalReceipt();
    showMcpAction(notice,pending ? 'warn' : '');
    const checked=await refreshMcpRuntime();
    if (!pending && checked) showMcpSaveResult(candidate);
    return true;
  } catch (error) {
    mcpModalReceipt={state:'failed'}; renderMcpModalReceipt();
    showMcpError('保存失败：'+error.message+'。当前输入已保留，请检查后重试。'); return false;
  } finally {
    mcpModalSaving=false; saveInFlight=false;
    if ($('mcpModalSave')) $('mcpModalSave').textContent='保存并连接';
    applyFieldAccess(); renderMcpList();
  }
}
function formatMcpSavedAt(value) {
  if (!value) return '';
  const date=new Date(value);
  return Number.isNaN(date.getTime()) ? '' : date.toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false})+'（北京时间）';
}
function markMcpModalEdited() {
  if (!mcpModalOpen || mcpModalSaving) return;
  mcpModalReceipt={state:'dirty'};
  if ($('mcpModalCancel')) $('mcpModalCancel').textContent='关闭';
  renderMcpModalReceipt();
}
function renderMcpModalReceipt() {
  if (!mcpModalOpen || !mcpModalReceipt) return;
  const receipt=mcpModalReceipt, target=$('mcpModalSaveStatus'), connection=$('mcpModalConnectionStatus');
  const time=formatMcpSavedAt(receipt.at);
  if (target) {
    target.className=['saved','stored'].includes(receipt.state) ? 'saved' : 'pending';
    if (receipt.state==='saved') target.textContent='✓ 保存成功，服务器已确认'+(time ? ' · '+time : '');
    else if (receipt.state==='stored') target.textContent='当前显示的是服务器已保存配置'+(time ? ' · '+time : '');
    else if (receipt.state==='saving') target.textContent='正在保存到服务器，请稍候…';
    else if (receipt.state==='failed') target.textContent='未确认保存成功，请检查下方错误；当前输入已保留';
    else target.textContent='有未保存的修改，点击“保存并连接”后生效';
  }
  if (!connection) return;
  if (['dirty','saving','failed'].includes(receipt.state)) {
    connection.textContent='连接状态：本次修改保存后会重新连接；保存与连接结果分别显示'; return;
  }
  if (!mcpRuntime.available) { connection.textContent='连接状态：暂未读取到，可使用“刷新状态”核对'; return; }
  const names=mcpModalTargets.filter(Boolean);
  if (!names.length) { connection.textContent='连接状态：未启用连接'; return; }
  connection.textContent=names.map(name => {
    const state=mcpRuntime.servers[name];
    if (state?.connected) return name+'：已连接（'+Number(state.tools_count ?? state.tool_count ?? 0)+' 个工具）';
    if (state?.status==='disabled') return name+'：已停用';
    if (state?.status==='error') return name+'：连接失败 · '+String(state.error || '请检查地址与认证');
    return name+'：正在连接…';
  }).join('；');
}

function showMcpAction(message, kind='') {
  const target=$('mcpActionMsg'); if (!target) return;
  target.textContent=message; target.className='mcp-action-message '+kind; target.hidden=!message;
}
function invalidateMcpRuntime(previous, candidate) {
  // A poll started before this save must not put the old authentication failure back.
  mcpRuntimeEpoch+=1;
  candidate.servers.forEach(server => {
    const saved=previous.servers.find(item => item.name===server.name);
    if (candidate.enabled!==previous.enabled || !saved || JSON.stringify(saved)!==JSON.stringify(server)) {
      mcpRuntime.servers[server.name]={name:server.name,connected:false,status:candidate.enabled && server.enabled ? 'connecting' : 'disabled',error:null,tools_count:0};
      delete mcpRuntime.tools[server.name];
    }
  });
}
function showMcpSaveResult(candidate) {
  const changed=candidate.servers.filter(server => server.enabled);
  if (!candidate.enabled || !changed.length) { showMcpAction('MCP 配置已保存，连接已停用。'); return; }
  if (!mcpRuntime.available) { showMcpAction('MCP 配置已保存，连接状态暂不可用；可点击“刷新状态”重试。','warn'); return; }
  const failed=changed.filter(server => mcpRuntime.servers[server.name]?.status==='error');
  if (failed.length) showMcpAction('配置已保存；'+failed.map(server => server.name).join('、')+' 连接失败，请查看下方错误并编辑或重连。','warn');
  else showMcpAction('MCP 配置已保存；真实连接结果会在下方自动更新。');
}

function renderMcpLabSelect() {
  const select=$('mcpDefaultTarget'); if (!select) return;
  const selected=mcpState.default_target_host;
  const options=[{ip:'',description:'（未选择）'},...mcpLabServers.filter(server => server && server.ip)];
  if (selected && !options.some(server => server.ip===selected)) options.push({ip:selected,description:'当前配置'});
  select.replaceChildren(); const seen=new Set();
  options.forEach(server => {
    const ip=String(server.ip || ''); if (seen.has(ip)) return; seen.add(ip);
    const option=document.createElement('option'); option.value=ip;
    option.textContent=ip ? ip+(server.description ? ' — '+String(server.description) : '') : '（未选择）'; select.append(option);
  });
  select.value=selected;
}
async function refreshMcpLabTargets() {
  if (!configLoaded || !canEditConfig) return;
  try {
    const data=await readResponse(await fetch('/api/puc-version/servers',{credentials:'same-origin',cache:'no-store'}));
    const list=Array.isArray(data) ? data : data.servers || data.items || [];
    mcpLabServers=Array.isArray(list) ? list : []; renderMcpLabSelect(); showMcpError('');
  } catch (error) { showMcpError('机器列表读取失败：'+error.message); }
}
async function refreshMcpRuntime() {
  if (!configLoaded || !canEditConfig || mcpRefreshPending) return;
  mcpRefreshPending=true; const epoch=mcpRuntimeEpoch; let applied=false;
  try {
    const [statusResult,toolsResult]=await Promise.allSettled(['/api/mcp/status','/api/mcp/tools'].map(async url => readResponse(await fetch(url,{credentials:'same-origin',cache:'no-store'}))));
    if (epoch!==mcpRuntimeEpoch) return false;
    if (statusResult.status==='rejected') throw statusResult.reason;
    const status=statusResult.value;
    if (status.ok===false) throw new Error(status.message || 'MCP 状态不可用');
    const tools=toolsResult.status==='fulfilled' ? toolsResult.value : {};
    const toolsError=toolsResult.status==='rejected' ? toolsResult.reason.message : tools.ok===false ? tools.message || '工具列表不可用' : '';
    const servers=Object.create(null), grouped=Object.create(null);
    (status.servers || status.items || []).forEach(server => { if (server && server.name) servers[server.name]=server; });
    (tools.tools || tools.items || []).forEach(tool => { const name=tool.server || tool.server_name; if (name) (grouped[name] ||= []).push(tool); });
    mcpRuntime={available:true,enabled:!!status.enabled,servers,tools:grouped,error:'',toolsError}; applied=true;
  } catch (error) { mcpRuntime={available:false,enabled:false,servers:Object.create(null),tools:Object.create(null),error:error.message,toolsError:''}; }
  finally { mcpRefreshPending=false; renderMcpList(); renderMcpModalReceipt(); }
  return applied;
}
async function reconnectMcp(serverName='') {
  if (!mcpEditable()) return;
  const key=serverName || '*';
  if (mcpReconnectPending.size) return;
  const server=serverName ? mcpState.servers.find(item => item.name===serverName) : null;
  if (serverName ? !server || mcpServerHasDraft(server) : mcpHasDraftChanges()) { showMcpError('请先保存 MCP 配置，再重新连接'); return; }
  if (!mcpSavedState.enabled || (server && !server.enabled)) return;
  mcpReconnectPending.add(key); renderMcpList(); showMcpAction('正在重新连接 '+(serverName || '全部 Server')+'…');
  try {
    const data=await readResponse(await fetch('/api/mcp/reconnect',{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json'},body:JSON.stringify(serverName ? {server_name:serverName} : {})}));
    if (data.ok===false) throw new Error(data.message || data.error || '重连请求失败');
    showMcpError(''); await refreshMcpRuntime();
    const selected=serverName ? [serverName] : mcpSavedState.servers.filter(item => item.enabled).map(item => item.name);
    const failed=selected.filter(name => mcpRuntime.servers[name]?.status==='error');
    if (failed.length) showMcpAction('重连后仍失败：'+failed.join('、')+'。请查看各项错误信息。','warn');
    else if (selected.length && selected.every(name => mcpRuntime.servers[name]?.connected)) showMcpAction('重连成功：'+selected.join('、'),'ok');
    else showMcpAction('已发起重连，真实连接状态会自动更新。');
  } catch (error) { showMcpError('重连失败：'+error.message); showMcpAction('重连请求未完成，请查看错误信息。','warn'); }
  finally { mcpReconnectPending.delete(key); renderMcpList(); }
}
async function startMcpRuntime() {
  mcpRuntimeStarted=true;
  async function tick() {
    if (!mcpRuntimeStarted) return;
    await refreshMcpRuntime();
    if (mcpRuntimeStarted) mcpPollTimer=setTimeout(tick,document.hidden ? 15000 : 5000);
  }
  await tick();
}
function bindMcpUi() {
  ['mcpFName','mcpFTransport','mcpFCommand','mcpFArgs','mcpFUrl','mcpFEnabled','mcpFJson'].forEach(id => {
    $(id)?.addEventListener('input',markMcpModalEdited); $(id)?.addEventListener('change',markMcpModalEdited);
  });
  const on=(id,event,callback) => { if ($(id)) $(id).addEventListener(event,callback); };
  on('mcpMaster','change',() => { if (!mcpEditable('mcp.enabled')) return; mcpState.enabled=!!$('mcpMaster').checked; markDirty('mcp'); renderMcpList(); });
  on('mcpDefaultTarget','change',() => { if (!mcpEditable('mcp.default_target_host')) return; mcpState.default_target_host=text('mcpDefaultTarget'); markDirty('mcp'); renderMcpList(); });
  on('mcpLabRefresh','click',refreshMcpLabTargets); on('mcpRefreshBtn','click',refreshMcpRuntime); on('mcpReconnectAll','click',() => reconnectMcp());
  ['mcpAddBtn','mcpEmptyAddBtn'].forEach(id => on(id,'click',() => openMcpModal()));
  ['mcpImportBtn','mcpEmptyImportBtn'].forEach(id => on(id,'click',openMcpImportModal));
  ['mcpModalCancel','mcpModalClose'].forEach(id => on(id,'click',closeMcpModal));
  on('mcpHeaderAdd','click',() => { addMcpKeyValue('headers'); markMcpModalEdited(); }); on('mcpEnvAdd','click',() => addMcpKeyValue('env'));
  on('mcpModalSave','click',saveMcpModal); on('mcpFTransport','change',updateMcpTransportFields);
  on('mcpModeForm','click',() => setMcpEditMode('form')); on('mcpModeJson','click',() => setMcpEditMode('json'));
  on('mcpModal','click',event => { if (event.target===$('mcpModal')) closeMcpModal(); });
  window.addEventListener('pagehide',() => { mcpRuntimeStarted=false; if (mcpPollTimer) clearTimeout(mcpPollTimer); });
  window.addEventListener('pageshow',event => { if (event.persisted && configLoaded && !mcpRuntimeStarted) void startMcpRuntime(); });
  document.addEventListener('keydown',event => { if (event.key==='Escape') closeMcpModal(); });
}

document.addEventListener('DOMContentLoaded', async () => {
  applyFieldAccess(); bindUi();
  if (await loadConfig()) { void startMcpRuntime(); void refreshMcpLabTargets(); }
});
