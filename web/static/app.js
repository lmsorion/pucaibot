// author:AI_orion Web 工作台：对接 /api/status、/chat/stream、/confirm（SSE over fetch POST）

// author:AI_orion 产品定位：单一对话框；后端 profile 固定为 chat
const meta = {
  chat: {
    t: "知识库问答",
    s: "手册检索 + PUC 版本巡检查询；可附带截图说明",
    ready: true,
    welcome:
      "你好，我是 PUC AI Bot。可问手册配置，也可问实验室机器/PUC 版本/使用人（数据来自「PUC版本巡检」已刷新结果）。",
  },
};

const STORAGE_PREFIX = "aibot:";
const LAST_AGENT_KEY = STORAGE_PREFIX + "lastAgent";
const DEFAULT_AGENT = "chat";

let currentAgent = DEFAULT_AGENT;
let conversationId = "";
let busy = false;
// author:AI_orion 当前流式请求的 AbortController；仅「中断」按钮 / 退出确认会 abort
let streamAbort = null;
let streamUserStopped = false;
// author:AI_orion 进行中请求锁定的助手；SSE 回包必须写入该助手，避免切助手后串台
let activeRequestAgent = null;
// author:AI_orion 本轮知识库截图先缓存，并入最终答问 Markdown，避免图文上下割裂
let pendingKbImagePaths = [];
let pendingConfirm = null;
// author:AI_orion 待发送的图片（data URL 数组），随下一条消息一起提交给多模态大模型
let attachedImages = [];
const MAX_ATTACH = 4;
const chatLogs = {};

function requestAgent() {
  return activeRequestAgent || currentAgent;
}

function isViewingAgent(agent) {
  return agent === currentAgent;
}

function convKey(agent) {
  return STORAGE_PREFIX + "conv:" + agent;
}

function logKey(agent) {
  return STORAGE_PREFIX + "log:" + agent;
}

function migrateLegacyConversation() {
  const legacy = sessionStorage.getItem("conversationId");
  if (legacy && !sessionStorage.getItem(convKey(DEFAULT_AGENT))) {
    sessionStorage.setItem(convKey(DEFAULT_AGENT), legacy);
    sessionStorage.removeItem("conversationId");
  }
  // author:AI_orion 旧版按助手拆会话：优先沿用 dispatch 会话到统一对话框
  if (!sessionStorage.getItem(convKey(DEFAULT_AGENT))) {
    const fromDispatch = sessionStorage.getItem(convKey("dispatch"));
    if (fromDispatch) {
      sessionStorage.setItem(convKey(DEFAULT_AGENT), fromDispatch);
    }
  }
  const oldLog = sessionStorage.getItem(logKey("dispatch"));
  if (oldLog && !sessionStorage.getItem(logKey(DEFAULT_AGENT))) {
    sessionStorage.setItem(logKey(DEFAULT_AGENT), oldLog);
  }
}

function loadChatLog(agent) {
  if (chatLogs[agent]) return chatLogs[agent];
  const raw = sessionStorage.getItem(logKey(agent));
  if (raw) {
    try {
      chatLogs[agent] = JSON.parse(raw);
    } catch (_) {
      chatLogs[agent] = [];
    }
  } else {
    chatLogs[agent] = [];
  }
  return chatLogs[agent];
}

function saveChatLog(agent) {
  sessionStorage.setItem(logKey(agent), JSON.stringify(chatLogs[agent] || []));
}

function pushLog(entry, agent) {
  const a = agent || requestAgent();
  const log = loadChatLog(a);
  log.push(entry);
  saveChatLog(a);
}

function removeConfirmFromLog(confirmId, agent) {
  const a = agent || requestAgent();
  const log = loadChatLog(a);
  chatLogs[a] = log.filter(
    (e) =>
      e.type !== "confirm" ||
      (confirmId && e.confirm && e.confirm.confirm_id !== confirmId)
  );
  saveChatLog(a);
}

function defaultWelcomeLog(agent) {
  return [{ type: "welcome", agent }];
}

function welcomeText(agent) {
  const m = meta[agent];
  return (m && m.welcome) || "";
}

function agentPayload(extra, agent) {
  const a = agent || currentAgent;
  const cid =
    a === currentAgent ? conversationId : getAgentConversationId(a);
  return { conversation_id: cid, profile: a, ...(extra || {}) };
}

function readyAgents() {
  return Object.keys(meta).filter((k) => meta[k].ready && !meta[k].hidden);
}

function isAgentVisible(agent) {
  const m = meta[agent];
  return !!(m && !m.hidden);
}

function newConversationId(agent) {
  const id =
    typeof crypto !== "undefined" && crypto.randomUUID
      ? crypto.randomUUID()
      : "conv-" + Date.now();
  sessionStorage.setItem(convKey(agent || currentAgent), id);
  return id;
}

function getAgentConversationId(agent) {
  const saved = sessionStorage.getItem(convKey(agent));
  return saved || newConversationId(agent);
}

function setAgentConversationId(agent, id) {
  sessionStorage.setItem(convKey(agent), id);
  // author:AI_orion 仅当该助手正在查看时更新内存 conversationId，防止串台污染
  if (agent === currentAgent) conversationId = id;
}

function scrollStream() {
  const s = $("stream");
  if (s) s.scrollTop = s.scrollHeight;
}

function ensureThinkingAtBottom() {
  // author:AI_orion 临时思考区始终贴在 stream 末尾，结束后清空不入 chat log
  const s = $("stream");
  const panel = $("thinkingPanel");
  if (s && panel && panel.parentElement === s) {
    s.appendChild(panel);
  }
}

function appendThinkingLine(text, agent) {
  const a = agent || requestAgent();
  if (!isViewingAgent(a)) return;
  const t = String(text || "").trim();
  if (!t) return;
  const panel = $("thinkingPanel");
  const body = $("thinkingBody");
  if (!panel || !body) return;
  ensureThinkingAtBottom();
  panel.classList.add("visible");
  if (body.textContent) body.textContent += "\n" + t;
  else body.textContent = t;
  // author:AI_orion 控制长度，避免长跑撑爆面板
  if (body.textContent.length > 4000) {
    body.textContent = body.textContent.slice(-3000);
  }
  scrollStream();
}

function clearThinkingPanel(agent) {
  const a = agent || requestAgent();
  if (agent && !isViewingAgent(a)) return;
  const panel = $("thinkingPanel");
  const body = $("thinkingBody");
  if (body) body.textContent = "";
  if (panel) panel.classList.remove("visible");
}

let _mdOptsReady = false;

