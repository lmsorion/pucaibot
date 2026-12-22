(() => {
  "use strict";

  const byId = (id) => document.getElementById(id);
  const dateFormat = new Intl.DateTimeFormat("zh-CN", { dateStyle: "medium", timeStyle: "short" });
  const allowedFile = /\.html?$/i;
  const actionIcons = {
  "预览": "<svg width=\"14\" height=\"14\" viewBox=\"0 0 24 24\" fill=\"none\" stroke=\"currentColor\" stroke-width=\"2\" stroke-linecap=\"round\" stroke-linejoin=\"round\" aria-hidden=\"true\"><path d=\"M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z\"/><circle cx=\"12\" cy=\"12\" r=\"3\"/></svg>",
  "下载": "<svg width=\"14\" height=\"14\" viewBox=\"0 0 24 24\" fill=\"none\" stroke=\"currentColor\" stroke-width=\"2\" stroke-linecap=\"round\" stroke-linejoin=\"round\" aria-hidden=\"true\"><path d=\"M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4\"/><polyline points=\"7 10 12 15 17 10\"/><line x1=\"12\" y1=\"15\" x2=\"12\" y2=\"3\"/></svg>",
  "删除": "<svg width=\"14\" height=\"14\" viewBox=\"0 0 24 24\" fill=\"none\" stroke=\"currentColor\" stroke-width=\"2\" stroke-linecap=\"round\" stroke-linejoin=\"round\" aria-hidden=\"true\"><polyline points=\"3 6 5 6 21 6\"/><path d=\"M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2\"/><line x1=\"10\" y1=\"11\" x2=\"10\" y2=\"17\"/><line x1=\"14\" y1=\"11\" x2=\"14\" y2=\"17\"/></svg>",
  "编辑": "<svg width=\"14\" height=\"14\" viewBox=\"0 0 24 24\" fill=\"none\" stroke=\"currentColor\" stroke-width=\"2\" aria-hidden=\"true\"><path d=\"m4 16 12-12 4 4L8 20H4z\"/></svg>",
  "重传覆盖": "<svg width=\"14\" height=\"14\" viewBox=\"0 0 24 24\" fill=\"none\" stroke=\"currentColor\" stroke-width=\"2\" aria-hidden=\"true\"><path d=\"M12 16V4m-5 5 5-5 5 5M4 16v4h16v-4\"/></svg>"
};
  const maxFileSize = 30 * 1024 * 1024;

  function node(tag, className, text) {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (text !== undefined) element.textContent = text;
    return element;
  }

  function formatDate(value) {
    if (!value) return "";
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? "" : dateFormat.format(date);
  }

  function formatSize(value) {
    const size = Number(value);
    if (!Number.isFinite(size) || size < 0) return "";
    if (size < 1024) return size + " B";
    if (size < 1024 ** 2) return (size / 1024).toFixed(1) + " KB";
    return (size / 1024 ** 2).toFixed(1) + " MB";
  }

  function feedback(element, message, status = "") {
    element.textContent = message;
    element.dataset.status = status;
  }

  async function api(url, options = {}) {
    const response = await fetch(url, { credentials: "same-origin", cache: "no-store", ...options });
    if (response.status === 401) {
      location.href = "/login.html";
      throw new Error("请先登录");
    }
    if (response.status === 204) return null;
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      const message = data.error?.message || data.detail;
      throw new Error(typeof message === "string" ? message : "操作失败（" + response.status + "）");
    }
    return data;
  }

  function catalog(query = "", page = 1) {
    const params = new URLSearchParams({ page });
    if (query) params.set("q", query);
    return api("/api/manuals/catalog?" + params.toString());
  }

  function sameOriginUrl(value) {
    if (!value) return "";
    try {
      const link = new URL(value, location.origin);
      return link.origin === location.origin && /^https?:$/.test(link.protocol) ? link.href : "";
    } catch {
      return "";
    }
  }

  function catalogPage() {
    const search = byId("manualSearch");
    const query = byId("manualQuery");
    const clear = byId("manualClearSearch");
    const status = byId("manualCatalogStatus");
    const groups = byId("manualGroups");
    const upload = byId("manualUploadLink");
    const dialog = byId("manualPreview");
    const frame = byId("manualPreviewFrame");
    const previewTitle = byId("manualPreviewTitle");
    const previewViewport = byId("manualPreviewViewport");
    const previewZoom = byId("manualPreviewZoom");
    const previewDownload = byId("manualPreviewDownload");
    const previewState = byId("manualPreviewState");
    const previewStateTitle = byId("manualPreviewStateTitle");
    const previewStateText = byId("manualPreviewStateText");
    const previewRetry = byId("manualPreviewRetry");
    const edit = byId("manualEdit");
    const editForm = byId("manualEditForm");
    const renameField = byId("manualRenameField");
    const renameInput = byId("manualRenameFilename");
    const deletePrompt = byId("manualDeletePrompt");
    const editStatus = byId("manualEditStatus");
    const changeStatus = byId("manualChangeStatus");
    const editCancel = byId("manualEditCancel");
    const editSave = byId("manualEditSave");
    const editVersionsField = byId("manualEditVersionsField");
    const editVersionQuery = byId("manualEditVersionQuery");
    const editVersionChips = byId("manualEditVersionChips");
    const editVersionOptions = byId("manualEditVersionOptions");
    let request = 0;
    let activeTerm = "";
    let previewSequence = 0;
    let previewTimer = 0;
    let currentPreview = null;
    let currentEdit = null;
    let saving = false;
    let availableVersions = [];
    let versionRequest;
    let page = 1;
    const versionLabels = new Map();
    const selectedManuals = new Set();
    const exports = new Map();
    const exportEndpoint = "/api/manuals/export-jobs";
    const selectedExportKey = "selected";
    const exportRequestTimeout = 15000;
    const exportWaitLimit = 8 * 60 * 1000;

    function renderExport(control) {
      const key = control.dataset.manualExport;
      const state = exports.get(key);
      const button = control.querySelector("button");
      const download = control.querySelector("a");
      button.disabled = state?.kind === "running" || (key === selectedExportKey && !selectedManuals.size);
      button.setAttribute("aria-busy", String(state?.kind === "running"));
      feedback(control.querySelector("[role='status']"), state?.message, state?.kind);
      download.hidden = !state?.url;
      if (state?.url) download.href = state.url;
      else download.removeAttribute("href");
    }

    function updateExport(key, state) {
      exports.set(key, state);
      const control = document.querySelector("[data-manual-export='" + CSS.escape(key) + "']");
      if (control) renderExport(control);
    }

    function exportControl(control, key, label, getPayload) {
      control.dataset.manualExport = key;
      const button = node("button", "ui-btn ui-btn-sm", label);
      button.type = "button";
      if (key === selectedExportKey) button.id = "manualExportSelected";
      const exportStatus = node("span", "manuals-export-status");
      exportStatus.setAttribute("role", "status");
      const download = node("a", "ui-btn ui-btn-sm", "下载压缩包");
      download.download = "";
      control.append(button, exportStatus, download);
      button.addEventListener("click", (event) => {
        event.preventDefault();
        exportManuals(key, getPayload());
      });
      download.addEventListener("click", (event) => event.stopPropagation());
      renderExport(control);
      return control;
    }

    async function requestExport(url, options = {}) {
      const controller = new AbortController();
      const timeout = setTimeout(() => controller.abort(), exportRequestTimeout);
      try {
        return await api(url, { ...options, signal: controller.signal });
      } catch (error) {
        if (controller.signal.aborted) throw new Error("打包请求超时，请检查网络后重试。");
        throw error;
      } finally {
        clearTimeout(timeout);
      }
    }

    async function exportManuals(key, payload) {
      if (exports.get(key)?.kind === "running" || (payload.ids && !payload.ids.length)) return;
      const deadline = Date.now() + exportWaitLimit;
      let message = "正在提交打包任务…";
      let slow = false;
      const showProgress = () => updateExport(key, {
        kind: "running",
        message: message + (slow ? "文件较多时需要一些时间，可继续浏览本页。" : "")
      });
      showProgress();
      const timer = setTimeout(() => {
        slow = true;
        showProgress();
      }, 8000);
      try {
        let job = await requestExport(exportEndpoint, {
          method: "POST",
          headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload)
        });
        if (!job?.id) throw new Error("无法创建打包任务，请重试。");
        const jobUrl = exportEndpoint + "/" + encodeURIComponent(job.id);
        while (job.state === "queued" || job.state === "packing") {
          if (Date.now() >= deadline) throw new Error("等待打包超时，请稍后重试。");
          if (job.state === "queued") message = "打包任务排队中…";
          else {
            message = job.total ? "正在打包 " + job.done + " / " + job.total + " 份" : "正在打包";
            message += job.message ? " · " + job.message : "…";
          }
          showProgress();
          await new Promise((resolve) => setTimeout(resolve, 1000));
          job = await requestExport(jobUrl);
        }
        if (job.state !== "ready") throw new Error(job.message || "打包失败，请重试。");
        const url = jobUrl + "/download";
        updateExport(key, { kind: "ok", message: "打包完成", url });
        const link = node("a");
        link.href = url;
        link.download = "";
        link.click();
      } catch (error) {
        updateExport(key, { kind: "error", message: error.message });
      } finally {
        clearTimeout(timer);
      }
    }

    const selectedExport = exportControl(byId("manualSelectedExport"), selectedExportKey, "导出已勾选手册",
      () => ({ ids: [...selectedManuals] }));
    const editVersions = new Map();

    async function loadAvailableVersions() {
      versionRequest ||= (async () => {
        const first = await api("/api/version-management?page=1&page_size=100");
        const versions = [...(first.versions || [])];
        for (let page = 2; page <= Number(first.pages || 1); page += 1) {
          const data = await api("/api/version-management?page=" + page + "&page_size=100");
          versions.push(...(data.versions || []));
        }
        availableVersions = versions;
      })().catch((error) => {
        versionRequest = null;
        throw error;
      });
      await versionRequest;
    }

    function paintEditVersions() {
      const chips = document.createDocumentFragment();
      for (const version of editVersions.values()) {
        const chip = node("span", "manuals-version-chip");
        chip.append(node("span", "", version.name));
        const remove = node("button", "", "×");
        remove.type = "button";
        remove.addEventListener("click", () => { editVersions.delete(String(version.id)); paintEditVersions(); });
        chip.append(remove);
        chips.append(chip);
      }
      if (!editVersions.size) chips.append(node("span", "muted", "尚未选择版本"));
      editVersionChips.replaceChildren(chips);
      const term = editVersionQuery.value.trim().toLocaleLowerCase();
      const options = document.createDocumentFragment();
      for (const version of availableVersions.filter((item) => !term || item.name.toLocaleLowerCase().includes(term)).slice(0, 50)) {
        const button = node("button", "manuals-version-option");
        button.type = "button";
        button.dataset.selected = editVersions.has(String(version.id)) ? "1" : "0";
        button.append(node("span", "", version.name));
        button.addEventListener("click", () => {
          const key = String(version.id);
          if (editVersions.has(key)) editVersions.delete(key); else editVersions.set(key, version);
          paintEditVersions();
        });
        options.append(button);
      }
      editVersionOptions.replaceChildren(options);
    }

    function openEdit(manual, removing) {
      if (saving) return;
      currentEdit = { manual, removing };
      byId("manualEditTitle").textContent = removing ? "删除手册" : "修改手册";
      renameField.hidden = removing;
      editVersionsField.hidden = removing;
      renameInput.disabled = removing;
      renameInput.value = manual.filename;
      editVersions.clear();
      for (const id of manual.version_ids || []) {
        const version = availableVersions.find((item) => String(item.id) === String(id));
        editVersions.set(String(id), version || { id, name: versionLabels.get(String(id)) || String(id) });
      }
      editVersionQuery.value = "";
      paintEditVersions();
      deletePrompt.hidden = !removing;
      deletePrompt.textContent = removing
        ? "确认删除“" + manual.filename + "”？此手册将从所有关联版本移除。"
        : "";
      editSave.textContent = removing ? "确认删除" : "保存";
      editSave.classList.toggle("ui-btn-danger", removing);
      editSave.classList.toggle("ui-btn-primary", !removing);
      feedback(editStatus, "");
      feedback(changeStatus, "");
      edit.showModal();
      if (removing) editCancel.focus();
      else {
        const extension = manual.filename.match(allowedFile);
        renameInput.setSelectionRange(0, extension?.index ?? manual.filename.length);
        const editing = currentEdit;
        loadAvailableVersions().then(() => {
          if (edit.open && currentEdit === editing) paintEditVersions();
        }).catch((error) => {
          if (edit.open && currentEdit === editing) feedback(editStatus, error.message, "error");
        });
      }
    }

    editCancel.addEventListener("click", () => edit.close());
    edit.addEventListener("cancel", (event) => {
      if (saving) event.preventDefault();
    });
    editForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      if (saving || !currentEdit) return;
      const { manual, removing } = currentEdit;
      const filename = renameInput.value.trim();
      const versionsUnchanged = JSON.stringify([...editVersions.keys()].sort()) === JSON.stringify((manual.version_ids || []).map(String).sort());
      if (!removing && ((!filename || filename === manual.filename) && versionsUnchanged)) {
        feedback(editStatus, "请修改文件名或适用版本。", "error");
        renameInput.focus();
        return;
      }
      if (!removing && !editVersions.size) {
        feedback(editStatus, "请至少选择一个适用版本。", "error");
        editVersionQuery.focus();
        return;
      }
      saving = true;
      editCancel.disabled = true;
      editSave.disabled = true;
      renameInput.disabled = true;
      feedback(editStatus, removing ? "正在删除…" : "正在保存…");
      try {
        const url = "/api/manuals/" + encodeURIComponent(manual.id);
        await api(url, removing ? { method: "DELETE" } : {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ filename, version_ids: [...editVersions.keys()] })
        });
        await load(activeTerm, page);
        edit.close();
        feedback(changeStatus, removing ? "手册已删除。" : "手册名称和版本已修改。", "ok");
        if (document.activeElement === document.body) query.focus();
      } catch (error) {
        feedback(editStatus, error.message, "error");
      } finally {
        saving = false;
        editCancel.disabled = false;
        editSave.disabled = false;
        renameInput.disabled = removing;
      }
    });
    editVersionQuery.addEventListener("input", paintEditVersions);

    function setPreviewState(kind, title, text, retry = false) {
      previewState.dataset.state = kind;
      previewStateTitle.textContent = title;
      previewStateText.textContent = text;
      previewRetry.hidden = !retry;
      previewState.hidden = false;
    }

    async function loadPreview() {
      if (!currentPreview) return;
      const sequence = ++previewSequence;
      if (previewTimer) clearTimeout(previewTimer);
      frame.hidden = true;
      frame.removeAttribute("src");
      setPreviewState("loading", "正在加载预览", "首次打开或手册资源较多时可能需要一些时间，请稍候。");
      previewTimer = setTimeout(() => {
        if (sequence !== previewSequence) return;
        setPreviewState("slow", "预览加载时间较长", "网络较慢、资源较多或预览加载失败。可以继续等待，也可以重新加载。", true);
      }, 20000);
      try {
        const result = await api(currentPreview.url);
        if (sequence !== previewSequence || !dialog.open) return;
        const url = sameOriginUrl(result.url);
        if (!url) throw new Error("预览地址无效");
        frame.src = url;
      } catch (error) {
        if (sequence !== previewSequence || !dialog.open) return;
        clearTimeout(previewTimer);
        setPreviewState("error", "预览加载失败", error.message, true);
      }
    }

    function preview(manual, previewUrl, downloadUrl) {
      const title = manual.title || manual.filename;
      previewTitle.textContent = title;
      previewTitle.title = title;
      frame.title = title;
      previewZoom.value = "1";
      previewViewport.style.removeProperty("--manual-preview-zoom");
      previewDownload.hidden = !downloadUrl;
      if (downloadUrl) {
        previewDownload.href = downloadUrl;
        previewDownload.download = manual.filename;
      }
      currentPreview = { url: previewUrl, hasText: manual.preview_has_text !== false };
      dialog.showModal();
      loadPreview();
    }

    frame.addEventListener("load", () => {
      if (!currentPreview || !frame.getAttribute("src")) return;
      if (previewTimer) clearTimeout(previewTimer);
      frame.hidden = false;
      if (!currentPreview.hasText) {
        setPreviewState("empty", "未检测到可见文字", "手册可能没有正文，也可能只包含图片。可查看预览或下载原文件确认。", true);
        return;
      }
      setPreviewState("success", "预览加载完成", "手册内容已加载。", false);
      const sequence = previewSequence;
      setTimeout(() => {
        if (sequence === previewSequence) previewState.hidden = true;
      }, 800);
    });
    frame.addEventListener("error", () => {
      if (previewTimer) clearTimeout(previewTimer);
      frame.hidden = true;
      setPreviewState("error", "预览加载失败", "请检查网络后重新加载，或直接下载原文件查看。", true);
    });
    previewRetry.addEventListener("click", loadPreview);
    previewZoom.addEventListener("change", () => {
      previewViewport.style.setProperty("--manual-preview-zoom", previewZoom.value);
    });
    dialog.addEventListener("close", () => {
      previewSequence += 1;
      currentPreview = null;
      if (previewTimer) clearTimeout(previewTimer);
      frame.hidden = true;
      frame.removeAttribute("src");
    });
    dialog.addEventListener("click", (event) => {
      if (event.target === dialog) dialog.close();
    });

    function manualRow(manual) {
      const row = node("li", "manuals-row");
      const copy = node("div", "manuals-row-copy");
      const title = manual.title || manual.filename;
      const uploadedBy = manual.uploaded_by || {};
      const uploader = uploadedBy.display_name || uploadedBy.username || uploadedBy.id;
      const details = [
        manual.filename === title ? "" : manual.filename,
        formatSize(manual.size),
        formatDate(manual.created_at),
        uploader ? "上传人 " + uploader : ""
      ].filter(Boolean);
      copy.append(node("h3", "", title));
      if (details.length) copy.append(node("p", "manuals-meta", details.join(" · ")));

      const actions = node("div", "manuals-actions");
      const checkbox = node("input");
      checkbox.type = "checkbox";
      checkbox.checked = selectedManuals.has(manual.id);
      checkbox.dataset.manualSelection = manual.id;
      checkbox.setAttribute("aria-label", "选择 " + title);
      checkbox.addEventListener("change", () => {
        if (checkbox.checked) selectedManuals.add(manual.id);
        else selectedManuals.delete(manual.id);
        renderExport(selectedExport);
        for (const item of groups.querySelectorAll("[data-manual-selection]")) {
          if (item.dataset.manualSelection === manual.id) item.checked = checkbox.checked;
        }
      });
      actions.append(checkbox);
      const previewUrl = sameOriginUrl(manual.preview_refresh_url);
      const downloadUrl = sameOriginUrl(manual.download_url);
      if (previewUrl) {
        const button = iconAction("button", "预览", "◉");
        button.type = "button";
        button.addEventListener("click", () => preview(manual, previewUrl, downloadUrl));
        actions.append(button);
      }
      if (downloadUrl) {
        const link = iconAction("a", "下载", "↓");
        link.href = downloadUrl;
        link.download = manual.filename;
        actions.append(link);
      }
      if (manual.can_rename ?? manual.can_manage) {
        const rename = iconAction("button", "编辑", "✎");
        rename.type = "button";
        rename.setAttribute("aria-label", "编辑 " + manual.filename);
        rename.addEventListener("click", () => openEdit(manual, false));
        actions.append(rename);
        const replace = iconAction("button", "重传覆盖");
        replace.type = "button";
        const fileInput = node("input");
        fileInput.type = "file";
        fileInput.accept = ".html,.htm";
        fileInput.hidden = true;
        replace.addEventListener("click", () => fileInput.click());
        fileInput.addEventListener("change", async () => {
          const file = fileInput.files[0];
          fileInput.value = "";
          if (!file || !confirm("用“" + file.name + "”覆盖“" + title + "”？")) return;
          const body = new FormData();
          body.set("file", file);
          replace.disabled = true;
          try {
            await api("/api/manuals/" + encodeURIComponent(manual.id) + "/replace", { method: "POST", body });
            await load(activeTerm, page);
            feedback(changeStatus, "已重传覆盖。", "ok");
          } catch (error) {
            feedback(changeStatus, error.message, "error");
          } finally {
            replace.disabled = false;
          }
        });
        actions.append(replace, fileInput);
      }
      if (manual.can_delete ?? manual.can_manage) {
        const remove = iconAction("button", "删除", "×");
        remove.classList.add("ui-btn-danger");
        remove.type = "button";
        remove.setAttribute("aria-label", "删除 " + manual.filename);
        remove.addEventListener("click", () => openEdit(manual, true));
        actions.append(remove);
      }
      row.append(copy, actions);
      return row;
    }

    function iconAction(tag, label) {
      const control = node(tag, "btn sm icon");
      control.innerHTML = actionIcons[label];
      control.title = label;
      control.setAttribute("aria-label", label);
      return control;
    }

    async function load(term = query.value.trim(), requestedPage = 1) {
      const current = ++request;
      activeTerm = term;
      clear.hidden = !term && !query.value.trim();
      groups.setAttribute("aria-busy", "true");
      feedback(status, "正在加载手册…");
      try {
        const data = await catalog(term, requestedPage);
        if (current !== request) return;
        upload.hidden = data.can_manage === false;
        const manuals = data.manuals || [];
        const versions = data.versions || [];
        for (const version of versions) versionLabels.set(String(version.id), version.name);
        for (const manual of manuals) {
          for (const version of manual.versions || []) versionLabels.set(String(version.id), version.name);
        }
        const byVersion = new Map(versions.map((version) => [String(version.id), []]));
        for (const manual of manuals) {
          for (const versionId of new Set(manual.version_ids || [])) {
            byVersion.get(String(versionId))?.push(manual);
          }
        }
        const fragment = document.createDocumentFragment();
        for (const version of versions) {
          const items = byVersion.get(String(version.id));
          const group = node("section", "ui-panel manuals-group");
          const header = node("summary", "ui-card-head");
          header.append(node("h2", "", version.name), node("span", "muted", items.length + " 份"));
          header.append(exportControl(node("div", "manuals-export"), "version:" + version.id, "导出此版本",
            () => ({ version: version.id })));
          if (items.length) {
            const list = node("ul", "manuals-list");
            list.append(...items.map(manualRow));
            const disclosure = node("details");
            disclosure.open = true;
            disclosure.append(header, list);
            group.append(disclosure);
            fragment.append(group);
          }
        }
        groups.replaceChildren(fragment);
        const pager = data.pagination || { page: 1, pages: 1 };
        page = pager.page;
        byId("manualPage").textContent = page + " / " + pager.pages;
        byId("manualPrev").disabled = page <= 1;
        byId("manualNext").disabled = page >= pager.pages;
        const summary = versions.length
          ? versions.length + " 个版本 · " + manuals.length + " 份手册"
          : "没有匹配的手册";
        feedback(status, summary);
      } catch (error) {
        if (current !== request) return;
        groups.replaceChildren();
        feedback(status, error.message, "error");
      } finally {
        if (current === request) groups.setAttribute("aria-busy", "false");
      }
    }

    byId("manualPrev").addEventListener("click", () => load(activeTerm, page - 1));
    byId("manualNext").addEventListener("click", () => load(activeTerm, page + 1));
    search.addEventListener("submit", (event) => {
      event.preventDefault();
      load();
    });
    query.addEventListener("input", () => { clear.hidden = !query.value.trim() && !activeTerm; });
    clear.addEventListener("click", () => {
      search.reset();
      query.focus();
      load();
    });
    load();
  }

  function uploadPage() {
    const versionStatus = byId("manualUploadStatus");
    const versionRetry = byId("manualVersionRetry");
    const uploadForm = byId("manualUploadForm");
    const uploadButton = byId("manualUploadButton");
    const uploadStatus = byId("manualUploadFeedback");
    const drop = byId("manualDrop");
    const fileInput = byId("manualFile");
    const pending = byId("manualPending");
    const pendingName = byId("manualPendingName");
    const clearFile = byId("manualClearFile");
    const versionQuery = byId("manualVersionQuery");
    const versionCaret = byId("manualVersionCaret");
    const versionChips = byId("manualVersionChips");
    const versionPicker = byId("manualVersionOptions");
    let versions = null;
    const selectedVersions = new Map();
    let busy = false;
    let selectedFile = null;

    function updateButtons() {
      uploadButton.disabled = busy || !versions?.length;
      drop.disabled = busy;
      clearFile.disabled = busy;
      versionQuery.disabled = busy || !versions;
      versionCaret.disabled = versionQuery.disabled;
    }

    function setFile(file) {
      selectedFile = file;
      pending.hidden = !file;
      pendingName.textContent = file ? file.name + " · " + formatSize(file.size) : "";
    }

    function pickFile(files) {
      if (busy || !files.length) return;
      const file = files[0];
      let error = "";
      if (files.length > 1) error = "每次只能上传一个手册文件。";
      else if (!allowedFile.test(file.name)) error = "请选择 HTML 或 HTM 文件。";
      else if (!file.size) error = "手册文件为空。";
      else if (file.size > maxFileSize) error = "手册文件不能超过 30 MiB。";
      if (error) {
        feedback(uploadStatus, error, "error");
        return;
      }
      setFile(file);
      feedback(uploadStatus, "");
    }

    function chosenVersions() {
      return [...selectedVersions.keys()];
    }

    function paintChips() {
      const fragment = document.createDocumentFragment();
      for (const version of selectedVersions.values()) {
        const chip = node("span", "manuals-version-chip");
        chip.append(node("span", "", version.name));
        const hidden = node("input");
        hidden.type = "hidden";
        hidden.name = "version_ids";
        hidden.value = version.id;
        const remove = node("button", "", "×");
        remove.type = "button";
        remove.setAttribute("aria-label", "取消版本 " + version.name);
        remove.addEventListener("click", () => {
          selectedVersions.delete(String(version.id));
          paintChips();
          paintVersions();
        });
        chip.append(hidden, remove);
        fragment.append(chip);
      }
      if (!selectedVersions.size) fragment.append(node("span", "muted", "尚未选择版本"));
      versionChips.replaceChildren(fragment);
    }

    function paintVersions() {
      const term = versionQuery.value.trim().toLocaleLowerCase();
      const matches = versions.filter((version) => !term || version.name.toLocaleLowerCase().includes(term));
      const fragment = document.createDocumentFragment();
      for (const version of matches.slice(0, 80)) {
        const option = node("button", "manuals-version-option");
        option.type = "button";
        option.dataset.selected = selectedVersions.has(String(version.id)) ? "1" : "0";
        option.append(node("span", "", version.name), node("small", "", version.release_date || ""));
        option.addEventListener("click", () => {
          const key = String(version.id);
          if (selectedVersions.has(key)) selectedVersions.delete(key);
          else selectedVersions.set(key, version);
          paintChips();
          paintVersions();
          versionQuery.focus();
        });
        fragment.append(option);
      }
      if (!matches.length) fragment.append(node("p", "muted", "没有匹配的版本"));
      else if (matches.length > 80) fragment.append(node("p", "muted", "匹配较多，请继续输入以缩小范围"));
      versionPicker.replaceChildren(fragment);
      updateButtons();
    }

    async function loadVersions() {
      versionRetry.hidden = true;
      feedback(versionStatus, "正在加载版本…");
      try {
        const data = await api("/api/version-management/options");
        versions = data.versions || [];
        feedback(versionStatus, versions.length ? "" : "暂无可选版本");
      } catch (error) {
        feedback(versionStatus, error.message, "error");
        versionRetry.hidden = false;
      }
      updateButtons();
    }

    versionRetry.addEventListener("click", loadVersions);
    versionQuery.addEventListener("focus", () => { versionPicker.hidden = false; paintVersions(); });
    versionQuery.addEventListener("input", () => { versionPicker.hidden = false; paintVersions(); });
    versionQuery.addEventListener("keydown", (event) => {
      if (event.key === "Escape") versionPicker.hidden = true;
      if (event.key === "Enter") {
        event.preventDefault();
        versionPicker.querySelector("button")?.click();
      }
    });
    versionCaret.addEventListener("click", () => {
      versionPicker.hidden = !versionPicker.hidden;
      if (!versionPicker.hidden) { paintVersions(); versionQuery.focus(); }
    });
    document.addEventListener("click", (event) => {
      if (!byId("manualVersionPicker").contains(event.target)) versionPicker.hidden = true;
    });

    drop.addEventListener("click", () => fileInput.click());
    fileInput.addEventListener("change", () => {
      pickFile(fileInput.files);
      fileInput.value = "";
    });
    drop.addEventListener("dragover", (event) => {
      event.preventDefault();
      if (event.dataTransfer) event.dataTransfer.dropEffect = busy ? "none" : "copy";
      if (!busy) drop.classList.add("drag");
    });
    drop.addEventListener("dragleave", () => drop.classList.remove("drag"));
    drop.addEventListener("drop", (event) => {
      event.preventDefault();
      drop.classList.remove("drag");
      if (event.dataTransfer) pickFile(event.dataTransfer.files);
    });
    clearFile.addEventListener("click", () => {
      setFile(null);
      feedback(uploadStatus, "");
      drop.focus();
    });

    uploadForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      if (uploadButton.disabled) return;
      if (!selectedFile) {
        feedback(uploadStatus, "请选择 HTML 或 HTM 文件。", "error");
        drop.focus();
        return;
      }
      if (!chosenVersions().length) {
        feedback(uploadStatus, "请至少勾选一个版本。", "error");
        versionQuery.focus();
        return;
      }
      const body = new FormData(uploadForm);
      body.set("file", selectedFile);
      busy = true;
      updateButtons();
      feedback(uploadStatus, "正在上传手册…");
      try {
        await api("/api/manuals/upload", { method: "POST", body });
        setFile(null);
        feedback(uploadStatus, "手册已上传。", "ok");
      } catch (error) {
        feedback(uploadStatus, error.message, "error");
      } finally {
        busy = false;
        updateButtons();
      }
    });
    paintChips();
    loadVersions();
  }

  const isUpload = new URLSearchParams(location.search).get("view") === "upload";
  const activeView = byId(isUpload ? "manualUploadView" : "manualSearchView");
  const activeLink = byId(isUpload ? "manualUploadLink" : "manualSearchLink");
  activeView.hidden = false;
  activeLink.setAttribute("aria-current", "page");
  activeLink.classList.add("on");
  if (isUpload) uploadPage();
  else catalogPage();
})();
