// author:AI_orion 个人小记 / Bot 小记页

function $(id) {
  return document.getElementById(id);
}

function escapeHtml(s) {
  return String(s)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function apiDetail(data, fallback) {
  const d = data && data.detail;
  if (typeof d === "string") return d;
  if (Array.isArray(d)) {
    return d
      .map((x) => (typeof x === "string" ? x : x.msg || JSON.stringify(x)))
      .join("；");
  }
  if (d != null) return JSON.stringify(d);
  return fallback || "请求失败";
}

function fmtTime(iso) {
  if (!iso) return "";
  try {
    return new Date(iso).toLocaleString();
  } catch (_) {
    return iso;
  }
}

function setTextMsg(el, text, ok) {
  if (!el) return;
  el.textContent = text || "";
  el.className = "msg" + (ok === true ? " ok" : ok === false ? " err" : "");
}

let me = null;
let personalItems = [];
let selectedPersonal = new Set();
let botItems = [];
let currentBotId = null;
let mdReady = false;

function renderMarkdown(raw) {
  const text = String(raw || "");
  if (!text.trim()) return '<div class="empty">预览区</div>';
  try {
    if (typeof marked !== "undefined") {
      if (!mdReady && typeof marked.setOptions === "function") {
        marked.setOptions({ breaks: true, gfm: true });
        mdReady = true;
      }
      const html = marked.parse(text);
      if (typeof DOMPurify !== "undefined") {
        return DOMPurify.sanitize(html);
      }
      return html;
    }
  } catch (_) {}
  return "<pre>" + escapeHtml(text) + "</pre>";
}

async function loadMe() {
  const resp = await fetch("/api/auth/me", { credentials: "same-origin" });
  const data = await resp.json();
  if (data.auth_enabled && !data.user) {
    location.href = "/login.html";
    return null;
  }
  const u = data.user;
  me = u;
  if (u) {
    $("who").textContent =
      (u.display_name || u.username) + (u.is_admin ? "（超管）" : "");
  }
  const showAdmin = !data.auth_enabled || !!(u && u.is_admin);
  const navSettings = $("navSettings");
  if (navSettings) navSettings.style.display = showAdmin ? "" : "none";
  const navPucVersion = $("navPucVersion");
  if (navPucVersion) {
    navPucVersion.style.display = data.auth_enabled && !u ? "none" : "";
  }
  return u;
}

function switchTab(name) {
  document.querySelectorAll(".tab").forEach((el) => {
    el.classList.toggle("active", el.dataset.tab === name);
  });
  $("panelPersonal").classList.toggle("active", name === "personal");
  $("panelBot").classList.toggle("active", name === "bot");
  if (name === "bot") loadBotList();
}

function updateMergeBtn() {
  $("pMergeBtn").disabled = selectedPersonal.size === 0;
}

async function loadPersonalList() {
  const owner = ($("pFilterOwner").value || "").trim();
  const q = ($("pFilterQ").value || "").trim();
  const merge_status = $("pFilterStatus").value || "";
  const qs = new URLSearchParams();
  if (owner) qs.set("owner", owner);
  if (q) qs.set("q", q);
  if (merge_status) qs.set("merge_status", merge_status);
  setTextMsg($("pListMsg"), "加载中…");
  const resp = await fetch("/api/notes/personal?" + qs.toString(), {
    credentials: "same-origin",
  });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    setTextMsg($("pListMsg"), apiDetail(data, "加载失败"), false);
    return;
  }
  personalItems = data.items || [];
  selectedPersonal = new Set(
    [...selectedPersonal].filter((id) => personalItems.some((x) => x.id === id))
  );
  updateMergeBtn();
  renderPersonalList();
  setTextMsg($("pListMsg"), "共 " + personalItems.length + " 条", true);
}