function normalizeMarkdownTables(text) {
  // author:AI_orion breaks:true 时，表格前若只有单换行会被并进段落，GFM 表解析失败只剩管道符
  const raw = String(text == null ? "" : text).replace(/\r\n/g, "\n");
  const lines = raw.split("\n");
  const out = [];
  const isTableRow = (ln) => /^\s*\|.*\|\s*$/.test(ln);
  const isSepRow = (ln) => /^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?\s*$/.test(ln);
  for (let i = 0; i < lines.length; i++) {
    const ln = lines[i];
    const prev = out.length ? out[out.length - 1] : "";
    const next = i + 1 < lines.length ? lines[i + 1] : "";
    if (
      isTableRow(ln) &&
      isSepRow(next) &&
      prev.trim() !== "" &&
      !isTableRow(prev)
    ) {
      out.push("");
    }
    out.push(ln);
  }
  return out.join("\n");
}

function renderMarkdownHtml(text) {
  // author:AI_orion Agent 回复用 GFM Markdown；DOMPurify 防 XSS
  const raw = normalizeMarkdownTables(text);
  if (!raw) return "";
  try {
    if (typeof marked !== "undefined" && marked.parse &&
        typeof DOMPurify !== "undefined" && DOMPurify.sanitize) {
      if (!_mdOptsReady && typeof marked.setOptions === "function") {
        marked.setOptions({ breaks: true, gfm: true });
        _mdOptsReady = true;
      }
      const html = marked.parse(raw);
      return DOMPurify.sanitize(html, {
        USE_PROFILES: { html: true },
      });
    }
  } catch (e) {
    /* fall through */
  }
  return escapeHtml(raw).replace(/\n/g, "<br>");
}

function appendUserToDom(text, images) {
  const s = $("stream");
  const d = document.createElement("div");
  d.className = "msg user plain";
  if (text) {
    const t = document.createElement("div");
    t.textContent = text;
    d.appendChild(t);
  }
  if (images && images.length) {
    const box = document.createElement("div");
    box.className = "imgs";
    images.forEach((url) => {
      const img = document.createElement("img");
      img.src = url;
      box.appendChild(img);
    });
    d.appendChild(box);
  }
  s.appendChild(d);
  scrollStream();
}

function appendMsgToDom(kind, text) {
  const s = $("stream");
  const d = document.createElement("div");
  if (kind === "ai") {
    d.className = "msg ai md";
    d.innerHTML = renderMarkdownHtml(text);
  } else {
    d.className = "msg " + kind + " plain";
    d.textContent = text;
  }
  s.appendChild(d);
  scrollStream();
}

function appendStepToDom(label, text) {
  const s = $("stream");
  const d = document.createElement("div");
  d.className = "step";
  d.innerHTML = `<span class="k">${escapeHtml(label)}</span> ${escapeHtml(text)}`;
  s.appendChild(d);
  scrollStream();
}

function knowledgeMediaUrl(path) {
  // author:AI_orion 知识库媒体经受控 API 读取，禁止直接暴露任意本地路径
  return "/api/knowledge/media?path=" + encodeURIComponent(path);
}

function collectKnowledgeImagePaths(frame) {
  const paths = [];
  const seen = new Set();
  const add = (p) => {
    const s = String(p || "").trim();
    if (!s || seen.has(s)) return;
    seen.add(s);
    paths.push(s);
  };
  const data = frame && frame.data;
  if (!data) return paths;
  (data.image_paths || []).forEach(add);
  (data.items || []).forEach((it) => {
    add(it && it.image_path);
  });
  return paths;
}

function queueKnowledgeImages(paths) {
  // author:AI_orion 本轮检索图入队，答问渲染时按 basename 纠偏 Markdown 图链
  if (!paths || !paths.length) return;
  const seen = new Set(pendingKbImagePaths);
  paths.forEach((p) => {
    const s = String(p || "").trim();
    if (!s || seen.has(s)) return;
    seen.add(s);
    pendingKbImagePaths.push(s);
  });
}

function mediaUrlBasename(url) {
  const raw = String(url || "").trim();
  if (!raw) return "";
  try {
    if (raw.indexOf("path=") >= 0) {
      const q = raw.split("path=")[1] || "";
      const path = decodeURIComponent(q.split("&")[0] || "");
      const parts = path.replace(/\\/g, "/").split("/");
      return (parts[parts.length - 1] || "").toLowerCase();
    }
  } catch (_) {
    /* ignore */
  }
  const noQuery = raw.split("?")[0];
  const parts = noQuery.replace(/\\/g, "/").split("/");
  return (parts[parts.length - 1] || "").toLowerCase();
}

function mergeAnswerWithKbImages(text, paths) {
  // author:AI_orion 按检索 basename 改写 ![…](…)；无映射则保持原文（不启发式插图）
  const src = String(text == null ? "" : text);
  const list = paths && paths.length ? paths : pendingKbImagePaths;
  if (!list || !list.length) return src;
  const byName = {};
  list.forEach((p) => {
    const s = String(p || "").trim();
    if (!s) return;
    const parts = s.replace(/\\/g, "/").split("/");
    const name = (parts[parts.length - 1] || "").toLowerCase();
    if (name) byName[name] = knowledgeMediaUrl(s);
  });
  return src.replace(/!\[([^\]]*)\]\(([^)]+)\)/g, (all, alt, url) => {
    const name = mediaUrlBasename(url);
    if (name && byName[name]) return `![${alt}](${byName[name]})`;
    return all;
  });
}

function appendKnowledgeImagesToDom(paths) {
  // author:AI_orion 兼容旧会话日志中的独立图块
  const s = $("stream");
  if (!s || !paths || !paths.length) return;
  const d = document.createElement("div");
  d.className = "msg ai md";
  const md = paths
    .map((p, i) => `![手册截图 ${i + 1}](${knowledgeMediaUrl(p)})`)
    .join("\n\n");
  d.innerHTML = renderMarkdownHtml(md);
  s.appendChild(d);
  scrollStream();
}

function appendResultCardToDom(ok, summary, tool) {
  const s = $("stream");
  const card = document.createElement("div");
  card.className = ok ? "card result" : "card result is-error";
  card.innerHTML = `
    <div class="hd">${ok ? "✔ 已执行" : "✖ 未执行"}</div>
    <div class="bd">
      <div class="kv">
        <div class="lb">工具</div><div>${escapeHtml(tool || "")}</div>
        <div class="lb">结果</div><div>${escapeHtml(summary || "")}</div>
      </div>
    </div>`;
  s.appendChild(card);
  scrollStream();
}

