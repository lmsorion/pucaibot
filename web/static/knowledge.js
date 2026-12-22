// author:AI_orion 知识库管理页：上传文档、标签、列表、删除、调试检索（工具包见 tools.html）

function $(id) {
  return document.getElementById(id);
}

const MAX_PURPOSE_CHARS = 300;

let currentUser = null;
let allTags = [];
let purposeViewById = {};
let selectedUploadFile = null;
let docLoadSeq = 0;
let listShown = false;
let docSocket = null;
let docSocketRetry = null;
// author:AI_orion 文档列表分页状态
const docPager =
  window.AibotListPager &&
  window.AibotListPager.create({
    rootId: "docPager",
    onChange: function () {
      loadDocs();
    },
  });

function setMsg(text, ok) {
  // author:AI_orion ok: true=成功绿 / false=错误红 / "run"=运行中橘黄 / 其它=默认
  const el = $("uploadMsg");
  if (!el) return;
  el.textContent = text || "";
  let cls = "msg";
  if (ok === true) cls += " ok";
  else if (ok === false) cls += " err";
  else if (ok === "run") cls += " run";
  el.className = cls;
  if (ok !== true) hideUploadOk();
}

function fmtTime(iso) {
  if (!iso) return "—";
  try {
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return iso;
    const p = (n) => String(n).padStart(2, "0");
    return (
      d.getFullYear() +
      "-" +
      p(d.getMonth() + 1) +
      "-" +
      p(d.getDate()) +
      " " +
      p(d.getHours()) +
      ":" +
      p(d.getMinutes())
    );
  } catch (_) {
    return iso;
  }
}

function statusLabel(status) {
  // author:AI_orion 状态中文化，避免英文 ready 与多枚徽章抢视线
  const s = String(status || "").toLowerCase();
  if (s === "ready") return { text: "就绪", cls: "ok" };
  if (s === "failed") return { text: "失败", cls: "bad" };
  if (s === "processing" || s === "running" || s === "uploading") {
    return { text: "处理中", cls: "run" };
  }
  if (!s) return { text: "—", cls: "" };
  return { text: s, cls: "" };
}

function _iconEye() {
  return `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"/><circle cx="12" cy="12" r="3"/></svg>`;
}
function _iconDownload() {
  return `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>`;
}
function _iconTag() {
  return `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20.59 13.41l-7.17 7.17a2 2 0 0 1-2.83 0L2 12V2h10l8.59 8.59a2 2 0 0 1 0 2.82z"/><line x1="7" y1="7" x2="7.01" y2="7"/></svg>`;
}
function _iconAudit(on) {
  // author:AI_orion 勾选=已审核可取消；空圈=未审核可通过
  if (on) {
    return `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M22 11.08V12a10 10 0 1 1-5.93-9.14"/><polyline points="22 4 12 14.01 9 11.01"/></svg>`;
  }
  return `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="10"/></svg>`;
}
function _iconLink() {
  return `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"/><path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"/></svg>`;
}
function _iconTrash() {
  return `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="3 6 5 6 21 6"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/><line x1="10" y1="11" x2="10" y2="17"/><line x1="14" y1="11" x2="14" y2="17"/></svg>`;
}
function _iconMore() {
  return `<svg width="14" height="14" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><circle cx="5" cy="12" r="1.6"/><circle cx="12" cy="12" r="1.6"/><circle cx="19" cy="12" r="1.6"/></svg>`;
}

function htmlPreviewUrl(d) {
  // author:AI_orion HTML 文档都给出预览；旧数据没有标记时按格式和文件名判断
  if (d.preview_url) return String(d.preview_url);
  const fmt = String(d.format || "").toLowerCase();
  const name = String(d.filename || "").toLowerCase();
  if (d.has_html_preview || fmt === "html" || fmt === "htm" || name.endsWith(".html") || name.endsWith(".htm")) {
    return `/api/knowledge/docs/${encodeURIComponent(d.id)}/preview`;
  }
  return "";
}

function opsCell(d) {
  // author:AI_orion 操作列只留下载、删除、更多三个图标，其余图标放进更多菜单
  const shown = [];
  const extra = [];
  const previewUrl = htmlPreviewUrl(d);
  if (previewUrl) {
    extra.push(
      `<a class="btn sm icon" role="menuitem" href="${escapeHtml(previewUrl)}" target="_blank" rel="noopener" title="预览 HTML" aria-label="预览 HTML">${_iconEye()}</a>`
    );
  }
  if (d.can_download !== false) {
    shown.push(
      `<button class="btn sm icon" type="button" data-frs-doc="${escapeHtml(d.id)}" data-filename="${escapeHtml(d.filename || "")}" data-frs-icon="1" title="下载原文" aria-label="下载">${_iconDownload()}</button>`
    );
  }
  if (d.can_edit_tags !== false) {
    const linked = Array.isArray(d.sim_tool_ids) ? d.sim_tool_ids : [];
    const tip = linked.length ? "已关联 " + linked.length + " 个模拟工具" : "关联模拟工具";
    extra.push(
      `<button class="btn sm icon${linked.length ? " on" : ""}" type="button" role="menuitem" data-id="${escapeHtml(d.id)}" data-tools="${escapeHtml(linked.join(","))}" title="${escapeHtml(tip)}" aria-label="关联模拟工具" onclick="editSimLink(this)">${_iconLink()}</button>`
    );
    const tagIds = (d.tags || []).map((t) => t.id).join(",");
    extra.push(
      `<button class="btn sm icon" type="button" role="menuitem" data-id="${escapeHtml(d.id)}" data-tags="${escapeHtml(tagIds)}" title="重新打标签" aria-label="标签" onclick="editDocTags(this)">${_iconTag()}</button>`
    );
  }
  if (d.can_audit) {
    const audited = !!d.audited;
    const next = audited ? "false" : "true";
    const tip = audited ? "取消审核" : "通过审核";
    extra.push(
      `<button class="btn sm icon" type="button" role="menuitem" data-id="${escapeHtml(d.id)}" data-audited="${next}" title="${tip}" aria-label="${tip}" onclick="toggleAudit(this)">${_iconAudit(audited)}</button>`
    );
  }
  if (d.can_delete !== false) {
    shown.push(
      `<button class="btn sm icon danger" type="button" data-id="${escapeHtml(d.id)}" title="删除" aria-label="删除" onclick="deleteDoc(this)">${_iconTrash()}</button>`
    );
  }
  if (extra.length) {
    shown.push(
      `<span class="ops-more"><button class="btn sm icon ops-more-btn" type="button" aria-haspopup="menu" aria-expanded="false" title="更多" aria-label="更多">${_iconMore()}</button><span class="ops-menu" role="menu" hidden>${extra.join("")}</span></span>`
    );
  }
  return `<div class="ops">${shown.join("")}</div>`;
}

function closeOpsMenus() {
  document.querySelectorAll(".ops-more.open").forEach(function (node) {
    node.classList.remove("open");
    const toggle = node.querySelector(".ops-more-btn");
    const menu = node.querySelector(".ops-menu");
    if (toggle) toggle.setAttribute("aria-expanded", "false");
    if (menu) {
      menu.hidden = true;
      menu.style.left = "";
      menu.style.top = "";
    }
  });
}

function openOpsMenu(box) {
  // author:AI_orion 菜单用视口坐标，避免被列表卡片裁切
  const toggle = box.querySelector(".ops-more-btn");
  const menu = box.querySelector(".ops-menu");
  if (!toggle || !menu) return;
  closeOpsMenus();
  box.classList.add("open");
  toggle.setAttribute("aria-expanded", "true");
  menu.hidden = false;
  const rect = toggle.getBoundingClientRect();
  const width = Math.max(menu.offsetWidth || 0, 36);
  const left = Math.min(Math.max(8, rect.right - width), Math.max(8, window.innerWidth - width - 8));
  let top = rect.bottom + 4;
  menu.style.left = left + "px";
  menu.style.top = top + "px";
  const height = menu.offsetHeight || 0;
  if (top + height > window.innerHeight - 8 && rect.top - height - 4 > 8) {
    menu.style.top = rect.top - height - 4 + "px";
  }
}

function bindOpsMenus() {
  document.addEventListener("click", function (event) {
    const toggle = event.target.closest && event.target.closest(".ops-more-btn");
    if (toggle) {
      event.preventDefault();
      const box = toggle.closest(".ops-more");
      if (!box) return;
      if (box.classList.contains("open")) closeOpsMenus();
      else openOpsMenu(box);
      return;
    }
    closeOpsMenus();
  });
  document.addEventListener("click", (event) => {
    const link = event.target && event.target.closest ? event.target.closest("[data-chunks]") : null;
    if (!link) return;
    event.preventDefault();
    openChunks(link.getAttribute("data-chunks") || "", link.getAttribute("data-name") || "");
  });
  window.addEventListener("scroll", closeOpsMenus, true);
  window.addEventListener("resize", closeOpsMenus);
}

