// author:AI_orion 工具上传页：仅 tool_package zip，用途+常用称呼，列表可下载/编辑/删除

function $(id) {
  return document.getElementById(id);
}

const MAX_PURPOSE_CHARS = 300;
let currentUser = null;
let selectedUploadFile = null;
let purposeViewById = {};
// author:AI_orion 工具包列表分页状态
const docPager =
  window.AibotListPager &&
  window.AibotListPager.create({
    rootId: "docPager",
    onChange: function () {
      loadDocs();
    },
  });

function escapeHtml(s) {
  return String(s)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function setMsg(text, ok) {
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

function showUploadOk(html) {
  const banner = $("uploadOkBanner");
  if (!banner) return;
  banner.innerHTML = html;
  banner.classList.add("show");
}

function hideUploadOk() {
  const banner = $("uploadOkBanner");
  if (!banner) return;
  banner.classList.remove("show");
  banner.innerHTML = "";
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

function syncPurposeCharCount() {
  const box = $("purposePrompt");
  const el = $("purposeCharCount");
  if (!box || !el) return;
  const n = String(box.value || "").length;
  el.textContent = n + " / " + MAX_PURPOSE_CHARS;
  el.classList.toggle("over", n > MAX_PURPOSE_CHARS);
}

function syncPurposeViewCharCount() {
  const box = $("purposeViewBody");
  const el = $("purposeViewCharCount");
  if (!box || !el) return;
  const n = String(box.value || "").length;
  el.textContent = n + " / " + MAX_PURPOSE_CHARS;
  el.classList.toggle("over", n > MAX_PURPOSE_CHARS);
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
    const showAdmin = !data.auth_enabled || !!(currentUser && currentUser.is_admin);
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

function pickUploadFile(file) {
  if (!file) return;
  selectedUploadFile = file;
  if ($("dropLabel")) $("dropLabel").textContent = "已选择：" + file.name + "（点击重选）";
  hideUploadOk();
  setMsg("已选择文件，请填写描述与常用称呼");
}

async function uploadFile() {
  const purpose = (($("purposePrompt") && $("purposePrompt").value) || "").trim();
  const aliases = (($("aliasesInput") && $("aliasesInput").value) || "").trim();
  if (!purpose) {
    setMsg("请填写用途提示词", false);
    return;
  }
  if (purpose.length > MAX_PURPOSE_CHARS) {
    setMsg("用途提示词不能超过 " + MAX_PURPOSE_CHARS + " 字", false);
    return;
  }
  if (!aliases) {
    setMsg("请填写常用称呼（至少一个）", false);
    return;
  }
  const file =
    selectedUploadFile || ($("fileInput") && $("fileInput").files && $("fileInput").files[0]);
  if (!file) {
    setMsg("请选择文件", false);
    return;
  }
  const dupMode = ($("dupMode") && $("dupMode").value) || "replace";
  hideUploadOk();
  setMsg("正在申请上传…", "run");
  const btn = $("uploadBtn");
  if (btn) btn.disabled = true;
  try {
    const fileGuid = window.frsNewGuid();
    const resp = await fetch("/api/toolpackage/upload-tickets", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        guid: fileGuid,
        filename: file.name,
        purpose_prompt: purpose,
        aliases: aliases.split(/[,，]/).map(function (part) { return part.trim(); }).filter(Boolean),
        on_duplicate: dupMode,
      }),
    });
    const data = await resp.json();
    if (!resp.ok) {
      throw new Error(
        typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail || data)
      );
    }
    setMsg("正在上传文件，入库完成前不会显示成功", "run");
    await window.frsPutFile(fileGuid, file);
    await window.frsWaitUpload(fileGuid, {
      doneType: "toolpackage.upload.done",
      failType: "toolpackage.upload.failed",
      pollUrl: "/api/toolpackage/upload-tickets/" + encodeURIComponent(fileGuid),
    });
    const verb = data.replaced ? "覆盖更新成功" : "上传成功";
    const fname = data.filename || file.name;
    setMsg("");
    showUploadOk(
      `<b>✓ ${escapeHtml(verb)}</b><br/>文件：${escapeHtml(fname)}` +
        `<br/><span class="muted" style="color:var(--ok)">对话中可用常用称呼检索并下载</span>`
    );
    selectedUploadFile = null;
    if ($("fileInput")) $("fileInput").value = "";
    if ($("dropLabel")) $("dropLabel").textContent = "拖拽文件到此处，或点击选择";
    if ($("purposePrompt")) $("purposePrompt").value = "";
    if ($("aliasesInput")) $("aliasesInput").value = "";
    syncPurposeCharCount();
    await reloadDocsFromFirstPage();
  } catch (e) {
    setMsg("上传失败：" + e.message, false);
  } finally {
    if (btn) btn.disabled = false;
  }
}