function renderChatLog(agent, log) {
  const s = $("stream");
  if (!s) return;
  s.innerHTML = "";
  pendingConfirm = null;
  hideConfirmDock();
  // author:AI_orion 重建临时思考区（不入 chat log，刷新后不恢复内容）
  const panel = document.createElement("div");
  panel.className = "thinking-panel";
  panel.id = "thinkingPanel";
  panel.setAttribute("aria-live", "polite");
  panel.innerHTML =
    '<div class="th-hd">思考 / 执行中</div><div class="th-body" id="thinkingBody"></div>';
  s.appendChild(panel);
  const entries = log && log.length ? log : defaultWelcomeLog(agent);
  for (const entry of entries) {
    if (entry.type === "welcome") {
      const w = welcomeText(entry.agent || agent);
      if (w) appendMsgToDom("ai", w);
    } else if (entry.type === "user") {
      appendUserToDom(entry.text, entry.images);
    } else if (entry.type === "ai") {
      appendMsgToDom("ai", entry.text);
    } else if (entry.type === "step") {
      appendStepToDom(entry.label, entry.text);
    } else if (entry.type === "kb_images") {
      appendKnowledgeImagesToDom(entry.paths || []);
    } else if (entry.type === "confirm" && entry.confirm) {
      const card = buildConfirmCardDom(entry.confirm);
      s.appendChild(card);
      pendingConfirm = entry.confirm;
      updateCtxPending(entry.confirm.summary || entry.confirm.tool || "写操作");
      showConfirmDock(entry.confirm);
    } else if (entry.type === "result") {
      appendResultCardToDom(entry.ok, entry.summary, entry.tool);
    }
  }
  ensureThinkingAtBottom();
  scrollStream();
}

function restoreAgentChat(agent) {
  const log = loadChatLog(agent);
  renderChatLog(agent, log.length ? log : defaultWelcomeLog(agent));
}

function applyAgentHeader(agent) {
  const m = meta[agent];
  if (!m) return;
  $("agentTitle").textContent = m.t;
  $("agentSub").textContent = m.s;
}

function pickAgent(_el) {
  // author:AI_orion 已取消多助手切换；保留空实现以免旧 onclick 报错
}

function newSession() {
  // author:AI_orion 思考中禁止开新会话，避免误清界面；需先中断或等完成
  if (busy) {
    alert("当前正在思考/执行中。请先点「中断」，或等待本轮结束后再开新对话。");
    return;
  }
  const id = newConversationId(DEFAULT_AGENT);
  conversationId = id;
  currentAgent = DEFAULT_AGENT;
  sessionStorage.setItem(LAST_AGENT_KEY, DEFAULT_AGENT);
  chatLogs[DEFAULT_AGENT] = defaultWelcomeLog(DEFAULT_AGENT);
  saveChatLog(DEFAULT_AGENT);
  renderChatLog(DEFAULT_AGENT, chatLogs[DEFAULT_AGENT]);
  attachedImages = [];
  renderAttachBar();
}

function setBusy(on) {
  // author:AI_orion 同步发送/中断按钮状态
  busy = !!on;
  const sendBtn = $("sendBtn");
  const stopBtn = $("stopBtn");
  if (sendBtn) {
    sendBtn.disabled = busy;
    sendBtn.title = busy ? "思考中，请稍候或点中断" : "发送";
  }
  if (stopBtn) {
    stopBtn.hidden = !busy;
    stopBtn.disabled = !busy;
  }
}

function stopThinking() {
  // author:AI_orion 用户手动中断：唯一主动取消流式思考的入口（除退出确认外）
  if (!busy || !streamAbort) return;
  streamUserStopped = true;
  try {
    streamAbort.abort();
  } catch (_) {
    /* ignore */
  }
}

function bindNavKeepStream() {
  // author:AI_orion 思考中切菜单用新标签打开，同页 fetch 不被浏览器掐断
  // author:AI_orion 导航在外壳里（/js/shell.js 生成），不在 .app 内，所以在整页上监听
  document.addEventListener("click", (e) => {
    const a = e.target && e.target.closest ? e.target.closest(".rail a") : null;
    if (!a) return;
    const href = (a.getAttribute("href") || "").trim();
    if (!href || href === "#" || href.startsWith("javascript:")) return;
    if (a.id === "navLogout") return;
    if (!busy) return;
    // author:AI_orion 登录页会结束会话，仍允许同页跳转并走 beforeunload 提示
    if (href.indexOf("login.html") >= 0) return;
    e.preventDefault();
    e.stopPropagation();
    window.open(href, "_blank", "noopener,noreferrer");
  });
  window.addEventListener("beforeunload", (e) => {
    if (!busy) return;
    e.preventDefault();
    e.returnValue = "思考尚未结束，离开将中断当前任务。确定离开？";
    return e.returnValue;
  });
}

function initWorkbench() {
  migrateLegacyConversation();
  currentAgent = DEFAULT_AGENT;
  sessionStorage.setItem(LAST_AGENT_KEY, DEFAULT_AGENT);
  conversationId = getAgentConversationId(currentAgent);
  applyAgentHeader(currentAgent);
  restoreAgentChat(currentAgent);
}

function $(id) {
  return document.getElementById(id);
}

function appendUser(text, images, agent) {
  const a = agent || requestAgent();
  pushLog({ type: "user", text: text || "", images: images || [] }, a);
  if (isViewingAgent(a)) appendUserToDom(text, images);
}

function appendAi(text, agent) {
  appendMsg("ai", text, agent);
}

function appendAiWithKnowledgeImages(text, agent) {
  // author:AI_orion 答问展示前按本轮检索图纠偏 Markdown 图链
  const paths = pendingKbImagePaths.slice();
  pendingKbImagePaths = [];
  appendMsg("ai", mergeAnswerWithKbImages(text, paths), agent);
}

function appendMsg(kind, text, agent) {
  const a = agent || requestAgent();
  pushLog({ type: kind, text: text || "" }, a);
  if (isViewingAgent(a)) appendMsgToDom(kind, text);
}

function appendStep(label, text, agent) {
  const a = agent || requestAgent();
  pushLog({ type: "step", label: label || "", text: text || "" }, a);
  if (isViewingAgent(a)) appendStepToDom(label, text);
}

