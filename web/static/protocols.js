(() => {
  "use strict";

  const byId = (id) => document.getElementById(id);
  const uploadBtn = byId("protocolUpload");
  const searchForm = byId("protocolSearch");
  const queryInput = byId("protocolQuery");
  const resetBtn = byId("protocolReset");
  const servicesBar = byId("protocolServices");
  const changeStatus = byId("protocolChangeStatus");
  const listStatus = byId("protocolListStatus");
  const listBox = byId("protocolList");

  const reader = byId("protocolReader");
  const readerService = byId("protocolReaderService");
  const readerTitle = byId("protocolReaderTitle");
  const readerMeta = byId("protocolReaderMeta");
  const switchSelect = byId("protocolSwitch");
  const fullscreenBtn = byId("protocolFullscreen");
  const openNewLink = byId("protocolOpenNew");
  const downloadLink = byId("protocolDownload");
  const closePreviewBtn = byId("protocolClosePreview");
  const previewStatus = byId("protocolPreviewStatus");
  const frame = byId("protocolFrame");

  const dialog = byId("protocolMutation");
  const dialogForm = byId("protocolMutationForm");
  const dialogTitle = byId("protocolMutationTitle");
  const serviceField = byId("protocolServiceField");
  const serviceInput = byId("protocolServiceInput");
  const serviceOptions = byId("protocolServiceOptions");
  const titleField = byId("protocolTitleField");
  const titleInput = byId("protocolTitleInput");
  const descField = byId("protocolDescField");
  const descInput = byId("protocolDescInput");
  const fileField = byId("protocolFileField");
  const dropZone = byId("protocolDrop");
  const fileHint = byId("protocolFileHint");
  const fileInput = byId("protocolFile");
  const pendingFile = byId("protocolPendingFile");
  const deletePrompt = byId("protocolDeletePrompt");
  const mutationStatus = byId("protocolMutationStatus");
  const cancelBtn = byId("protocolCancel");
  const submitBtn = byId("protocolSubmit");

  const dateFormat = new Intl.DateTimeFormat("zh-CN", { dateStyle: "medium", timeStyle: "short" });
  const collator = new Intl.Collator("zh-CN", { numeric: true });
  const allowedExt = /\.(?:html|htm)$/i;
  const maxFileSize = 30 * 1024 * 1024;
  const maxTotalSize = 50 * 1024 * 1024;

  let items = [];
  let services = [];
  let activeService = "";
  let activeQuery = "";
  let listSeq = 0;
  let previewSeq = 0;
  let previewBlobUrl = null;
  let pendingFiles = [];
  let mode = null; // { kind: "upload" | "edit" | "replace" | "delete", item?: object }
  let busy = false;

  function node(tag, className, text) {
    const el = document.createElement(tag);
    if (className) el.className = className;
    if (text !== undefined) el.textContent = text;
    return el;
  }

  function setStatus(el, text, error = false) {
    el.textContent = text;
    el.toggleAttribute("data-error", error);
  }

  function formatDate(value) {
    if (!value) return "";
    const d = new Date(value);
    return Number.isNaN(d.getTime()) ? "" : dateFormat.format(d);
  }

  function formatSize(bytes) {
    if (!Number.isFinite(bytes) || bytes < 0) return "";
    if (bytes < 1024) return bytes + " B";
    if (bytes < 1024 ** 2) return (bytes / 1024).toFixed(1) + " KB";
    return (bytes / 1024 ** 2).toFixed(1) + " MB";
  }

  function formatMeta(item) {
    return [
      item.filename,
      formatSize(item.size),
      item.uploader && "上传人 " + item.uploader,
      formatDate(item.updated_at),
    ].filter(Boolean).join(" · ");
  }

  const endpoint = (id) => "/api/protocols/" + encodeURIComponent(id);

  async function requestJson(url, options = {}) {
    const response = await fetch(url, { credentials: "same-origin", cache: "no-store", ...options });
    if (response.status === 401) {
      location.href = "/login.html";
      throw new Error("请先登录");
    }
    if (response.status === 204) return null;
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      const msg = data.error?.message || data.detail;
      throw new Error(typeof msg === "string" ? msg : "操作失败（" + response.status + "）");
    }
    return data;
  }

  function renderServiceOptions() {
    serviceOptions.innerHTML = "";
    services.forEach((svc) => {
      const opt = document.createElement("option");
      opt.value = svc.name;
      serviceOptions.appendChild(opt);
    });
  }

  function renderServiceChips() {
    servicesBar.innerHTML = "";
    if (!services.length) return;
    const total = services.reduce((sum, s) => sum + s.count, 0);

    const makeChip = (name, label, count) => {
      const btn = node("button", "protocol-chip" + (activeService === name ? " active" : ""));
      btn.type = "button";
      btn.setAttribute("role", "tab");
      btn.setAttribute("aria-selected", String(activeService === name));
      btn.append(node("span", "", label), node("span", "protocol-chip-count", String(count)));
      btn.addEventListener("click", () => {
        if (activeService === name) return;
        activeService = name;
        loadList();
      });
      return btn;
    };

    servicesBar.appendChild(makeChip("", "全部服务", total));
    services.forEach((svc) => {
      servicesBar.appendChild(makeChip(svc.name, svc.name, svc.count));
    });
  }

  function renderList() {
    listBox.innerHTML = "";
    resetBtn.hidden = !activeQuery && !activeService;

    if (!items.length) {
      const empty = node("div", "ui-panel protocol-empty");
      empty.textContent = activeQuery || activeService
        ? "未找到匹配的协议文件，可尝试切换服务或清空搜索词。"
        : "还没有上传任何协议文件，点击右上角「上传协议」添加第一份 HTML 协议。";
      listBox.appendChild(empty);
      return;
    }

    const groups = new Map();
    items.forEach((item) => {
      const key = item.service_name || "未分类服务";
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(item);
    });

    const sortedServices = Array.from(groups.keys()).sort((a, b) => collator.compare(a, b));
    sortedServices.forEach((serviceName) => {
      const groupItems = groups.get(serviceName);
      const details = node("details", "ui-panel protocol-group");
      details.open = true;

      const summary = node("summary", "protocol-group-header");
      const titleWrap = node("div", "protocol-group-title");
      titleWrap.append(
        node("span", "protocol-service-name", serviceName),
        node("span", "protocol-service-count", groupItems.length + " 份协议")
      );

      const quickUpload = node("button", "ui-btn ui-btn-sm", "+ 上传到此服务");
      quickUpload.type = "button";
      quickUpload.addEventListener("click", (ev) => {
        ev.preventDefault();
        ev.stopPropagation();
        openUploadDialog(serviceName);
      });

      summary.append(titleWrap, quickUpload);
      details.appendChild(summary);

      const ul = node("ul", "protocol-items");
      groupItems.forEach((item) => {
        const li = node("li", "protocol-row");
        const copy = node("div", "protocol-row-copy");

        const titleBtn = node("button", "protocol-row-title", item.title);
        titleBtn.type = "button";
        titleBtn.title = "点击预览协议";
        titleBtn.addEventListener("click", () => openPreview(item, groupItems));
        copy.appendChild(titleBtn);

        if (item.description) {
          copy.appendChild(node("p", "protocol-desc", item.description));
        }
        copy.appendChild(node("p", "protocol-meta", formatMeta(item)));

        const actions = node("div", "protocol-actions");

        const previewBtn = node("button", "ui-btn ui-btn-sm ui-btn-primary", "预览");
        previewBtn.type = "button";
        previewBtn.addEventListener("click", () => openPreview(item, groupItems));
        actions.appendChild(previewBtn);

        const openLink = node("a", "ui-btn ui-btn-sm", "新窗口");
        openLink.href = endpoint(item.id) + "/preview";
        openLink.target = "_blank";
        openLink.rel = "noopener noreferrer";
        actions.appendChild(openLink);

        const dlLink = node("a", "ui-btn ui-btn-sm", "下载");
        dlLink.href = endpoint(item.id) + "/download";
        dlLink.download = item.filename;
        actions.appendChild(dlLink);

        if (item.can_manage) {
          const editBtn = node("button", "ui-btn ui-btn-sm", "编辑");
          editBtn.type = "button";
          editBtn.addEventListener("click", () => openEditDialog(item));

          const replaceBtn = node("button", "ui-btn ui-btn-sm", "重传覆盖");
          replaceBtn.type = "button";
          replaceBtn.addEventListener("click", () => openReplaceDialog(item));

          const deleteBtn = node("button", "ui-btn ui-btn-sm ui-btn-danger", "删除");
          deleteBtn.type = "button";
          deleteBtn.addEventListener("click", () => openDeleteDialog(item));

          actions.append(editBtn, replaceBtn, deleteBtn);
        }

        li.append(copy, actions);
        ul.appendChild(li);
      });

      details.appendChild(ul);
      listBox.appendChild(details);
    });
  }

  async function loadList() {
    const seq = ++listSeq;
    listBox.setAttribute("aria-busy", "true");
    setStatus(listStatus, "正在加载协议…");
    const params = new URLSearchParams();
    if (activeQuery) params.set("q", activeQuery);
    if (activeService) params.set("service", activeService);
    const qs = params.toString();
    try {
      const data = await requestJson("/api/protocols" + (qs ? "?" + qs : ""));
      if (seq !== listSeq) return;
      items = Array.isArray(data.items) ? data.items : [];
      services = Array.isArray(data.services) ? data.services : [];
      if (activeService && !services.some((s) => s.name === activeService)) {
        activeService = "";
      }
      renderServiceOptions();
      renderServiceChips();
      renderList();
      setStatus(listStatus, "");
      uploadBtn.disabled = false;
    } catch (err) {
      if (seq !== listSeq) return;
      setStatus(listStatus, err.message || "加载协议列表失败", true);
    } finally {
      if (seq === listSeq) listBox.setAttribute("aria-busy", "false");
    }
  }

  function revokePreviewBlob() {
    if (previewBlobUrl) {
      URL.revokeObjectURL(previewBlobUrl);
      previewBlobUrl = null;
    }
  }

  async function renderPreviewContent(item) {
    const seq = ++previewSeq;
    readerService.textContent = item.service_name || "";
    readerTitle.textContent = item.title || item.filename;
    readerMeta.textContent = formatMeta(item);
    openNewLink.href = endpoint(item.id) + "/preview";
    downloadLink.href = endpoint(item.id) + "/download";
    downloadLink.download = item.filename;

    frame.hidden = true;
    revokePreviewBlob();
    frame.src = "about:blank";
    setStatus(previewStatus, "正在加载协议内容…");

    try {
      const response = await fetch(endpoint(item.id) + "/preview", {
        credentials: "same-origin",
        cache: "no-store",
      });
      if (seq !== previewSeq) return;
      if (response.status === 401) {
        location.href = "/login.html";
        return;
      }
      if (!response.ok) {
        const errData = await response.json().catch(() => ({}));
        throw new Error(errData.detail || errData.error?.message || "无法加载协议内容（" + response.status + "）");
      }
      const html = await response.text();
      if (seq !== previewSeq) return;
      const blob = new Blob([html], { type: "text/html;charset=utf-8" });
      previewBlobUrl = URL.createObjectURL(blob);
      frame.src = previewBlobUrl;
      frame.hidden = false;
      setStatus(previewStatus, "");
    } catch (err) {
      if (seq !== previewSeq) return;
      setStatus(previewStatus, err.message || "协议预览加载失败", true);
    }
  }

  function openPreview(item, siblingItems) {
    const peers = Array.isArray(siblingItems) && siblingItems.length > 1 ? siblingItems : [];
    switchSelect.innerHTML = "";
    if (peers.length > 1) {
      peers.forEach((peer) => {
        const opt = document.createElement("option");
        opt.value = peer.id;
        opt.textContent = peer.title;
        if (peer.id === item.id) opt.selected = true;
        switchSelect.appendChild(opt);
      });
      switchSelect.hidden = false;
      switchSelect.onchange = () => {
        const target = peers.find((p) => p.id === switchSelect.value);
        if (target) renderPreviewContent(target);
      };
    } else {
      switchSelect.hidden = true;
      switchSelect.onchange = null;
    }

    reader.classList.remove("is-fullscreen");
    fullscreenBtn.textContent = "全屏";
    if (!reader.open) reader.showModal();
    renderPreviewContent(item);
  }

  function setPendingFiles(fileList) {
    const selected = Array.from(fileList || []);
    if (!selected.length) {
      pendingFiles = [];
      pendingFile.textContent = "";
      return;
    }
    if (mode?.kind === "replace" && selected.length > 1) {
      setStatus(mutationStatus, "重传覆盖只能选择一个 HTML 文件", true);
      return;
    }
    let total = 0;
    for (const f of selected) {
      if (!allowedExt.test(f.name)) {
        setStatus(mutationStatus, "仅支持上传 .html / .htm 格式文件：" + f.name, true);
        return;
      }
      if (f.size === 0) {
        setStatus(mutationStatus, "文件为空：" + f.name, true);
        return;
      }
      if (f.size > maxFileSize) {
        setStatus(mutationStatus, "单个文件不能超过 30 MiB：" + f.name, true);
        return;
      }
      total += f.size;
    }
    if (total > maxTotalSize) {
      setStatus(mutationStatus, "单次上传文件总大小不能超过 50 MiB", true);
      return;
    }
    pendingFiles = selected;
    setStatus(mutationStatus, "");
    if (selected.length === 1) {
      pendingFile.textContent = `已选择：${selected[0].name}（${formatSize(selected[0].size)}）`;
    } else {
      pendingFile.textContent = `已选择 ${selected.length} 份协议（合计 ${formatSize(total)}）：` +
        selected.map((f) => f.name).join("、");
    }
    if (mode?.kind === "upload") {
      titleInput.disabled = selected.length > 1;
      if (selected.length > 1) titleInput.value = "";
    }
  }

  function resetDialog() {
    pendingFiles = [];
    fileInput.value = "";
    pendingFile.textContent = "";
    setStatus(mutationStatus, "");
    serviceInput.disabled = false;
    titleInput.disabled = false;
    descInput.disabled = false;
    submitBtn.className = "ui-btn ui-btn-primary";
  }

  function openUploadDialog(presetService = "") {
    resetDialog();
    mode = { kind: "upload" };
    dialogTitle.textContent = "上传 HTML 协议";
    serviceField.hidden = false;
    titleField.hidden = false;
    descField.hidden = false;
    fileField.hidden = false;
    deletePrompt.hidden = true;
    fileInput.multiple = true;
    fileHint.textContent = "支持 .html / .htm 文件，单文件最大 30 MiB；支持同时选择多个文件批量上传。";
    serviceInput.value = presetService || activeService || "";
    titleInput.value = "";
    descInput.value = "";
    submitBtn.textContent = "上传";
    dialog.showModal();
    serviceInput.focus();
  }

  function openEditDialog(item) {
    resetDialog();
    mode = { kind: "edit", item };
    dialogTitle.textContent = "编辑协议信息";
    serviceField.hidden = false;
    titleField.hidden = false;
    descField.hidden = false;
    fileField.hidden = true;
    deletePrompt.hidden = true;
    serviceInput.value = item.service_name || "";
    titleInput.value = item.title || "";
    descInput.value = item.description || "";
    submitBtn.textContent = "保存修改";
    dialog.showModal();
    titleInput.focus();
  }

  function openReplaceDialog(item) {
    resetDialog();
    mode = { kind: "replace", item };
    dialogTitle.textContent = "重传覆盖协议文件";
    serviceField.hidden = true;
    titleField.hidden = true;
    descField.hidden = true;
    fileField.hidden = false;
    deletePrompt.hidden = true;
    fileInput.multiple = false;
    fileHint.textContent = `将用新上传的 HTML 文件替换「${item.title}」（原文件：${item.filename}）。`;
    submitBtn.textContent = "确认覆盖";
    dialog.showModal();
  }

  function openDeleteDialog(item) {
    resetDialog();
    mode = { kind: "delete", item };
    dialogTitle.textContent = "删除协议";
    serviceField.hidden = true;
    titleField.hidden = true;
    descField.hidden = true;
    fileField.hidden = true;
    deletePrompt.hidden = false;
    deletePrompt.textContent = `确认删除「${item.service_name}」下的协议「${item.title}」吗？删除后无法恢复。`;
    submitBtn.textContent = "确认删除";
    submitBtn.className = "ui-btn ui-btn-danger";
    dialog.showModal();
  }

  async function handleSubmit(ev) {
    ev.preventDefault();
    if (busy || !mode) return;
    setStatus(mutationStatus, "");

    try {
      busy = true;
      submitBtn.disabled = true;

      if (mode.kind === "upload") {
        const svc = serviceInput.value.trim();
        if (!svc) {
          setStatus(mutationStatus, "请填写或选择所属服务", true);
          serviceInput.focus();
          return;
        }
        if (!pendingFiles.length) {
          setStatus(mutationStatus, "请选择要上传的 HTML 协议文件", true);
          return;
        }
        const formData = new FormData();
        formData.append("service_name", svc);
        if (pendingFiles.length === 1 && titleInput.value.trim()) {
          formData.append("title", titleInput.value.trim());
        }
        if (descInput.value.trim()) {
          formData.append("description", descInput.value.trim());
        }
        pendingFiles.forEach((f) => formData.append("file", f));
        setStatus(mutationStatus, "正在上传…");
        await requestJson("/api/protocols", { method: "POST", body: formData });
        dialog.close();
        setStatus(changeStatus, pendingFiles.length > 1
          ? `已上传 ${pendingFiles.length} 份协议到「${svc}」`
          : `已上传协议到「${svc}」`);
        await loadList();
        return;
      }

      if (mode.kind === "edit") {
        const svc = serviceInput.value.trim();
        const title = titleInput.value.trim();
        if (!svc) {
          setStatus(mutationStatus, "所属服务不能为空", true);
          serviceInput.focus();
          return;
        }
        if (!title) {
          setStatus(mutationStatus, "协议标题不能为空", true);
          titleInput.focus();
          return;
        }
        setStatus(mutationStatus, "正在保存…");
        await requestJson(endpoint(mode.item.id), {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            service_name: svc,
            title,
            description: descInput.value.trim(),
          }),
        });
        dialog.close();
        setStatus(changeStatus, `已更新协议「${title}」`);
        await loadList();
        return;
      }

      if (mode.kind === "replace") {
        if (pendingFiles.length !== 1) {
          setStatus(mutationStatus, "请选择一个 HTML 协议文件", true);
          return;
        }
        const formData = new FormData();
        formData.append("file", pendingFiles[0]);
        setStatus(mutationStatus, "正在上传覆盖…");
        await requestJson(endpoint(mode.item.id) + "/file", { method: "PUT", body: formData });
        dialog.close();
        setStatus(changeStatus, `已覆盖更新协议「${mode.item.title}」`);
        await loadList();
        return;
      }

      if (mode.kind === "delete") {
        setStatus(mutationStatus, "正在删除…");
        await requestJson(endpoint(mode.item.id), { method: "DELETE" });
        dialog.close();
        setStatus(changeStatus, `已删除协议「${mode.item.title}」`);
        await loadList();
      }
    } catch (err) {
      setStatus(mutationStatus, err.message || "操作失败", true);
    } finally {
      busy = false;
      submitBtn.disabled = false;
    }
  }

  uploadBtn.addEventListener("click", () => openUploadDialog());
  searchForm.addEventListener("submit", (ev) => {
    ev.preventDefault();
    activeQuery = queryInput.value.trim();
    loadList();
  });
  resetBtn.addEventListener("click", () => {
    queryInput.value = "";
    activeQuery = "";
    activeService = "";
    loadList();
  });

  fullscreenBtn.addEventListener("click", () => {
    const full = reader.classList.toggle("is-fullscreen");
    fullscreenBtn.textContent = full ? "退出全屏" : "全屏";
  });
  closePreviewBtn.addEventListener("click", () => reader.close());
  reader.addEventListener("close", () => {
    revokePreviewBlob();
    frame.src = "about:blank";
    frame.hidden = true;
  });

  dropZone.addEventListener("click", () => fileInput.click());
  fileInput.addEventListener("change", () => setPendingFiles(fileInput.files));
  dropZone.addEventListener("dragover", (ev) => {
    ev.preventDefault();
    dropZone.classList.add("is-over");
  });
  dropZone.addEventListener("dragleave", () => dropZone.classList.remove("is-over"));
  dropZone.addEventListener("drop", (ev) => {
    ev.preventDefault();
    dropZone.classList.remove("is-over");
    setPendingFiles(ev.dataTransfer?.files);
  });

  cancelBtn.addEventListener("click", () => dialog.close());
  dialogForm.addEventListener("submit", handleSubmit);

  loadList();
})();