function renderPersonalList() {
  const box = $("pList");
  if (!personalItems.length) {
    box.innerHTML = '<div class="empty">暂无小记</div>';
    return;
  }
  box.innerHTML = personalItems
    .map((it) => {
      const merged = it.merge_status === "merged";
      const tag = merged
        ? '<span class="tag merged">已合并</span>'
        : '<span class="tag open">未合并</span>';
      const checked = selectedPersonal.has(it.id) ? " checked" : "";
      const editBox = it.can_edit
        ? `<div class="edit-box">
            <input type="text" class="edit-title" value="${escapeHtml(it.title || "")}" placeholder="标题（可选）" style="margin-bottom:8px" />
            <textarea class="edit-content">${escapeHtml(it.content || "")}</textarea>
            <div class="resize-hint">可拖动右下角调整编辑框高度</div>
            <div class="actions">
              <button class="btn primary" type="button" data-act="save" data-id="${it.id}">保存</button>
              <button class="btn" type="button" data-act="cancel" data-id="${it.id}">取消</button>
            </div>
          </div>`
        : "";
      const actions = [];
      actions.push(
        `<label class="chk"><input type="checkbox" data-sel="${it.id}"${checked}/> 选择</label>`
      );
      if (it.can_edit) {
        actions.push(
          `<button class="btn" type="button" data-act="edit" data-id="${it.id}">编辑</button>`
        );
      }
      if (it.can_delete) {
        actions.push(
          `<button class="btn danger" type="button" data-act="del" data-id="${it.id}">删除</button>`
        );
      }
      return `<div class="item" data-id="${it.id}" id="pitem-${it.id}">
        <div class="meta">
          <span>${escapeHtml(it.owner_display_name || it.owner_username || "")}</span>
          <span>${fmtTime(it.updated_at)}</span>
          ${tag}
          ${
            merged && it.merged_bot_note_id
              ? `<span>→ Bot #${it.merged_bot_note_id}</span>`
              : ""
          }
        </div>
        ${it.title ? `<div class="title">${escapeHtml(it.title)}</div>` : ""}
        <div class="content">${escapeHtml(it.content || "")}</div>
        ${editBox}
        <div class="actions actions-view">${actions.join("")}</div>
      </div>`;
    })
    .join("");
}

async function createPersonal() {
  const title = ($("pTitle").value || "").trim();
  const content = ($("pContent").value || "").trim();
  setTextMsg($("pMsg"), "保存中…");
  const resp = await fetch("/api/notes/personal", {
    method: "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ title, content }),
  });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    setTextMsg($("pMsg"), apiDetail(data, "保存失败"), false);
    return;
  }
  $("pTitle").value = "";
  $("pContent").value = "";
  setTextMsg($("pMsg"), "已保存", true);
  await loadPersonalList();
}

async function savePersonal(id, card) {
  const title = (card.querySelector(".edit-title").value || "").trim();
  const content = (card.querySelector(".edit-content").value || "").trim();
  const resp = await fetch("/api/notes/personal/" + id, {
    method: "PATCH",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ title, content }),
  });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    setTextMsg($("pListMsg"), apiDetail(data, "保存失败"), false);
    return;
  }
  await loadPersonalList();
  // author:AI_orion 已合并小记会回写 Bot，并在已入库时自动重传知识库
  const sync = data.sync || {};
  const synced = sync.synced_bot_ids || [];
  const legacy = sync.skipped_legacy_bot_ids || [];
  const kb = data.kb_reuploads || [];
  const kbOk = kb.filter((x) => x && x.ok).length;
  const kbFail = kb.filter((x) => x && !x.ok).length;
  const parts = [];
  if (synced.length) parts.push("已同步 Bot #" + synced.join(", #"));
  if (kbOk) parts.push("知识库重传 " + kbOk + " 篇");
  if (kbFail) parts.push("知识库重传失败 " + kbFail + " 篇");
  if (legacy.length) {
    parts.push(
      "旧合并块无法自动同步（Bot #" +
        legacy.join(", #") +
        "），请重新合并一次"
    );
  }
  setTextMsg(
    $("pListMsg"),
    parts.length ? "已保存；" + parts.join("；") : "已保存",
    kbFail ? false : true
  );
}

async function deletePersonal(id) {
  if (!confirm("确认删除这条个人小记？")) return;
  const resp = await fetch("/api/notes/personal/" + id, {
    method: "DELETE",
    credentials: "same-origin",
  });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    setTextMsg($("pListMsg"), apiDetail(data, "删除失败"), false);
    return;
  }
  selectedPersonal.delete(id);
  await loadPersonalList();
}

async function loadBotList(selectId) {
  const resp = await fetch("/api/notes/bot", { credentials: "same-origin" });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    $("bList").innerHTML =
      '<div class="empty">' + escapeHtml(apiDetail(data, "加载失败")) + "</div>";
    return;
  }
  botItems = data.items || [];
  renderBotList();
  const want = selectId != null ? selectId : currentBotId;
  if (want && botItems.some((x) => x.id === want)) {
    await selectBot(want);
  } else if (botItems.length) {
    await selectBot(botItems[0].id);
  } else {
    currentBotId = null;
    fillBotEditor(null);
  }
}

function renderBotList() {
  const box = $("bList");
  if (!botItems.length) {
    box.innerHTML = '<div class="empty">暂无 Bot 小记</div>';
    return;
  }
  box.innerHTML = botItems
    .map((it) => {
      const active = it.id === currentBotId ? " active" : "";
      const locked = it.locked
        ? '<span class="tag open" style="margin-left:6px">固定</span>'
        : "";
      return `<div class="bot-row${active}" data-id="${it.id}">
        <div class="t">${escapeHtml(it.title || "未命名")}${locked}</div>
        <div class="m">${escapeHtml(it.updated_by_display_name || "")} · ${fmtTime(
        it.updated_at
      )}${it.kb_doc_id ? " · 已入库" : ""}${
        it.locked ? " · 不可删除" : ""
      }</div>
      </div>`;
    })
    .join("");
}

function fillBotEditor(it) {
  const enabled = !!it;
  $("bTitle").disabled = !enabled;
  $("bContent").disabled = !enabled;
  $("bSaveBtn").disabled = !enabled;
  $("bUploadBtn").disabled = !enabled;
  $("bDeleteBtn").disabled = !enabled || !(it && it.can_delete);
  $("bDeleteBtn").title = it && it.locked ? "系统固定小记不可删除" : "";
  if (!it) {
    $("bEditorTitle").textContent = "选择或新建 Bot 小记";
    $("bTitle").value = "";
    $("bTitle").readOnly = false;
    $("bContent").value = "";
    $("bPreview").innerHTML = '<div class="empty">预览区</div>';
    $("bChapters").innerHTML = "";
    return;
  }
  $("bEditorTitle").textContent =
    "编辑 · #" + it.id + (it.locked ? "（固定 · lab_gateway）" : "");
  $("bTitle").value = it.title || "";
  $("bTitle").readOnly = !!it.locked;
  $("bContent").value = it.content_md || "";
  refreshBotPreview();
}

function refreshBotPreview() {
  const md = $("bContent").value || "";
  $("bPreview").innerHTML = renderMarkdown(md);
  const chapters = [];
  (md.split("\n") || []).forEach((line) => {
    const m = /^##\s+(.+?)\s*$/.exec(line);
    if (m && m[1].trim()) chapters.push(m[1].trim());
  });
  $("bChapters").innerHTML = chapters.length
    ? chapters.map((c) => `<span class="chip">${escapeHtml(c)}</span>`).join("")
    : '<span class="empty">尚无 ## 章节</span>';
}

async function selectBot(id) {
  currentBotId = id;
  renderBotList();
  const resp = await fetch("/api/notes/bot/" + id, { credentials: "same-origin" });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    setTextMsg($("bMsg"), apiDetail(data, "加载失败"), false);
    return;
  }
  fillBotEditor(data.item);
  setTextMsg($("bMsg"), "");
}

function openCreateBotModal() {
  // author:AI_orion 用页面内弹层代替浏览器原生 prompt
  $("createBotTitle").value = "共享知识";
  setTextMsg($("createBotMsg"), "");
  $("createBotModal").classList.add("show");
  setTimeout(() => {
    const el = $("createBotTitle");
    if (el) {
      el.focus();
      el.select();
    }
  }, 0);
}

async function confirmCreateBot() {
  const title = ($("createBotTitle").value || "").trim() || "共享知识";
  setTextMsg($("createBotMsg"), "创建中…");
  const resp = await fetch("/api/notes/bot", {
    method: "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ title }),
  });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    setTextMsg($("createBotMsg"), apiDetail(data, "创建失败"), false);
    return;
  }
  $("createBotModal").classList.remove("show");
  await loadBotList(data.item && data.item.id);
  setTextMsg($("bMsg"), "已创建", true);
}

async function saveBot() {
  if (!currentBotId) return;
  const resp = await fetch("/api/notes/bot/" + currentBotId, {
    method: "PATCH",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      title: ($("bTitle").value || "").trim(),
      content_md: $("bContent").value || "",
    }),
  });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    setTextMsg($("bMsg"), apiDetail(data, "保存失败"), false);
    return;
  }
  await loadBotList(currentBotId);
  setTextMsg($("bMsg"), "已保存", true);
}

async function deleteBot() {
  if (!currentBotId) return;
  if (!confirm("确认删除这篇 Bot 小记？")) return;
  const resp = await fetch("/api/notes/bot/" + currentBotId, {
    method: "DELETE",
    credentials: "same-origin",
  });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    setTextMsg($("bMsg"), apiDetail(data, "删除失败"), false);
    return;
  }
  currentBotId = null;
  await loadBotList();
  setTextMsg($("bMsg"), "已删除", true);
}

async function openMergeModal() {
  if (!selectedPersonal.size) return;
  setTextMsg($("mergeMsg"), "");
  if (!botItems.length) {
    const resp = await fetch("/api/notes/bot", { credentials: "same-origin" });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      setTextMsg($("pListMsg"), apiDetail(data, "加载 Bot 小记失败"), false);
      return;
    }
    botItems = data.items || [];
  }
  const sel = $("mergeBotSelect");
  sel.innerHTML = botItems
    .map(
      (it) =>
        `<option value="${it.id}">${escapeHtml(it.title || "#" + it.id)}</option>`
    )
    .join("");
  if (!botItems.length) {
    sel.innerHTML = '<option value="">暂无 Bot 小记，请先创建</option>';
    $("mergeChapterSelect").innerHTML = "";
    $("mergeModal").classList.add("show");
    return;
  }
  await refreshMergeChapters();
  $("mergeModal").classList.add("show");
}

async function refreshMergeChapters() {
  const botId = Number($("mergeBotSelect").value || 0);
  const chapSel = $("mergeChapterSelect");
  if (!botId) {
    chapSel.innerHTML = "";
    return;
  }
  const resp = await fetch("/api/notes/bot/" + botId, { credentials: "same-origin" });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    chapSel.innerHTML = "";
    setTextMsg($("mergeMsg"), apiDetail(data, "加载章节失败"), false);
    return;
  }
  const chapters = (data.item && data.item.chapters) || [];
  chapSel.innerHTML = chapters
    .map((c) => `<option value="${escapeHtml(c)}">${escapeHtml(c)}</option>`)
    .join("");
  if (!chapters.length) {
    setTextMsg($("mergeMsg"), "该 Bot 小记没有 ## 章节", false);
  } else {
    setTextMsg($("mergeMsg"), "");
  }
}

async function confirmMerge() {
  const botId = Number($("mergeBotSelect").value || 0);
  const chapter = $("mergeChapterSelect").value || "";
  if (!botId || !chapter) {
    setTextMsg($("mergeMsg"), "请选择 Bot 小记与章节", false);
    return;
  }
  setTextMsg($("mergeMsg"), "合并中…");
  const resp = await fetch("/api/notes/bot/" + botId + "/merge", {
    method: "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      personal_note_ids: [...selectedPersonal],
      chapter,
    }),
  });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    setTextMsg($("mergeMsg"), apiDetail(data, "合并失败"), false);
    return;
  }
  $("mergeModal").classList.remove("show");
  selectedPersonal.clear();
  await loadPersonalList();
  setTextMsg(
    $("pListMsg"),
    "已合并 " + (data.merged_count || 0) + " 条到「" + chapter + "」",
    true
  );
}

function openUploadModal() {
  if (!currentBotId) return;
  $("uploadPurpose").value = "";
  setTextMsg($("uploadMsg"), "");
  $("uploadModal").classList.add("show");
}

async function confirmUpload() {
  if (!currentBotId) return;
  const purpose_prompt = ($("uploadPurpose").value || "").trim();
  const on_duplicate = $("uploadDup").value || "replace";
  if (!purpose_prompt) {
    setTextMsg($("uploadMsg"), "请填写用途提示词", false);
    return;
  }
  setTextMsg($("uploadMsg"), "上传中…");
  const resp = await fetch(
    "/api/notes/bot/" + currentBotId + "/upload-knowledge",
    {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ purpose_prompt, on_duplicate }),
    }
  );
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    setTextMsg($("uploadMsg"), apiDetail(data, "上传失败"), false);
    return;
  }
  $("uploadModal").classList.remove("show");
  await loadBotList(currentBotId);
  setTextMsg($("bMsg"), "已上传知识库", true);
}

function bindEvents() {
  document.querySelectorAll(".tab").forEach((el) => {
    el.addEventListener("click", () => switchTab(el.dataset.tab));
  });
  $("pCreateBtn").addEventListener("click", createPersonal);
  $("pRefreshBtn").addEventListener("click", loadPersonalList);
  $("pFilterBtn").addEventListener("click", loadPersonalList);
  $("pMergeBtn").addEventListener("click", openMergeModal);
  $("bCreateBtn").addEventListener("click", openCreateBotModal);
  $("createBotCancel").addEventListener("click", () =>
    $("createBotModal").classList.remove("show")
  );
  $("createBotConfirm").addEventListener("click", confirmCreateBot);
  $("createBotTitle").addEventListener("keydown", (ev) => {
    if (ev.key === "Enter") {
      ev.preventDefault();
      confirmCreateBot();
    } else if (ev.key === "Escape") {
      $("createBotModal").classList.remove("show");
    }
  });
  $("bSaveBtn").addEventListener("click", saveBot);
  $("bDeleteBtn").addEventListener("click", deleteBot);
  $("bUploadBtn").addEventListener("click", openUploadModal);
  $("bContent").addEventListener("input", refreshBotPreview);
  $("bList").addEventListener("click", (ev) => {
    const row = ev.target.closest(".bot-row");
    if (!row) return;
    selectBot(Number(row.dataset.id));
  });
  $("pList").addEventListener("click", (ev) => {
    const t = ev.target;
    if (t && t.matches("input[data-sel]")) {
      const id = Number(t.getAttribute("data-sel"));
      if (t.checked) selectedPersonal.add(id);
      else selectedPersonal.delete(id);
      updateMergeBtn();
      return;
    }
    const btn = t.closest("[data-act]");
    if (!btn) return;
    const id = Number(btn.dataset.id);
    const card = $("pitem-" + id);
    const act = btn.dataset.act;
    if (act === "edit" && card) card.classList.add("editing");
    if (act === "cancel" && card) card.classList.remove("editing");
    if (act === "save" && card) savePersonal(id, card);
    if (act === "del") deletePersonal(id);
  });
  $("mergeBotSelect").addEventListener("change", refreshMergeChapters);
  $("mergeCancel").addEventListener("click", () =>
    $("mergeModal").classList.remove("show")
  );
  $("mergeConfirm").addEventListener("click", confirmMerge);
  $("uploadCancel").addEventListener("click", () =>
    $("uploadModal").classList.remove("show")
  );
  $("uploadConfirm").addEventListener("click", confirmUpload);
}

async function main() {
  bindEvents();
  await loadMe();
  await loadPersonalList();
}

main();