function escapeHtml(s) {
  return String(s)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function renderConfirmCard(confirm, agent) {
  const a = agent || requestAgent();
  if (isViewingAgent(a)) pendingConfirm = confirm;
  pushLog({ type: "confirm", confirm }, a);
  if (!isViewingAgent(a)) return;
  updateCtxPending(confirm.summary || confirm.tool || "写操作");
  showConfirmDock(confirm);
  const s = $("stream");
  if (!s) return;
  const card = buildConfirmCardDom(confirm);
  s.appendChild(card);
  scrollStream();
}

function renderResultCard(ok, summary, tool, agent) {
  const a = agent || requestAgent();
  if (isViewingAgent(a)) pendingConfirm = null;
  pushLog({ type: "result", ok: !!ok, summary: summary || "", tool: tool || "" }, a);
  if (!isViewingAgent(a)) return;
  updateCtxPending("—");
  hideConfirmDock();
  appendResultCardToDom(!!ok, summary, tool);
}

function updateCtxPending(text) {
  const el = $("ctxPending");
  if (el) el.textContent = text;
}

function resetConfirmDockButtons() {
  const dock = $("confirmDock");
  if (!dock) return;
  dock.classList.remove("executing");
  const title = dock.querySelector(".confirm-dock-title");
  if (title) title.textContent = "⚠ 待确认：写操作";
  const btns = dock.querySelector(".btns");
  if (btns) btns.style.display = "";
}

function hideConfirmDock() {
  const dock = $("confirmDock");
  if (dock) {
    dock.classList.remove("show", "executing");
  }
  resetConfirmDockButtons();
}

function showConfirmExecuting(summary) {
  // author:AI_orion /confirm 会等整条链路跑完才返回 SSE，点击后先切到执行中避免确认框像卡住
  const dock = $("confirmDock");
  if (!dock) return;
  const title = dock.querySelector(".confirm-dock-title");
  const summaryEl = $("confirmSummary");
  const tool = $("confirmTool");
  const risk = $("confirmRisk");
  if (title) title.textContent = "⏳ 正在执行写操作";
  if (summaryEl) {
    summaryEl.textContent = summary
      ? `已确认：${summary}`
      : "已收到确认，正在调用浏览器与模型…";
  }
  if (tool) {
    tool.textContent =
      "后台可能继续观察页面并调用模型，通常需 10～60 秒；完成后会自动更新。";
  }
  if (risk) risk.textContent = "executing";
  const btns = dock.querySelector(".btns");
  if (btns) btns.style.display = "none";
  dock.classList.add("show", "executing");
}

function dismissApprovedConfirm(confirmId, summary, agent) {
  const a = agent || requestAgent();
  if (isViewingAgent(a)) pendingConfirm = null;
  removeConfirmFromLog(confirmId, a);
  pushLog({ type: "step", label: "执行中", text: "已确认，正在执行写操作…" }, a);
  if (!isViewingAgent(a)) return;
  updateCtxPending("执行中…");
  document.querySelectorAll("#stream .card.confirm").forEach((el) => {
    if (!confirmId || el.dataset.confirmId === confirmId) el.remove();
  });
  showConfirmExecuting(summary);
  appendStepToDom("执行中", "已确认，正在执行写操作…");
}

function showConfirmDock(confirm) {
  const dock = $("confirmDock");
  if (!dock) return;
  resetConfirmDockButtons();
  const summary = $("confirmSummary");
  const tool = $("confirmTool");
  const risk = $("confirmRisk");
  if (summary) summary.textContent = confirm.summary || "请确认是否执行该写操作";
  if (tool) tool.textContent = confirm.tool ? "工具：" + confirm.tool : "";
  if (risk) risk.textContent = confirm.risk || "write_confirm_required";
  dock.classList.add("show");
  dock.scrollIntoView({ block: "nearest", behavior: "smooth" });
}

function buildConfirmCardDom(confirm) {
  const card = document.createElement("div");
  card.className = "card confirm";
  card.dataset.confirmId = confirm.confirm_id || "";

  const hd = document.createElement("div");
  hd.className = "hd";
  hd.textContent = "⚠ 待确认：写操作";
  card.appendChild(hd);

  const bd = document.createElement("div");
  bd.className = "bd";

  const kv = document.createElement("div");
  kv.className = "kv";
  const lb1 = document.createElement("div");
  lb1.className = "lb";
  lb1.textContent = "摘要";
  const v1 = document.createElement("div");
  v1.textContent = confirm.summary || "";
  const lb2 = document.createElement("div");
  lb2.className = "lb";
  lb2.textContent = "工具";
  const v2 = document.createElement("div");
  v2.textContent = confirm.tool || "";
  kv.appendChild(lb1);
  kv.appendChild(v1);
  kv.appendChild(lb2);
  kv.appendChild(v2);
  bd.appendChild(kv);

  const risk = document.createElement("div");
  risk.className = "risk";
  risk.textContent = confirm.risk || "write_confirm_required";
  bd.appendChild(risk);

  const btns = document.createElement("div");
  btns.className = "btns";
  const approveBtn = document.createElement("button");
  approveBtn.className = "ui-btn ui-btn-primary";
  approveBtn.type = "button";
  approveBtn.textContent = "确认执行";
  approveBtn.addEventListener("click", () => approveConfirm(approveBtn));
  const cancelBtn = document.createElement("button");
  cancelBtn.className = "ui-btn";
  cancelBtn.type = "button";
  cancelBtn.textContent = "取消";
  cancelBtn.addEventListener("click", () => cancelConfirm(cancelBtn));
  btns.appendChild(approveBtn);
  btns.appendChild(cancelBtn);
  bd.appendChild(btns);
  card.appendChild(bd);
  return card;
}

function updateCandidatesFromTool(frame) {
  const box = $("candBox");
  if (!box || !frame.data || !frame.data.items) return;
  const items = frame.data.items;
  if (!Array.isArray(items) || items.length === 0) {
    box.innerHTML = '<div class="empty">无候选</div>';
    return;
  }
  box.innerHTML = items
    .slice(0, 8)
    .map((it) => {
      const name = it.name || it.number || JSON.stringify(it);
      const num = it.number || it.id || "";
      return `<div class="cand"><div><div>${escapeHtml(name)}</div><div class="m">${escapeHtml(String(num))}</div></div><span class="tag">候选</span></div>`;
    })
    .join("");
}

function setAuthNavMode(mode) {
  // author:AI_orion mode: logout | login | none；先按缓存展示，避免闪登录入口
  const navLogin = $("navLogin");
  const navLogout = $("navLogout");
  if (!navLogin || !navLogout) return;
  if (mode === "logout") {
    navLogin.style.display = "none";
    navLogout.style.display = "block";
  } else if (mode === "login") {
    navLogin.style.display = "block";
    navLogout.style.display = "none";
  } else {
    navLogin.style.display = "none";
    navLogout.style.display = "none";
  }
}

function rememberAuthNavMode(mode) {
  try {
    sessionStorage.setItem("aibot_auth_nav", mode);
  } catch (_) {}
}

const STATUS_PILLS_KEY = "aibot_status_pills";

function rememberStatusPills(cache) {
  // author:AI_orion 缓存顶栏连通状态，返回工作台时同步恢复，避免闪「未配」
  try {
    sessionStorage.setItem(STATUS_PILLS_KEY, JSON.stringify(cache || {}));
  } catch (_) {}
}

function clearStatusPillsCache() {
  try {
    sessionStorage.removeItem(STATUS_PILLS_KEY);
  } catch (_) {}
}

function applyCachedStatusPills() {
  try {
    const raw = sessionStorage.getItem(STATUS_PILLS_KEY);
    if (!raw) return;
    const c = JSON.parse(raw);
    if (!c || typeof c !== "object") return;
    setPill("pillLlm", !!c.llm, "LLM");
    setPill("pillPg", !!c.pg, "PostgreSQL", true);
    setPill("pillKnowledge", !!c.knowledge, "知识库", true);
    setPill("pillFtp", !!c.ftp, "FTP", true);
    if (c.who && $("whoAgent")) $("whoAgent").textContent = c.who;
    if (c.build && $("buildVer")) $("buildVer").textContent = c.build;
  } catch (_) {}
}

function applyCachedAuthNav() {
  // author:AI_orion 与 index 内联脚本一致；无缓存时默认退出（门禁下多为已登录）
  try {
    const mode = sessionStorage.getItem("aibot_auth_nav");
    if (mode === "login" || mode === "none" || mode === "logout") {
      setAuthNavMode(mode);
    } else {
      setAuthNavMode("logout");
    }
  } catch (_) {
    setAuthNavMode("logout");
  }
}

async function logoutApp() {
  if (busy) {
    const ok = window.confirm(
      "当前正在思考/执行中。退出登录将中断任务。确定退出？"
    );
    if (!ok) return;
    stopThinking();
  }
  try {
    await fetch("/api/auth/logout", { method: "POST", credentials: "same-origin" });
  } catch (_) {}
  rememberAuthNavMode("login");
  clearStatusPillsCache();
  location.href = "/login.html";
}

async function ensureLoggedIn() {
  // author:AI_orion 防缓存页：门禁开启且无用户时强制回登录
  try {
    const resp = await fetch("/api/auth/me", {
      credentials: "same-origin",
      cache: "no-store",
    });
    const data = await resp.json();
    if (data.auth_enabled && !data.user) {
      location.href = "/login.html";
      return false;
    }
  } catch (_) {}
  return true;
}

function setChangePwdMsg(text, ok) {
  const el = $("changePwdMsg");
  if (!el) return;
  el.textContent = text || "";
  el.className = "msg" + (ok === true ? " ok" : ok === false ? " err" : "");
}

let changePwdTrigger = null;

function openChangePassword() {
  const overlay = $("changePwdOverlay");
  if (!overlay) return;
  ["pwdOld", "pwdNew", "pwdNewConfirm"].forEach((id) => {
    const input = $(id);
    if (input) input.value = "";
  });
  setChangePwdMsg("");
  changePwdTrigger = document.activeElement;
  overlay.hidden = false;
  document.querySelector(".app").inert = true;
  $("logDock").inert = true;
  if ($("shellNav")) $("shellNav").inert = true;
  const first = $("pwdOld");
  if (first) first.focus();
}

function closeChangePassword() {
  const overlay = $("changePwdOverlay");
  if (!overlay || overlay.hidden) return;
  overlay.hidden = true;
  document.querySelector(".app").inert = false;
  $("logDock").inert = false;
  if ($("shellNav")) $("shellNav").inert = false;
  if (changePwdTrigger) changePwdTrigger.focus();
  changePwdTrigger = null;
}

async function submitChangePassword() {
  const oldPwd = ($("pwdOld").value || "").trim();
  const newPwd = $("pwdNew").value || "";
  const confirm = $("pwdNewConfirm").value || "";
  if (!oldPwd || !newPwd) {
    setChangePwdMsg("请填写原密码和新密码", false);
    return;
  }
  if (newPwd !== confirm) {
    setChangePwdMsg("两次输入的新密码不一致", false);
    return;
  }
  if (newPwd.length < 6) {
    setChangePwdMsg("新密码至少 6 位", false);
    return;
  }
  const btn = $("changePwdSubmit");
  if (btn) btn.disabled = true;
  setChangePwdMsg("保存中…");
  try {
    const resp = await fetch("/api/auth/change-password", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        old_password: oldPwd,
        new_password: newPwd,
        new_password_confirm: confirm,
      }),
    });
    const data = await resp.json();
    if (!resp.ok) {
      throw new Error(parseHttpError(JSON.stringify(data) || "", resp.statusText));
    }
    setChangePwdMsg("密码已修改", true);
    setTimeout(closeChangePassword, 900);
  } catch (e) {
    setChangePwdMsg(e.message || String(e), false);
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function loadStatus() {
  try {
    // author:AI_orion 不再先串行 /api/auth/me；status 已含 auth，少一次 PG 会话查询
    const resp = await fetch("/api/status", { credentials: "same-origin" });
    if (resp.status === 401) {
      clearStatusPillsCache();
      location.href = "/login.html";
      return;
    }
    const st = await resp.json();
    const llmOk = !!(st.llm && st.llm.ok);
    const pgOk = !!(st.postgres && st.postgres.ok);
    const kbOkPill = !!(st.knowledge && st.knowledge.ok);
    const ftpOk = !!(st.ftp && st.ftp.ok);
    setPill("pillLlm", llmOk, "LLM");
    setPill("pillPg", pgOk, "PostgreSQL", true);
    setPill("pillKnowledge", kbOkPill, "知识库", true);
    setPill("pillFtp", ftpOk, "FTP", true);
    const authUser = st.auth && st.auth.user;
    if (st.auth && st.auth.enabled && !authUser) {
      clearStatusPillsCache();
      location.href = "/login.html";
      return;
    }
    const user =
      (authUser && (authUser.display_name || authUser.username)) ||
      (st.agent_user && st.agent_user.username) ||
      "local";
    const schemaHint =
      st.postgres && st.postgres.schema ? " · schema " + st.postgres.schema : "";
    const whoText =
      "登录用户：" +
      user +
      (authUser && authUser.is_admin ? "（超管）" : "") +
      schemaHint;
    $("whoAgent").textContent = whoText;
    const navLogin = $("navLogin");
    const navLogout = $("navLogout");
    const navSettings = $("navSettings");
    const navPucVersion = $("navPucVersion");
    // author:AI_orion 设置仅超管；门禁关闭时本地开发仍显示
    const showAdminNav =
      !(st.auth && st.auth.enabled) || !!(authUser && authUser.is_admin);
    if (navSettings) {
      navSettings.style.display = showAdminNav ? "block" : "none";
    }
    // author:AI_orion PUC版本巡检：登录后默认显示；仅确认未登录时隐藏
    if (navPucVersion) {
      const hidePuc = !!(st.auth && st.auth.enabled && !authUser);
      navPucVersion.style.display = hidePuc ? "none" : "block";
    }
    if (navLogin && navLogout) {
      let mode = "none";
      if (st.auth && st.auth.enabled && authUser) mode = "logout";
      else if (st.auth && st.auth.enabled) mode = "login";
      setAuthNavMode(mode);
      rememberAuthNavMode(mode);
    }
    const navChangePwd = $("navChangePwd");
    if (navChangePwd) {
      navChangePwd.style.display =
        st.auth && st.auth.enabled && authUser ? "block" : "none";
    }
    if (st.build_label && $("buildVer")) {
      $("buildVer").textContent = st.build_label;
    }
    rememberStatusPills({
      llm: llmOk,
      pg: pgOk,
      knowledge: kbOkPill,
      ftp: ftpOk,
      who: whoText,
      build: st.build_label || ($("buildVer") && $("buildVer").textContent) || "",
    });
    const kbOk = kbOkPill;
    const ctxKb = $("ctxKnowledge");
    if (ctxKb) ctxKb.textContent = kbOk ? "已就绪" : "未就绪";
    if (meta.chat) {
      meta.chat.s = kbOk
        ? "知识库已就绪 · 可检索已入库手册"
        : "请先在设置中配置 PostgreSQL / 知识库，并在知识库页上传文档";
    }
    const active = meta[currentAgent] || meta.chat;
    if (active) {
      $("agentTitle").textContent = active.t;
      $("agentSub").textContent = active.s;
    }
    const banner = $("banner");
    if (banner && st.llm && !st.llm.ok) {
      const prefix = st.build && st.build.build_id ? `[${st.build.build_id}] ` : "";
      banner.textContent =
        prefix +
        "大模型未正确配置：请打开设置页填写 llm.api_key 后重启 puc-aibot";
    }
  } catch (e) {
    $("banner").textContent = "无法连接本地服务，请确认 puc-aibot 已启动";
  }
}

function parseHttpError(text, statusText) {
  if (!text) return statusText || "未知错误";
  try {
    const j = JSON.parse(text);
    if (j.detail) return typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail);
  } catch (_) {
    /* not json */
  }
  if (text.indexOf("Internal Server Error") >= 0) {
    return "服务内部错误，请检查 config.toml 中的 llm.api_key 与服务日志";
  }
  return text.length > 200 ? text.slice(0, 200) + "…" : text;
}