function bundleAssetLinks(d) {
  // author:AI_orion 图片走 HTML 预览；脚本和文本在列表里按类给出预览、下载
  const items = Array.isArray(d.bundle_assets) ? d.bundle_assets : [];
  const extra = items.filter((a) => a && a.path && a.category && a.category !== "image");
  if (!extra.length) return "";
  const groups = {};
  extra.forEach((a) => {
    const key = String(a.category);
    if (!groups[key]) groups[key] = [];
    groups[key].push(a);
  });
  const html = Object.keys(groups)
    .map((cat) => {
      const label = escapeHtml(groups[cat][0].category_label || cat);
      const links = groups[cat]
        .map((a) => {
          const rel = String(a.path)
            .split("/")
            .map((seg) => encodeURIComponent(seg))
            .join("/");
          const site = `/api/knowledge/docs/${encodeURIComponent(d.id)}/site/${rel}`;
          const name = escapeHtml(a.name || a.path);
          return `<span class="asset-item"><code>${name}</code> <a href="${site}" target="_blank" rel="noopener">预览</a><a href="${site}?download=1">下载</a></span>`;
        })
        .join("");
      return `<div class="asset-cat"><span class="asset-k">${label}</span>${links}</div>`;
    })
    .join("");
  return `<div class="bundle-assets">${html}</div>`;
}

function kindBadge(kind) {
  if (kind === "tool_package") {
    return '<span class="kind-badge">工具包</span>';
  }
  return '<span class="kind-badge doc">文档</span>';
}

function metaCell(d, store) {
  // author:AI_orion 格式/状态压成两行：主行格式+状态+审核，次行存储与块数
  const st = statusLabel(d.status);
  const auditCls = d.audited ? "ok" : "warn";
  const auditText = d.audited ? "已审" : "未审";
  const fmt = escapeHtml(d.format || "—");
  const storeTxt = escapeHtml(store || "—");
  const count = d.chunk_count != null ? Number(d.chunk_count) : null;
  const chunkLabel = count != null ? count + " 块" : "";
  const chunks =
    count != null && d.id
      ? `<button type="button" class="chunk-link" data-chunks="${escapeHtml(d.id)}" data-name="${escapeHtml(d.filename || "")}">${chunkLabel}</button>`
      : "";
  const kind = String(d.kind || (d.meta && d.meta.kind) || "document");
  const sub = [storeTxt, chunks].filter(Boolean).join(" · ");
  const tip = [
    kind === "tool_package" ? "工具包" : "文档",
    fmt,
    st.text,
    d.audited ? "已审核" : "未审核",
    store || "",
    chunkLabel,
  ]
    .filter(Boolean)
    .join(" · ");
  return (
    `<div class="meta-cell" title="${escapeHtml(tip)}">` +
    `<div class="meta-main">` +
    kindBadge(kind) +
    `<span class="tag fmt">${fmt}</span>` +
    `<span class="meta-st ${st.cls}">${escapeHtml(st.text)}</span>` +
    `<span class="meta-dot">·</span>` +
    `<span class="meta-st ${auditCls}">${auditText}</span>` +
    `</div>` +
    (sub ? `<div class="meta-sub">${sub}</div>` : "") +
    `</div>`
  );
}

function closeChunks() {
  const mask = $("chunkMask");
  if (mask) mask.style.display = "none";
}

async function openChunks(id, name) {
  const mask = $("chunkMask");
  const list = $("chunkList");
  const title = $("chunkTitle");
  if (!mask || !list) return;
  if (title) title.textContent = name ? "切块文字 · " + name : "切块文字";
  list.innerHTML = '<div class="muted">正在读取切块…</div>';
  mask.style.display = "flex";
  try {
    const resp = await fetch("/api/knowledge/docs/" + encodeURIComponent(id) + "/chunks", {
      credentials: "same-origin",
      cache: "no-store",
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) throw new Error(data.detail || "读取切块失败");
    const items = data.items || [];
    if (!items.length) {
      list.innerHTML = '<div class="muted">还没有可查看的切块文字。这份文档如果是这次改动之前入库的，需要重新切块入库后才能看。</div>';
      return;
    }
    list.innerHTML = items
      .map((item) => {
        const label = "第 " + item.ordinal + " 块" + (item.section ? " · " + item.section : "") + " · " + String(item.text || "").length + " 字";
        return `<div class="chunk-item"><div class="k">${escapeHtml(label)}</div><pre>${linkifyChunk(item.text || "", item.image || "")}</pre></div>`;
      })
      .join("");
  } catch (err) {
    list.innerHTML = '<div class="muted">' + escapeHtml(err.message || "读取切块失败") + "</div>";
  }
}

function showUploadOk(html) {
  const banner = $("uploadOkBanner");
  if (!banner) return;
  banner.innerHTML = html;
  banner.classList.add("show");
  try {
    banner.scrollIntoView({ behavior: "smooth", block: "nearest" });
  } catch (_) {}
}

function hideUploadOk() {
  const banner = $("uploadOkBanner");
  if (!banner) return;
  banner.classList.remove("show");
  banner.innerHTML = "";
}

function linkifyChunk(text, cover) {
  // author:AI_orion 段落里的图片按原文位置显示，地址仍然可以点开
  const seen = {};
  const html = String(text || "").split(/(\/api\/knowledge\/[^\s]+)/).map((part) => {
    if (!part.startsWith("/api/knowledge/")) return escapeHtml(part);
    const url = escapeHtml(part);
    if (/\.(?:jpg|jpeg|png|gif|webp)$/i.test(part)) {
      seen[part] = true;
      return `<a href="${url}" target="_blank" rel="noopener">打开图片</a><img class="chunk-pic" src="${url}" alt="">`;
    }
    return `<a href="${url}" target="_blank" rel="noopener">${url}</a>`;
  }).join("");
  if (cover && !seen[cover]) {
    const url = escapeHtml(cover);
    return `<a href="${url}" target="_blank" rel="noopener">打开图片</a><img class="chunk-pic" src="${url}" alt="">` + html;
  }
  return html;
}

function escapeHtml(s) {
  return String(s)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function selectedTagIds() {
  return Array.from(document.querySelectorAll('#tagPicks input[type="checkbox"]:checked')).map((el) =>
    Number(el.value)
  );
}

function renderTagPicks() {
  const box = $("tagPicks");
  if (!allTags.length) {
    box.innerHTML = '<span style="color:var(--muted);font-size:12px">暂无标签</span>';
    return;
  }
  const canManageTags = currentUser?.permissions?.includes("knowledge.tags.manage");
  box.innerHTML = allTags
    .map((t) => {
      const useN = Number(t.doc_count || 0);
      const useHint =
        useN > 0 ? `<span class="tag-use" title="已关联 ${useN} 篇文档">${useN}</span>` : "";
      const delBtn = canManageTags
        ? `<button type="button" class="tag-del" data-id="${escapeHtml(String(t.id))}" data-name="${escapeHtml(
            t.name
          )}" data-count="${useN}" title="删除标签" aria-label="删除标签">×</button>`
        : "";
      return (
        `<label class="tag-pick"><input type="checkbox" value="${t.id}" /> ` +
        `${escapeHtml(t.name)}${useHint}${delBtn}</label>`
      );
    })
    .join("");
  box.querySelectorAll(".tag-pick").forEach((lab) => {
    const inp = lab.querySelector("input");
    const sync = () => lab.classList.toggle("on", !!inp.checked);
    inp.addEventListener("change", sync);
    sync();
  });
  box.querySelectorAll(".tag-del").forEach((btn) => {
    btn.addEventListener("click", (ev) => {
      ev.preventDefault();
      ev.stopPropagation();
      deleteTag(btn);
    });
  });
}

async function loadMe() {
  try {
    const resp = await fetch("/api/auth/me", { credentials: "same-origin" });
    const data = await resp.json();
    currentUser = data.user || null;
    if (data.auth_enabled && !currentUser) {
      location.href = "/login.html";
      return;
    }
    if ($("adminTagBox")) {
      $("adminTagBox").style.display = currentUser?.permissions?.includes("knowledge.tags.manage") ? "flex" : "none";
    }
    // author:AI_orion 设置仅超管；门禁关闭时本地开发仍显示
    const showAdmin =
      !data.auth_enabled || !!(currentUser && currentUser.is_admin);
    const navSettings = $("navSettings");
    if (navSettings) navSettings.style.display = showAdmin ? "" : "none";
    // author:AI_orion PUC版本巡检：默认显示，仅确认未登录时隐藏
    const navPucVersion = $("navPucVersion");
    if (navPucVersion) {
      const hidePuc = !!(data.auth_enabled && !currentUser);
      navPucVersion.style.display = hidePuc ? "none" : "";
    }
  } catch (_) {}
}

async function loadTags() {
  try {
    const resp = await fetch("/api/knowledge/tags", { credentials: "same-origin" });
    if (resp.status === 401) {
      location.href = "/login.html";
      return;
    }
    if (resp.status === 503) {
      allTags = [];
      renderTagPicks();
      return;
    }
    const data = await resp.json();
    if (!resp.ok) throw new Error(data.detail || resp.statusText);
    allTags = data.tags || [];
    renderTagPicks();
  } catch (e) {
    $("tagPicks").innerHTML = `<span style="color:var(--danger);font-size:12px">${escapeHtml(e.message)}</span>`;
  }
}

async function addTag() {
  const name = ($("newTagName").value || "").trim();
  if (!name) return;
  try {
    const resp = await fetch("/api/knowledge/tags", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name }),
    });
    const data = await resp.json();
    if (!resp.ok) throw new Error(typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail));
    $("newTagName").value = "";
    await loadTags();
  } catch (e) {
    alert("新增标签失败：" + e.message);
  }
}

