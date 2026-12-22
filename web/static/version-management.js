// author:AI_orion 交付版本增删改查、动态字段表单与可选列表列。
(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const coreColumns = [
    { key: "release_date", label: "发布时间", core: true },
    { key: "name", label: "版本名", core: true }
  ];
  const storageKey = "pucaibot_version_columns_v1";
  let fields = [];
  let versions = [];
  let selectedColumns = new Set();
  let editingId = "";
  let canCreate = false;
  let savingVersion = false;
  let currentPage = 1;
  let pageSize = 20;
  let total = 0;
  let totalPages = 1;
  let filterColumn = "";
  let releaseYear = "";
  let releaseMonth = "";
  let activeQuery = "";
  let listRequest = 0;
  let fieldBusy = false;
  let extraColumnsInitialized = false;
  const columnFilters = new Map();
  const columnSort = new Map();

  function feedback(element, text, status = "") {
    element.textContent = text || "";
    element.dataset.status = status;
  }

  async function api(url, options = {}) {
    const response = await fetch(url, {
      credentials: "same-origin", cache: "no-store",
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
      ...options
    });
    if (response.status === 401) {
      location.href = "/login.html";
      throw new Error("请先登录");
    }
    if (response.status === 204) return null;
    const body = await response.json().catch(() => ({}));
    if (!response.ok) {
      const error = new Error(typeof body.detail === "string" ? body.detail : "操作失败（" + response.status + "）");
      error.status = response.status;
      throw error;
    }
    return body;
  }

  function readColumns() {
    try {
      const stored = localStorage.getItem(storageKey);
      const value = stored === null ? null : JSON.parse(stored);
      extraColumnsInitialized = Array.isArray(value);
      return new Set(Array.isArray(value) ? value.map(String) : []);
    } catch (_) {
      return new Set();
    }
  }

  function saveColumns() {
    try { localStorage.setItem(storageKey, JSON.stringify([...selectedColumns])); } catch (_) {}
  }

  function allColumns() {
    return coreColumns.concat(fields.map((field) => ({ ...field, core: false })));
  }

  function visibleColumns() {
    return allColumns().filter((column) => column.core || selectedColumns.has(column.key));
  }

  function cellText(version, key) {
    if (key === "release_date" || key === "name") return version[key] || "";
    return String((version.attributes || {})[key] || "");
  }

  function setupProjects() {
    const root = "/api/version-management";
    const branchFilter = $("projectBranchFilter");
    const branchCreate = $("branchCreate");
    const projectCreate = $("projectCreate");
    const projectQuery = $("projectQuery");
    const projectRows = $("projectRows");
    const prev = $("projectPrev");
    const next = $("projectNext");
    const dialog = $("projectDialog");
    const dialogBranch = $("projectDialogBranch");
    const nameInput = $("projectName");
    const save = $("projectSave");
    const cancel = $("projectCancel");
    let branches = [];
    let mayCreateBranch = false;
    let mayCreateProject = false;
    let branchesLoaded = false;
    let branchesPending = false;
    let creatingBranch = false;
    let saving = false;
    let projectPage = 1;
    let projectPages = 1;
    let activeProjectQuery = "";
    let request = 0;

    function fillBranches(select, placeholder, value) {
      select.replaceChildren(new Option(placeholder, ""));
      for (const branch of branches) select.add(new Option(branch.name, branch.id));
      select.value = value;
      if (select.selectedIndex < 0) select.selectedIndex = 0;
    }

    function updateActions() {
      branchCreate.hidden = !mayCreateBranch;
      branchCreate.disabled = saving || !mayCreateBranch;
      projectCreate.hidden = !mayCreateProject;
      projectCreate.disabled = saving || !mayCreateProject || !branches.length;
    }

    async function loadBranches() {
      if (branchesPending) return;
      branchesPending = true;
      feedback($("projectBranchStatus"), "正在加载分支…");
      try {
        const data = await api(root + "/branches");
        branches = data.items || [];
        mayCreateBranch = data.can_create_branch === true;
        mayCreateProject = data.can_create_project === true;
        const defaultBranch = branches.find((branch) => branch.name.toUpperCase() === "V4.3") || branches[0];
        const currentBranch = branchFilter.value || String(defaultBranch?.id || "");
        fillBranches(branchFilter, "请选择分支", currentBranch);
        if (branches.length) branchFilter.options[0].remove();
        branchFilter.disabled = !branches.length;
        projectQuery.disabled = !branches.length;
        $("projectSearchButton").disabled = !branches.length;
        branchesLoaded = true;
        feedback($("projectBranchStatus"), branches.length ? "" : "暂无分支");
      } catch (error) {
        feedback($("projectBranchStatus"), error.message, "error");
      } finally {
        branchesPending = false;
        updateActions();
      }
    }

    async function loadProjects(page = 1) {
      const sequence = ++request;
      const branchId = branchFilter.value;
      if (!branchId) {
        projectRows.replaceChildren();
        $("projectResults").removeAttribute("aria-busy");
        $("projectPageSummary").textContent = "";
        feedback($("projectStatus"), branchesLoaded ? "选择分支后可查看项目。" : "");
        prev.disabled = true;
        next.disabled = true;
        return;
      }
      const params = new URLSearchParams({ branch_id: branchId, page, page_size: 20 });
      if (activeProjectQuery) params.set("q", activeProjectQuery);
      $("projectResults").setAttribute("aria-busy", "true");
      prev.disabled = true;
      next.disabled = true;
      feedback($("projectStatus"), "正在加载项目…");
      try {
        const data = await api(root + "/projects?" + params);
        if (sequence !== request) return;
        const items = data.items || [];
        const names = new Map(branches.map((branch) => [String(branch.id), branch.name]));
        const fragment = document.createDocumentFragment();
        for (const project of items) {
          const row = document.createElement("tr");
          const title = document.createElement("td");
          const branch = document.createElement("td");
          title.textContent = project.name;
          branch.textContent = project.branch_name || names.get(String(project.branch_id)) || (project.branch_id ? "—" : "待归类");
          row.append(title, branch);
          fragment.append(row);
        }
        projectRows.replaceChildren(fragment);
        projectPage = Number(data.page) || 1;
        projectPages = Number(data.pages) || 1;
        $("projectPageSummary").textContent = "共 " + (data.total ?? items.length) + " 个项目 · 第 " + projectPage + " / " + projectPages + " 页";
        feedback($("projectStatus"), items.length ? "" : "没有匹配的项目。");
      } catch (error) {
        if (sequence === request) feedback($("projectStatus"), error.message, "error");
      } finally {
        if (sequence === request) {
          $("projectResults").removeAttribute("aria-busy");
          prev.disabled = projectPage <= 1;
          next.disabled = projectPage >= projectPages;
        }
      }
    }

    function openProjectDialog(branch) {
      if (saving || (branch ? !mayCreateBranch : !mayCreateProject || !branches.length)) return;
      creatingBranch = branch;
      $("projectDialogTitle").textContent = branch ? "新建分支" : "新建项目";
      $("projectNameLabel").textContent = branch ? "分支名称" : "项目名称";
      $("projectDialogBranchField").hidden = branch;
      dialogBranch.disabled = branch;
      fillBranches(dialogBranch, "请选择分支", branchFilter.value);
      nameInput.value = "";
      save.disabled = false;
      feedback($("projectFeedback"), "");
      dialog.showModal();
      (branch || dialogBranch.value ? nameInput : dialogBranch).focus();
    }

    async function submitProject(event) {
      event.preventDefault();
      if (!dialog.open || saving || (creatingBranch ? !mayCreateBranch : !mayCreateProject)) return;
      const name = nameInput.value.trim();
      const branchId = dialogBranch.value;
      if (!name || (!creatingBranch && !branchId)) {
        feedback($("projectFeedback"), creatingBranch ? "请输入分支名称。" : "请选择分支并输入项目名称。", "error");
        return;
      }
      saving = true;
      save.disabled = true;
      cancel.disabled = true;
      updateActions();
      feedback($("projectFeedback"), "正在保存…");
      try {
        const created = await api(root + (creatingBranch ? "/branches" : "/projects"), {
          method: "POST",
          body: JSON.stringify(creatingBranch ? { name } : { branch_id: branchId, name })
        });
        if (creatingBranch) await loadBranches();
        const selectedBranch = creatingBranch ? created?.item?.id || created?.id : branchId;
        if (selectedBranch && branches.some((branch) => String(branch.id) === String(selectedBranch))) {
          branchFilter.value = String(selectedBranch);
        }
        projectQuery.value = "";
        activeProjectQuery = "";
        dialog.close();
        await loadProjects();
      } catch (error) {
        feedback($("projectFeedback"), error.message, "error");
        if (error.status === 403) {
          if (creatingBranch) mayCreateBranch = false;
          else mayCreateProject = false;
        }
      } finally {
        saving = false;
        save.disabled = creatingBranch ? !mayCreateBranch : !mayCreateProject;
        cancel.disabled = false;
        updateActions();
      }
    }

    branchFilter.addEventListener("change", () => loadProjects());
    branchCreate.addEventListener("click", () => openProjectDialog(true));
    projectCreate.addEventListener("click", () => openProjectDialog(false));
    cancel.addEventListener("click", () => dialog.close());
    dialog.addEventListener("cancel", (event) => { if (saving) event.preventDefault(); });
    $("projectForm").addEventListener("submit", submitProject);
    $("projectSearch").addEventListener("submit", (event) => {
      event.preventDefault();
      if ($("projectSearchButton").disabled) return;
      activeProjectQuery = projectQuery.value.trim();
      loadProjects();
    });
    prev.addEventListener("click", () => { if (!prev.disabled) loadProjects(projectPage - 1); });
    next.addEventListener("click", () => { if (!next.disabled) loadProjects(projectPage + 1); });

    let initialized = false;
    return async () => {
      if (initialized && branchesLoaded) return;
      initialized = true;
      await loadBranches();
      await loadProjects();
    };
  }

  function setupBuildGuides() {
    const endpoint = "/api/version-management/build-guides";
    const list = $("buildGuideList");
    const results = $("buildGuideResults");
    const branchFilter = $("buildGuideBranchFilter");
    const listStatus = $("buildStatus");
    const create = $("buildCreate");
    const dialog = $("buildDialog");
    const form = $("buildForm");
    const save = $("buildSave");
    const cancel = $("buildCancel");
    const fields = ["description", "notes"];
    const tagEditors = [
      { field: "dp_tags", label: "DP", rows: $("buildDpTags"), add: $("buildDpTagAdd") },
      { field: "db_tags", label: "DB", rows: $("buildDbTags"), add: $("buildDbTagAdd") }
    ];
    const roles = [["server", "Server"], ["gateway", "Gateway"], ["config", "配置"]];
    const branchName = $("buildBranchName");
    const branchQuery = $("buildBranchQuery");
    const branchPopup = $("buildBranchPopup");
    const branchOptions = $("buildBranchOptions");
    const branchEmpty = $("buildBranchEmpty");
    const branchStatus = $("buildBranchStatus");
    const branchReload = $("buildBranchReload");
    const targetList = $("buildTargets");
    const targetAdd = $("buildTargetAdd");
    const targetClear = $("buildTargetClear");
    const picker = $("buildJenkinsPicker");
    const pickerTitle = $("buildJenkinsTitle");
    const pickerPath = $("buildJenkinsPath");
    const pickerStatus = $("buildJenkinsStatus");
    const pickerItems = $("buildJenkinsItems");
    const pickerUp = $("buildJenkinsUp");
    const pickerRetry = $("buildJenkinsRetry");
    let editable = false;
    let loaded = false;
    let busy = false;
    let request = 0;
    let guideQuery = "";
    let filterTimer;
    let editing = null;
    let branches = [];
    let branchRequest = 0;
    let branchLoading = false;
    let activeBranch = -1;
    let targetDraft = [];
    let targetsChanged = false;
    let pickerContext = null;
    let pickerRequest = 0;
    let pickerDirectory = "";

    function node(tag, text, className) {
      const element = document.createElement(tag);
      if (text !== undefined) element.textContent = text;
      if (className) element.className = className;
      return element;
    }

    function branchSearchKey(value) {
      return value.trim().normalize("NFKC").toLowerCase();
    }

    function paintBranches() {
      const original = editing?.name || "";
      const term = branchQuery.value === branchName.value ? "" : branchSearchKey(branchQuery.value);
      const candidates = original ? new Set([...branches, original]) : branches;
      const options = document.createDocumentFragment();
      for (const name of candidates) {
        if (!branchSearchKey(name).includes(term)) continue;
        const option = node("li", name);
        option.id = "buildBranchOption-" + options.childElementCount;
        option.setAttribute("role", "option");
        option.setAttribute("aria-selected", String(name === branchName.value));
        options.append(option);
      }
      branchOptions.replaceChildren(options);
      activeBranch = -1;
      branchQuery.removeAttribute("aria-activedescendant");
      branchPopup.scrollTop = 0;
      branchEmpty.hidden = branchOptions.childElementCount > 0;
      if (!branchEmpty.hidden) {
        branchEmpty.textContent = branchLoading ? "正在加载分支…" : term ? "没有匹配的分支。" : "暂无可选分支。";
      }
    }

    function showBranches() {
      branchPopup.hidden = false;
      branchQuery.setAttribute("aria-expanded", "true");
      paintBranches();
    }

    function hideBranches() {
      branchPopup.hidden = true;
      branchQuery.setAttribute("aria-expanded", "false");
      branchQuery.removeAttribute("aria-activedescendant");
      activeBranch = -1;
    }

    function chooseBranch(name) {
      branchName.value = name;
      branchQuery.value = name;
      hideBranches();
      feedback($("buildFeedback"), "");
    }

    async function loadBranches(refresh = false) {
      if (!dialog.open || busy) return;
      const sequence = ++branchRequest;
      branchLoading = true;
      branchReload.hidden = false;
      branchReload.disabled = true;
      feedback(branchStatus, "正在加载 PUC_Server 分支…");
      if (!branchPopup.hidden) paintBranches();
      try {
        const data = await api(endpoint + "/branch-options" + (refresh ? "?refresh=true" : ""));
        if (sequence !== branchRequest || !dialog.open) return;
        if (!Array.isArray(data.items)) throw new Error("分支列表加载失败，请重试。");
        branches = [...new Set(data.items.filter((name) => typeof name === "string" && name.trim()))];
        const message = !branches.length ? "暂无可选分支。" : data.source === "saved" ? "当前显示已保存的分支列表。" : "";
        feedback(branchStatus, message);
      } catch (error) {
        if (sequence === branchRequest && dialog.open) feedback(branchStatus, error.message, "error");
      } finally {
        if (sequence === branchRequest && dialog.open) {
          branchLoading = false;
          branchReload.disabled = busy;
          if (!branchPopup.hidden) paintBranches();
        }
      }
    }

    function validatedUrl(value) {
      try {
        const url = new URL(value);
        return ["http:", "https:"].includes(url.protocol) && !url.username && !url.password && !/[\s\\]/.test(value) ? url.href : "";
      } catch {
        return "";
      }
    }

    function buildLink(label, url) {
      const link = node("a", label);
      link.href = url;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      return link;
    }

    function urlJobs(value) {
      try {
        const names = new URL(value).pathname.split("/");
        return names.flatMap((name, index) => name === "job" && names[index + 1]
          ? [decodeURIComponent(names[index + 1])]
          : []);
      } catch {
        return [];
      }
    }

    function urlPath(value) {
      return urlJobs(value).join(" / ") || new URL(value).hostname;
    }

    function setTargetsChanged() {
      targetsChanged = true;
      showTargets();
    }

    function appendTagRow(editor, tag = {}) {
      const row = node("div", undefined, "build-tag-row");
      const key = node("input");
      key.type = "text";
      key.maxLength = 100;
      key.value = tag.key || "";
      key.placeholder = "键";
      key.setAttribute("aria-label", editor.label + " 标签键");
      const value = node("textarea");
      value.rows = 2;
      value.maxLength = 600;
      value.value = tag.value || "";
      value.placeholder = "值";
      value.setAttribute("aria-label", editor.label + " 标签值");
      const remove = action("移除", () => {
        row.remove();
        editor.add.disabled = false;
        editor.add.focus();
      });
      remove.setAttribute("aria-label", "移除 " + editor.label + " 标签");
      row.append(key, value, remove);
      editor.rows.append(row);
      editor.add.disabled = editor.rows.childElementCount >= 30;
      return key;
    }

    function readTags(editor) {
      return [...editor.rows.children].map((row) => {
        const [key, value] = row.children;
        return { key: key.value.trim(), value: value.value.trim() };
      }).filter(({ key, value }) => key || value);
    }

    function hidePicker(restoreFocus = false) {
      const opener = pickerContext?.opener;
      pickerRequest += 1;
      pickerContext = null;
      picker.hidden = true;
      pickerItems.replaceChildren();
      if (restoreFocus) {
        if (opener?.isConnected) opener.focus();
        else targetAdd.focus();
      }
    }

    function showTargets() {
      targetClear.hidden = !targetDraft.length && (!editing?.build_job || targetsChanged);
      $("buildTargetLegacy").hidden = !editing?.build_job || targetDraft.length > 0 || targetsChanged;
      const blocks = document.createDocumentFragment();
      for (const group of targetDraft) {
        const card = node("section", undefined, "build-target-group");
        const title = node("div", undefined, "build-target-actions");
        const aliasLabel = node("label", undefined, "ui-form-item build-target-alias");
        const alias = node("input");
        alias.type = "text";
        alias.maxLength = 100;
        alias.value = group.alias || "";
        alias.placeholder = group.project;
        alias.addEventListener("input", () => {
          group.alias = alias.value;
          targetsChanged = true;
        });
        aliasLabel.append(node("span", "工程别名", "ui-label"), alias);
        title.append(aliasLabel);
        const remove = action("移除工程", () => {
          hidePicker();
          targetDraft = targetDraft.filter((item) => item !== group);
          setTargetsChanged();
          targetAdd.focus();
        });
        remove.setAttribute("aria-label", "移除工程 " + group.project);
        title.append(remove);
        card.append(title);
        const entries = node("ul", undefined, "build-target-roles");
        for (const [key, label] of roles) {
          const entry = node("li", undefined, "build-target-role");
          const selected = group[key];
          const url = validatedUrl(selected?.url);
          const name = node("strong", label);
          const path = url
            ? buildLink(selected.path || urlPath(url), url)
            : node("span", "未选择", "muted");
          const choose = action(url ? "更换" : "选择", () => openPicker({ group, key, label, opener: choose }));
          choose.setAttribute("aria-label", (url ? "更换 " : "选择 ") + group.project + " " + label);
          entry.append(name, path, choose);
          if (url) {
            const clear = action("清除", () => {
              hidePicker();
              delete group[key];
              setTargetsChanged();
              focusTargetRole(group, key, label);
            });
            clear.setAttribute("aria-label", "清除 " + group.project + " " + label);
            entry.append(clear);
          }
          entries.append(entry);
        }
        card.append(entries);
        blocks.append(card);
      }
      targetList.replaceChildren(blocks);
    }

    function focusTargetRole(group, key, label) {
      const prefix = group[key]?.url ? "更换 " : "选择 ";
      const expected = prefix + group.project + " " + label;
      const control = [...targetList.querySelectorAll("button")].find((button) => button.getAttribute("aria-label") === expected);
      (control || targetAdd).focus();
    }

    function openPicker(context) {
      if (busy) return;
      pickerContext = context;
      picker.hidden = false;
      pickerTitle.textContent = context.group ? "选择 " + context.group.project + " " + context.label : "选择 Jenkins 工程";
      pickerTitle.focus();
      const group = context.group;
      const jobs = urlJobs(group?.[context.key]?.url);
      const parent = jobs[0] === "PUC_MICRO" && jobs[1] === group?.folder
        ? jobs.slice(1, -1).join("/")
        : "";
      browse(parent || group?.folder || "");
    }

    async function browse(path) {
      const context = pickerContext;
      if (!context) return;
      const sequence = ++pickerRequest;
      pickerDirectory = path;
      pickerPath.textContent = context.group ? path : "请选择工程，接着选择 Server 任务。";
      pickerItems.replaceChildren();
      pickerUp.hidden = !context.group;
      pickerUp.disabled = path === context.group?.folder;
      pickerRetry.hidden = true;
      pickerItems.setAttribute("aria-busy", "true");
      feedback(pickerStatus, "正在读取 Jenkins 目录…");
      try {
        const data = await api(endpoint + "/jenkins?" + new URLSearchParams({ path }));
        if (sequence !== pickerRequest || !dialog.open) return;
        const preferredTask = context.key === "config" ? "0.0build" : "build";
        const items = data.items || [];
        if (context.group) {
          items.sort((left, right) => Number(right.name === preferredTask && !right.folder)
            - Number(left.name === preferredTask && !left.folder));
        }
        for (const child of items) {
          const row = node("li");
          if (!context.group && child.folder) {
            const choose = action("选择工程 " + child.name, () => pickProject(child.path));
            choose.disabled = targetDraft.some((item) => item.project === child.name);
            row.append(choose);
          } else if (context.group && child.folder) {
            row.append(action("打开 " + child.name, () => browse(child.path)));
          } else if (context.group && validatedUrl(child.url)) {
            row.append(action("选择 " + child.name, () => {
              context.group[context.key] = { url: child.url, path: child.path };
              hidePicker();
              setTargetsChanged();
              focusTargetRole(context.group, context.key, context.label);
            }));
          } else {
            continue;
          }
          pickerItems.append(row);
        }
        feedback(pickerStatus, pickerItems.childElementCount ? "" : context.group
          ? "此目录没有可选择的构建任务。"
          : "此目录没有可选工程。");
      } catch (error) {
        if (sequence !== pickerRequest || !dialog.open) return;
        pickerRetry.hidden = false;
        feedback(pickerStatus, error.message || "Jenkins 目录读取失败。", "error");
      } finally {
        if (sequence === pickerRequest) pickerItems.removeAttribute("aria-busy");
      }
    }

    function pickProject(folder) {
      if (!pickerContext || pickerContext.group || !folder || folder.includes("/")) return;
      const group = { project: folder, folder };
      targetDraft.push(group);
      setTargetsChanged();
      openPicker({ group, key: "server", label: "Server" });
    }

    function readBuildTargets() {
      return targetDraft.flatMap((group) => {
        const selected = Object.fromEntries(roles.filter(([key]) => group[key]?.url).map(([key]) => [key, group[key].url]));
        return Object.keys(selected).length ? [{ project: group.project, alias: (group.alias || "").trim(), ...selected }] : [];
      });
    }

    function buildJobCell(item) {
      const cell = node("td", undefined, "build-guide-job");
      const targets = Array.isArray(item.build_targets)
        ? item.build_targets.filter((target) => typeof target?.project === "string" && target.project.trim())
        : [];
      if (targets.length) {
        const projects = node("ul", undefined, "build-guide-projects");
        for (const target of targets) {
          const project = node("li", undefined, "build-guide-project");
          const name = node("strong", target.alias || target.project);
          if (target.alias) name.title = target.project;
          const links = node("span", undefined, "build-guide-roles");
          for (const [key, label] of roles) {
            const url = validatedUrl(target[key]);
            if (url) {
              const link = buildLink(label, url);
              link.setAttribute("aria-label", (target.alias || target.project) + " " + label);
              links.append(link);
            } else {
              const missing = node("span", label + " —", "muted");
              links.append(missing);
            }
          }
          project.append(name, links);
          projects.append(project);
        }
        cell.append(projects);
        return cell;
      }
      const value = item.build_job;
      if (!value) {
        cell.append(node("span", "—", "muted"));
        return cell;
      }
      const text = node("p", undefined, "build-guide-text");
      let end = 0;
      for (const match of value.matchAll(/https?:\/\/[^\s<>"'，。；、（）【】]+/gi)) {
        const address = match[0].replace(/[),;.!]+$/, "");
        const url = validatedUrl(address);
        text.append(value.slice(end, match.index));
        text.append(url ? buildLink("构建链接", url) : node("span", "链接不可用", "muted"));
        end = match.index + address.length;
      }
      text.append(value.slice(end));
      cell.append(text);
      return cell;
    }

    function action(label, callback, danger = false) {
      const button = node("button", label, "ui-btn ui-btn-sm" + (danger ? " ui-btn-danger" : ""));
      button.type = "button";
      button.addEventListener("click", callback);
      return button;
    }

    function paint(items) {
      const rows = document.createDocumentFragment();
      $("buildGuideActions").hidden = !editable;
      for (const item of items) {
        const row = node("tr");
        const name = node("th", item.name || "—", "build-guide-name");
        name.scope = "row";
        const description = textCell(item.description, "build-guide-description");
        const dp = tagCell(item.dp_tags, item.dp_branch);
        const db = tagCell(item.db_tags, item.db_branch);
        row.append(name, description, dp, db, buildJobCell(item), textCell(item.notes, "build-guide-remarks"));
        if (editable) {
          const cell = node("td");
          const tools = node("div", undefined, "build-guide-tools");
          const edit = action("编辑", () => open(item));
          const remove = action("删除", () => removeGuide(item), true);
          const label = item.name || item.build_job || "当前条目";
          edit.setAttribute("aria-label", "编辑 " + label);
          remove.setAttribute("aria-label", "删除 " + label);
          tools.append(edit, remove);
          cell.append(tools);
          row.append(cell);
        }
        rows.append(row);
      }
      list.replaceChildren(rows);
    }

    function textCell(value, className) {
      const cell = node("td", undefined, className);
      cell.append(value ? node("p", value, "build-guide-text") : node("span", "—", "muted"));
      return cell;
    }

    function tagCell(tags, legacy) {
      const cell = node("td", undefined, "build-guide-branch");
      if (tags?.length) {
        const list = node("dl", undefined, "build-guide-tags");
        for (const { key, value } of tags) {
          const item = node("div");
          item.append(node("dt", key), node("dd", value));
          list.append(item);
        }
        cell.append(list);
      } else {
        cell.append(legacy ? node("code", legacy) : node("span", "—", "muted"));
      }
      return cell;
    }

    async function load() {
      clearTimeout(filterTimer);
      const sequence = ++request;
      const filters = new URLSearchParams();
      if (guideQuery) filters.set("q", guideQuery);
      const branch = branchFilter.value.trim();
      if (branch) filters.set("branch", branch);
      results.setAttribute("aria-busy", "true");
      feedback(listStatus, "正在加载打包指南…");
      try {
        const data = await api(endpoint + (filters.size ? "?" + filters : ""));
        if (sequence !== request) return;
        loaded = true;
        editable = data.can_manage === true;
        create.hidden = !editable;
        create.disabled = !editable;
        const items = data.items || [];
        paint(items);
        feedback(listStatus, items.length ? "共 " + items.length + " 项" : "没有匹配的打包指南。");
      } catch (error) {
        if (sequence === request) feedback(listStatus, error.message, "error");
      } finally {
        if (sequence === request) results.removeAttribute("aria-busy");
      }
    }

    function open(item = null) {
      if (!editable || busy) return;
      editing = item;
      form.reset();
      for (const name of fields) form.elements.namedItem(name).value = item?.[name] || "";
      for (const editor of tagEditors) {
        editor.rows.replaceChildren();
        editor.add.disabled = false;
        for (const tag of item?.[editor.field] || []) appendTagRow(editor, tag);
      }
      branchName.value = item?.name || "";
      branchQuery.value = branchName.value;
      hideBranches();
      hidePicker();
      targetsChanged = false;
      targetDraft = (item?.build_targets || []).map((target) => {
        const group = { project: target.project, folder: target.project, alias: target.alias || "" };
        for (const [key] of roles) {
          if (validatedUrl(target[key])) group[key] = { url: target[key] };
        }
        return group;
      });
      showTargets();
      $("buildDialogTitle").textContent = item ? "编辑打包指南" : "新增打包指南";
      feedback($("buildFeedback"), "");
      dialog.showModal();
      branchQuery.focus();
      loadBranches();
    }

    async function submit(event) {
      event.preventDefault();
      if (!dialog.open || !editable || busy) return;
      const data = Object.fromEntries(fields.map((key) => [key, form.elements.namedItem(key).value.trim()]));
      data.name = branchName.value;
      const existingBranch = editing && data.name === (editing.name || "");
      if (branchQuery.value !== data.name || (!existingBranch && !branches.includes(data.name))) {
        feedback($("buildFeedback"), "请从 PUC_Server 分支列表选择分支。", "error");
        branchQuery.focus();
        showBranches();
        return;
      }
      const selected = readBuildTargets();
      if (targetsChanged && selected.length !== targetDraft.length) {
        feedback($("buildFeedback"), "请为每个工程选择至少一个构建入口，或移除该工程。", "error");
        return;
      }
      data.build_job = targetsChanged && !selected.length ? "" : editing?.build_job || "";
      if (targetsChanged || !editing) data.build_targets = selected;
      const tags = Object.fromEntries(tagEditors.map((editor) => [editor.field, readTags(editor)]));
      const changedTags = Object.fromEntries(Object.entries(tags).filter(([field, items]) => {
        return JSON.stringify(items) !== JSON.stringify(editing?.[field] || []);
      }));
      if (!data.build_job && !selected.length && !Object.values(tags).some((items) => items.length)
          && ![data.name, data.description, data.notes].some(Boolean)) {
        feedback($("buildFeedback"), "请至少填写一项分支或打包信息。", "error");
        return;
      }
      busy = true;
      hidePicker();
      hideBranches();
      save.disabled = true;
      cancel.disabled = true;
      branchQuery.disabled = true;
      branchReload.disabled = true;
      feedback($("buildFeedback"), "正在保存…");
      try {
        await api(editing ? endpoint + "/" + encodeURIComponent(editing.id) : endpoint, {
          method: editing ? "PUT" : "POST", body: JSON.stringify({ ...data, ...changedTags })
        });
        dialog.close();
        await load();
      } catch (error) {
        feedback($("buildFeedback"), error.message, "error");
      } finally {
        busy = false;
        save.disabled = false;
        cancel.disabled = false;
        branchQuery.disabled = false;
        branchReload.disabled = branchLoading;
      }
    }

    async function removeGuide(item) {
      const title = item.name || item.build_job;
      if (!editable || busy || !confirm(title ? "确认删除“" + title + "”？" : "确认删除此条记录？")) return;
      busy = true;
      feedback(listStatus, "正在删除…");
      try {
        await api(endpoint + "/" + encodeURIComponent(item.id), { method: "DELETE" });
        await load();
      } catch (error) {
        feedback(listStatus, error.message, "error");
      } finally {
        busy = false;
      }
    }

    $("buildSearch").addEventListener("submit", (event) => {
      event.preventDefault();
      guideQuery = $("buildQuery").value.trim();
      load();
    });
    branchFilter.addEventListener("input", (event) => {
      if (event.isComposing) return;
      clearTimeout(filterTimer);
      request += 1;
      filterTimer = setTimeout(load, 160);
    });
    branchFilter.addEventListener("keydown", (event) => {
      if (event.key !== "Enter" || event.isComposing) return;
      event.preventDefault();
      load();
    });
    branchQuery.addEventListener("click", () => { if (branchPopup.hidden) showBranches(); });
    branchQuery.addEventListener("input", showBranches);
    branchQuery.addEventListener("blur", hideBranches);
    branchOptions.addEventListener("mousedown", (event) => {
      if (event.target.closest("[role=option]")) event.preventDefault();
    });
    branchOptions.addEventListener("click", (event) => {
      const option = event.target.closest("[role=option]");
      if (option) chooseBranch(option.textContent);
    });
    branchQuery.addEventListener("keydown", (event) => {
      if (event.isComposing) return;
      if (event.key === "Escape" && !branchPopup.hidden) {
        event.preventDefault();
        branchQuery.value = branchName.value;
        hideBranches();
      } else if (event.key === "Enter") {
        event.preventDefault();
        if (activeBranch >= 0) chooseBranch(branchOptions.children[activeBranch].textContent);
        else if (branchPopup.hidden) showBranches();
      } else if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        if (branchPopup.hidden) showBranches();
        const count = branchOptions.childElementCount;
        if (!count) return;
        branchOptions.children[activeBranch]?.classList.remove("active");
        const direction = event.key === "ArrowDown" ? 1 : -1;
        activeBranch = activeBranch === -1 && direction === -1 ? count - 1 : (activeBranch + direction + count) % count;
        const option = branchOptions.children[activeBranch];
        option.classList.add("active");
        branchQuery.setAttribute("aria-activedescendant", option.id);
        option.scrollIntoView({ block: "nearest" });
      }
    });
    branchReload.addEventListener("click", () => loadBranches(true));
    create.addEventListener("click", () => open());
    for (const editor of tagEditors) {
      editor.add.addEventListener("click", () => appendTagRow(editor).focus());
    }
    targetAdd.addEventListener("click", () => openPicker({ opener: targetAdd }));
    targetClear.addEventListener("click", () => {
      if (busy) return;
      hidePicker();
      targetDraft = [];
      setTargetsChanged();
      targetAdd.focus();
    });
    $("buildJenkinsClose").addEventListener("click", () => hidePicker(true));
    pickerUp.addEventListener("click", () => {
      if (pickerContext?.group && !pickerUp.disabled) browse(pickerDirectory.split("/").slice(0, -1).join("/"));
    });
    pickerRetry.addEventListener("click", () => browse(pickerDirectory));
    cancel.addEventListener("click", () => dialog.close());
    dialog.addEventListener("cancel", (event) => { if (busy) event.preventDefault(); });
    dialog.addEventListener("close", () => {
      branchRequest += 1;
      branchLoading = false;
      hideBranches();
      hidePicker();
    });
    form.addEventListener("submit", submit);
    return () => { if (!loaded) load(); };
  }

  function setupViews() {
    const views = [
      ["", $("versionTab"), $("versionsView"), load],
      ["projects", $("projectTab"), $("projectsView"), setupProjects()],
      ["builds", $("buildTab"), $("buildsView"), setupBuildGuides()]
    ];
    let versionsLoaded = false;
    const sync = () => {
      const requested = new URLSearchParams(location.search).get("view");
      const activeView = views.find(([name]) => name === requested) || views[0];
      for (const view of views) {
        const [, tab, panel] = view;
        const active = view === activeView;
        panel.hidden = !active;
        tab.classList.toggle("on", active);
        if (active) tab.setAttribute("aria-current", "page");
        else tab.removeAttribute("aria-current");
      }
      if (activeView[0]) activeView[3]();
      else if (!versionsLoaded) {
        versionsLoaded = true;
        load();
      }
    };
    for (const [, tab] of views) {
      tab.addEventListener("click", (event) => {
        if (event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
        event.preventDefault();
        if (tab.getAttribute("aria-current") === "page") return;
        history.pushState(null, "", tab.href);
        sync();
      });
    }
    window.addEventListener("popstate", sync);
    sync();
  }

  function sortLabel(direction) {
    return direction === "asc" ? "升序" : "降序";
  }

  function clearColumn(key) {
    columnFilters.delete(key);
    columnSort.delete(key);
    if (key === "release_date") {
      releaseYear = "";
      releaseMonth = "";
    }
  }

  function openColumn(column) {
    filterColumn = column.key;
    const isDate = column.key === "release_date";
    $("versionColumnTitle").textContent = column.label + " · 筛选与排序";
    $("versionColumnFilter").value = columnFilters.get(column.key) || "";
    $("versionColumnSort").value = columnSort.get(column.key) || "";
    $("versionDateFilters").hidden = !isDate;
    $("versionDateYear").value = releaseYear;
    $("versionDateMonth").value = releaseMonth;
    $("versionColumnDialog").showModal();
    $("versionColumnFilter").focus();
  }

  function renderConditions() {
    const items = document.createDocumentFragment();
    const labels = new Map(allColumns().map((column) => [column.key, column.label]));
    function add(prefix, value) {
      const tag = document.createElement("span");
      tag.className = "version-condition";
      const label = document.createElement("strong");
      label.textContent = prefix;
      tag.append(label, document.createTextNode(value));
      items.append(tag);
    }
    for (const [key, term] of columnFilters) add(labels.get(key), "包含“" + term + "”");
    if (releaseYear) add("发布时间", releaseYear + " 年");
    if (releaseMonth) add("发布时间", releaseMonth + " 月");
    let priority = 0;
    for (const [key, direction] of columnSort) {
      priority += 1;
      add("排序 " + priority, labels.get(key) + " " + sortLabel(direction));
    }
    $("versionConditions").hidden = !items.childNodes.length;
    $("versionConditionTags").replaceChildren(items);
  }

  function queryPayload() {
    return {
      version: activeQuery,
      filters: Object.fromEntries(columnFilters),
      sort: [...columnSort].map(([key, direction]) => ({ key, direction })),
      ...(releaseYear ? { year: Number(releaseYear) } : {}),
      ...(releaseMonth ? { month: Number(releaseMonth) } : {})
    };
  }

  function renderColumnOptions() {
    const options = $("columnOptions");
    options.replaceChildren();
    for (const field of fields) {
      const label = document.createElement("label");
      const input = document.createElement("input");
      input.type = "checkbox";
      input.checked = selectedColumns.has(field.key);
      input.addEventListener("change", () => {
        input.checked ? selectedColumns.add(field.key) : selectedColumns.delete(field.key);
        saveColumns();
        renderTable();
      });
      label.append(input, document.createTextNode(field.label));
      options.append(label);
    }
  }

  function renderTable() {
    const columns = visibleColumns();
    const head = $("versionHead");
    const body = $("versionBody");
    const focusedColumn = document.activeElement?.dataset.column;
    const sortKeys = [...columnSort.keys()];
    let restoreFocus;
    head.replaceChildren();
    body.replaceChildren();
    const serialHead = document.createElement("th");
    serialHead.textContent = "序号";
    serialHead.scope = "col";
    serialHead.className = "version-serial-column";
    head.append(serialHead);
    for (const column of columns) {
      const th = document.createElement("th");
      th.scope = "col";
      if (column.core) th.className = "version-core-column";
      const header = document.createElement("div");
      header.className = "version-column-header";
      const label = document.createElement("span");
      label.textContent = column.label;
      const button = document.createElement("button");
      button.type = "button";
      button.className = "version-column-control";
      button.dataset.column = column.key;
      const sortIndex = sortKeys.indexOf(column.key);
      const direction = columnSort.get(column.key);
      const filtered = columnFilters.has(column.key) || (column.key === "release_date" && Boolean(releaseYear || releaseMonth));
      const status = [filtered ? "已筛选" : "", direction ? sortLabel(direction) + "，优先级 " + (sortIndex + 1) : ""].filter(Boolean);
      button.textContent = direction ? (direction === "asc" ? "↑" : "↓") + (sortIndex + 1) : "⋯";
      button.classList.toggle("active", Boolean(status.length));
      button.setAttribute("aria-label", [column.label + "筛选与排序", ...status].join("，"));
      button.setAttribute("aria-haspopup", "dialog");
      button.title = button.getAttribute("aria-label");
      button.addEventListener("click", () => openColumn(column));
      if (column.key === focusedColumn) restoreFocus = button;
      if (sortIndex === 0) th.setAttribute("aria-sort", direction === "asc" ? "ascending" : "descending");
      header.append(label, button);
      th.append(header);
      head.append(th);
    }
    const actionHead = document.createElement("th");
    actionHead.textContent = "操作";
    actionHead.scope = "col";
    actionHead.className = "version-actions-column";
    head.append(actionHead);
    restoreFocus?.focus({ preventScroll: true });
    if (!versions.length) {
      const row = document.createElement("tr");
      const cell = document.createElement("td");
      cell.colSpan = columns.length + 2;
      cell.className = "ui-empty";
      cell.textContent = "暂无版本记录";
      row.append(cell);
      body.append(row);
      return;
    }
    for (const [index, version] of versions.entries()) {
      const row = document.createElement("tr");
      const serial = document.createElement("td");
      serial.className = "version-serial-column";
      serial.textContent = String((currentPage - 1) * pageSize + index + 1);
      row.append(serial);
      for (const column of columns) {
        const cell = document.createElement("td");
        cell.textContent = cellText(version, column.key);
        cell.title = cell.textContent;
        if (column.core) cell.className = "version-core-column";
        row.append(cell);
      }
      const actions = document.createElement("td");
      actions.className = "version-row-actions";
      const edit = document.createElement("button");
      edit.className = "ui-btn ui-btn-sm";
      edit.type = "button";
      edit.textContent = "编辑";
      edit.addEventListener("click", () => openVersion(version));
      const remove = document.createElement("button");
      remove.className = "ui-btn ui-btn-sm ui-btn-danger";
      remove.type = "button";
      remove.textContent = "删除";
      remove.addEventListener("click", () => deleteVersion(version));
      actions.append(edit, remove);
      row.append(actions);
      body.append(row);
    }
  }

  function renderPager() {
    $("versionPageSummary").textContent = "共 " + total + " 条 · 第 " + currentPage + " / " + totalPages + " 页";
    $("versionPrev").disabled = currentPage <= 1;
    $("versionNext").disabled = currentPage >= totalPages;
    $("versionPageSize").value = String(pageSize);
  }

  function renderFormFields() {
    const root = $("versionFields");
    root.replaceChildren();
    for (const field of fields) {
      const label = document.createElement("label");
      label.className = "ui-form-item";
      const title = document.createElement("span");
      title.className = "ui-label";
      title.textContent = field.label;
      const input = document.createElement("textarea");
      input.rows = 2;
      input.maxLength = 4000;
      input.dataset.field = field.key;
      label.append(title, input);
      root.append(label);
    }
  }

  function openVersion(version = null) {
    if ((!version && !canCreate) || savingVersion) return;
    editingId = version ? version.id : "";
    $("versionDialogTitle").textContent = version ? "编辑版本" : "新建版本";
    $("releaseDate").value = version ? version.release_date : new Date().toISOString().slice(0, 10);
    $("versionName").value = version ? version.name : "";
    for (const input of document.querySelectorAll("[data-field]")) {
      input.value = version ? String((version.attributes || {})[input.dataset.field] || "") : "";
    }
    feedback($("versionFeedback"), "");
    updateVersionControls();
    $("versionDialog").showModal();
    $("versionName").focus();
  }

  function versionPayload() {
    const attributes = {};
    for (const input of document.querySelectorAll("[data-field]")) {
      const value = input.value.trim();
      if (value) attributes[input.dataset.field] = value;
    }
    return { release_date: $("releaseDate").value, name: $("versionName").value.trim(), attributes };
  }

  function updateVersionControls() {
    $("versionCreate").hidden = !canCreate;
    $("versionCreate").disabled = !canCreate || savingVersion;
    $("versionSave").disabled = savingVersion || (!editingId && !canCreate);
  }

  async function saveVersion(event) {
    event.preventDefault();
    const creating = !editingId;
    if (savingVersion || (creating && !canCreate)) return;
    savingVersion = true;
    updateVersionControls();
    feedback($("versionFeedback"), "正在保存…");
    try {
      await api("/api/version-management" + (editingId ? "/" + encodeURIComponent(editingId) : ""), {
        method: creating ? "POST" : "PUT", body: JSON.stringify(versionPayload())
      });
      $("versionDialog").close();
      await load();
    } catch (error) {
      if (creating && error.status === 403) canCreate = false;
      feedback($("versionFeedback"), error.message, "error");
    } finally {
      savingVersion = false;
      updateVersionControls();
    }
  }

  async function deleteVersion(version) {
    if (!confirm("确认删除版本“" + version.name + "”？删除后不可恢复。")) return;
    try {
      await api("/api/version-management/" + encodeURIComponent(version.id), { method: "DELETE" });
      await load();
    } catch (error) {
      feedback($("versionStatus"), error.message, "error");
    }
  }

  async function createField(event) {
    event.preventDefault();
    if (fieldBusy) return;
    setFieldBusy(true);
    feedback($("fieldFeedback"), "正在新增…");
    try {
      const field = await api("/api/version-management/fields", {
        method: "POST", body: JSON.stringify({ key: $("fieldKey").value.trim(), label: $("fieldLabel").value.trim() })
      });
      selectedColumns.add(field.key);
      saveColumns();
      await load();
      $("fieldForm").reset();
      feedback($("fieldFeedback"), "字段已新增");
    } catch (error) {
      feedback($("fieldFeedback"), error.message, "error");
    } finally {
      setFieldBusy(false);
    }
  }

  function setFieldBusy(busy) {
    fieldBusy = busy;
    $("fieldSave").disabled = busy;
    $("versionManagedFields").querySelectorAll("button").forEach((button) => { button.disabled = busy; });
  }

  function renderManagedFields() {
    const list = $("versionManagedFields");
    const items = document.createDocumentFragment();
    for (const field of allColumns()) {
      const item = document.createElement("li");
      const name = document.createElement("span");
      name.textContent = field.label;
      item.append(name);
      if (field.deletable === true && !field.core) {
        const remove = document.createElement("button");
        remove.type = "button";
        remove.className = "ui-btn ui-btn-sm ui-btn-danger";
        remove.textContent = "删除";
        remove.setAttribute("aria-label", "删除字段 " + field.label);
        remove.disabled = fieldBusy;
        remove.addEventListener("click", () => deleteField(field));
        item.append(remove);
      } else {
        const badge = document.createElement("span");
        badge.className = "muted";
        badge.textContent = "内置";
        item.append(badge);
      }
      items.append(item);
    }
    list.replaceChildren(items);
  }

  async function deleteField(field) {
    if (fieldBusy || field.deletable !== true) return;
    if (!confirm("确认删除字段“" + field.label + "”？删除后将从版本表和导出中隐藏。")) return;
    setFieldBusy(true);
    feedback($("fieldFeedback"), "正在删除字段…");
    try {
      await api("/api/version-management/fields/" + encodeURIComponent(field.key), { method: "DELETE" });
      selectedColumns.delete(field.key);
      saveColumns();
      clearColumn(field.key);
      await load(1);
      feedback($("fieldFeedback"), "字段已删除");
    } catch (error) {
      feedback($("fieldFeedback"), error.message, "error");
    } finally {
      setFieldBusy(false);
    }
  }

  async function load(page = currentPage) {
    const request = ++listRequest;
    feedback($("versionStatus"), "正在加载版本…");
    const params = new URLSearchParams();
    const { version, filters, sort, year, month } = queryPayload();
    if (version) params.set("version", version);
    if (columnFilters.size) params.set("filters", JSON.stringify(filters));
    if (columnSort.size) params.set("sort", JSON.stringify(sort));
    if (year) params.set("year", String(year));
    if (month) params.set("month", String(month));
    params.set("page", String(page));
    params.set("page_size", String(pageSize));
    try {
      const data = await api("/api/version-management?" + params);
      if (request !== listRequest) return;
      canCreate = data.can_create === true;
      updateVersionControls();
      fields = data.fields || [];
      versions = data.versions || [];
      currentPage = Number(data.page) || 1;
      pageSize = Number(data.page_size) || pageSize;
      total = Number(data.total) || 0;
      totalPages = Number(data.pages) || 1;
      const known = new Set(fields.map((field) => field.key));
      selectedColumns = new Set([...selectedColumns].filter((key) => known.has(key)));
      if (!extraColumnsInitialized && fields.length) {
        fields.slice(0, 5).forEach((field) => selectedColumns.add(field.key));
        extraColumnsInitialized = true;
      }
      renderColumnOptions();
      renderManagedFields();
      renderFormFields();
      renderTable();
      renderPager();
      renderConditions();
      feedback($("versionStatus"), "共 " + total + " 条版本记录 · 当前页 " + versions.length + " 条 · 展示 " + visibleColumns().length + " 个数据列");
    } catch (error) {
      if (request !== listRequest) return;
      feedback($("versionStatus"), error.message, "error");
    }
  }

  async function exportVersions(all) {
    const button = all ? $("exportAll") : $("exportVisible");
    const original = button.textContent;
    button.disabled = true;
    button.textContent = "正在导出…";
    const columns = all
      ? fields.map((field) => field.key)
      : fields.filter((field) => selectedColumns.has(field.key)).map((field) => field.key);
    try {
      const response = await fetch("/api/version-management/export", {
        method: "POST", credentials: "same-origin", cache: "no-store",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...queryPayload(), columns })
      });
      if (response.status === 401) {
        location.href = "/login.html";
        return;
      }
      if (!response.ok) {
        const data = await response.json().catch(() => ({}));
        throw new Error(typeof data.detail === "string" ? data.detail : "导出失败");
      }
      const blob = await response.blob();
      const disposition = response.headers.get("Content-Disposition") || "";
      const match = disposition.match(/filename\*=UTF-8''([^;]+)/i);
      const filename = match ? decodeURIComponent(match[1]) : "版本管理.xlsx";
      const link = document.createElement("a");
      link.href = URL.createObjectURL(blob);
      link.download = filename;
      document.body.append(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(link.href);
      feedback($("versionStatus"), "已导出 " + total + " 条匹配记录");
    } catch (error) {
      feedback($("versionStatus"), error.message, "error");
    } finally {
      button.disabled = false;
      button.textContent = original;
    }
  }

  selectedColumns = readColumns();
  $("versionCreate").addEventListener("click", () => openVersion());
  $("versionCancel").addEventListener("click", () => $("versionDialog").close());
  $("versionForm").addEventListener("submit", saveVersion);
  $("versionSearch").addEventListener("submit", (event) => {
    event.preventDefault();
    activeQuery = $("versionQuery").value.trim();
    load(1);
  });
  $("versionClear").addEventListener("click", () => {
    $("versionQuery").value = "";
    activeQuery = "";
    load(1);
  });
  $("versionColumnForm").addEventListener("submit", (event) => {
    event.preventDefault();
    const term = $("versionColumnFilter").value.trim();
    const direction = $("versionColumnSort").value;
    if (term) columnFilters.set(filterColumn, term);
    else columnFilters.delete(filterColumn);
    if (direction) columnSort.set(filterColumn, direction);
    else columnSort.delete(filterColumn);
    if (filterColumn === "release_date") {
      releaseYear = $("versionDateYear").value;
      releaseMonth = $("versionDateMonth").value;
    }
    $("versionColumnDialog").close();
    load(1);
  });
  $("versionColumnClear").addEventListener("click", () => {
    clearColumn(filterColumn);
    $("versionColumnDialog").close();
    load(1);
  });
  $("versionColumnCancel").addEventListener("click", () => $("versionColumnDialog").close());
  $("versionConditionsClear").addEventListener("click", () => {
    columnFilters.clear();
    columnSort.clear();
    releaseYear = "";
    releaseMonth = "";
    load(1);
  });
  $("columnAll").addEventListener("click", () => {
    selectedColumns = new Set(fields.map((field) => field.key));
    saveColumns();
    renderColumnOptions();
    renderTable();
  });
  $("fieldCreate").addEventListener("click", () => {
    $("fieldForm").reset();
    feedback($("fieldFeedback"), "");
    renderManagedFields();
    $("fieldDialog").showModal();
  });
  $("fieldCancel").addEventListener("click", () => $("fieldDialog").close());
  $("fieldForm").addEventListener("submit", createField);
  $("versionPrev").addEventListener("click", () => load(currentPage - 1));
  $("versionNext").addEventListener("click", () => load(currentPage + 1));
  $("versionPageSize").addEventListener("change", () => {
    pageSize = Number($("versionPageSize").value) || 20;
    load(1);
  });
  $("exportVisible").addEventListener("click", () => exportVersions(false));
  $("exportAll").addEventListener("click", () => exportVersions(true));
  setupViews();
})();