function setPill(id, ok, label, invertOptional) {
  const el = $(id);
  if (!el) return;
  const cls = ok ? "ok" : invertOptional ? "off" : "warn";
  const text = ok ? label : label + " 未配";
  // author:AI_orion 整块重写，避免 lastChild 文本节点在缓存恢复后结构漂移
  el.innerHTML = '<span class="dot ' + cls + '"></span>' + text;
}

async function consumeSse(url, body, onFrame, agent, signal) {
  const forAgent = agent || requestAgent();
  const resp = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    signal: signal || undefined,
    credentials: "same-origin",
  });
  if (!resp.ok) {
    const err = await resp.text();
    throw new Error(parseHttpError(err, resp.statusText));
  }
  const reader = resp.body.getReader();
  const decoder = new TextDecoder();
  let buf = "";
  while (true) {
    if (signal && signal.aborted) {
      try {
        await reader.cancel();
      } catch (_) {
        /* ignore */
      }
      const err = new Error("aborted");
      err.name = "AbortError";
      throw err;
    }
    const { done, value } = await reader.read();
    if (done) break;
    buf += decoder.decode(value, { stream: true });
    let idx;
    while ((idx = buf.indexOf("\n\n")) >= 0) {
      const block = buf.slice(0, idx);
      buf = buf.slice(idx + 2);
      const lines = block.split("\n");
      let event = "message";
      let data = "";
      for (const line of lines) {
        if (line.startsWith("event:")) event = line.slice(6).trim();
        if (line.startsWith("data:")) data = line.slice(5).trim();
      }
      if (data) {
        let frame;
        try {
          frame = JSON.parse(data);
        } catch (_) {
          frame = { raw: data };
        }
        frame.event = frame.event || event;
        // author:AI_orion 会话 id 绑到发起请求的助手，禁止写到当前切走的助手
        if (frame.conversation_id) setAgentConversationId(forAgent, frame.conversation_id);
        onFrame(frame);
      }
    }
  }
}