let docLoadSeq = 0;

function setListBusy(on) {
  const wait = $("docListWait");
  const btn = $("refreshDocsBtn");
  if (wait) wait.classList.toggle("show", !!on);
  if (btn) {
    btn.disabled = !!on;
    btn.textContent = on ? "正在刷新…" : "刷新";
  }
}

function refreshClock() {
  const now = new Date();
  const pad = function (n) { return String(n).padStart(2, "0"); };
  return now.getFullYear() + "-" + pad(now.getMonth() + 1) + "-" + pad(now.getDate()) + " " + pad(now.getHours()) + ":" + pad(now.getMinutes()) + ":" + pad(now.getSeconds());
}

async function loadDocs() {
  // author:AI_orion 每次列表都绕过浏览器缓存，后返回的旧请求不能盖住新结果
  const seq = ++docLoadSeq;
  setListBusy(true);
  const tbody = $("docRows");
  const hint = $("storageHint");
  const filename = (($("filterFilename") && $("filterFilename").value) || "").trim();
  const params = new URLSearchParams();
  params.set("kind", "tool_package");
  params.set("t", String(Date.now()));
  if (filename) params.set("filename", filename);
  if (docPager) docPager.applyQuery(params);
  try {
    const resp = await fetch("/api/toolpackage/packages?" + params.toString(), {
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
        hint.innerHTML = "当前存储：<b>共享 FTP</b> — 工具包原文上传到 FTP。";
      } else {
        hint.dataset.state = "warn";
        hint.innerHTML =
          "当前存储：<b>仅本机</b> — 建议在设置中开启共享 FTP 后再上传。";
      }
    }
    const pageMeta = docPager ? docPager.syncFromResponse(data) : null;
    if (docPager) {
      const matched = pageMeta ? pageMeta.count : data.count || 0;
      const pageItems = pageMeta ? pageMeta.pageItems : (data.docs || []).length;
      docPager.setHint(
        "本页 " + pageItems + " 个 / 匹配 " + matched + " 个工具包"
      );
    }
    const docs = data.docs || [];
    purposeViewById = {};
    const note = $("refreshNote");
    if (note) note.textContent = "列表已刷新 " + refreshClock();
    if (!docs.length) {
      tbody.innerHTML =
        '<tr><td colspan="5" class="muted">' +
        (filename ? "无匹配工具包" : "暂无工具包，请上传单个文件") +
        "</td></tr>";
      return;
    }
    tbody.innerHTML = docs
      .map((d) => {
        const name = String(d.filename || "");
        const purposeRaw = String(d.purpose_prompt || "").trim();
        const aliasesArr = Array.isArray(d.aliases) ? d.aliases : [];
        const aliasesText = aliasesArr.map((x) => String(x || "").trim()).filter(Boolean).join("、");
        const docId = String(d.id || "");
        if (docId) {
          purposeViewById[docId] = {
            filename: name,
            purpose: purposeRaw,
            aliases: aliasesText,
          };
        }
        const purposeCell =
          `<div style="font-size:12px;line-height:1.45">` +
          `<div>${escapeHtml(purposeRaw || "—")}</div>` +
          (aliasesText
            ? `<div class="muted" style="margin-top:4px">称呼：${escapeHtml(aliasesText)}</div>`
            : "") +
          `</div>`;
        const ops = [];
        if (d.can_download !== false) {
          ops.push(
            `<button class="btn sm" type="button" data-frs-tool="${escapeHtml(docId)}" data-filename="${escapeHtml(name)}">下载</button>`
          );
        }
        if (d.can_edit !== false) {
          ops.push(
            `<button class="btn sm" type="button" data-id="${escapeHtml(docId)}" onclick="openPurposeView(this)">编辑</button>`
          );
        }
        if (d.can_delete !== false) {
          ops.push(
            `<button class="btn sm danger" type="button" data-id="${escapeHtml(docId)}" onclick="deleteDoc(this)">删除</button>`
          );
        }
        return `<tr>
          <td><span class="fn" title="${escapeHtml(name)}">${escapeHtml(name)}</span><span class="kind-badge">工具包</span></td>
          <td>${purposeCell}</td>
          <td>${escapeHtml(d.status || "—")} · ${escapeHtml(d.storage || data.storage || "—")}</td>
          <td>${fmtTime(d.uploaded_at)}</td>
          <td><div class="ops">${ops.join("")}</div></td>
        </tr>`;
      })
        .join("");
  } catch (e) {
    if (seq !== docLoadSeq) return;
    if (hint) {
      hint.textContent = "无法读取：" + e.message;
      hint.dataset.state = "error";
    }
    tbody.innerHTML = `<tr><td colspan="5" style="color:var(--danger)">${escapeHtml(e.message)}</td></tr>`;
    const note = $("refreshNote");
    if (note) note.textContent = "刷新失败";
  } finally {
    if (seq !== docLoadSeq) return;
    setListBusy(false);
  }
}