async function deleteTag(btn) {
  // author:AI_orion 删除标签后刷新关联文档。
  if (!currentUser?.permissions?.includes("knowledge.tags.manage")) {
    alert("没有删除标签的权限");
    return;
  }
  const id = btn && btn.getAttribute("data-id");
  const name = (btn && btn.getAttribute("data-name")) || "";
  const count = Number((btn && btn.getAttribute("data-count")) || 0);
  if (!id) return;
  let tip = '确认删除标签「' + name + '」？';
  if (count > 0) {
    tip += "\n已有 " + count + " 篇文档使用该标签，删除后这些文档将去掉该标签。";
  }
  if (!confirm(tip)) return;
  try {
    const resp = await fetch("/api/knowledge/tags/" + encodeURIComponent(id), {
      method: "DELETE",
      credentials: "same-origin",
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      throw new Error(typeof data.detail === "string" ? data.detail : resp.statusText);
    }
    const cleared =
      data.tag && data.tag.cleared_doc_count != null ? Number(data.tag.cleared_doc_count) : count;
    await loadTags();
    await loadDocs();
    if (cleared > 0) {
      setMsg("已删除标签，并清除 " + cleared + " 篇文档上的该标签", true);
    } else {
      setMsg("已删除标签「" + name + "」", true);
    }
  } catch (e) {
    alert("删除标签失败：" + (e && e.message ? e.message : String(e)));
  }
}

function renderDocTags(tags) {
  if (!tags || !tags.length) return '<span style="color:var(--muted)">—</span>';
  return tags.map((t) => `<span class="pill-tag">${escapeHtml(t.name)}</span>`).join("");
}

function uploaderCell(d) {
  // author:AI_orion 与旧站点一样显示姓名全文，超长时换行，不用省略号
  const raw = d && d.uploaded_by;
  let username = "";
  let display = "";
  if (raw && typeof raw === "object") {
    username = String(raw.username || "");
    display = String(raw.display_name || "");
  } else {
    display = String(raw || "");
    username = String((d && d.uploaded_by_username) || "");
  }
  if (!display) display = String((d && d.uploaded_by_display_name) || "");
  const text = (display || username).trim();
  return text ? `<span class="user-line">${escapeHtml(text)}</span>` : "—";
}

function setListBusy(on, text) {
  const wait = $("docListWait");
  if (!wait) return;
  const label = wait.querySelector("[data-wait-text]");
  if (label && text) label.textContent = text;
  wait.classList.toggle("show", !!on);
}

function rowOf(id) {
  const nodes = document.querySelectorAll("#docRows [data-id]");
  for (let i = 0; i < nodes.length; i++) {
    if (nodes[i].getAttribute("data-id") === id) return nodes[i].closest("tr");
  }
  return null;
}

function paintDocChange(payload) {
  // author:AI_orion 推送先改当前行，不等下一次整表请求
  const id = String((payload && payload.id) || "");
  if (!id) return;
  const tr = rowOf(id);
  if (!tr || !Array.isArray(payload.tags)) return;
  const cell = tr.querySelector(".col-tags");
  if (cell) cell.innerHTML = renderDocTags(payload.tags);
  const tagBtn = tr.querySelector("[data-tags]");
  if (tagBtn) tagBtn.setAttribute("data-tags", payload.tags.map((t) => t.id).join(","));
}

function connectDocChanges() {
  if (docSocket && docSocket.readyState <= 1) return;
  const proto = location.protocol === "https:" ? "wss://" : "ws://";
  docSocket = new WebSocket(proto + location.host + "/ws");
  docSocket.onopen = function () {
    docSocket.send(JSON.stringify({ type: "auth", watch: true }));
  };
  docSocket.onmessage = function (ev) {
    let frame = {};
    try {
      frame = JSON.parse(ev.data);
    } catch (e) {
      return;
    }
    if (frame.type !== "knowledge.doc.changed") return;
    paintDocChange(frame.payload || {});
    loadDocs();
  };
  docSocket.onclose = function () {
    docSocket = null;
    clearTimeout(docSocketRetry);
    docSocketRetry = setTimeout(connectDocChanges, 2000);
  };
}

async function loadDocs() {
  // author:AI_orion 每次列表都绕过缓存，后返回的旧请求不能盖住新标签
  const seq = ++docLoadSeq;
  setListBusy(true, "正在加载列表");
  const tbody = $("docRows");
  const hint = $("storageHint");
  const filename = (($("filterFilename") && $("filterFilename").value) || "").trim();
  const uploader = (($("filterUploader") && $("filterUploader").value) || "").trim();
  const kind = (($("filterKind") && $("filterKind").value) || "document").trim();
  const params = new URLSearchParams();
  params.set("t", String(Date.now()));
  if (filename) params.set("filename", filename);
  if (uploader) params.set("uploader", uploader);
  if (kind && kind !== "all") params.set("kind", kind);
  if (docPager) docPager.applyQuery(params);
  try {
    const resp = await fetch("/api/knowledge/docs?" + params.toString(), {
      credentials: "same-origin",
      cache: "no-store",
    });
    if (seq !== docLoadSeq) return;
    const data = await resp.json();
    if (resp.status === 401) {
      location.href = "/login.html";
      return;
    }
    if (!resp.ok) throw new Error(data.detail || resp.statusText);
    if (hint) {
      if (data.ftp_configured || data.storage === "ftp") {
        hint.dataset.state = "ok";
        hint.innerHTML =
          "当前存储：<b>共享 FTP</b> — 原文与分片图上传到 FTP；本机仅短时缓存。旧文档若仍是本地路径，请覆盖重新上传。";
      } else {
        hint.dataset.state = "warn";
        hint.innerHTML =
          "当前存储：<b>仅本机</b> — 原文与分片图写在 <code>data/knowledge/files</code>。<a href=\"settings.html\" style=\"color:var(--accent)\">去设置开启「共享 FTP」</a> 后重启，再覆盖上传手册。";
      }
    }
    const pageMeta = docPager ? docPager.syncFromResponse(data) : null;
    if (docPager) {
      const matched = pageMeta ? pageMeta.count : data.count || 0;
      const total = pageMeta ? pageMeta.total : data.total != null ? data.total : matched;
      const pageItems = pageMeta ? pageMeta.pageItems : (data.docs || []).length;
      if (filename || uploader || (kind && kind !== "all")) {
        docPager.setHint(
          "本页 " + pageItems + " 篇 · 匹配 " + matched + " / 共 " + (total || 0) + " 篇"
        );
      } else {
        docPager.setHint(
          "本页 " + pageItems + " 篇 · 共 " + (total || 0) + " 篇"
        );
      }
    }
    const docs = data.docs || [];
    if (!docs.length) {
      purposeViewById = {};
      tbody.innerHTML =
        '<tr><td colspan="7" class="muted">' +
        (filename || uploader || (kind && kind !== "all")
          ? "无匹配条目，请调整查询条件"
          : "暂无条目，请上传文档（.doc/.docx/.md/.html/.pdf）或工具包（.zip）") +
        "</td></tr>";
      return;
    }
    purposeViewById = {};
    tbody.innerHTML = docs
      .map((d) => {
        const name = String(d.filename || "");
        const uploaderName = uploaderCell(d);
        const store = d.storage || data.storage || "";
        const purposeRaw = String(d.purpose_prompt || (d.meta && d.meta.purpose_prompt) || "").trim();
        const kindVal = String(d.kind || (d.meta && d.meta.kind) || "document");
        const aliasesArr = Array.isArray(d.aliases)
          ? d.aliases
          : Array.isArray(d.meta && d.meta.aliases)
            ? d.meta.aliases
            : [];
        const aliasesText = aliasesArr.map((x) => String(x || "").trim()).filter(Boolean).join("、");
        const docId = String(d.id || "");
        if (docId) {
          purposeViewById[docId] = {
            filename: name,
            purpose: purposeRaw,
            kind: kindVal,
            aliases: aliasesText,
            canEdit: d.can_edit !== false,
          };
        }
        // author:AI_orion 用途悬停浮层 + 点击进入可编辑弹窗
        const tipBody =
          purposeRaw +
          (aliasesText ? "\n常用称呼：" + aliasesText : "");
        const purposeCell = docId
          ? `<div class="purpose-tip" data-id="${escapeHtml(docId)}">` +
            `<button type="button" class="purpose-tip-trigger" aria-label="查看或编辑用途提示词" onclick="openPurposeView(this)">${
              purposeRaw ? "查看" : "编辑"
            }</button>` +
            (purposeRaw
              ? `<div class="purpose-tip-box" role="tooltip">${escapeHtml(tipBody)}</div>`
              : "") +
            `</div>`
          : `<span class="purpose-tip empty">—</span>`;
        return `<tr>
          <td class="col-name"><span class="fn" title="${escapeHtml(name)}">${escapeHtml(name)}</span>${kindBadge(kindVal)}${bundleAssetLinks(d)}</td>
          <td class="col-purpose">${purposeCell}</td>
          <td class="col-meta">${metaCell(d, store)}</td>
          <td class="col-tags">${renderDocTags(d.tags)}</td>
          <td class="col-user">${uploaderName}</td>
          <td class="col-time"><span class="time">${fmtTime(d.uploaded_at)}</span></td>
          <td class="col-ops">${opsCell(d)}</td>
        </tr>`;
      })
      .join("");
  } catch (e) {
    if (seq !== docLoadSeq) return;
    if (hint) {
      hint.textContent = "无法读取知识库：" + e.message;
      hint.dataset.state = "error";
    }
    tbody.innerHTML = `<tr><td colspan="7" style="color:var(--danger)">${escapeHtml(e.message)}</td></tr>`;
  } finally {
    if (seq === docLoadSeq) {
      setListBusy(false);
      listShown = true;
    }
  }
}

function setPurposeViewMsg(text, kind) {
  const el = $("purposeViewMsg");
  if (!el) return;
  el.textContent = text || "";
  el.className = "purpose-msg" + (kind ? " " + kind : "");
}

function syncPurposeViewCharCount() {
  const box = $("purposeViewBody");
  const el = $("purposeViewCharCount");
  if (!box || !el) return;
  const n = String(box.value || "").length;
  el.textContent = n + " / " + MAX_PURPOSE_CHARS;
  el.classList.toggle("over", n > MAX_PURPOSE_CHARS);
}

function openPurposeView(el) {
  // author:AI_orion 打开可编辑用途弹窗；支持保存与 AI 重读生成
  const root = el && el.closest ? el.closest(".purpose-tip") : el;
  const id = root && root.getAttribute("data-id");
  const row = id ? purposeViewById[id] : null;
  if (!id || !row) return;
  const mask = $("purposeViewMask");
  const isTool = row.kind === "tool_package";
  if ($("purposeViewDocId")) $("purposeViewDocId").value = id;
  if ($("purposeViewKind")) $("purposeViewKind").value = row.kind || "document";
  if ($("purposeViewFilename")) $("purposeViewFilename").textContent = row.filename || "";
  if ($("purposeViewBody")) {
    $("purposeViewBody").value = row.purpose || "";
    $("purposeViewBody").readOnly = !row.canEdit;
  }
  if ($("purposeViewAliases")) {
    $("purposeViewAliases").value = row.aliases || "";
    $("purposeViewAliases").readOnly = !row.canEdit;
  }
  $("purposeViewSaveBtn").hidden = !row.canEdit;
  if ($("purposeViewAliasesWrap")) {
    $("purposeViewAliasesWrap").style.display = isTool ? "block" : "none";
  }
  if ($("purposeViewRegenBtn")) {
    $("purposeViewRegenBtn").hidden = isTool || !row.canEdit;
    $("purposeViewRegenBtn").disabled = isTool || !row.canEdit;
  }
  syncPurposeViewCharCount();
  setPurposeViewMsg("");
  if (mask) mask.style.display = "flex";
}

function closePurposeView() {
  const mask = $("purposeViewMask");
  if (mask) mask.style.display = "none";
  setPurposeViewMsg("");
}

async function readPurpose(resp) {
  // author:AI_orion 成功是 agent 的事件流，失败仍是原来的 JSON 错误
  const raw = await resp.text();
  const kind = (resp.headers.get("content-type") || "").toLowerCase();
  if (resp.ok && kind.indexOf("text/event-stream") >= 0) {
    let purpose = "";
    let truncated = false;
    let docId = "";
    raw.split(/\n\n/).forEach(function (block) {
      let event = "message";
      let data = "";
      block.split(/\n/).forEach(function (line) {
        if (line.indexOf("event:") === 0) event = line.slice(6).trim();
        else if (line.indexOf("data:") === 0) data += line.slice(5).trim();
      });
      if (!data) return;
      const payload = JSON.parse(data);
      if (event === "error") throw new Error(payload.message || "生成失败");
      if (event === "done") {
        if (payload.purpose_prompt) purpose = String(payload.purpose_prompt);
        truncated = !!payload.truncated;
        docId = payload.doc_id || docId;
      } else if (event === "delta" && payload.text && !purpose) {
        purpose += String(payload.text);
      }
    });
    return { purpose_prompt: purpose, truncated: truncated, doc_id: docId };
  }
  let data = {};
  try {
    data = JSON.parse(raw);
  } catch (e) {}
  if (!resp.ok) {
    const detail =
      typeof data.detail === "string"
        ? data.detail
        : Array.isArray(data.detail)
          ? data.detail.map((x) => x.msg || JSON.stringify(x)).join("; ")
          : resp.statusText;
    throw new Error(detail || "HTTP " + resp.status);
  }
  return data;
}

async function regenPurposeFromDoc() {
  // author:AI_orion 重读已入库原文，用大模型重新生成用途（需再点保存才落库）
  const id = (($("purposeViewDocId") && $("purposeViewDocId").value) || "").trim();
  if (!id) return;
  if ((($("purposeViewKind") && $("purposeViewKind").value) || "") === "tool_package") {
    setPurposeViewMsg("工具包请手写用途与常用称呼", "err");
    return;
  }
  const regenBtn = $("purposeViewRegenBtn");
  const saveBtn = $("purposeViewSaveBtn");
  if (regenBtn) regenBtn.disabled = true;
  if (saveBtn) saveBtn.disabled = true;
  setPurposeViewMsg("正在重读文档并用大模型生成…", "run");
  try {
    const resp = await fetch(
      "/api/knowledge/docs/" + encodeURIComponent(id) + "/purpose-preview",
      { method: "POST", credentials: "same-origin" }
    );
    const data = await readPurpose(resp);
    let text = String(data.purpose_prompt || "");
    if (text.length > MAX_PURPOSE_CHARS) text = text.slice(0, MAX_PURPOSE_CHARS);
    if ($("purposeViewBody")) $("purposeViewBody").value = text;
    syncPurposeViewCharCount();
    if (data.truncated) {
      setPurposeViewMsg("已生成预览（文档较长，仅基于首尾摘要），请核对后保存", "ok");
    } else {
      setPurposeViewMsg("已生成预览，请核对后保存", "ok");
    }
  } catch (e) {
    setPurposeViewMsg("生成失败：" + (e && e.message ? e.message : String(e)), "err");
  } finally {
    if (regenBtn) regenBtn.disabled = false;
    if (saveBtn) saveBtn.disabled = false;
  }
}

async function savePurposeFromView() {
  // author:AI_orion 保存用途提示词并刷新列表
  const id = (($("purposeViewDocId") && $("purposeViewDocId").value) || "").trim();
  const purpose = (($("purposeViewBody") && $("purposeViewBody").value) || "").trim();
  const kind = (($("purposeViewKind") && $("purposeViewKind").value) || "document").trim();
  const aliasesRaw = (($("purposeViewAliases") && $("purposeViewAliases").value) || "").trim();
  if (!id) return;
  if (!purpose) {
    setPurposeViewMsg("用途提示词不能为空", "err");
    return;
  }
  if (purpose.length > MAX_PURPOSE_CHARS) {
    setPurposeViewMsg("用途提示词不能超过 " + MAX_PURPOSE_CHARS + " 字", "err");
    return;
  }
  if (kind === "tool_package" && !aliasesRaw) {
    setPurposeViewMsg("工具包必须填写常用称呼", "err");
    return;
  }
  const regenBtn = $("purposeViewRegenBtn");
  const saveBtn = $("purposeViewSaveBtn");
  if (regenBtn) regenBtn.disabled = true;
  if (saveBtn) saveBtn.disabled = true;
  setPurposeViewMsg("正在保存…", "run");
  const t0 = performance.now();
  const payload = { purpose_prompt: purpose };
  if (kind === "tool_package") payload.aliases = aliasesRaw;
  try {
    const resp = await fetch(
      "/api/knowledge/docs/" + encodeURIComponent(id) + "/purpose",
      {
        method: "PATCH",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      }
    );
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      throw new Error(typeof data.detail === "string" ? data.detail : resp.statusText);
    }
    if (purposeViewById[id]) {
      purposeViewById[id].purpose = purpose;
      if (kind === "tool_package") purposeViewById[id].aliases = aliasesRaw;
    }
    const clientMs = Math.round(performance.now() - t0);
    const tm = data.timings || {};
    // author:AI_orion 把服务端分阶段耗时打到控制台与提示，便于定位慢点
    const tip =
      "用途已更新（总 " +
      (tm.total_ms != null ? tm.total_ms : clientMs) +
      "ms" +
      (tm.path ? " /" + tm.path : "") +
      (tm.embed_ms != null ? " embed=" + tm.embed_ms : "") +
      (tm.pg_write_ms != null ? " pg=" + tm.pg_write_ms : "") +
      (tm.milvus_ms != null ? " milvus=" + tm.milvus_ms : "") +
      (tm.ftp_meta_ms != null ? " ftp=" + tm.ftp_meta_ms : "") +
      ")";
    try {
      console.log("[purpose-save]", tm, "client_ms=", clientMs);
    } catch (_) {}
    closePurposeView();
    setMsg(tip, true);
    await loadDocs();
  } catch (e) {
    setPurposeViewMsg("保存失败：" + (e && e.message ? e.message : String(e)), "err");
  } finally {
    if (regenBtn) regenBtn.disabled = false;
    if (saveBtn) saveBtn.disabled = false;
  }
}