function handleFrame(frame, agent) {
  const forAgent = agent || requestAgent();
  const ev = frame.event;
  if (ev === "thinking") {
    appendThinkingLine(frame.text || "", forAgent);
    return;
  }
  if (ev === "tool") {
    // author:AI_orion 工具过程只进临时思考区，结束后清空；不入 chat log
    const line = `${frame.name || "tool"} · ${frame.summary || ""}`;
    appendThinkingLine(line, forAgent);
    if (frame.name === "search_knowledge") {
      queueKnowledgeImages(collectKnowledgeImagePaths(frame));
    }
    if (frame.name && frame.name.startsWith("search_") && isViewingAgent(forAgent)) {
      updateCandidatesFromTool(frame);
    }
    return;
  }
  if (ev === "confirm_request") {
    clearThinkingPanel(forAgent);
    appendAi(
      "⚠ 写操作需确认：请点击下方「确认执行」按钮，或在输入框回复「确认」。仅发新指令不会自动填表。",
      forAgent
    );
    renderConfirmCard(frame, forAgent);
    return;
  }
  if (ev === "result") {
    renderResultCard(!!frame.ok, frame.summary || (frame.ok ? "成功" : "失败"), frame.tool, forAgent);
    return;
  }
  if (ev === "cancelled") {
    clearThinkingPanel(forAgent);
    appendStep("已取消", frame.tool || "写操作", forAgent);
    if (isViewingAgent(forAgent)) {
      pendingConfirm = null;
      updateCtxPending("—");
      hideConfirmDock();
    }
    return;
  }
  if (ev === "error") {
    clearThinkingPanel(forAgent);
    appendAi("⚠ " + (frame.message || "未知错误"), forAgent);
    return;
  }
  if (ev === "message") {
    clearThinkingPanel(forAgent);
    if (frame.answer) appendAiWithKnowledgeImages(frame.answer, forAgent);
    return;
  }
  if (ev === "done") {
    clearThinkingPanel(forAgent);
    return;
  }
}

