(() => {
  "use strict";

  const byId = (id) => document.getElementById(id);
  const search = byId("designSearch");
  const query = byId("designQuery");
  const list = byId("designList");
  const listStatus = byId("designListStatus");
  const reader = byId("designReader");
  const preview = byId("designMarkdown");
  const previewStatus = byId("designPreviewStatus");
  const changeStatus = byId("designChangeStatus");
  const dialog = byId("designMutation");
  const submit = byId("designSubmit");
  const cancel = byId("designCancel");
  const inputFile = byId("designFile");
  const attachmentFiles = byId("designAttachmentFiles");
  const pendingAttachments = byId("designPendingAttachments");
  const drop = byId("designDrop");
  const titleInput = byId("designName");
  const sourceInput = byId("designSource");
  const mutationStatus = byId("designMutationStatus");
  const tagFields = byId("designTagFields");
  const branchInput = byId("designBranch");
  const projectInput = byId("designProject");
  const projectQuery = byId("designProjectQuery");
  const projectFind = byId("designFindProject");
  const projectPages = byId("designProjectPages");
  const projectPrevious = byId("designProjectPrevious");
  const projectNext = byId("designProjectNext");
  const versionInput = byId("designBaseVersion");
  const imageDialog = byId("designImageDialog");
  const image = byId("designImage");
  const dateFormat = new Intl.DateTimeFormat("zh-CN", { dateStyle: "medium", timeStyle: "short" });
  const branchOrder = new Intl.Collator("zh-CN", { numeric: true });
  const maxFileSize = 30 * 1024 * 1024;
  const maxMarkdownSize = 2 * 1024 * 1024;
  const maxAttachmentCount = 10;
  const maxUploadSize = 60 * 1024 * 1024;
  const markdownFile = /\.(?:md|markdown)$/i;
  const allowedFile = /\.(?:md|markdown|zip)$/i;
  const embeddedImage = /^data:image\/(?:png|jpeg|gif|webp);base64,[A-Za-z0-9+/]+={0,2}$/i;
  const actionIcons = {
    "预览": '<path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"/><circle cx="12" cy="12" r="3"/>',
    "下载": '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4M7 10l5 5 5-5M12 15V3"/>',
    "编辑": '<path d="m4 16 12-12 4 4L8 20H4z"/>',
    "重传覆盖": '<path d="M12 16V4m-5 5 5-5 5 5M4 16v4h16v-4"/>',
    "删除": '<path d="M3 6h18m-2 0v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2m-6 5v6m4-6v6"/>'
  };
  const exportEndpoint = "/api/designs/export-jobs";
  const selectedExportKey = "selected";
  const selectedDesigns = new Set();
  const exports = new Map();
  let items = [];
  let currentFile = null;
  let currentFiles = [];
  let listRequest = 0;
  let previewRequest = 0;
  let previewDocuments = [];
  let mutation = null;
  let tagState = null;
  let busy = false;
  let activeQuery = "";

  function node(tag, className, text) {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (text !== undefined) element.textContent = text;
    return element;
  }

  function status(element, text, error = false) {
    element.textContent = text;
    element.toggleAttribute("data-error", error);
  }

  function displayName(uploader) {
    if (typeof uploader === "string") return uploader;
    return uploader?.display_name || uploader?.username || uploader?.id || "";
  }

  function shortDate(value) {
    if (!value) return "";
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? "" : dateFormat.format(date);
  }

  function metadata(item, includeFile = false) {
    const owner = displayName(item.uploader);
    const count = item.attachment_count > 0 ? item.attachment_count + " 个附件" : "";
    return [includeFile && item.filename, owner && ("上传人 " + owner), shortDate(item.updated_at), count].filter(Boolean).join(" · ");
  }

  function formatSize(size) {
    if (!Number.isFinite(size) || size < 0) return "";
    if (size < 1024) return size + " B";
    if (size < 1024 ** 2) return (size / 1024).toFixed(1) + " KB";
    return (size / 1024 ** 2).toFixed(1) + " MB";
  }

  function category(item) {
    return [item.project_name, item.base_version_name].filter(Boolean).join(" · ");
  }

  const endpoint = (item) => "/api/designs/" + encodeURIComponent(item.id);

  function configureDownload(link, item, count = item.attachment_count) {
    link.href = endpoint(item) + "/download";
    if (count > 0) link.removeAttribute("download");
    else link.download = item.filename;
  }

  async function request(url, options = {}) {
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

  function renderExport(control) {
    const key = control.dataset.designExport;
    const task = exports.get(key);
    const running = task?.kind === "running";
    const button = control.querySelector("button");
    const label = control.querySelector("[role='status']");
    const download = control.querySelector("a");
    button.disabled = running || (key === selectedExportKey && !selectedDesigns.size);
    button.setAttribute("aria-busy", String(running));
    if (key === selectedExportKey) {
      button.textContent = selectedDesigns.size ? `导出已勾选方案（${selectedDesigns.size}）` : "导出已勾选方案";
    }
    status(label, task?.message || "", task?.kind === "error");
    label.toggleAttribute("data-success", task?.kind === "ok");
    download.hidden = !task?.url;
    if (task?.url) {
      download.href = task.url;
      download.download = task.filename || "";
    } else download.removeAttribute("href");
  }

  function updateExport(key, task) {
    exports.set(key, task);
    const control = document.querySelector("[data-design-export='" + CSS.escape(key) + "']");
    if (control) renderExport(control);
  }

  function exportControl(container, key, label, payload) {
    container.dataset.designExport = key;
    const button = node("button", "ui-btn ui-btn-sm", label);
    const feedback = node("span", "design-export-status");
    const download = node("a", "ui-btn ui-btn-sm", "下载压缩包");
    button.type = "button";
    feedback.setAttribute("role", "status");
    button.addEventListener("click", (event) => {
      event.preventDefault();
      exportDesigns(key, payload());
    });
    download.addEventListener("click", (event) => event.stopPropagation());
    container.append(button, feedback, download);
    renderExport(container);
    return container;
  }

  async function exportRequest(url, options = {}) {
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 15000);
    try {
      return await request(url, { ...options, signal: controller.signal });
    } catch (error) {
      if (controller.signal.aborted) throw new Error("打包请求超时，请稍后重试。");
      throw error;
    } finally {
      clearTimeout(timeout);
    }
  }

  async function exportDesigns(key, payload) {
    if (exports.get(key)?.kind === "running" || (payload.ids && !payload.ids.length)) return;
    const deadline = Date.now() + 8 * 60 * 1000;
    updateExport(key, { kind: "running", message: "正在提交打包任务…" });
    try {
      let task = await exportRequest(exportEndpoint, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload)
      });
      if (!task?.id) throw new Error("无法创建打包任务，请重试。");
      const url = exportEndpoint + "/" + encodeURIComponent(task.id);
      while (task.state === "queued" || task.state === "packing") {
        if (Date.now() >= deadline) throw new Error("等待打包超时，请稍后重试。");
        let message = task.state === "queued" ? "打包任务排队中…" : "正在打包…";
        if (task.state === "packing" && task.total) message = `正在打包 ${task.done} / ${task.total} 份`;
        if (task.message) message += " · " + task.message;
        updateExport(key, { kind: "running", message });
        await new Promise((resolve) => setTimeout(resolve, 1000));
        task = await exportRequest(url);
      }
      if (task.state !== "ready") throw new Error(task.message || "打包失败，请重试。");
      const download = node("a");
      download.href = url + "/download";
      download.download = task.filename || "";
      updateExport(key, { kind: "ok", message: "打包完成", url: download.href, filename: task.filename });
      download.click();
    } catch (error) {
      updateExport(key, { kind: "error", message: error.message });
    }
  }

  const selectedExport = exportControl(byId("designSelectedExport"), selectedExportKey, "导出已勾选方案",
    () => ({ ids: [...selectedDesigns] }));

  function iconAction(tag, label, title) {
    const control = node(tag, "btn sm icon");
    control.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
      + actionIcons[label] + '</svg>';
    control.title = label;
    control.setAttribute("aria-label", label + " " + title);
    if (tag === "button") control.type = "button";
    return control;
  }

  function designRow(item) {
    const title = item.title || item.filename;
    const row = node("li", "design-row");
    const copy = node("div", "design-row-copy");
    copy.append(node("h3", "", title));
    for (const detail of [category(item), metadata(item, item.filename !== title)]) {
      if (detail) copy.append(node("p", "design-meta", detail));
    }
    const actions = node("div", "design-actions");
    const checkbox = node("input");
    checkbox.type = "checkbox";
    checkbox.checked = selectedDesigns.has(item.id);
    checkbox.setAttribute("aria-label", "选择 " + title);
    checkbox.addEventListener("change", () => {
      if (checkbox.checked) selectedDesigns.add(item.id);
      else selectedDesigns.delete(item.id);
      renderExport(selectedExport);
    });
    const previewButton = iconAction("button", "预览", title);
    previewButton.addEventListener("click", () => openPreview(item));
    const download = iconAction("a", "下载", title);
    configureDownload(download, item);
    actions.append(checkbox, previewButton, download);
    if (item.can_manage === true) {
      for (const [label, mode] of [["编辑", "edit"], ["重传覆盖", "replace"], ["删除", "delete"]]) {
        const action = iconAction("button", label, title);
        if (mode === "delete") action.classList.add("ui-btn-danger");
        action.addEventListener("click", () => openMutation(mode, item));
        actions.append(action);
      }
    }
    row.append(copy, actions);
    return row;
  }

  function renderList() {
    const rows = document.createDocumentFragment();
    const expanded = new Map([...list.querySelectorAll("details")].map((group) => [group.dataset.branch, group.open]));
    const groups = new Map();
    for (const item of items) {
      const key = item.branch_id || "";
      if (!groups.has(key)) groups.set(key, { key, name: item.branch_name || "未分类", items: [] });
      groups.get(key).items.push(item);
    }
    const ordered = [...groups.values()].sort((left, right) => (
      Number(!left.key) - Number(!right.key) || branchOrder.compare(left.name, right.name)
    ));
    for (const group of ordered) {
      const section = node("details", "ui-panel design-group");
      const branch = group.key || "unclassified";
      section.dataset.branch = branch;
      section.open = expanded.get(branch) ?? true;
      const header = node("summary", "ui-card-head design-group-header");
      header.append(node("h2", "design-branch-name", group.name), node("span", "muted", group.items.length + " 份"));
      header.append(exportControl(node("span", "design-export"), "branch:" + branch, "导出此分支", () => ({ branch_id: branch })));
      const labels = node("ul", "design-branch-list");
      const designs = new Map();
      for (const item of group.items) {
        const key = item.title || item.filename;
        if (!designs.has(key)) designs.set(key, { ...item, items: [] });
        designs.get(key).items.push(item);
      }
      labels.append(...[...designs.values()].map((item) => {
        const row = designRow(item);
        if (item.items.length > 1) {
          const meta = row.querySelector(".design-row-copy");
          meta.append(node("p", "design-meta", item.items.length + " 个 Markdown 文档"));
        }
        return row;
      }));
      section.append(header, labels);
      rows.append(section);
    }
    list.replaceChildren(rows);
  }

  async function loadList(term = activeQuery) {
    const sequence = ++listRequest;
    activeQuery = term;
    list.setAttribute("aria-busy", "true");
    status(listStatus, "正在加载方案…");
    try {
      const params = term ? "?" + new URLSearchParams({ q: term }) : "";
      const data = await request("/api/designs" + params);
      if (sequence !== listRequest) return;
      if (!Array.isArray(data.items)) throw new Error("方案列表加载失败，请重试。");
      items = data.items;
      byId("designUpload").disabled = data.can_upload === false;
      status(listStatus, items.length ? "" : term ? "没有匹配的方案。" : "还没有方案。");
      if (!term) {
        const ids = new Set(items.map((item) => item.id));
        for (const id of selectedDesigns) if (!ids.has(id)) selectedDesigns.delete(id);
        renderExport(selectedExport);
      }
      renderList();
    } catch (error) {
      if (sequence === listRequest) status(listStatus, error.message, true);
    } finally {
      if (sequence === listRequest) list.removeAttribute("aria-busy");
    }
  }

  function archiveName(value, directory) {
    let path;
    try {
      path = decodeURIComponent(value.split(/[?#]/, 1)[0]);
    } catch {
      return "";
    }
    if (!path || path.startsWith("/") || /[:\\\x00-\x1f\x7f]/.test(path)) return "";
    const result = directory ? directory.split("/").filter(Boolean) : [];
    for (const part of path.split("/")) {
      if (!part || part === ".") continue;
      if (part === "..") {
        if (!result.length) return "";
        result.pop();
      } else {
        result.push(part);
      }
    }
    return result.join("/");
  }

  function assetUrl(reference, data) {
    const name = archiveName(reference, data.base_path || "");
    if (!name || !data.assets || !Object.hasOwn(data.assets, name)) return "";
    try {
      const url = new URL(data.assets[name], location.origin);
      return url.origin === location.origin && url.pathname.startsWith("/api/designs/") ? url.href : "";
    } catch {
      return "";
    }
  }

  function escapeHtml(value) {
    return String(value).replace(/[&<>"']/g, (character) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
    })[character]);
  }

  function renderMarkdown(data, append = false, label = "") {
    if (!append) preview.replaceChildren();
    if (append && label) preview.append(node("h2", "design-batch-title", label));
    const outline = byId("designOutline");
    const entries = byId("designOutlineItems");
    entries.replaceChildren();
    outline.hidden = true;
    if (typeof data.markdown !== "string") throw new Error("方案正文加载失败，请重新选择方案。");
    if (!window.marked?.Marked || !window.DOMPurify?.isSupported) {
      preview.append(node("pre", "", data.markdown));
      return;
    }
    const parser = new window.marked.Marked({
      gfm: true,
      renderer: {
        html(token) { return escapeHtml(token.text); },
        image(token) {
          const url = embeddedImage.test(token.href) ? token.href : assetUrl(token.href, data);
          return url
            ? '<img src="' + escapeHtml(url) + '" alt="' + escapeHtml(token.text) + '" loading="lazy">'
            : '<span>' + escapeHtml(token.text || "图片不可用") + '</span>';
        }
      }
    });
    const rendered = window.DOMPurify.sanitize(parser.parse(data.markdown), {
      RETURN_DOM_FRAGMENT: true,
      ALLOWED_TAGS: ["p", "br", "hr", "h1", "h2", "h3", "h4", "h5", "h6", "strong", "em", "del", "blockquote",
        "ul", "ol", "li", "pre", "code", "table", "thead", "tbody", "tr", "th", "td", "a", "img", "span"],
      ALLOWED_ATTR: ["href", "src", "alt", "title", "loading", "align", "start"],
      ALLOW_DATA_ATTR: false,
      ALLOW_ARIA_ATTR: false
    });
    const headings = new Map();
    for (const heading of rendered.querySelectorAll("h1,h2,h3,h4,h5,h6")) {
      const title = heading.textContent.trim();
      if (!title) continue;
      const slug = title.toLocaleLowerCase().replace(/[^\p{L}\p{N}\s_-]/gu, "").replace(/\s+/g, "-") || "section";
      let key = slug;
      for (let suffix = 1; headings.has(key); suffix += 1) key = slug + "-" + suffix;
      heading.id = "design-heading-" + key;
      headings.set(key, heading.id);
      const item = node("li");
      item.dataset.level = heading.tagName[1];
      const link = node("a", "", title);
      link.href = "#" + encodeURIComponent(heading.id);
      item.append(link);
      entries.append(item);
    }
    outline.hidden = !entries.childElementCount;
    for (const link of rendered.querySelectorAll("a[href]")) {
      const href = link.getAttribute("href");
      if (href.startsWith("#")) {
        let key = href.slice(1);
        try { key = decodeURIComponent(key); } catch {}
        const id = headings.get(key.toLocaleLowerCase());
        if (id) link.href = "#" + encodeURIComponent(id);
        else link.removeAttribute("href");
      } else {
        const url = assetUrl(href, data);
        if (url) link.href = url;
        else if (/^https?:\/\//i.test(href)) {
          link.target = "_blank";
          link.rel = "noopener noreferrer";
          link.referrerPolicy = "no-referrer";
        } else if (!/^mailto:/i.test(href)) {
          link.removeAttribute("href");
        }
      }
    }
    for (const table of rendered.querySelectorAll("table")) {
      const scrollBox = node("div", "design-table-scroll");
      scrollBox.tabIndex = 0;
      scrollBox.setAttribute("role", "region");
      scrollBox.setAttribute("aria-label", "正文表格");
      table.replaceWith(scrollBox);
      scrollBox.append(table);
    }
    for (const photo of rendered.querySelectorAll("img")) {
      const zoom = node("button", "design-zoom");
      zoom.type = "button";
      zoom.setAttribute("aria-label", photo.alt ? "放大图片 " + photo.alt : "放大图片");
      zoom.addEventListener("click", () => {
        image.src = photo.src;
        image.alt = photo.alt;
        imageDialog.showModal();
      });
      photo.replaceWith(zoom);
      zoom.append(photo);
    }
    preview.append(rendered);
  }

  function renderAttachments(attachments, item = null) {
    const list = byId("designAttachmentList");
    list.replaceChildren();
    for (const attachment of attachments) {
      if (!attachment.download_url || !attachment.filename) continue;
      let url;
      try {
        url = new URL(attachment.download_url, location.origin);
      } catch {
        continue;
      }
      if (url.origin !== location.origin || !url.pathname.startsWith(endpoint(item) + "/attachments/") || !url.pathname.endsWith("/download")) continue;
      const row = node("li");
      const link = node("a", "", attachment.filename);
      link.href = url.href;
      link.download = "";
      row.append(link);
      const size = formatSize(attachment.size);
      if (size) row.append(node("span", "design-meta", size));
      list.append(row);
    }
    byId("designAttachments").hidden = !list.childElementCount;
  }

  function showPreviewDocument(index) {
    const current = previewDocuments[index];
    if (!current) return;
    renderMarkdown(current.data);
    renderAttachments(current.data.attachments || [], current.item);
    byId("designDocument").hidden = false;
  }

  async function openPreview(item) {
    const sequence = ++previewRequest;
    const download = byId("designDownload");
    configureDownload(download, item);
    byId("designTitle").textContent = item.title || item.filename;
    byId("designMetadata").textContent = [item.branch_name, category(item), metadata(item, true)].filter(Boolean).join(" ? ");
    byId("designDocument").hidden = true;
    renderAttachments([]);
    reader.showModal();
    try {
      const items = Array.isArray(item?.items) ? item.items : [item];
      previewDocuments = [];
      for (const current of items) {
        const data = await request(endpoint(current) + "/preview");
        if (sequence !== previewRequest) return;
        previewDocuments.push({ item: current, data });
      }
      const selector = byId("designDocumentSelect");
      selector.replaceChildren(...previewDocuments.map((entry, index) => new Option(entry.item.filename || `?? ${index + 1}`, String(index))));
      selector.hidden = previewDocuments.length < 2;
      selector.value = "0";
      showPreviewDocument(0);
      status(previewStatus, "");
    } catch (error) {
      if (sequence === previewRequest) status(previewStatus, error.message, true);
    }
  }

  reader.addEventListener("close", () => {
    previewRequest += 1;
    preview.replaceChildren();
    renderAttachments([]);
    previewDocuments = [];
  });

  byId("designDocumentSelect").addEventListener("change", (event) => { showPreviewDocument(Number(event.target.value)); });

  function renderPendingAttachments() {
    const files = [...attachmentFiles.files];
    pendingAttachments.replaceChildren(...files.map((file, index) => {
      const row = node("li", "", file.name + " · " + formatSize(file.size));
      const remove = node("button", "ui-btn ui-btn-sm", "移除");
      remove.type = "button";
      remove.addEventListener("click", () => {
        const transfer = new DataTransfer();
        files.forEach((candidate, candidateIndex) => { if (candidateIndex !== index) transfer.items.add(candidate); });
        attachmentFiles.files = transfer.files;
        renderPendingAttachments();
      });
      row.append(remove);
      return row;
    }));
    pendingAttachments.hidden = !files.length;
  }

  function trackFile(files) {
    if (busy || !files.length) return;
    const file = files[0];
    currentFiles = [...files];
    const limit = markdownFile.test(file.name) ? maxMarkdownSize : maxFileSize;
    if (!allowedFile.test(file.name)) {
      status(mutationStatus, "请选择一个 Markdown 或 ZIP 文件。", true);
    } else if (!file.size || file.size > limit) {
      status(mutationStatus, file.size ? "文件超过大小限制。" : "文件为空。", true);
    } else {
      currentFile = file;
      byId("designPendingFile").textContent = files.length > 1 ? `已选择 ${files.length} 个文件` : file.name;
      status(mutationStatus, "");
    }
  }

  function setOptions(select, rows, placeholder, selectedId = "", selectedName = "") {
    if (!Array.isArray(rows)) throw new Error("分类目录加载失败，请重试。");
    const value = String(selectedId || "");
    select.replaceChildren(new Option(placeholder, ""));
    for (const row of rows) select.add(new Option(row.name, String(row.id)));
    if (value && ![...select.options].some((option) => option.value === value)) {
      select.add(new Option(selectedName || value, value));
    }
    select.value = value;
    if (select.selectedIndex < 0) select.selectedIndex = 0;
  }

  function tagFeedback(state) {
    if (tagState !== state) return;
    const field = byId("designTagStatus");
    const error = state.branchError || state.projectError || state.versionError;
    if (error) status(field, error, true);
    else if (state.loadingBranch || state.loadingProject || state.loadingVersion) status(field, "正在加载分类…");
    else status(field, "");
    submit.disabled = busy;
  }

  async function loadProjects(state, page = 1, existing = null) {
    const branch = branchInput.value;
    if (!branch) return;
    const sequence = ++state.projectRequest;
    const selectedOption = projectInput.selectedOptions[0];
    const id = existing?.project_id || projectInput.value;
    const name = existing?.project_name || selectedOption?.text;
    state.loadingProject = true;
    state.projectError = "";
    projectInput.disabled = true;
    projectPrevious.disabled = true;
    projectNext.disabled = true;
    tagFeedback(state);
    try {
      const params = new URLSearchParams({ branch_id: branch, page, page_size: 100, q: state.projectTerm });
      const data = await request("/api/version-management/projects?" + params);
      if (tagState !== state || sequence !== state.projectRequest) return;
      const projects = data.items;
      setOptions(projectInput, projects, projects.length ? "不选项目" : "不选项目（无搜索结果）", id, name);
      state.projectPage = data.page;
      const pages = data.pages;
      byId("designProjectPage").textContent = state.projectPage + " / " + pages;
      projectPages.hidden = pages <= 1;
      projectPrevious.disabled = state.projectPage <= 1;
      projectNext.disabled = state.projectPage >= pages;
    } catch (error) {
      if (tagState !== state || sequence !== state.projectRequest) return;
      state.projectError = error.message;
      projectPages.hidden = true;
    } finally {
      if (tagState === state && sequence === state.projectRequest) {
        state.loadingProject = false;
        projectInput.disabled = false;
        tagFeedback(state);
      }
    }
  }

  async function loadBranchOptions(state, existing = null) {
    const sequence = ++state.versionRequest;
    state.projectRequest += 1;
    state.projectTerm = "";
    projectQuery.value = "";
    state.loadingProject = false;
    state.projectError = "";
    state.versionError = "";
    projectPages.hidden = true;
    const branch = branchInput.value;
    setOptions(projectInput, [], branch ? "不选项目" : "选择主分支后可选项目", existing?.project_id, existing?.project_name);
    setOptions(versionInput, [], branch ? "不选基础版本" : "选择主分支后可选基础版本",
      existing?.base_version_id, existing?.base_version_name);
    versionInput.disabled = true;
    projectInput.disabled = true;
    projectQuery.disabled = !branch;
    projectFind.disabled = !branch;
    if (!branch) {
      versionInput.disabled = !versionInput.value;
      projectInput.disabled = !projectInput.value;
      state.loadingVersion = false;
      tagFeedback(state);
      return;
    }
    state.loadingVersion = true;
    tagFeedback(state);
    const pendingProject = loadProjects(state, 1, existing);
    try {
      const params = new URLSearchParams({ branch_id: branch });
      const data = await request("/api/version-management/options?" + params);
      if (tagState !== state || sequence !== state.versionRequest) return;
      const versions = data.versions || [];
      setOptions(versionInput, versions, versions.length ? "不选基础版本" : "不选基础版本（无可选版本）",
        existing?.base_version_id, existing?.base_version_name);
    } catch (error) {
      if (tagState !== state || sequence !== state.versionRequest) return;
      state.versionError = error.message;
    } finally {
      if (tagState === state && sequence === state.versionRequest) {
        state.loadingVersion = false;
        versionInput.disabled = false;
        tagFeedback(state);
      }
    }
    await pendingProject;
  }

  async function openTags(existing) {
    const state = { loadingBranch: true, projectRequest: 0, versionRequest: 0, projectTerm: "", projectPage: 1 };
    tagState = state;
    branchInput.disabled = true;
    projectInput.disabled = true;
    projectQuery.disabled = true;
    projectFind.disabled = true;
    versionInput.disabled = true;
    setOptions(branchInput, [], "不选主分支", existing?.branch_id, existing?.branch_name);
    setOptions(projectInput, [], "选择主分支后可选项目", existing?.project_id, existing?.project_name);
    setOptions(versionInput, [], "选择主分支后可选基础版本", existing?.base_version_id, existing?.base_version_name);
    projectQuery.value = "";
    projectPages.hidden = true;
    tagFeedback(state);
    try {
      const data = await request("/api/version-management/branches");
      if (tagState !== state) return;
      const branches = data.items;
      setOptions(branchInput, branches, branches.length ? "不选主分支" : "不选主分支（无可选分支）",
        existing?.branch_id, existing?.branch_name);
    } catch (error) {
      state.branchError = error.message;
    }
    if (tagState !== state) return;
    state.loadingBranch = false;
    branchInput.disabled = false;
    await loadBranchOptions(state, existing);
  }

  async function openMutation(mode, item = null) {
    if (busy || (mode !== "upload" && item?.can_manage !== true)) return;
    if (mode === "source" && !markdownFile.test(item.filename)) return;
    const labels = { upload: "上传方案", edit: "编辑方案", tags: "编辑分类", rename: "修改标题", replace: "替换方案文件", source: "编辑正文", delete: "删除方案" };
    const current = { mode, item };
    mutation = current;
    currentFile = null;
    currentFiles = [];
    inputFile.value = "";
    attachmentFiles.value = "";
    renderPendingAttachments();
    byId("designPendingFile").textContent = "";
    byId("designMutationTitle").textContent = labels[mode];
    byId("designEditChoices").hidden = mode !== "edit";
    byId("designEditSource").hidden = mode !== "edit" || !markdownFile.test(item.filename);
    const choosingFiles = mode === "upload" || mode === "replace";
    byId("designFileField").hidden = !choosingFiles;
    byId("designAttachmentField").hidden = !choosingFiles;
    attachmentFiles.disabled = !choosingFiles;
    byId("designAttachmentHint").textContent = mode === "replace"
      ? "新选附件会追加到原有附件。每次最多 10 个，每个不超过 30 MiB。"
      : "每次最多 10 个附件，每个不超过 30 MiB。";
    const tagging = mode === "upload" || mode === "tags";
    tagState = null;
    tagFields.hidden = !tagging;
    tagFields.disabled = !tagging;
    byId("designNameField").hidden = !["rename", "upload"].includes(mode);
    byId("designSourceField").hidden = mode !== "source";
    titleInput.disabled = mode !== "rename";
    sourceInput.disabled = true;
    titleInput.value = mode === "rename" ? item.title || item.filename : "";
    titleInput.disabled = mode !== "rename" && mode !== "upload";
    if (mode === "upload") titleInput.disabled = false;
    sourceInput.value = "";
    const prompt = byId("designDeletePrompt");
    prompt.hidden = mode !== "delete";
    prompt.textContent = mode === "delete" ? "确认删除“" + (item.title || item.filename) + "”？" : "";
    submit.hidden = mode === "edit";
    submit.disabled = mode === "source";
    submit.textContent = mode === "delete" ? "确认删除" : mode === "upload" ? "上传" : "保存";
    submit.classList.toggle("ui-btn-danger", mode === "delete");
    submit.classList.toggle("ui-btn-primary", mode !== "delete");
    status(changeStatus, "");
    status(mutationStatus, "");
    if (!dialog.open) dialog.showModal();
    if (mode === "edit") byId("designRename").focus();
    if (tagging) openTags(mode === "tags" ? item : null);
    if (mode === "rename") titleInput.select();
    if (mode === "delete") cancel.focus();
    if (mode !== "source") return;
    status(mutationStatus, "正在加载 Markdown 正文…");
    try {
      const data = await request(endpoint(item) + "/preview");
      if (mutation !== current || !dialog.open) return;
      if (typeof data.markdown !== "string") throw new Error("方案正文加载失败，请重试。");
      sourceInput.value = data.markdown;
      sourceInput.disabled = false;
      submit.disabled = false;
      sourceInput.focus();
      status(mutationStatus, "");
    } catch (error) {
      if (mutation === current && dialog.open) status(mutationStatus, error.message, true);
    }
  }

  function fileBody(file) {
    const data = new FormData();
    for (const item of (Array.isArray(file) ? file : [file])) data.append("file", item);
    return data;
  }

  async function saveMutation(event) {
    event.preventDefault();
    if (busy || !mutation || submit.hidden || submit.disabled) return;
    const { mode, item } = mutation;
    let url = item ? endpoint(item) : "/api/designs";
    let options;
    const tags = mode === "upload" || mode === "tags"
      ? { title: mode === "upload" ? titleInput.value.trim() : "", branch_id: branchInput.value, project_id: projectInput.value, base_version_id: versionInput.value } : null;
    if (mode === "rename") {
      const title = titleInput.value.trim();
      if (!title) {
        status(mutationStatus, "请输入方案标题。", true);
        titleInput.focus();
        return;
      }
      options = { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ title }) };
    } else if (mode === "tags") {
      options = { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(tags) };
    } else if (mode === "delete") {
      options = { method: "DELETE" };
    } else {
      let file = currentFile;
      if (mode === "source") file = new File([sourceInput.value], item.filename, { type: "text/markdown" });
      if (!file?.size || (mode === "source" && file.size > maxMarkdownSize)) {
        status(mutationStatus, mode === "source" ? "请输入正文，最多 2 MiB。" : "请选择要上传的文件。", true);
        return;
      }
      if (mode !== "upload") url += "/file";
      else url = "/api/designs";
      const body = fileBody(mode === "upload" ? currentFiles : file);
      if (mode === "upload" || mode === "replace") {
        const files = [...attachmentFiles.files];
        let error = "";
        if (files.length > maxAttachmentCount) error = "每次最多上传 10 个附件。";
        else if (files.some((attachment) => !attachment.size || attachment.size > maxFileSize)) {
          error = "每个附件须大于 0 字节且不超过 30 MiB。";
        } else if (currentFiles.reduce((size, selected) => size + selected.size, 0) + files.reduce((size, attachment) => size + attachment.size, 0) > maxUploadSize) {
          error = "方案文件与本次附件合计不能超过 60 MiB。";
        }
        if (error) {
          status(mutationStatus, error, true);
          attachmentFiles.focus();
          return;
        }
        for (const attachment of files) body.append("attachments", attachment);
      }
      if (tags) for (const [key, value] of Object.entries(tags)) body.set(key, value);
      options = { method: mode === "upload" ? "POST" : "PUT", body };
    }
    busy = true;
    for (const control of [submit, cancel, drop]) control.disabled = true;
    attachmentFiles.disabled = true;
    tagFields.disabled = true;
    status(mutationStatus, "正在提交…");
    try {
      await request(url, options);
      mutation = null;
      dialog.close();
      const notices = { upload: "方案已上传。", tags: "分类已更新。", rename: "标题已修改。", replace: "方案文件已替换。", source: "正文已保存。", delete: "方案已删除。" };
      status(changeStatus, notices[mode]);
      if (mode === "delete") {
        selectedDesigns.delete(item.id);
        renderExport(selectedExport);
      }
      if (mode === "upload") query.value = "";
      await loadList(mode === "upload" ? "" : activeQuery);
    } catch (error) {
      status(mutationStatus, error.message, true);
    } finally {
      busy = false;
      for (const control of [submit, cancel, drop]) control.disabled = false;
      attachmentFiles.disabled = byId("designAttachmentField").hidden;
      tagFields.disabled = tagFields.hidden;
      if (tagState) tagFeedback(tagState);
    }
  }

  search.addEventListener("submit", (event) => {
    event.preventDefault();
    loadList(query.value.trim());
  });
  query.addEventListener("input", () => {
    if (!query.value.trim() && activeQuery) loadList("");
  });
  byId("designUpload").addEventListener("click", () => openMutation("upload"));
  for (const [id, mode] of [["designRename", "rename"], ["designEditTags", "tags"], ["designEditSource", "source"]]) {
    byId(id).addEventListener("click", () => openMutation(mode, mutation?.item));
  }
  cancel.addEventListener("click", () => dialog.close());
  dialog.addEventListener("cancel", (event) => { if (busy) event.preventDefault(); });
  dialog.addEventListener("close", () => {
    mutation = null;
    tagState = null;
  });
  branchInput.addEventListener("change", () => { if (tagState) loadBranchOptions(tagState); });
  function searchProjects() {
    if (!tagState || !branchInput.value) return;
    tagState.projectTerm = projectQuery.value.trim();
    loadProjects(tagState);
  }
  projectFind.addEventListener("click", searchProjects);
  projectQuery.addEventListener("keydown", (event) => {
    if (event.key !== "Enter" || event.isComposing) return;
    event.preventDefault();
    searchProjects();
  });
  projectPrevious.addEventListener("click", () => { if (tagState) loadProjects(tagState, tagState.projectPage - 1); });
  projectNext.addEventListener("click", () => { if (tagState) loadProjects(tagState, tagState.projectPage + 1); });
  byId("designMutationForm").addEventListener("submit", saveMutation);
  drop.addEventListener("click", () => inputFile.click());
  inputFile.addEventListener("change", () => { trackFile(inputFile.files); inputFile.value = ""; });
  attachmentFiles.addEventListener("change", renderPendingAttachments);
  drop.addEventListener("dragover", (event) => {
    event.preventDefault();
    if (!busy) drop.classList.add("drag");
  });
  drop.addEventListener("dragleave", () => drop.classList.remove("drag"));
  drop.addEventListener("drop", (event) => {
    event.preventDefault();
    drop.classList.remove("drag");
    if (event.dataTransfer) trackFile(event.dataTransfer.files);
  });
  imageDialog.addEventListener("close", () => image.removeAttribute("src"));
  window.hidePageEnter?.();
  loadList();
})();