function syncPurposeCharCount() {
  const box = $("purposePrompt");
  const el = $("purposeCharCount");
  if (!box || !el) return;
  const n = String(box.value || "").length;
  el.textContent = n + " / " + MAX_PURPOSE_CHARS;
  el.classList.toggle("over", n > MAX_PURPOSE_CHARS);
}

function syncPurposePreviewBtn() {
  const btn = $("purposePreviewBtn");
  if (!btn) return;
  btn.disabled = !selectedUploadFile;
  btn.title = selectedUploadFile ? "先解析文档，再由 AI 生成用途" : "先选择文件";
}

function pickUploadFile(file) {
  if (!file) return;
  const name = (file.name || "").toLowerCase();
  if (
    !name.endsWith(".doc") &&
    !name.endsWith(".docx") &&
    !name.endsWith(".md") &&
    !name.endsWith(".markdown") &&
    !name.endsWith(".html") &&
    !name.endsWith(".htm") &&
    !name.endsWith(".pdf") &&
    !name.endsWith(".zip")
  ) {
    setMsg("仅支持 .doc / .docx / .md / .html / .pdf，或含相对路径图片的 HTML zip（工具包请到「工具上传」页）", false);
    return;
  }
  submitDroppedFile(file);
}

const parseTasks = {};
let parsePollTimer = 0;
let parseClockTimer = 0;

