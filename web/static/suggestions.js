// author:AI_orion 建议收集页：状态（待处理/已完成）+ 发起人；超管改状态；已完成不可改内容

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

function setMsg(text, ok) {
  const el = $("msg");
  el.textContent = text || "";
  el.className = "msg" + (ok === true ? " ok" : ok === false ? " err" : "");
}

function setListMsg(text, ok) {
  const el = $("listMsg");
  if (!el) return;
  el.textContent = text || "";
  el.className = "list-msg" + (ok === true ? " ok" : ok === false ? " err" : "");
}

function fmtTime(iso) {
  if (!iso) return "";
  try {
    return new Date(iso).toLocaleString();
  } catch (_) {
    return iso;
  }
}

function statusLabel(status) {
  return status === "done" ? "已完成" : "待处理";
}

function statusClass(status) {
  return status === "done" ? "done" : "pending";
}

async function loadMe() {
  const resp = await fetch("/api/auth/me", { credentials: "same-origin" });
  const data = await resp.json();
  if (data.auth_enabled && !data.user) {
    location.href = "/login.html";
    return null;
  }
  const u = data.user;
  if (u) {
    $("who").textContent =
      (u.display_name || u.username) + (u.is_admin ? "（超管）" : "");
  }
  const showAdmin = !data.auth_enabled || !!(u && u.is_admin);
  const navSettings = $("navSettings");
  if (navSettings) navSettings.style.display = showAdmin ? "" : "none";
  const navPucVersion = $("navPucVersion");
  if (navPucVersion) {
    const hidePuc = !!(data.auth_enabled && !u);
    navPucVersion.style.display = hidePuc ? "none" : "";
  }
  return u;
}

async function loadList() {
  const box = $("list");
  try {
    const resp = await fetch("/api/suggestions", { credentials: "same-origin" });
    const data = await resp.json();
    if (resp.status === 401) {
      location.href = "/login.html";
      return;
    }
    if (!resp.ok) throw new Error(apiDetail(data, resp.statusText));
    const items = data.items || [];
    if (!items.length) {
      box.innerHTML = '<div style="color:var(--muted)">暂无建议</div>';
      return;
    }
    box.innerHTML = items
      .map((it) => {
        const name = escapeHtml(it.display_name || it.username || "未知用户");
        const id = escapeHtml(String(it.id));
        const raw = String(it.content || "");
        const status = it.status === "done" ? "done" : "pending";
        const viewActions = [];
        if (it.can_edit) {
          viewActions.push(
            `<button class="btn" type="button" data-id="${id}" onclick="startEdit(this)">修改</button>`
          );
        }
        if (it.can_delete) {
          viewActions.push(
            `<button class="btn danger" type="button" data-id="${id}" onclick="deleteItem(this)">删除</button>`
          );
        }
        const statusCtl = it.can_set_status
          ? `<label class="status-ctl">状态
              <select data-id="${id}" onchange="changeStatus(this)">
                <option value="pending"${status === "pending" ? " selected" : ""}>待处理</option>
                <option value="done"${status === "done" ? " selected" : ""}>已完成</option>
              </select>
            </label>`
          : `<span class="tag ${statusClass(status)}">${statusLabel(status)}</span>`;
        const editActions = it.can_edit
          ? `<div class="actions">
              <button class="btn primary" type="button" data-id="${id}" onclick="saveEdit(this)">保存</button>
              <button class="btn" type="button" onclick="cancelEdit(this)">取消</button>
            </div>`
          : "";
        const lockedHint =
          status === "done" && !it.can_edit
            ? `<div class="hint-locked">已完成，内容不可再修改</div>`
            : "";
        return `<div class="item" data-id="${id}" data-status="${status}">
          <div class="meta">
            <span>发起人：${name}</span>
            ${statusCtl}
            <span>${fmtTime(it.updated_at)}</span>
          </div>
          <div class="content">${escapeHtml(raw)}</div>
          <div class="edit-box">
            <textarea>${escapeHtml(raw)}</textarea>
            ${editActions}
          </div>
          ${lockedHint}
          ${
            viewActions.length
              ? `<div class="actions actions-view">${viewActions.join("")}</div>`
              : ""
          }
        </div>`;
      })
      .join("");
  } catch (e) {
    box.innerHTML = `<div style="color:var(--danger)">${escapeHtml(e.message)}</div>`;
  }
}