function openPurposeView(el) {
  const id = el && el.getAttribute("data-id");
  const row = id ? purposeViewById[id] : null;
  if (!id || !row) return;
  if ($("purposeViewDocId")) $("purposeViewDocId").value = id;
  if ($("purposeViewFilename")) $("purposeViewFilename").textContent = row.filename || "";
  if ($("purposeViewBody")) $("purposeViewBody").value = row.purpose || "";
  if ($("purposeViewAliases")) $("purposeViewAliases").value = row.aliases || "";
  syncPurposeViewCharCount();
  setPurposeViewMsg("");
  const mask = $("purposeViewMask");
  if (mask) mask.style.display = "flex";
}

function closePurposeView() {
  const mask = $("purposeViewMask");
  if (mask) mask.style.display = "none";
  setPurposeViewMsg("");
}

function setPurposeViewMsg(text, kind) {
  const el = $("purposeViewMsg");
  if (!el) return;
  el.textContent = text || "";
  el.className = "purpose-msg" + (kind ? " " + kind : "");
}

async function savePurposeFromView() {
  const id = (($("purposeViewDocId") && $("purposeViewDocId").value) || "").trim();
  const purpose = (($("purposeViewBody") && $("purposeViewBody").value) || "").trim();
  const aliases = (($("purposeViewAliases") && $("purposeViewAliases").value) || "").trim();
  if (!id) return;
  if (!purpose) {
    setPurposeViewMsg("用途提示词不能为空", "err");
    return;
  }
  if (!aliases) {
    setPurposeViewMsg("常用称呼不能为空", "err");
    return;
  }
  const saveBtn = $("purposeViewSaveBtn");
  if (saveBtn) saveBtn.disabled = true;
  setPurposeViewMsg("正在保存…", "run");
  try {
    const resp = await fetch("/api/toolpackage/packages/" + encodeURIComponent(id), {
      method: "PATCH",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ purpose_prompt: purpose, aliases: aliases }),
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      throw new Error(typeof data.detail === "string" ? data.detail : resp.statusText);
    }
    closePurposeView();
    setMsg("用途与称呼已更新", true);
    await loadDocs();
  } catch (e) {
    setPurposeViewMsg("保存失败：" + e.message, "err");
  } finally {
    if (saveBtn) saveBtn.disabled = false;
  }
}

async function deleteDoc(btn) {
  const id = btn.getAttribute("data-id");
  if (!id || !confirm("确定删除该工具包及其索引？")) return;
  btn.disabled = true;
  try {
    const resp = await fetch(
      "/api/toolpackage/packages/" + encodeURIComponent(id) + "/delete",
      { method: "POST", credentials: "same-origin", headers: { Accept: "application/json" } }
    );
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      throw new Error(typeof data.detail === "string" ? data.detail : resp.statusText);
    }
    await loadDocs();
  } catch (e) {
    alert("删除失败：" + e.message);
  } finally {
    btn.disabled = false;
  }
}

function bindUpload() {
  const drop = $("dropZone");
  const input = $("fileInput");
  if (!drop || !input) return;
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
    pickUploadFile(e.dataTransfer.files && e.dataTransfer.files[0]);
  });
  if ($("uploadBtn")) $("uploadBtn").addEventListener("click", uploadFile);
  if ($("purposePrompt")) $("purposePrompt").addEventListener("input", syncPurposeCharCount);
  if ($("purposeViewBody")) {
    $("purposeViewBody").addEventListener("input", syncPurposeViewCharCount);
  }
  syncPurposeCharCount();
}

function reloadDocsFromFirstPage() {
  if (docPager) docPager.resetPage();
  return loadDocs();
}

if ($("filterBtn")) $("filterBtn").addEventListener("click", reloadDocsFromFirstPage);
if ($("refreshDocsBtn")) $("refreshDocsBtn").addEventListener("click", () => loadDocs());
if ($("filterResetBtn")) {
  $("filterResetBtn").addEventListener("click", () => {
    if ($("filterFilename")) $("filterFilename").value = "";
    reloadDocsFromFirstPage();
  });
}
if ($("filterFilename")) {
  $("filterFilename").addEventListener("keydown", (e) => {
    if (e.key === "Enter") reloadDocsFromFirstPage();
  });
}
bindUpload();
loadMe();
loadDocs();