function taskElapsed(created) {
  const sec = Math.max(0, Math.floor(Date.now() / 1000) - Number(created || 0));
  const min = Math.floor(sec / 60);
  const rest = sec % 60;
  return (min < 10 ? "0" : "") + min + ":" + (rest < 10 ? "0" : "") + rest;
}

function rememberIngestTasks() {
  const rows = Object.keys(parseTasks)
    .map((id) => parseTasks[id])
    .filter((row) => row && row.kind === "ingest" && row.status !== "done" && row.status !== "failed")
    .map((row) => ({
      id: row.id,
      guid: row.guid,
      filename: row.filename,
      status: row.status,
      stage: row.stage,
      message: row.message || "",
      created_at: row.created_at || 0,
    }));
  try {
    sessionStorage.setItem("pucaibot.parseIngest", JSON.stringify(rows));
  } catch (e) {}
}

function taskSignature(row) {
  const steps = row.steps || {};
  return [
    row.status, row.step, row.stage, row.page, row.pages, row.phase, row.message,
    row.purpose, row.failed_step, row.guid, steps.parse, steps.purpose, steps.tags, steps.ingest,
    currentView(row), (row.tag_ids || []).join(","),
  ].join("|");
}

const TASK_STEP_ORDER = ["parse", "purpose", "tags", "ingest"];

function defaultView(row) {
  if (row.status === "failed" && row.failed_step) return row.failed_step;
  if (row.status === "running" && row.step) return row.step;
  if (row.status === "done") return "ingest";
  if ((row.steps || {}).parse === "done") return "purpose";
  return "parse";
}

function currentView(row) {
  // author:AI_orion 一次只显示当前这一步；解析还没完成时不能翻到后面
  let view = row.viewStep || defaultView(row);
  if (!TASK_STEP_ORDER.includes(view)) view = "parse";
  if (row.status === "running" && row.step) return row.step;
  if (view !== "parse" && (row.steps || {}).parse !== "done") return "parse";
  return view;
}

function canGoto(row, target) {
  if (row.status === "running") return target === (row.step || "parse");
  if (!TASK_STEP_ORDER.includes(target)) return false;
  if (target !== "parse" && (row.steps || {}).parse !== "done") return false;
  const view = currentView(row);
  if (TASK_STEP_ORDER.indexOf(target) <= TASK_STEP_ORDER.indexOf(view)) return true;
  const state = (row.steps || {})[target];
  return state === "done" || state === "failed" || state === "running" || (row.status === "failed" && row.failed_step === target);
}

let taskTab = "active";

function renderParseTasks() {
  const board = $("parseTaskBoard");
  if (!board) return;
  const rows = Object.keys(parseTasks)
    .map((id) => parseTasks[id])
    .filter(Boolean)
    .sort((a, b) => Number(b.created_at || 0) - Number(a.created_at || 0));
  const active = rows.filter((row) => row.status !== "done");
  const done = rows.filter((row) => row.status === "done");
  const activeCount = $("taskActiveCount");
  const doneCount = $("taskDoneCount");
  if (activeCount) activeCount.textContent = String(active.length);
  if (doneCount) doneCount.textContent = String(done.length);
  const shown = taskTab === "done" ? done : active;
  const sig = taskTab + "|" + shown.map(taskSignature).join(";");
  if (sig === board.getAttribute("data-sig") && board.querySelector(".task-card, .muted")) {
    paintTaskClocks();
    return;
  }
  board.setAttribute("data-sig", sig);
  if (!shown.length) {
    board.innerHTML =
      taskTab === "done"
        ? '<div class="muted">还没有已完成的任务。</div>'
        : '<div class="muted" id="parseTaskEmpty">没有正在处理的任务。把文档拖进上方区域后，解析会在这里进行。</div>';
    return;
  }
  board.innerHTML = shown.map((row) => (row.status === "done" ? doneTaskHtml(row) : taskCardHtml(row))).join("");
  paintTaskClocks();
}

function doneTaskHtml(row) {
  // author:AI_orion 已完成只留一条记录，解析缓存已在服务端删掉
  const id = escapeHtml(row.id);
  return (
    '<div class="task-card" data-task-card="' +
    id +
    '"><div class="task-top"><div class="task-name" title="' +
    escapeHtml(row.filename || "") +
    '">' +
    escapeHtml(row.filename || "未命名") +
    '</div><div class="task-stage ok">已入库</div></div><div class="task-actions"><button class="btn sm" type="button" data-task-act="delete" data-task="' +
    id +
    '">删除</button></div></div>'
  );
}

function stepClass(row, name) {
  const steps = row.steps || {};
  const value = steps[name] || "pending";
  let cls = "";
  if (value === "done") cls = "ok";
  else if (value === "failed" || (row.status === "failed" && row.failed_step === name)) cls = "bad";
  else if (value === "running" || (row.status === "running" && row.step === name)) cls = "on";
  if (currentView(row) === name) cls += " here";
  return cls;
}

function taskCardHtml(row) {
  const id = escapeHtml(row.id);
  const cls = row.status === "done" ? "ok" : row.status === "failed" ? "bad" : "";
  const names = [
    ["parse", "1 解析文档"],
    ["purpose", "2 AI生成用途"],
    ["tags", "3 标签"],
    ["ingest", "4 切块入库"],
  ];
  const steps = names
    .map((item, index) => {
      const clsName = stepClass(row, item[0]);
      const piece = canGoto(row, item[0])
        ? '<button type="button" class="task-step ' +
          clsName +
          '" data-task-act="goto" data-goto="' +
          item[0] +
          '" data-task="' +
          id +
          '">' +
          item[1] +
          "</button>"
        : '<span class="task-step ' + clsName + '">' + item[1] + "</span>";
      return index ? '<span class="task-arrow">→</span>' + piece : piece;
    })
    .join("");
  return (
    '<div class="task-card" data-task-card="' +
    id +
    '"><div class="task-top"><div class="task-name" title="' +
    escapeHtml(row.filename || "") +
    '">' +
    escapeHtml(row.filename || "未命名") +
    '</div><div class="task-stage ' +
    cls +
    '" data-clock="1" data-stage="' +
    escapeHtml(row.stage || "排队") +
    '">' +
    escapeHtml(row.stage || "排队") +
    "</div></div><div class=\"task-steps\">" +
    steps +
    "</div>" +
    taskPageHtml(row) +
    taskButtons(row) +
    "</div>"
  );
}

function taskPageHtml(row) {
  const view = currentView(row);
  const id = escapeHtml(row.id);
  const titles = {
    parse: "第 1 步 · 解析文档",
    purpose: "第 2 步 · AI生成用途",
    tags: "第 3 步 · 标签",
    ingest: "第 4 步 · 切块入库",
  };
  let body = "";
  if (view === "parse") {
    if (row.status === "failed" && row.message) body += '<div class="task-meta">' + escapeHtml(row.message) + "</div>";
    else if ((row.steps || {}).parse === "done") body += '<div class="task-meta">解析完成。点下一步填写用途。</div>';
    if (row.status === "running") body += taskLiveHtml(row) + taskBarHtml(row);
  } else if (view === "purpose") {
    if (row.status === "failed" && row.failed_step === "purpose" && row.message) {
      body += '<div class="task-meta">' + escapeHtml(row.message) + "</div>";
    } else if (row.status === "running") {
      body += '<div class="task-meta">正在生成用途…</div>';
    }
    body +=
      '<textarea class="task-purpose" data-purpose-box="' +
      id +
      '" maxlength="300" placeholder="用途，1 到 300 字。可点 AI生成用途，也可自己改">' +
      escapeHtml(row.purposeDraft != null ? row.purposeDraft : row.purpose || "") +
      "</textarea>";
  } else if (view === "tags") {
    if (row.status === "failed" && row.failed_step === "tags" && row.message) {
      body += '<div class="task-meta">' + escapeHtml(row.message) + "</div>";
    }
    body += '<div class="task-meta">选择标签后进入入库。可以不选。</div>' + taskTagHtml(row);
  } else {
    if (row.status === "failed" && row.message) body += '<div class="task-meta">' + escapeHtml(row.message) + "</div>";
    else if (row.status === "done") body += '<div class="task-meta">文档已入库</div>';
    else if (row.status === "running") body += '<div class="task-meta">' + escapeHtml(row.stage || "正在切块入库") + "</div>" + taskBarHtml(row);
    else body += '<div class="task-meta">确认同名文件怎么处理，然后切块入库。</div>';
  }
  return '<div class="task-page">' + escapeHtml(titles[view] || "") + "</div>" + body;
}