async function createItem() {
  const content = ($("content").value || "").trim();
  if (!content) {
    setMsg("请填写建议内容", false);
    return;
  }
  const btn = $("createBtn");
  btn.disabled = true;
  try {
    const resp = await fetch("/api/suggestions", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ content }),
    });
    const data = await resp.json();
    if (!resp.ok) throw new Error(apiDetail(data, resp.statusText));
    $("content").value = "";
    setMsg("已提交（待处理）", true);
    setListMsg("");
    await loadList();
  } catch (e) {
    setMsg(e.message, false);
  } finally {
    btn.disabled = false;
  }
}

function startEdit(btn) {
  const item = btn.closest(".item");
  if (!item) return;
  if (item.getAttribute("data-status") === "done") {
    setListMsg("已完成的建议不可再修改", false);
    return;
  }
  document.querySelectorAll(".item.editing").forEach((el) => {
    if (el !== item) el.classList.remove("editing");
  });
  item.classList.add("editing");
  const ta = item.querySelector(".edit-box textarea");
  if (ta) {
    ta.focus();
    ta.setSelectionRange(ta.value.length, ta.value.length);
  }
  setListMsg("正在编辑，保存后写入数据库", true);
}

function cancelEdit(btn) {
  const item = btn.closest(".item");
  if (!item) return;
  const view = item.querySelector(".content");
  const ta = item.querySelector(".edit-box textarea");
  if (view && ta) ta.value = view.textContent;
  item.classList.remove("editing");
  setListMsg("");
}

async function saveEdit(btn) {
  const id = btn.getAttribute("data-id");
  const item = btn.closest(".item");
  if (!id || !item) return;
  const ta = item.querySelector(".edit-box textarea");
  const content = ((ta && ta.value) || "").trim();
  if (!content) {
    setListMsg("内容不能为空", false);
    return;
  }
  btn.disabled = true;
  setListMsg("保存中…");
  try {
    const resp = await fetch("/api/suggestions/" + encodeURIComponent(id), {
      method: "PUT",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ content }),
    });
    let data = {};
    try {
      data = await resp.json();
    } catch (_) {}
    if (!resp.ok) throw new Error(apiDetail(data, resp.statusText || "HTTP " + resp.status));
    setListMsg("已保存并入库", true);
    await loadList();
  } catch (e) {
    setListMsg("修改失败：" + e.message, false);
  } finally {
    btn.disabled = false;
  }
}

async function changeStatus(sel) {
  const id = sel.getAttribute("data-id");
  const status = sel.value;
  if (!id) return;
  sel.disabled = true;
  setListMsg("更新状态中…");
  try {
    const resp = await fetch("/api/suggestions/" + encodeURIComponent(id), {
      method: "PUT",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ status }),
    });
    let data = {};
    try {
      data = await resp.json();
    } catch (_) {}
    if (!resp.ok) throw new Error(apiDetail(data, resp.statusText || "HTTP " + resp.status));
    setListMsg("状态已更新为「" + statusLabel(status) + "」", true);
    await loadList();
  } catch (e) {
    setListMsg("状态更新失败：" + e.message, false);
    await loadList();
  } finally {
    sel.disabled = false;
  }
}

async function deleteItem(btn) {
  const id = btn.getAttribute("data-id");
  if (!id || !confirm("确定删除该建议？仅超级管理员可删除。")) return;
  try {
    const resp = await fetch("/api/suggestions/" + encodeURIComponent(id), {
      method: "DELETE",
      credentials: "same-origin",
    });
    const data = await resp.json();
    if (!resp.ok) throw new Error(apiDetail(data, resp.statusText));
    setListMsg("已删除", true);
    await loadList();
  } catch (e) {
    setListMsg("删除失败：" + e.message, false);
  }
}

$("createBtn").addEventListener("click", createItem);
loadMe().then(() => loadList());