function isApproveText(text) {
  const t = String(text || "").trim();
  if (!t) return false;
  return /^(确认|同意|执行|确认执行|ok|yes|approve)([，,].*)?$/i.test(t);
}

function isCancelText(text) {
  const t = String(text || "").trim();
  return /^(取消|不要|否|no|cancel)([，,].*)?$/i.test(t);
}

function renderAttachBar() {
  const bar = $("attachBar");
  if (!bar) return;
  bar.innerHTML = "";
  attachedImages.forEach((url, i) => {
    const chip = document.createElement("div");
    chip.className = "thumb";
    const img = document.createElement("img");
    img.src = url;
    img.alt = "待发送的图片 " + (i + 1);
    const rm = document.createElement("button");
    rm.type = "button";
    rm.className = "rm";
    rm.textContent = "×";
    rm.title = "移除";
    rm.setAttribute("aria-label", "移除图片 " + (i + 1));
    rm.addEventListener("click", () => {
      attachedImages.splice(i, 1);
      renderAttachBar();
    });
    chip.appendChild(img);
    chip.appendChild(rm);
    bar.appendChild(chip);
  });
}

function fileToDataUrl(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = reject;
    reader.readAsDataURL(file);
  });
}

async function addImageFiles(files) {
  for (const file of files) {
    if (!file || !file.type || file.type.indexOf("image/") !== 0) continue;
    if (attachedImages.length >= MAX_ATTACH) {
      appendAi(`最多一次附带 ${MAX_ATTACH} 张图片，其余已忽略。`);
      break;
    }
    try {
      const url = await fileToDataUrl(file);
      if (typeof url === "string" && url.indexOf("data:image/") === 0) {
        attachedImages.push(url);
      }
    } catch (_) {
      /* skip unreadable file */
    }
  }
  renderAttachBar();
}

async function sendMessage() {
  if (busy) return;
  const ta = $("composerInput");
  const text = (ta.value || "").trim();
  const images = attachedImages.slice();
  if (!text && images.length === 0) return;
  const agent = currentAgent;
  const m = meta[agent];
  if (!m || !m.ready) {
    appendUser(text, images, agent);
    ta.value = "";
    attachedImages = [];
    renderAttachBar();
    appendAi("该助手尚未实现，请切换到已启用的助手。", agent);
    return;
  }
  // author:AI_orion 写操作停在确认卡片时，聊天里说「确认」须走 /confirm，否则会开新轮且不填表
  if (pendingConfirm) {
    ta.value = "";
    attachedImages = [];
    renderAttachBar();
    appendUser(text, null, agent);
    if (isApproveText(text)) {
      await approveConfirm(null);
      return;
    }
    if (isCancelText(text)) {
      await cancelConfirm(null);
      return;
    }
    appendAi(
      "当前有待确认的写操作（如登录填表）。请先点底部或卡片上的「确认执行」，或回复「确认」/「取消」。",
      agent
    );
    return;
  }
  setBusy(true);
  streamUserStopped = false;
  streamAbort = new AbortController();
  activeRequestAgent = agent;
  pendingKbImagePaths = [];
  appendUser(text, images, agent);
  ta.value = "";
  attachedImages = [];
  renderAttachBar();
  try {
    const payload = { message: text };
    if (images.length) payload.images = images;
    await consumeSse(
      "/chat/stream",
      agentPayload(payload, agent),
      (frame) => handleFrame(frame, agent),
      agent,
      streamAbort.signal
    );
  } catch (e) {
    if (streamUserStopped || (e && e.name === "AbortError")) {
      clearThinkingPanel(agent);
      appendAi("已手动中断思考。", agent);
    } else {
      appendAi("请求失败：" + e.message, agent);
    }
  } finally {
    if (activeRequestAgent === agent) activeRequestAgent = null;
    streamAbort = null;
    streamUserStopped = false;
    setBusy(false);
  }
}

async function approveConfirm(btn) {
  if (busy || !pendingConfirm) return;
  const agent = currentAgent;
  setBusy(true);
  streamUserStopped = false;
  streamAbort = new AbortController();
  activeRequestAgent = agent;
  if (btn) btn.disabled = true;
  const dockApprove = $("confirmApproveBtn");
  const dockCancel = $("confirmCancelBtn");
  if (dockApprove) dockApprove.disabled = true;
  if (dockCancel) dockCancel.disabled = true;
  const approvedId = pendingConfirm.confirm_id || "";
  const approvedSummary = pendingConfirm.summary || "";
  dismissApprovedConfirm(approvedId, approvedSummary, agent);
  let followUpConfirm = false;
  try {
    await consumeSse(
      "/confirm",
      agentPayload({ approve: true }, agent),
      (frame) => {
        // author:AI_orion 同一次 /confirm 可能连续执行到下一步待确认，勿误删新卡片
        if (frame.event === "confirm_request" && frame.confirm_id && frame.confirm_id !== approvedId) {
          followUpConfirm = true;
        }
        handleFrame(frame, agent);
      },
      agent,
      streamAbort.signal
    );
    if (!followUpConfirm && isViewingAgent(agent)) {
      hideConfirmDock();
    }
  } catch (e) {
    if (streamUserStopped || (e && e.name === "AbortError")) {
      clearThinkingPanel(agent);
      appendAi("已手动中断思考。", agent);
      if (isViewingAgent(agent)) hideConfirmDock();
    } else {
      if (isViewingAgent(agent)) hideConfirmDock();
      appendAi("确认失败：" + e.message, agent);
    }
  } finally {
    if (activeRequestAgent === agent) activeRequestAgent = null;
    streamAbort = null;
    streamUserStopped = false;
    setBusy(false);
    if (dockApprove) dockApprove.disabled = false;
    if (dockCancel) dockCancel.disabled = false;
  }
}

async function cancelConfirm(btn) {
  if (busy || !pendingConfirm) return;
  const agent = currentAgent;
  setBusy(true);
  streamUserStopped = false;
  streamAbort = new AbortController();
  activeRequestAgent = agent;
  if (btn) btn.disabled = true;
  const dockApprove = $("confirmApproveBtn");
  const dockCancel = $("confirmCancelBtn");
  if (dockApprove) dockApprove.disabled = true;
  if (dockCancel) dockCancel.disabled = true;
  try {
    await consumeSse(
      "/confirm",
      agentPayload({ approve: false }, agent),
      (frame) => handleFrame(frame, agent),
      agent,
      streamAbort.signal
    );
    if (isViewingAgent(agent)) {
      hideConfirmDock();
      if (btn && btn.closest) {
        const card = btn.closest(".card");
        if (card) card.remove();
      }
      document.querySelectorAll("#stream .card.confirm").forEach((el) => el.remove());
    }
    removeConfirmFromLog(null, agent);
  } catch (e) {
    if (streamUserStopped || (e && e.name === "AbortError")) {
      clearThinkingPanel(agent);
      appendAi("已手动中断思考。", agent);
    } else {
      appendAi("取消失败：" + e.message, agent);
    }
  } finally {
    if (activeRequestAgent === agent) activeRequestAgent = null;
    streamAbort = null;
    streamUserStopped = false;
    setBusy(false);
    if (dockApprove) dockApprove.disabled = false;
    if (dockCancel) dockCancel.disabled = false;
  }
}