function taskLiveHtml(row) {
  return (
    '<div class="task-meta" data-live="1" data-page="' +
    Number(row.page || 0) +
    '" data-pages="' +
    Number(row.pages || 0) +
    '" data-phase="' +
    escapeHtml(row.phase || row.stage || "") +
    '"></div>'
  );
}

function taskBarHtml(row) {
  if (!(Number(row.pages) > 0)) return '<div class="task-bar"><i></i></div>';
  return (
    '<div class="task-bar solid"><i style="width:' +
    Math.max(4, Math.min(100, Math.round((Number(row.page || 0) / Number(row.pages)) * 100))) +
    '%;animation:none"></i></div>'
  );
}

function btnTask(id, act, label, primary) {
  return (
    '<button class="btn sm' +
    (primary ? " primary" : "") +
    '" type="button" data-task-act="' +
    act +
    '" data-task="' +
    id +
    '">' +
    label +
    "</button>"
  );
}

function taskButtons(row) {
  if (row.status === "running") return "";
  const id = escapeHtml(row.id);
  const view = currentView(row);
  if (row.status === "done") {
    const parts = [];
    if (view !== "parse") parts.push(btnTask(id, "back", "上一步", false));
    parts.push(btnTask(id, "delete", "删除", false));
    return '<div class="task-actions">' + parts.join("") + "</div>";
  }
  const btn = (act, label, primary) => btnTask(id, act, label, primary);
  const parts = [];
  if (view !== "parse") parts.push(btn("back", "上一步", false));
  if (view === "parse") {
    if (row.status === "failed") parts.push(btn("continue", "继续", true));
    else if ((row.steps || {}).parse === "done") parts.push(btn("next", "下一步", true));
  } else if (view === "purpose") {
    parts.push(btn("purpose", "AI生成用途", false));
    if (row.status !== "failed" || row.failed_step !== "purpose") parts.push(btn("next", "下一步", true));
    else parts.push(btn("continue", "继续", true));
  } else if (view === "tags") {
    parts.push(btn("next", "下一步", true));
  } else if (view === "ingest" && row.status !== "done") {
    parts.push(
      '<select data-dup="' +
        id +
        '" style="background:var(--panel);border:1px solid var(--line);border-radius:8px;color:var(--text);padding:4px 8px;font-size:12px">' +
        '<option value="replace"' +
        (row.on_duplicate !== "reject" && row.on_duplicate !== "keep" ? " selected" : "") +
        ">覆盖更新</option>" +
        '<option value="reject"' +
        (row.on_duplicate === "reject" ? " selected" : "") +
        ">禁止重复</option>" +
        '<option value="keep"' +
        (row.on_duplicate === "keep" ? " selected" : "") +
        ">允许并存</option></select>"
    );
    parts.push(btn("ingest", "切块入库", true));
  }
  parts.push(btn("delete", "删除", false));
  return '<div class="task-actions">' + parts.join("") + "</div>";
}

function taskTagHtml(row) {
  const selected = {};
  (row.tagDraft || row.tag_ids || []).forEach((item) => {
    selected[String(item)] = true;
  });
  if (!allTags.length) return '<div class="task-meta">还没有标签。超管可以在上方新增。</div>';
  return (
    '<div class="tags" style="margin-top:8px">' +
    allTags
      .map((tag) => {
        const on = selected[String(tag.id)] ? " checked" : "";
        return (
          '<label class="tag-pick"><input type="checkbox" data-task-tag="' +
          escapeHtml(row.id) +
          '" value="' +
          escapeHtml(String(tag.id)) +
          '"' +
          on +
          " /> " +
          escapeHtml(tag.name) +
          "</label>"
        );
      })
      .join("") +
    "</div>"
  );
}

function noteElapsed(next, incoming) {
  // author:AI_orion 耗时以服务端返回的秒数为准，再用本机经过的时间往上加
  if (incoming && incoming.elapsed_seconds != null && incoming.elapsed_seconds !== "") {
    next._tickBase = Number(incoming.elapsed_seconds) || 0;
    next._tickAt = Date.now();
    return;
  }
  if (!next._tickAt) {
    next._tickBase = 0;
    next._tickAt = Date.now();
  }
}

function shownElapsed(row) {
  const base = Number(row && row._tickBase) || 0;
  const at = Number(row && row._tickAt) || Date.now();
  return Math.max(0, base + (Date.now() - at) / 1000);
}

function paintTaskClocks() {
  document.querySelectorAll("[data-task-card]").forEach((card) => {
    const row = parseTasks[card.getAttribute("data-task-card") || ""];
    if (!row) return;
    const elapsed = shownElapsed(row);
    if (row.status === "done") return;
    const clock = card.querySelector("[data-clock]");
    if (clock) {
      const stage = clock.getAttribute("data-stage") || "进行中";
      clock.textContent = stage + " · 已用 " + clockFromSeconds(elapsed);
    }
    const live = card.querySelector("[data-live]");
    if (!live) return;
    const page = Number(live.getAttribute("data-page") || 0);
    const pages = Number(live.getAttribute("data-pages") || 0);
    const phase = live.getAttribute("data-phase") || "解析文档";
    let where = phase;
    if (pages > 0) where += " · 第 " + Math.max(page, 1) + " / " + pages + " 页";
    live.textContent = where + " · 已用 " + clockFromSeconds(elapsed);
  });
}

function clockFromSeconds(sec) {
  sec = Math.max(0, Math.floor(sec));
  const min = Math.floor(sec / 60);
  const rest = sec % 60;
  return (min < 10 ? "0" : "") + min + ":" + (rest < 10 ? "0" : "") + rest;
}

function trackParseTask(row) {
  if (!row || !row.id) return;
  const prev = parseTasks[row.id] || {};
  const next = Object.assign({}, prev, row);
  const parseJustFinished = prev.status === "running" && (prev.steps || {}).parse !== "done" && (next.steps || {}).parse === "done";
  if (row.viewStep) next.viewStep = row.viewStep;
  else if (parseJustFinished && (prev.viewStep || "parse") === "parse") next.viewStep = "purpose";
  else if (next.status === "failed" && next.failed_step && prev.status !== "failed") next.viewStep = next.failed_step;
  else if (!next.viewStep) next.viewStep = defaultView(next);
  noteElapsed(next, row);
  parseTasks[row.id] = next;
  renderParseTasks();
  ensureParsePoll();
  rememberIngestTasks();
}

function ensureParsePoll() {
  if (!parseClockTimer) {
    parseClockTimer = setInterval(renderParseTasks, 1000);
  }
  if (parsePollTimer) return;
  parsePollTimer = setInterval(pollParseTasks, 2000);
  pollParseTasks();
}

async function pollParseTasks() {
  const rows = Object.keys(parseTasks).map((id) => parseTasks[id]).filter(Boolean);
  await Promise.all(
    rows.map(async (row) => {
      if (!row || row.status === "done" || row.status === "failed" || row.status === "waiting") return;
      try {
        if (row.kind === "ingest") {
          const resp = await fetch(
            "/api/knowledge/upload-tickets/" + encodeURIComponent(row.guid),
            { credentials: "same-origin", cache: "no-store" }
          );
          const data = await resp.json().catch(() => ({}));
          if (!resp.ok) return;
          const status = String(data.status || "");
          if (status === "done") {
            trackParseTask({ id: row.id, status: "done", stage: "已入库", message: "" });
            reloadDocsFromFirstPage();
          } else if (status === "failed") {
            trackParseTask({
              id: row.id,
              status: "failed",
              stage: "失败",
              message: data.message || "入库失败",
            });
          } else if (status) {
            trackParseTask({ id: row.id, status: "running", stage: "解析入库" });
          }
          return;
        }
        const resp = await fetch("/api/knowledge/parse-tasks/" + encodeURIComponent(row.id), {
          credentials: "same-origin",
          cache: "no-store",
        });
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok) return;
        const prev = row.status;
        trackParseTask(data);
        if (prev !== "done" && data.status === "done") reloadDocsFromFirstPage();
      } catch (e) {}
    })
  );
}

async function loadParseTasks() {
  try {
    const resp = await fetch("/api/knowledge/parse-tasks?t=" + Date.now(), {
      credentials: "same-origin",
      cache: "no-store",
    });
    const data = await resp.json().catch(() => ({}));
    if (resp.ok) {
      (data.items || []).forEach((row) => trackParseTask(row));
    }
  } catch (e) {}
  try {
    const saved = JSON.parse(sessionStorage.getItem("pucaibot.parseIngest") || "[]");
    (saved || []).forEach((row) => {
      if (row && row.id) trackParseTask(Object.assign({ kind: "ingest", status: "running", stage: "解析入库" }, row));
    });
  } catch (e) {}
}

