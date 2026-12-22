(() => {
  "use strict";

  const byId = (id) => document.getElementById(id);
  const searchForm = byId("authorizationSearch");
  const search = byId("authorizationUserSearch");
  const lookup = byId("authorizationLookup");
  const lookupFeedback = byId("authorizationLookupFeedback");
  const userList = byId("authorizationUserList");
  const noUsers = byId("authorizationNoUsers");
  const pager = byId("authorizationPager");
  const pageRange = byId("authorizationPageRange");
  const previous = byId("authorizationPrevious");
  const next = byId("authorizationNext");
  const loadStatus = byId("authorizationLoadStatus");
  const loadRetry = byId("authorizationRetry");
  const editorLoad = byId("authorizationEditorLoad");
  const historyLoad = byId("authorizationHistoryLoad");
  const historyRetry = byId("authorizationHistoryRetry");
  const content = byId("authorizationContent");
  const tabs = [...content.querySelectorAll('[role="tab"]')];
  const noTarget = byId("authorizationNoTarget");
  const adminTarget = byId("authorizationAdminTarget");
  const directoryTarget = byId("authorizationDirectoryTarget");
  const form = byId("authorizationForm");
  const groups = byId("authorizationGroups");
  const revokeOnly = byId("authorizationRevokeOnly");
  const target = byId("authorizationTarget");
  const actions = byId("authorizationActions");
  const save = byId("authorizationSave");
  const reset = byId("authorizationReset");
  const feedback = byId("authorizationFeedback");
  const auditList = byId("authorizationAudit");
  const noAudit = byId("authorizationNoAudit");
  const dateFormat = new Intl.DateTimeFormat("zh-CN", { dateStyle: "medium", timeStyle: "short" });
  const drafts = new Map();
  const pageSize = 20;
  let selected = null;
  let users = [];
  let permissions = [];
  let saving = false;
  let lookingUp = false;
  let pagination = null;
  let activeQuery = "";
  let loaded = false;
  let initialPending = false;

  function selectTab(tab) {
    for (const button of tabs) {
      const active = button === tab;
      button.setAttribute("aria-selected", String(active));
      button.tabIndex = active ? 0 : -1;
      button.classList.toggle("on", active);
      byId(button.getAttribute("aria-controls")).hidden = !active;
    }
  }

  function syncTab() {
    const historyView = new URLSearchParams(location.search).get("view") === "history";
    const tab = tabs[historyView ? 1 : 0];
    const activeElement = document.activeElement;
    const focusedPanel = activeElement.closest('[role="tabpanel"]');
    if (tabs.includes(activeElement) || (focusedPanel && focusedPanel.id !== tab.getAttribute("aria-controls"))) {
      tab.focus();
    }
    selectTab(tab);
  }

  for (const [index, tab] of tabs.entries()) {
    tab.addEventListener("click", () => {
      if (tab.getAttribute("aria-selected") === "true") return;
      const url = new URL(location.href);
      if (index === 1) url.searchParams.set("view", "history");
      else url.searchParams.delete("view");
      history.pushState(null, "", url);
      selectTab(tab);
    });
    tab.addEventListener("keydown", (event) => {
      const next = { ArrowLeft: 1 - index, ArrowRight: 1 - index, Home: 0, End: 1 }[event.key];
      if (next === undefined) return;
      event.preventDefault();
      tabs[next].focus();
      tabs[next].click();
    });
  }
  window.addEventListener("popstate", syncTab);
  syncTab();

  function element(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text) node.textContent = text;
    return node;
  }

  async function request(url, options) {
    const response = await fetch(url, { credentials: "same-origin", cache: "no-store", ...options });
    if (response.status === 401) {
      location.href = "/login.html";
      throw new Error("请先登录");
    }
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      const message = data.error?.message || data.detail;
      const error = new Error(typeof message === "string" ? message : "操作失败（" + response.status + "）");
      error.status = response.status;
      throw error;
    }
    return data;
  }

  function accountName(displayName, username) {
    if (displayName && username && displayName !== username) return displayName + "（" + username + "）";
    return displayName || username || "—";
  }

  function showFeedback(text, error = false) {
    feedback.textContent = text;
    feedback.toggleAttribute("data-error", error);
  }

  function canEdit(user) {
    return user && user.role !== "admin" && (!user.directory_only || user.can_pregrant);
  }

  function controlEditor() {
    const editable = canEdit(selected);
    const dirty = editable && drafts.has(selected.id);
    const busy = !loaded || saving || lookingUp;
    actions.hidden = !editable;
    save.disabled = busy || !dirty;
    reset.disabled = busy || !dirty;
    search.disabled = busy;
    lookup.disabled = busy;
    previous.disabled = busy || !pagination || pagination.page <= 1;
    next.disabled = busy || !pagination || pagination.page * pagination.page_size >= pagination.total;
    userList.querySelectorAll("button").forEach((button) => { button.disabled = busy; });
    groups.querySelectorAll("input").forEach((input) => {
      input.disabled = !editable || busy || input.dataset.canChange !== "true";
    });
  }

  function paintUsers(focusId) {
    const items = document.createDocumentFragment();
    let resumeFocus;
    for (const user of users) {
      const entry = element("li");
      const button = element("button", "authorization-user");
      const role = user.user_attribute || (user.role === "admin" ? "超级管理员" : "普通用户");
      const status = user.login_status || (user.directory_only ? "never" : "offline");
      const statusLabel = status === "online" ? "在线" : "未登录";
      const draftLabel = drafts.has(user.id) ? " · 有未保存修改" : "";
      button.type = "button";
      button.disabled = saving || lookingUp;
      button.setAttribute("aria-pressed", String(selected?.id === user.id));
      button.append(
        element("strong", "", accountName(user.display_name, user.username)),
        (() => {
          const meta = element("span", "authorization-user-meta");
          const login = element("span", "authorization-login-status " + status);
          login.append(element("i", "", ""), document.createTextNode(statusLabel));
          meta.append(login, element("span", "authorization-user-attribute", role + draftLabel));
          return meta;
        })()
      );
      button.addEventListener("click", () => {
        selected = user;
        showFeedback("");
        paintUsers(user.id);
        paintPermissions();
      });
      if (user.id === focusId) resumeFocus = button;
      entry.append(button);
      items.append(entry);
    }
    noUsers.hidden = Boolean(users.length);
    userList.replaceChildren(items);
    resumeFocus?.focus();
  }

  function paintPagination() {
    pager.hidden = !pagination;
    if (!pagination) return;
    const { page, page_size: size, total } = pagination;
    const start = total ? (page - 1) * size + 1 : 0;
    const end = Math.min(page * size, total);
    pageRange.textContent = total ? `第 ${start}–${end} 项，共 ${total} 个账号` : "共 0 个账号";
  }

  function setDraft(user, keys) {
    const current = new Set(user.permissions);
    if (current.size === keys.length && keys.every((key) => current.has(key))) {
      drafts.delete(user.id);
    } else {
      drafts.set(user.id, keys);
    }
  }

  function updateDraft() {
    const picked = [...groups.querySelectorAll("input[data-can-change='true']:checked")].map((input) => input.value);
    setDraft(selected, picked);
    showFeedback("");
    paintUsers();
    controlEditor();
  }

  function paintPermissions() {
    target.textContent = selected ? accountName(selected.display_name, selected.username) : "";
    noTarget.hidden = Boolean(selected);
    adminTarget.hidden = selected?.role !== "admin";
    directoryTarget.hidden = !selected?.directory_only;
    directoryTarget.textContent = selected?.can_pregrant
      ? "可提前分配权限，账号登录工作台后生效。"
      : "当前尚未在人员目录中确认该账号。";
    groups.hidden = !selected || Boolean(selected.directory_only && !selected.can_pregrant);
    revokeOnly.hidden = !selected?.revoke_only || Boolean(selected.directory_only);
    const savedKeys = selected?.permissions || [];
    const selectedKeys = new Set(drafts.get(selected?.id) || savedKeys);
    const entries = new Map();
    for (const permission of permissions) {
      const group = permission.group || "其他";
      if (!entries.has(group)) {
        const fieldset = element("fieldset", "authorization-group");
        fieldset.append(element("legend", "", group));
        entries.set(group, fieldset);
      }
      const row = element("label", "authorization-permission");
      const checkbox = element("input");
      const label = element("span");
      checkbox.type = "checkbox";
      checkbox.value = permission.key;
      checkbox.dataset.canChange = String(
        permission.delegable && (!selected?.revoke_only || savedKeys.includes(permission.key))
      );
      checkbox.checked = selectedKeys.has(permission.key);
      checkbox.addEventListener("change", updateDraft);
      label.append(element("strong", "", permission.label));
      if (permission.description) label.append(element("span", "muted", permission.description));
      row.append(checkbox, label);
      if (!permission.delegable) row.append(element("span", "ui-badge", "仅超级管理员"));
      entries.get(group).append(row);
    }
    groups.replaceChildren(...entries.values());
    controlEditor();
  }

  function paintAudit(events) {
    const names = new Map(permissions.map((permission) => [permission.key, permission.label]));
    const items = document.createDocumentFragment();
    for (const entry of events) {
      const item = element("li");
      const actor = accountName(entry.actor_display_name, entry.actor_username || entry.actor_id);
      const user = accountName(entry.display_name, entry.username || entry.user_id);
      const heading = element("div", "authorization-audit-heading");
      heading.append(element("strong", "", user), element("span", "muted", "操作人 " + actor));
      item.append(heading);
      const date = new Date(entry.created_at);
      if (!Number.isNaN(date.getTime())) {
        const time = element("time", "muted", dateFormat.format(date));
        time.dateTime = entry.created_at;
        item.append(time);
      }
      for (const [keys, label, tone] of [[entry.added, "授予", "granted"], [entry.removed, "撤回", "revoked"]]) {
        if (!keys?.length) continue;
        const change = element("div", "authorization-audit-change");
        change.append(
          element("span", "authorization-audit-badge " + tone, label),
          element("span", "", keys.map((key) => names.get(key) || key).join("、"))
        );
        item.append(change);
      }
      items.append(item);
    }
    noAudit.hidden = Boolean(items.childElementCount);
    auditList.replaceChildren(items);
  }

  function showLookupFeedback(text, error = false) {
    lookupFeedback.textContent = text;
    lookupFeedback.toggleAttribute("data-error", error);
  }

  function directoryUrl(page, username = "") {
    const params = new URLSearchParams({ page, page_size: pageSize });
    if (username) params.set("username", username);
    return "/api/authorization?" + params;
  }

  async function requestPage(page, username, options) {
    const data = await request(directoryUrl(page, username), options);
    if (!data.pagination || !Array.isArray(data.users) || !Array.isArray(data.permissions) || !Array.isArray(data.audit)) {
      throw new Error("账号目录返回了旧版数据。请重新打开授权管理后重试。");
    }
    return data;
  }

  function reconcileDraft(user) {
    if (!canEdit(user)) {
      drafts.delete(user.id);
    } else if (drafts.has(user.id)) {
      const draft = drafts.get(user.id);
      setDraft(user, user.revoke_only ? draft.filter((key) => user.permissions.includes(key)) : draft);
    }
  }

  async function loadPage(page, username, focusControl) {
    if (!loaded || lookingUp) return;
    lookingUp = true;
    userList.setAttribute("aria-busy", "true");
    controlEditor();
    showLookupFeedback("正在加载账号…");
    try {
      const data = await requestPage(page, username);
      users = data.users;
      permissions = data.permissions;
      pagination = data.pagination;
      activeQuery = username;
      const url = new URL(location.href);
      if (username) url.searchParams.set("q", username);
      else url.searchParams.delete("q");
      history.replaceState(history.state, "", url);
      for (const user of users) {
        reconcileDraft(user);
        if (selected?.id === user.id) selected = user;
      }
      paintUsers();
      userList.scrollTop = 0;
      paintPagination();
      paintPermissions();
      paintAudit(data.audit);
      showLookupFeedback("");
    } catch (error) {
      showLookupFeedback(error.message, true);
    } finally {
      lookingUp = false;
      userList.removeAttribute("aria-busy");
      controlEditor();
      if (focusControl && !byId("authorizationAssign").hidden && document.activeElement === document.body) {
        if (!focusControl.disabled) focusControl.focus();
        else if (focusControl === previous && !next.disabled) next.focus();
        else if (focusControl === next && !previous.disabled) previous.focus();
        else if (!search.disabled) search.focus();
      }
    }
  }

  previous.addEventListener("click", () => {
    if (!previous.disabled) loadPage(pagination.page - 1, activeQuery, previous);
  });
  next.addEventListener("click", () => {
    if (!next.disabled) loadPage(pagination.page + 1, activeQuery, next);
  });
  search.addEventListener("input", () => {
    if (!search.value.trim() && activeQuery && !saving) loadPage(1, "", search);
  });
  searchForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (lookup.disabled) return;
    await loadPage(1, search.value.trim(), event.submitter || search);
  });
  reset.addEventListener("click", () => {
    if (reset.disabled) return;
    drafts.delete(selected.id);
    showFeedback("");
    paintUsers();
    paintPermissions();
  });

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!loaded || save.disabled) return;
    saving = true;
    controlEditor();
    showFeedback("正在保存权限…");
    try {
      const data = await request("/api/authorization/users/" + encodeURIComponent(selected.id), {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ permissions: drafts.get(selected.id) })
      });
      drafts.delete(selected.id);
      const index = users.indexOf(selected);
      paintAudit(data.audit);
      if (data.user.revoke_only && !data.user.permissions.length) {
        if (index >= 0) users.splice(index, 1);
        selected = null;
        if (pagination) await loadPage(pagination.page, activeQuery);
      } else {
        if (index >= 0) users[index] = data.user;
        selected = data.user;
      }
      paintUsers();
      paintPermissions();
      showFeedback("权限已保存");
    } catch (error) {
      showFeedback(error.message, true);
    } finally {
      saving = false;
      controlEditor();
    }
  });

  async function load() {
    if (loaded || initialPending) return;
    initialPending = true;
    const retryFocused = [loadRetry, historyRetry].includes(document.activeElement);
    const query = (new URLSearchParams(location.search).get("q") || "").trim();
    search.value = query;
    userList.setAttribute("aria-busy", "true");
    loadStatus.textContent = "正在加载账号与权限…";
    historyLoad.textContent = "正在加载变更记录…";
    editorLoad.textContent = "等待权限数据…";
    loadStatus.removeAttribute("data-error");
    historyLoad.removeAttribute("data-error");
    loadRetry.hidden = true;
    historyRetry.hidden = true;
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 20000);
    try {
      const data = await requestPage(1, query, { signal: controller.signal });
      activeQuery = query;
      users = data.users;
      permissions = data.permissions;
      pagination = data.pagination;
      loaded = true;
      paintUsers();
      paintPagination();
      paintPermissions();
      paintAudit(data.audit);
      loadStatus.parentElement.hidden = true;
      historyLoad.parentElement.hidden = true;
      editorLoad.hidden = true;
    } catch (error) {
      const message = controller.signal.aborted ? "加载超时，请重新加载。" : error.message;
      loadStatus.textContent = message;
      historyLoad.textContent = message;
      editorLoad.textContent = "账号与权限尚未加载。";
      loadStatus.setAttribute("data-error", "");
      historyLoad.setAttribute("data-error", "");
      loadRetry.hidden = error.status === 403;
      historyRetry.hidden = loadRetry.hidden;
    } finally {
      clearTimeout(timeout);
      initialPending = false;
      userList.removeAttribute("aria-busy");
      controlEditor();
      if (retryFocused && document.activeElement === document.body) {
        const historyVisible = !byId("authorizationHistory").hidden;
        const control = historyVisible
          ? (historyRetry.hidden ? tabs[1] : historyRetry)
          : (loaded ? search : loadRetry.hidden ? tabs[0] : loadRetry);
        control.focus();
      }
    }
  }

  loadRetry.addEventListener("click", load);
  historyRetry.addEventListener("click", load);
  window.hidePageEnter?.();
  load();
})();