// author:AI_orion 底部运行日志面板：订阅 /api/logs/stream（含原控制台 HTTP 行）
function appendLogLine(line) {
  const view = $("logView");
  if (!view || !line) return;
  const row = document.createElement("div");
  const upper = String(line).toUpperCase();
  if (upper.indexOf(" ERROR") >= 0 || upper.indexOf("ERROR ") === 0) row.className = "err";
  else if (upper.indexOf(" WARNING") >= 0 || upper.indexOf("WARN ") >= 0) row.className = "warn";
  row.textContent = line;
  view.appendChild(row);
  const body = view.parentElement;
  if (body) body.scrollTop = body.scrollHeight;
  while (view.childNodes.length > 2000) view.removeChild(view.firstChild);
}

function setLogDockCollapsed(collapsed) {
  const dock = $("logDock");
  const btn = $("logToggleBtn");
  if (!dock) return;
  dock.classList.toggle("collapsed", !!collapsed);
  if (btn) {
    btn.textContent = collapsed ? "展开" : "收起";
    btn.setAttribute("aria-expanded", String(!collapsed));
  }
}

function bindLogPanel() {
  const dock = $("logDock");
  if (!dock) return;
  // author:AI_orion 默认收起，避免启动时占满底部
  setLogDockCollapsed(true);
  const head = $("logDockHead");
  const toggle = $("logToggleBtn");
  const clearBtn = $("logClearBtn");
  if (head) {
    head.addEventListener("click", (e) => {
      if (e.target && e.target.closest && e.target.closest(".log-dock-actions")) return;
      setLogDockCollapsed(!dock.classList.contains("collapsed"));
    });
  }
  if (toggle) {
    toggle.addEventListener("click", () => {
      setLogDockCollapsed(!dock.classList.contains("collapsed"));
    });
  }
  if (clearBtn) {
    clearBtn.addEventListener("click", () => {
      const view = $("logView");
      if (view) view.textContent = "";
    });
  }
  let es = null;
  const connect = () => {
    if (es) {
      try { es.close(); } catch (_) {}
    }
    es = new EventSource("/api/logs/stream");
    es.onmessage = (ev) => {
      try {
        const data = JSON.parse(ev.data || "{}");
        if (data.line) appendLogLine(data.line);
      } catch (_) {}
    };
    es.onerror = () => {
      try { es.close(); } catch (_) {}
      // author:AI_orion 未登录时 EventSource 会 401 后每 2s 空转；只在仍有会话（或门禁关闭）时重连
      fetch("/api/auth/me", { credentials: "same-origin", cache: "no-store" })
        .then((r) => r.json())
        .then((data) => {
          if (data && (data.user || data.auth_enabled === false)) {
            setTimeout(connect, 2000);
          }
        })
        .catch(() => {
          setTimeout(connect, 8000);
        });
    };
  };
  // author:AI_orion 推迟订阅日志流，避免回主界面首屏被历史日志拖慢
  setTimeout(connect, 0);
}

function bindUi() {
  applyCachedAuthNav();
  applyCachedStatusPills();
  initWorkbench();
  bindLogPanel();
  bindNavKeepStream();
  setBusy(false);
  $("sendBtn").addEventListener("click", sendMessage);
  const stopBtn = $("stopBtn");
  if (stopBtn) stopBtn.addEventListener("click", stopThinking);
  const ta = $("composerInput");
  ta.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      sendMessage();
    }
  });
  const attachBtn = $("attachBtn");
  const imageInput = $("imageInput");
  if (attachBtn && imageInput) {
    attachBtn.addEventListener("click", () => imageInput.click());
    imageInput.addEventListener("change", async () => {
      await addImageFiles(Array.from(imageInput.files || []));
      imageInput.value = "";
    });
  }
  // author:AI_orion 支持直接把截图粘贴进输入框
  ta.addEventListener("paste", (e) => {
    const items = (e.clipboardData && e.clipboardData.items) || [];
    const files = [];
    for (const it of items) {
      if (it.kind === "file" && it.type.indexOf("image/") === 0) {
        const f = it.getAsFile();
        if (f) files.push(f);
      }
    }
    if (files.length) {
      e.preventDefault();
      addImageFiles(files);
    }
  });
  const approveBtn = $("confirmApproveBtn");
  const cancelBtn = $("confirmCancelBtn");
  if (approveBtn) approveBtn.addEventListener("click", () => approveConfirm(approveBtn));
  if (cancelBtn) cancelBtn.addEventListener("click", () => cancelConfirm(cancelBtn));
  // author:AI_orion 修改密码弹窗
  const changePwdSubmit = $("changePwdSubmit");
  $("changePwdOverlay").addEventListener("keydown", (e) => {
    if (e.key === "Escape") closeChangePassword();
  });
  if (changePwdSubmit) {
    changePwdSubmit.addEventListener("click", submitChangePassword);
  }
  ["pwdOld", "pwdNew", "pwdNewConfirm"].forEach((id) => {
    const el = $(id);
    if (el) {
      el.addEventListener("keydown", (e) => {
        if (e.key === "Enter") submitChangePassword();
      });
    }
  });
  document.querySelectorAll(".pwd-modal .pw-toggle").forEach((btn) => {
    btn.addEventListener("click", () => {
      const id = btn.getAttribute("data-target");
      const input = $(id);
      if (!input) return;
      const show = input.type === "password";
      input.type = show ? "text" : "password";
      btn.textContent = show ? "隐藏" : "显示";
    });
  });
  window.openChangePassword = openChangePassword;
  window.closeChangePassword = closeChangePassword;
  window.approveConfirm = approveConfirm;
  window.cancelConfirm = cancelConfirm;
  window.stopThinking = stopThinking;
  window.pickAgent = pickAgent;
  window.newSession = newSession;
  ensureLoggedIn().then(function (ok) {
    if (ok) loadStatus();
  });
}

document.addEventListener("DOMContentLoaded", bindUi);