async function submitDroppedFile(file) {
  setMsg("正在开始解析文档…", "run");
  try {
    const fd = new FormData();
    fd.append("file", file, file.name);
    const resp = await fetch("/api/knowledge/parse-tasks", {
      method: "POST",
      credentials: "same-origin",
      body: fd,
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      const detail = typeof data.detail === "string" ? data.detail : "提交失败";
      throw new Error(detail);
    }
    trackParseTask(Object.assign({ filename: file.name }, data));
    setMsg("已开始解析「" + file.name + "」。进度在下方任务里，页面可以继续操作。", true);
    const board = $("parseTaskSec");
    if (board && board.scrollIntoView) board.scrollIntoView({ behavior: "smooth", block: "start" });
  } catch (e) {
    setMsg("提交失败：" + (e && e.message ? e.message : String(e)), false);
  } finally {
    if ($("fileInput")) $("fileInput").value = "";
    if ($("dropLabel")) $("dropLabel").textContent = "拖拽文件到此处，或点击选择。松开后立即解析文档";
  }
}

async function postTaskAction(id, act, body) {
  const resp = await fetch("/api/knowledge/parse-tasks/" + encodeURIComponent(id) + "/" + act, {
    method: "POST",
    credentials: "same-origin",
    headers: body ? { "Content-Type": "application/json" } : { Accept: "application/json" },
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    const detail = typeof data.detail === "string" ? data.detail : "操作失败";
    throw new Error(detail);
  }
  return data;
}

async function uploadFile() {
  const purpose = (($("purposePrompt") && $("purposePrompt").value) || "").trim();
  if (!purpose) {
    setMsg("请填写用途提示词", false);
    return;
  }
  if (purpose.length > MAX_PURPOSE_CHARS) {
    setMsg("用途提示词不能超过 " + MAX_PURPOSE_CHARS + " 字", false);
    return;
  }
  const file = selectedUploadFile || ($("fileInput") && $("fileInput").files && $("fileInput").files[0]);
  if (!file) {
    setMsg("请选择要上传的文件", false);
    return;
  }
  const dupMode = ($("dupMode") && $("dupMode").value) || "replace";
  hideUploadOk();
  setMsg("正在申请上传…", "run");
  const btn = $("uploadBtn");
  if (btn) btn.disabled = true;
  try {
    const fileGuid = window.frsNewGuid();
    const resp = await fetch("/api/knowledge/upload-tickets", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        guid: fileGuid,
        filename: file.name,
        kind: "document",
        purpose_prompt: purpose,
        on_duplicate: dupMode,
        tag_ids: selectedTagIds(),
      }),
    });
    const data = await resp.json();
    if (!resp.ok)
      throw new Error(typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail || data));
    setMsg("正在把文件交给存储…", "run");
    await window.frsPutFile(fileGuid, file);
    trackParseTask({
      id: "up-" + fileGuid,
      guid: fileGuid,
      kind: "ingest",
      filename: data.filename || file.name,
      status: "running",
      stage: "解析入库",
      message: "",
      created_at: Math.floor(Date.now() / 1000),
    });
    setMsg("已提交入库。解析和切块在下方任务里进行，本页可以继续操作。", true);
    selectedUploadFile = null;
    if ($("fileInput")) $("fileInput").value = "";
    if ($("dropLabel")) {
      $("dropLabel").textContent = "拖拽文件到此处，或点击选择 .doc / .docx / .md / .html / .pdf / HTML 资源 zip";
    }
    if ($("purposePrompt")) $("purposePrompt").value = "";
    syncPurposeCharCount();
    syncPurposePreviewBtn();
    await reloadDocsFromFirstPage();
  } catch (e) {
    setMsg("上传失败：" + e.message, false);
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function deleteDoc(btn) {
  const id = btn.getAttribute("data-id");
  if (!id || !confirm("确定删除该文档及其索引？")) return;
  btn.disabled = true;
  try {
    // author:AI_orion 优先 POST /delete，规避部分环境拦截 DELETE 导致 Failed to fetch
    const resp = await fetch(
      "/api/knowledge/docs/" + encodeURIComponent(id) + "/delete",
      {
        method: "POST",
        credentials: "same-origin",
        headers: { Accept: "application/json" },
      }
    );
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      const detail =
        typeof data.detail === "string"
          ? data.detail
          : Array.isArray(data.detail)
            ? data.detail.map((x) => x.msg || JSON.stringify(x)).join("; ")
            : resp.statusText;
      throw new Error(detail || "HTTP " + resp.status);
    }
    await loadDocs();
  } catch (e) {
    const msg = e && e.message ? e.message : String(e);
    alert(
      "删除失败：" +
        msg +
        (msg === "Failed to fetch"
          ? "（服务无响应或连接被中断，请确认 puc-aibot 仍在运行后重试）"
          : "")
    );
  } finally {
    btn.disabled = false;
  }
}

async function toggleAudit(btn) {
  const id = btn.getAttribute("data-id");
  const audited = btn.getAttribute("data-audited") === "true";
  if (!id) return;
  btn.disabled = true;
  try {
    const resp = await fetch("/api/knowledge/docs/" + encodeURIComponent(id) + "/audit", {
      method: "PATCH",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ audited }),
    });
    const data = await resp.json();
    if (!resp.ok) throw new Error(typeof data.detail === "string" ? data.detail : resp.statusText);
    await loadDocs();
  } catch (e) {
    alert("更新审核失败：" + e.message);
  } finally {
    btn.disabled = false;
  }
}

let simToolCatalog = null;

function closeSimLink() {
  const mask = $("simLinkMask");
  if (mask) mask.style.display = "none";
}

function simLinkMsg(text, ok) {
  const el = $("simLinkMsg");
  if (!el) return;
  el.textContent = text || "";
  el.className = "purpose-msg" + (ok === true ? " ok" : ok === false ? " err" : ok === "run" ? " run" : "");
}

async function ensureSimTools() {
  if (simToolCatalog) return simToolCatalog;
  const resp = await fetch("/api/sim/overview", { credentials: "same-origin" });
  const data = await resp.json().catch(function () { return {}; });
  if (!resp.ok) {
    const detail = data.detail || data.message || ("HTTP " + resp.status);
    throw new Error(typeof detail === "string" ? detail : "无法读取模拟工具");
  }
  simToolCatalog = (data.tools || []).map(function (tool) {
    return { id: String(tool.id || ""), name: String(tool.name || tool.id || "") };
  }).filter(function (tool) { return tool.id; });
  return simToolCatalog;
}

async function editSimLink(btn) {
  // author:AI_orion 已入库文档勾选要出现在哪些模拟工具页
  const id = btn.getAttribute("data-id");
  if (!id) return;
  const selected = new Set(
    String(btn.getAttribute("data-tools") || "")
      .split(",")
      .map(function (x) { return x.trim(); })
      .filter(Boolean)
  );
  const mask = $("simLinkMask");
  const picks = $("simLinkPicks");
  const docIdEl = $("simLinkDocId");
  if (!mask || !picks || !docIdEl) return;
  docIdEl.value = id;
  picks.innerHTML = '<span class="muted">正在读取模拟工具…</span>';
  simLinkMsg("");
  mask.style.display = "flex";
  try {
    const tools = await ensureSimTools();
    if (!tools.length) {
      picks.innerHTML = '<span class="muted">没有可关联的模拟工具</span>';
      return;
    }
    picks.innerHTML = tools
      .map(function (tool) {
        const on = selected.has(tool.id);
        return (
          '<label class="tag-pick' + (on ? " on" : "") + '">' +
          '<input type="checkbox" value="' + escapeHtml(tool.id) + '"' + (on ? " checked" : "") + " /> " +
          escapeHtml(tool.name) +
          "</label>"
        );
      })
      .join("");
    picks.querySelectorAll(".tag-pick").forEach(function (lab) {
      const inp = lab.querySelector("input");
      const sync = function () { lab.classList.toggle("on", !!inp.checked); };
      inp.addEventListener("change", sync);
      sync();
    });
  } catch (e) {
    picks.innerHTML = "";
    simLinkMsg(e.message || String(e), false);
  }
}

async function saveSimLink() {
  const id = ($("simLinkDocId") && $("simLinkDocId").value) || "";
  if (!id) return;
  const ids = Array.from(document.querySelectorAll('#simLinkPicks input[type="checkbox"]:checked')).map(function (el) {
    return el.value;
  });
  const btn = $("simLinkSave");
  if (btn) btn.disabled = true;
  simLinkMsg("保存中…", "run");
  try {
    const resp = await fetch("/api/knowledge/docs/" + encodeURIComponent(id) + "/sim-tools", {
      method: "PATCH",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ tool_ids: ids }),
    });
    const data = await resp.json().catch(function () { return {}; });
    if (!resp.ok) {
      const detail = data.detail || resp.statusText;
      throw new Error(typeof detail === "string" ? detail : "保存失败");
    }
    closeSimLink();
    await loadDocs();
  } catch (e) {
    simLinkMsg(e.message || String(e), false);
  } finally {
    if (btn) btn.disabled = false;
  }
}

function closeTagEditor() {
  const mask = $("tagEditorMask");
  if (mask) mask.style.display = "none";
}

function editDocTags(btn) {
  // author:AI_orion 列表行内打开标签编辑弹层
  const id = btn.getAttribute("data-id");
  if (!id) return;
  const selected = new Set(
    String(btn.getAttribute("data-tags") || "")
      .split(",")
      .map((x) => x.trim())
      .filter(Boolean)
  );
  const mask = $("tagEditorMask");
  const picks = $("tagEditorPicks");
  const docIdEl = $("tagEditorDocId");
  if (!mask || !picks || !docIdEl) return;
  docIdEl.value = id;
  if (!allTags.length) {
    picks.innerHTML = '<span class="muted">暂无标签，请先在上方新增</span>';
  } else {
    picks.innerHTML = allTags
      .map((t) => {
        const on = selected.has(String(t.id));
        return `<label class="tag-pick${on ? " on" : ""}"><input type="checkbox" value="${t.id}"${
          on ? " checked" : ""
        } /> ${escapeHtml(t.name)}</label>`;
      })
      .join("");
    picks.querySelectorAll(".tag-pick").forEach((lab) => {
      const inp = lab.querySelector("input");
      const sync = () => lab.classList.toggle("on", !!inp.checked);
      inp.addEventListener("change", sync);
      sync();
    });
  }
  mask.style.display = "flex";
}

async function saveDocTags() {
  const id = ($("tagEditorDocId") && $("tagEditorDocId").value) || "";
  if (!id) return;
  const ids = Array.from(
    document.querySelectorAll('#tagEditorPicks input[type="checkbox"]:checked')
  ).map((el) => Number(el.value));
  const btn = $("tagEditorSave");
  if (btn) btn.disabled = true;
  try {
    const resp = await fetch("/api/knowledge/docs/" + encodeURIComponent(id) + "/tags", {
      method: "PATCH",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ tag_ids: ids }),
    });
    const data = await resp.json();
    if (!resp.ok)
      throw new Error(typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail));
    closeTagEditor();
    paintDocChange({ id: id, tags: data.tags || [] });
    await loadDocs();
  } catch (e) {
    alert("保存标签失败：" + e.message);
  } finally {
    if (btn) btn.disabled = false;
  }
}

function knowledgeMediaUrl(path) {
  // author:AI_orion 调试检索预览截图
  return "/api/knowledge/media?path=" + encodeURIComponent(path);
}

async function runSearch() {
  const q = ($("searchQ").value || "").trim();
  const kind = (($("searchKind") && $("searchKind").value) || "all").trim();
  const out = $("searchOut");
  if (!q) {
    out.textContent = "请输入检索词";
    return;
  }
  out.textContent = "检索中…";
  try {
    const resp = await fetch("/api/knowledge/search", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ query: q, kind: kind || "all" }),
    });
    const data = await resp.json();
    if (!resp.ok) throw new Error(data.detail || resp.statusText);
    const paths = [];
    const seen = new Set();
    (data.items || []).forEach((it) => {
      const p = it && it.image_path;
      if (p && !seen.has(p)) {
        seen.add(p);
        paths.push(p);
      }
    });
    out.innerHTML = "";
    if (paths.length) {
      const gallery = document.createElement("div");
      gallery.className = "kb-search-imgs";
      paths.forEach((p) => {
        const a = document.createElement("a");
        a.href = knowledgeMediaUrl(p);
        a.target = "_blank";
        a.rel = "noopener";
        const img = document.createElement("img");
        img.src = knowledgeMediaUrl(p);
        img.alt = "hit";
        a.appendChild(img);
        gallery.appendChild(a);
      });
      out.appendChild(gallery);
    }
    const pre = document.createElement("pre");
    pre.textContent = JSON.stringify(data, null, 2);
    out.appendChild(pre);
  } catch (e) {
    out.textContent = "检索失败：" + e.message;
  }
}

function bindUpload() {
  const drop = $("dropZone");
  const input = $("fileInput");
  drop.addEventListener("click", () => input.click());
  input.addEventListener("change", () => pickUploadFile(input.files && input.files[0]));
  drop.addEventListener("dragover", (e) => {
    e.preventDefault();
    drop.classList.add("drag");
  });
  drop.addEventListener("dragleave", () => drop.classList.remove("drag"));
  drop.addEventListener("drop", (e) => {
    e.preventDefault();
    drop.classList.remove("drag");
    const f = e.dataTransfer.files && e.dataTransfer.files[0];
    pickUploadFile(f);
  });
  if ($("uploadBtn")) $("uploadBtn").addEventListener("click", uploadFile);
  if ($("purposePreviewBtn")) {
    $("purposePreviewBtn").addEventListener("click", previewPurposePrompt);
  }
  if ($("purposePrompt")) {
    $("purposePrompt").addEventListener("input", syncPurposeCharCount);
  }
  if ($("purposeViewBody")) {
    $("purposeViewBody").addEventListener("input", syncPurposeViewCharCount);
  }
  syncPurposePreviewBtn();
  syncPurposeCharCount();
}

function reloadDocsFromFirstPage() {
  if (docPager) docPager.resetPage();
  return loadDocs();
}

$("searchBtn").addEventListener("click", runSearch);
if ($("addTagBtn")) $("addTagBtn").addEventListener("click", addTag);
if ($("filterBtn")) $("filterBtn").addEventListener("click", reloadDocsFromFirstPage);
if ($("filterResetBtn")) {
  $("filterResetBtn").addEventListener("click", () => {
    if ($("filterFilename")) $("filterFilename").value = "";
    if ($("filterUploader")) $("filterUploader").value = "";
    if ($("filterKind")) $("filterKind").value = "document";
    reloadDocsFromFirstPage();
  });
}
if ($("filterKind")) {
  $("filterKind").addEventListener("change", reloadDocsFromFirstPage);
}
["filterFilename", "filterUploader"].forEach((id) => {
  const el = $(id);
  if (el) {
    el.addEventListener("keydown", (e) => {
      if (e.key === "Enter") reloadDocsFromFirstPage();
    });
  }
});
document.addEventListener("input", (ev) => {
  const id = ev.target && ev.target.getAttribute ? ev.target.getAttribute("data-purpose-box") : "";
  if (id && parseTasks[id]) parseTasks[id].purposeDraft = ev.target.value;
});
document.addEventListener("click", (ev) => {
  const tab = ev.target && ev.target.closest ? ev.target.closest("[data-task-tab]") : null;
  if (!tab) return;
  taskTab = tab.getAttribute("data-task-tab") === "done" ? "done" : "active";
  document.querySelectorAll("[data-task-tab]").forEach((el) => {
    el.classList.toggle("on", el.getAttribute("data-task-tab") === taskTab);
  });
  const board = $("parseTaskBoard");
  if (board) board.removeAttribute("data-sig");
  renderParseTasks();
});
document.addEventListener("click", async (ev) => {
  const btn = ev.target && ev.target.closest ? ev.target.closest("[data-task-act]") : null;
  if (!btn) return;
  const id = btn.getAttribute("data-task") || "";
  const act = btn.getAttribute("data-task-act") || "";
  const row = parseTasks[id];
  if (!row) return;
  btn.disabled = true;
  try {
    if (act === "goto") {
      const target = btn.getAttribute("data-goto") || "";
      if (canGoto(row, target)) {
        row.viewStep = target;
        renderParseTasks();
      }
      return;
    }
    if (act === "back") {
      const view = currentView(row);
      const index = TASK_STEP_ORDER.indexOf(view);
      row.viewStep = TASK_STEP_ORDER[Math.max(0, index - 1)];
      renderParseTasks();
      return;
    }
    if (act === "next") {
      const view = currentView(row);
      if (view === "parse") {
        row.viewStep = "purpose";
        renderParseTasks();
        return;
      }
      if (view === "purpose") {
        const box = document.querySelector('[data-purpose-box="' + id + '"]');
        const text = (box ? box.value : row.purposeDraft != null ? row.purposeDraft : row.purpose || "").trim();
        if (!text || text.length > 300) {
          setMsg("用途需要 1 到 300 字", false);
          return;
        }
        row.purposeDraft = text;
        row.viewStep = "tags";
        renderParseTasks();
        return;
      }
      if (view === "tags") {
        const ids = Array.from(document.querySelectorAll('[data-task-tag="' + id + '"]:checked')).map((el) => el.value);
        row.tagDraft = ids;
        const data = await postTaskAction(id, "tags", { tag_ids: ids });
        data.viewStep = "ingest";
        trackParseTask(data);
        setMsg("标签已保存", true);
        return;
      }
    }
    if (act === "delete") {
      await postTaskAction(id, "delete");
      delete parseTasks[id];
      const board = $("parseTaskBoard");
      if (board) board.removeAttribute("data-sig");
      renderParseTasks();
      setMsg("任务已删除", true);
      return;
    }
    let data;
    const typedPurpose = row.purposeDraft != null ? row.purposeDraft : row.purpose || "";
    if (act === "ingest") {
      const dup = document.querySelector('[data-dup="' + id + '"]');
      data = await postTaskAction(id, "ingest", {
        purpose: typedPurpose,
        on_duplicate: dup ? dup.value : row.on_duplicate || "replace",
      });
      if (data) data.viewStep = "ingest";
    } else if (act === "purpose") {
      row.purposeDraft = null;
      data = await postTaskAction(id, "purpose");
      if (data) data.viewStep = "purpose";
    } else if (act === "continue") {
      data = await postTaskAction(id, "continue", { purpose: typedPurpose });
      if (data) data.viewStep = data.failed_step || data.step || currentView(row);
    }
    if (data) {
      if (act === "purpose") data.purposeDraft = null;
      trackParseTask(data);
      setMsg(data.status === "failed" ? data.message || "这一步失败了" : "已提交，进度在这张任务卡上", data.status !== "failed");
    }
  } catch (e) {
    setMsg((e && e.message) || "操作失败", false);
  } finally {
    btn.disabled = false;
  }
});
bindUpload();
bindOpsMenus();
connectDocChanges();
loadParseTasks();
loadDocs();
loadMe().then(() => loadTags());
