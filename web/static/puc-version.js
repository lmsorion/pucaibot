// author:AI_orion PUC 版本巡检页：单搜索栏含描述；表格列宽保证 Error/描述可读
(function () {
  const $ = (id) => document.getElementById(id);
  const rootStyles = getComputedStyle(document.documentElement);
  const chartInk = {
    text: rootStyles.getPropertyValue("--text").trim(),
    muted: rootStyles.getPropertyValue("--muted").trim(),
    grid: rootStyles.getPropertyValue("--line").trim(),
    axis: rootStyles.getPropertyValue("--line-strong").trim(),
    accent: rootStyles.getPropertyValue("--accent").trim(),
  };

  const serverList = $("serverList");
  const resultBody = $("resultBody");
  const serverCount = $("serverCount");
  const statusText = $("statusText");
  const outputPath = $("outputPath");
  const refreshBtn = $("refreshBtn");
  const addBtn = $("addBtn");
  const addForm = $("addForm");
  const ipInput = $("ipInput");
  const descriptionInput = $("descriptionInput");
  const ownerInput = $("ownerInput");
  const expiresAtInput = $("expiresAtInput");
  const statusBadge = $("statusBadge");
  const scanOverlay = $("scanOverlay");
  const pageLoad = $("pageLoad");
  const scanTitle = $("scanTitle");
  const searchInput = $("searchInput");
  const tablePanel = $("tablePanel");
  const versionTable = $("versionTable");
  const wirePanel = $("wirePanel");
  const wireBody = $("wireBody");
  const wireTitle = $("wireTitle");
  const pageMsg = $("pageMsg");

  let currentServers = [];
  let currentResults = [];
  let pendingIp = "";
  let overlayNote = "";
  let pendingTimer = null;
  let scanSocket = null;
  let wireIp = "";
  let wireSeq = 0;
  let wireFiles = [];
  let wireChartSeq = 0;
  let wireSeries = null;
  let scanRetry = null;
  let editingIp = "";
  let currentSort = { field: "", direction: "" };

  function escapeHtml(value) {
    return String(value ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;")
      .replaceAll("'", "&#039;");
  }

  function iconEdit() {
    return '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L8 18l-4 1 1-4Z"/></svg>';
  }

  function iconTrash() {
    return '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 6h18"/><path d="M8 6V4h8v2"/><path d="M19 6l-1 14H6L5 6"/><path d="M10 11v6M14 11v6"/></svg>';
  }

  function errDetail(data, fallback) {
    if (!data) return fallback;
    if (typeof data.detail === "string") return data.detail;
    if (Array.isArray(data.detail)) {
      return data.detail.map((x) => x.msg || JSON.stringify(x)).join("; ");
    }
    return data.error || fallback;
  }

  async function requestJson(url, options = {}) {
    const headers = { ...(options.headers || {}) };
    if (options.body && !headers["Content-Type"]) {
      headers["Content-Type"] = "application/json";
    }
    const response = await fetch(url, {
      credentials: "same-origin",
      ...options,
      headers,
    });
    let data = {};
    try {
      data = await response.json();
    } catch (_) {
      data = {};
    }
    if (!response.ok) {
      throw new Error(errDetail(data, "请求失败 (" + response.status + ")"));
    }
    return data;
  }

  function normalizeServer(server) {
    if (typeof server === "string") {
      return { ip: server, description: "", owner: "", expires_at: "" };
    }
    return {
      ip: server.ip || "",
      description: server.description || "",
      owner: server.owner || "",
      expires_at: server.expires_at || "",
    };
  }

  function ipToParts(ip) {
    return String(ip || "")
      .split(".")
      .map((part) => Number.parseInt(part, 10))
      .filter((part) => Number.isFinite(part));
  }

  function compareIp(left, right) {
    const a = ipToParts(left);
    const b = ipToParts(right);
    for (let index = 0; index < Math.max(a.length, b.length); index += 1) {
      const diff = (a[index] || 0) - (b[index] || 0);
      if (diff !== 0) return diff;
    }
    return String(left || "").localeCompare(String(right || ""));
  }

  function compareText(left, right) {
    return String(left || "").localeCompare(String(right || ""), "zh-CN", {
      numeric: true,
      sensitivity: "base",
    });
  }

  // author:AI_orion PUC 三界面入口：YSP / WebConfs / WebPUC
  const IP_PORTALS = [
    { id: "ysp", label: "YSP", port: 12183 },
    { id: "webconfs", label: "WebConfs", port: 16890 },
    { id: "webpuc", label: "WebPUC", port: 443 },
  ];

  function ipLink(ip) {
    const safeIp = escapeHtml(ip);
    const items = IP_PORTALS.map(
      (portal) =>
        `<a class="ip-menu-item" role="menuitem" href="https://${safeIp}:${portal.port}" target="_blank" rel="noopener noreferrer">` +
        `<span class="ip-menu-label">${escapeHtml(portal.label)}</span>` +
        `<span class="ip-menu-port">:${portal.port}</span></a>`
    ).join("");
    return (
      `<span class="ip-dropdown">` +
      `<button type="button" class="ip-link ip-dropdown-toggle" data-ip-menu="${safeIp}" aria-haspopup="menu" aria-expanded="false">${safeIp}</button>` +
      `<span class="ip-menu" role="menu" hidden>${items}</span>` +
      `</span>`
    );
  }

  function closeAllMoreMenus() {
    document.querySelectorAll(".server-more.open").forEach((node) => {
      node.classList.remove("open");
      const toggle = node.querySelector(".server-more-toggle");
      const menu = node.querySelector(".server-more-menu");
      if (toggle) toggle.setAttribute("aria-expanded", "false");
      if (menu) {
        menu.hidden = true;
        menu.style.left = "";
        menu.style.top = "";
      }
    });
  }

  function openMoreMenu(dropdown) {
    const toggle = dropdown.querySelector(".server-more-toggle");
    const menu = dropdown.querySelector(".server-more-menu");
    if (!toggle || !menu) return;
    closeAllIpMenus();
    closeAllMoreMenus();
    dropdown.classList.add("open");
    toggle.setAttribute("aria-expanded", "true");
    menu.hidden = false;
    // author:AI_orion 列表区域会裁切溢出，更多菜单固定在按钮下方
    const rect = toggle.getBoundingClientRect();
    const menuWidth = Math.max(menu.offsetWidth || 0, 132);
    const left = Math.min(Math.max(8, rect.right - menuWidth), Math.max(8, window.innerWidth - menuWidth - 8));
    let top = rect.bottom + 4;
    menu.style.left = left + "px";
    menu.style.top = top + "px";
    const menuHeight = menu.offsetHeight || 0;
    if (top + menuHeight > window.innerHeight - 8 && rect.top - menuHeight - 4 > 8) {
      menu.style.top = rect.top - menuHeight - 4 + "px";
    }
  }

  function closeAllIpMenus() {
    document.querySelectorAll(".ip-dropdown.open").forEach((node) => {
      node.classList.remove("open");
      const toggle = node.querySelector(".ip-dropdown-toggle");
      const menu = node.querySelector(".ip-menu");
      if (toggle) toggle.setAttribute("aria-expanded", "false");
      if (menu) {
        menu.hidden = true;
        menu.style.left = "";
        menu.style.top = "";
      }
    });
  }

  function openIpMenu(dropdown) {
    const toggle = dropdown.querySelector(".ip-dropdown-toggle");
    const menu = dropdown.querySelector(".ip-menu");
    if (!toggle || !menu) return;
    closeAllIpMenus();
    dropdown.classList.add("open");
    toggle.setAttribute("aria-expanded", "true");
    menu.hidden = false;
    // author:AI_orion fixed 定位避免被 table-wrap / server-list 的 overflow 裁切
    const rect = toggle.getBoundingClientRect();
    const menuWidth = Math.max(menu.offsetWidth || 0, 168);
    const left = Math.min(
      Math.max(8, rect.left),
      Math.max(8, window.innerWidth - menuWidth - 8)
    );
    let top = rect.bottom + 4;
    menu.style.left = left + "px";
    menu.style.top = top + "px";
    const menuHeight = menu.offsetHeight || 0;
    if (top + menuHeight > window.innerHeight - 8 && rect.top - menuHeight - 4 > 8) {
      top = rect.top - menuHeight - 4;
      menu.style.top = top + "px";
    }
  }

  function bindIpMenuEvents() {
    document.addEventListener("click", (event) => {
      const toggle = event.target.closest(".ip-dropdown-toggle");
      if (toggle) {
        event.preventDefault();
        event.stopPropagation();
        const dropdown = toggle.closest(".ip-dropdown");
        if (!dropdown) return;
        closeAllMoreMenus();
        if (dropdown.classList.contains("open")) {
          closeAllIpMenus();
        } else {
          openIpMenu(dropdown);
        }
        return;
      }
      const moreToggle = event.target.closest(".server-more-toggle");
      if (moreToggle) {
        event.preventDefault();
        const dropdown = moreToggle.closest(".server-more");
        if (!dropdown) return;
        if (dropdown.classList.contains("open")) closeAllMoreMenus();
        else openMoreMenu(dropdown);
        return;
      }
      const perfItem = event.target.closest("button[data-perf-ip]");
      if (perfItem) {
        event.preventDefault();
        closeAllMoreMenus();
        showWire(perfItem.dataset.perfIp || "");
        return;
      }
      if (!event.target.closest(".ip-menu")) {
        closeAllIpMenus();
      }
      if (!event.target.closest(".server-more-menu")) {
        closeAllMoreMenus();
      }
    });
    document.addEventListener(
      "scroll",
      () => {
        closeAllIpMenus();
        closeAllMoreMenus();
      },
      true
    );
    window.addEventListener("resize", () => {
      closeAllIpMenus();
      closeAllMoreMenus();
    });
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape") {
        closeAllIpMenus();
        closeAllMoreMenus();
      }
    });
  }

  function getSearchKeyword() {
    return (searchInput.value || "").trim().toLowerCase();
  }

  function matchesKeyword(record, keyword) {
    if (!keyword) return true;
    // author:AI_orion 单栏搜索：IP / Version / 使用人 / 服务器描述
    return [record.ip, record.version, record.owner, record.description].some((value) =>
      String(value || "").toLowerCase().includes(keyword)
    );
  }

  function visibleExpiresAt(record) {
    if (!record.description && !record.owner) return "";
    return record.expires_at || "";
  }

  function formatCst(value) {
    // author:AI_orion 巡检时间按东八区显示，精确到秒
    const raw = String(value || "").trim();
    if (!raw || raw === "-") return raw;
    const date = new Date(raw);
    if (Number.isNaN(date.getTime())) return raw;
    const shifted = new Date(date.getTime() + 8 * 60 * 60 * 1000);
    const pad = (n) => String(n).padStart(2, "0");
    return (
      shifted.getUTCFullYear() +
      "-" +
      pad(shifted.getUTCMonth() + 1) +
      "-" +
      pad(shifted.getUTCDate()) +
      " " +
      pad(shifted.getUTCHours()) +
      ":" +
      pad(shifted.getUTCMinutes()) +
      ":" +
      pad(shifted.getUTCSeconds())
    );
  }

  function formatOutputPath(path) {
    // author:AI_orion 兼容旧 get_puc_version 绝对路径展示
    const raw = String(path || "").trim();
    if (!raw) return "";
    const name = raw.replace(/\\/g, "/").split("/").pop();
    if (!name) return "";
    return "data/puc_version/results/" + name;
  }

  function renderServers(servers) {
    currentServers = servers.map(normalizeServer);
    const keyword = getSearchKeyword();
    const visibleServers = currentServers.filter((server) => matchesKeyword(server, keyword));
    if (editingIp && !visibleServers.some((server) => server.ip === editingIp)) {
      editingIp = "";
    }
    serverCount.textContent = keyword
      ? `${visibleServers.length} / ${currentServers.length} 台服务器`
      : `${currentServers.length} 台服务器`;
    serverList.innerHTML = visibleServers
      .map((server) => {
        const isEditing = editingIp === server.ip;
        const expiresAt = visibleExpiresAt(server);
        const metaParts = [];
        if (server.description) metaParts.push(server.description);
        if (server.owner) metaParts.push("使用人 " + server.owner);
        if (expiresAt) metaParts.push("截止 " + expiresAt);
        const detail = metaParts.join(" · ");
        return `
        <div class="server-row ${isEditing ? "editing" : ""} ${wireIp === server.ip ? "monitoring" : ""}">
          <div class="server-row-main">
            <div class="server-info">
              <strong>${ipLink(server.ip)}</strong>
              <span class="server-meta">${escapeHtml(detail || "暂无描述")}</span>
            </div>
            <div class="server-actions">
              <button type="button" class="btn sm icon ghost" title="编辑" aria-label="编辑" data-edit-ip="${escapeHtml(server.ip)}">${iconEdit()}</button>
              <button type="button" class="btn sm icon danger" title="删除" aria-label="删除" data-ip="${escapeHtml(server.ip)}">${iconTrash()}</button>
              <span class="server-more">
                <button type="button" class="btn sm icon ghost server-more-toggle" title="更多" aria-label="更多" aria-haspopup="menu" aria-expanded="false">...</button>
                <span class="server-more-menu" role="menu" hidden>
                  <button type="button" class="server-more-item" role="menuitem" data-perf-ip="${escapeHtml(server.ip)}">性能监控</button>
                </span>
              </span>
            </div>
          </div>
          ${
            isEditing
              ? `
                <form class="edit-form" data-edit-form="${escapeHtml(server.ip)}">
                  <div class="edit-grid">
                    <div class="f"><label>服务器描述</label><input name="description" type="text" placeholder="用途 / 环境说明" value="${escapeHtml(server.description)}"></div>
                    <div class="f"><label>使用人</label><input name="owner" type="text" placeholder="使用人" value="${escapeHtml(server.owner)}"></div>
                    <div class="f"><label>使用截止日期</label><input name="expires_at" type="date" value="${escapeHtml(server.expires_at)}"></div>
                  </div>
                  <div class="edit-actions">
                    <button type="button" class="btn sm ghost" data-cancel-edit>取消</button>
                    <button type="submit" class="btn sm primary">保存</button>
                  </div>
                </form>`
              : ""
          }
        </div>`;
      })
      .join("");
  }

  function wireSpin(text) {
    return '<div class="wire-spin"><span class="spinner"></span><span>' + escapeHtml(text) + "</span></div>";
  }

  function showWire(ip) {
    wireChartSeq += 1;
    wireSeq += 1;
    wireSeries = null;
    wireIp = String(ip || "");
    wireFiles = [];
    clearTimeout(analysisCatalogTimer);
    analysisCatalogSequence += 1;
    resetAnalysisPanel();
    renderServers(currentServers);
    versionTable.hidden = true;
    wirePanel.hidden = false;
    wireTitle.textContent = "性能监控 · " + wireIp;
    wireBody.innerHTML = wireSpin("正在读取 /home/wire …");
    loadWire();
  }

  function hideWire() {
    wireChartSeq += 1;
    wireSeq += 1;
    wireSeries = null;
    wireIp = "";
    wireFiles = [];
    clearTimeout(analysisCatalogTimer);
    analysisCatalogSequence += 1;
    resetAnalysisPanel();
    versionTable.hidden = false;
    wirePanel.hidden = true;
    renderServers(currentServers);
  }

  function renderWire(data) {
    const present = !!data.present;
    const running = !!data.running;
    applyAnalysisCatalog(data);
    const status = '<div class="wire-status"><span class="wire-chip ' + (present ? 'on' : 'off') + '">' +
      (present ? '有 /home/wire' : '没有 /home/wire') + '</span><span class="wire-chip ' + (running ? 'on' : 'off') + '">' +
      (running ? '监控脚本在运行' : '监控脚本未运行') + '</span></div>';
    wireBody.innerHTML = status +
      '<div class="wire-charts" id="wireCharts"><div class="wire-chart wide"><h3>性能曲线</h3><div class="wire-readout">正在提取 CPU、内存和磁盘曲线…</div></div></div>' +
      (data.error ? '<div class="analysis-hint">' + escapeHtml(data.error) + '</div>' : '');
  }

  function chartBox(canvas, right) {
    const width = Math.max(canvas.clientWidth || 280, 160);
    const height = 136;
    const dpr = window.devicePixelRatio || 1;
    canvas.width = Math.floor(width * dpr);
    canvas.height = Math.floor(height * dpr);
    const g = canvas.getContext("2d");
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    const box = { g: g, width: width, height: height, left: 46, right: right || 14, top: 8, bottom: 22 };
    canvas._left = box.left;
    canvas._right = box.right;
    return box;
  }

  function chartX(box, index, count) {
    const inner = Math.max(1, box.width - box.left - box.right);
    if (count <= 1) return box.left + inner / 2;
    return box.left + (index / (count - 1)) * inner;
  }

  function chartIndex(canvas, count, event) {
    const rect = canvas.getBoundingClientRect();
    const x = event.clientX - rect.left;
    const left = canvas._left || 46;
    const right = canvas._right || 14;
    const inner = Math.max(1, rect.width - left - right);
    const ratio = (x - left) / inner;
    return Math.max(0, Math.min(count - 1, Math.round(ratio * (count - 1))));
  }

  function strokeHover(box, index, count) {
    if (index == null || index < 0) return;
    const x = chartX(box, index, count);
    box.g.strokeStyle = chartInk.muted;
    box.g.beginPath();
    box.g.moveTo(x, box.top);
    box.g.lineTo(x, box.height - box.bottom);
    box.g.stroke();
  }

  function chartTime(text) {
    const matched = String(text || "").match(/(\d{2})-(\d{2})[ T](\d{2}:\d{2})/);
    return matched ? matched[1] + "-" + matched[2] + " " + matched[3] : String(text || "").slice(0, 16);
  }

  function chartCompact(value) {
    const number = Number(value) || 0;
    if (number >= 10000) return String(Math.round(number / 1000)) + "k";
    if (number >= 100) return String(Math.round(number));
    return String(Math.round(number * 10) / 10);
  }

  function drawYAxis(box, ticks) {
    const g = box.g;
    g.lineWidth = 1;
    g.font = "11px sans-serif";
    g.textAlign = "left";
    ticks.forEach((tick) => {
      g.strokeStyle = tick.axis ? chartInk.axis : chartInk.grid;
      g.beginPath();
      g.moveTo(box.left, tick.y);
      g.lineTo(box.width - box.right, tick.y);
      g.stroke();
      g.fillStyle = chartInk.text;
      g.fillText(tick.label, 2, Math.min(box.height - box.bottom, Math.max(box.top + 10, tick.y + 4)));
    });
    g.strokeStyle = chartInk.axis;
    g.beginPath();
    g.moveTo(box.left, box.top);
    g.lineTo(box.left, box.height - box.bottom);
    g.lineTo(box.width - box.right, box.height - box.bottom);
    g.stroke();
  }

  function drawXLabels(box, points) {
    if (!points.length) return;
    const g = box.g;
    g.fillStyle = chartInk.muted;
    g.font = "11px sans-serif";
    g.textAlign = "left";
    g.fillText(chartTime(points[0].t), box.left, box.height - 4);
    if (points.length > 2 && box.width > 460) {
      const mid = points[Math.floor((points.length - 1) / 2)];
      g.fillText(chartTime(mid.t), (box.left + box.width - box.right) / 2 - 34, box.height - 4);
    }
    const end = chartTime(points[points.length - 1].t);
    g.fillText(end, Math.max(box.left + 78, box.width - box.right - 72), box.height - 4);
  }

  function drawCpuChart() {
    const canvas = $("wireCpu");
    const points = (wireSeries && wireSeries.cpu) || [];
    if (!canvas) return;
    const box = chartBox(canvas);
    const g = box.g;
    g.clearRect(0, 0, box.width, box.height);
    const plotH = box.height - box.top - box.bottom;
    const yOf = (value) => box.top + (1 - value / 100) * plotH;
    drawYAxis(box, [0, 50, 100].map((tick) => ({ y: yOf(tick), label: tick + "%", axis: tick === 0 })));
    drawXLabels(box, points);
    if (!points.length) return;
    const keys = ["us", "sy", "wa"];
    const colors = ["#4d8dff", "#f0a020", "#f2555a"];
    keys.forEach((key, layer) => {
      g.beginPath();
      points.forEach((point, index) => {
        let below = 0;
        for (let i = 0; i < layer; i += 1) below += Number(point[keys[i]]) || 0;
        const y = yOf(below + (Number(point[key]) || 0));
        if (index === 0) g.moveTo(chartX(box, index, points.length), y);
        else g.lineTo(chartX(box, index, points.length), y);
      });
      for (let index = points.length - 1; index >= 0; index -= 1) {
        let below = 0;
        for (let i = 0; i < layer; i += 1) below += Number(points[index][keys[i]]) || 0;
        g.lineTo(chartX(box, index, points.length), yOf(below));
      }
      g.closePath();
      g.fillStyle = colors[layer];
      g.globalAlpha = 0.85;
      g.fill();
      g.globalAlpha = 1;
    });
    strokeHover(box, canvas._hover, points.length);
  }

  function drawLineChart(canvas, points, series) {
    if (!canvas) return;
    const box = chartBox(canvas);
    const g = box.g;
    g.clearRect(0, 0, box.width, box.height);
    const plotH = box.height - box.top - box.bottom;
    let maxValue = 1;
    points.forEach((point) => {
      maxValue = Math.max(maxValue, Number(point.total) || 0);
      series.forEach((item) => {
        maxValue = Math.max(maxValue, Number(point[item.key]) || 0);
      });
    });
    const yOf = (value) => box.top + (1 - value / maxValue) * plotH;
    drawYAxis(box, [0, maxValue / 2, maxValue].map((tick, index) => ({
      y: yOf(tick),
      label: chartCompact(tick),
      axis: index === 0,
    })));
    drawXLabels(box, points);
    series.forEach((item) => {
      if (!points.length) return;
      g.beginPath();
      points.forEach((point, index) => {
        const x = chartX(box, index, points.length);
        const y = yOf(Number(point[item.key]) || 0);
        if (index === 0) g.moveTo(x, y);
        else g.lineTo(x, y);
      });
      g.strokeStyle = item.color;
      g.lineWidth = 1.5;
      g.stroke();
    });
    strokeHover(box, canvas._hover, points.length);
  }

  function drawDiskChart() {
    const canvas = $("wireDisk");
    const points = (wireSeries && wireSeries.disk) || [];
    if (!canvas) return;
    const box = chartBox(canvas, 46);
    const g = box.g;
    g.clearRect(0, 0, box.width, box.height);
    const plotH = box.height - box.top - box.bottom;
    const yUtil = (value) => box.top + (1 - value / 100) * plotH;
    let maxAwait = 1;
    points.forEach((point) => {
      maxAwait = Math.max(maxAwait, Number(point.await) || 0);
    });
    const yAwait = (value) => box.top + (1 - value / maxAwait) * plotH;
    drawYAxis(box, [0, 50, 100].map((tick) => ({ y: yUtil(tick), label: tick + "%", axis: tick === 0 })));
    drawXLabels(box, points);
    g.fillStyle = chartInk.accent;
    g.font = "11px sans-serif";
    g.textAlign = "right";
    g.fillText(chartCompact(maxAwait) + "ms", box.width - 2, box.top + 10);
    g.fillText("0", box.width - 2, box.height - box.bottom);
    g.textAlign = "left";
    if (points.length) {
      g.beginPath();
      points.forEach((point, index) => {
        const x = chartX(box, index, points.length);
        const y = yUtil(Number(point.util) || 0);
        if (index === 0) g.moveTo(x, y);
        else g.lineTo(x, y);
      });
      g.lineTo(chartX(box, points.length - 1, points.length), box.height - box.bottom);
      g.lineTo(chartX(box, 0, points.length), box.height - box.bottom);
      g.closePath();
      g.fillStyle = "rgba(242,85,90,.45)";
      g.fill();
      g.beginPath();
      points.forEach((point, index) => {
        const x = chartX(box, index, points.length);
        const y = yAwait(Number(point.await) || 0);
        if (index === 0) g.moveTo(x, y);
        else g.lineTo(x, y);
      });
      g.strokeStyle = "#4d8dff";
      g.lineWidth = 1.5;
      g.stroke();
    }
    strokeHover(box, canvas._hover, points.length);
  }

  function showCpuRead(point) {
    const node = $("wireCpuRead");
    if (!node) return;
    if (!point) {
      node.textContent = "没有 top 采样";
      return;
    }
    const hot = point.hot ? "  " + point.hot + " " + point.hotcpu + "%" : "";
    node.textContent =
      point.t + "  用户态 " + point.us + "%  内核态 " + point.sy + "%  IO等待 " + point.wa + "%  load " + point.load + hot;
  }

  function showMemRead(point) {
    const node = $("wireMemRead");
    if (!node) return;
    if (!point) {
      node.textContent = "没有内存采样";
      return;
    }
    node.textContent = point.t + "  已用 " + point.used + "  可用 " + point.avail + "  总共 " + point.total;
  }

  function showDiskRead(point) {
    const node = $("wireDiskRead");
    if (!node) return;
    if (!point) {
      node.textContent = "没有 iostat 采样";
      return;
    }
    node.textContent = point.t + "  " + point.dev + "  利用率 " + point.util + "%  写入等待 " + point.await + " ms";
  }

  function bindChart(canvas, points, show, redraw) {
    if (!canvas) return;
    const paint = (index) => {
      canvas._hover = index;
      redraw();
      if (points[index]) show(points[index]);
    };
    if (points.length) paint(points.length - 1);
    else show(null);
    canvas.onmousemove = (event) => {
      if (!points.length) return;
      paint(chartIndex(canvas, points.length, event));
    };
  }

  function legendHtml(items) {
    return (
      '<div class="wire-legend">' +
      items
        .map(
          (item) =>
            '<span><i style="background:' + item.color + '"></i>' + escapeHtml(item.label) + "</span>"
        )
        .join("") +
      "</div>"
    );
  }

  function renderWireCharts(data) {
    const box = $("wireCharts");
    if (!box) return;
    wireSeries = data || {};
    if (!analysisTimeTouched && analysisHost === wireIp) {
      const last = [...(wireSeries.cpu || []), ...(wireSeries.disk || [])].map(x => x.t).filter(Boolean).sort().pop();
      if (last) {
        const date = new Date(String(last).replace(' ', 'T') + (/[Zz]|[+-]\d\d:\d\d$/.test(String(last)) ? '' : '+08:00'));
        if (!Number.isNaN(date.getTime())) setAnalysisRange(10, date, true);
      }
    }
    const cpu = wireSeries.cpu || [];
    const disk = wireSeries.disk || [];
    if (wireSeries.error && !cpu.length && !disk.length) {
      box.innerHTML = '<div class="wire-chart wide"><h3>性能曲线</h3><div class="wire-readout">' + escapeHtml(wireSeries.error) + "</div></div>";
      return;
    }
    if (!cpu.length && !disk.length) {
      box.innerHTML = '<div class="wire-chart wide"><h3>性能曲线</h3><div class="wire-readout">这份日志里没有抽出 CPU 或磁盘采样</div></div>';
      return;
    }
    box.innerHTML =
      '<div class="wire-chart wide"><h3>CPU</h3>' +
      legendHtml([
        { color: "#4d8dff", label: "用户态" },
        { color: "#f0a020", label: "内核态" },
        { color: "#f2555a", label: "IO等待" },
      ]) +
      '<div class="wire-readout" id="wireCpuRead"></div><canvas id="wireCpu"></canvas></div>' +
      '<div class="wire-chart"><h3>内存</h3>' +
      legendHtml([
        { color: "#f0a020", label: "已用 MiB" },
        { color: "#31c48d", label: "可用 MiB" },
      ]) +
      '<div class="wire-readout" id="wireMemRead"></div><canvas id="wireMem"></canvas></div>' +
      '<div class="wire-chart"><h3>磁盘</h3>' +
      legendHtml([
        { color: "#f2555a", label: "利用率 %（左轴）" },
        { color: "#4d8dff", label: "写入等待 ms（右轴）" },
      ]) +
      '<div class="wire-readout" id="wireDiskRead"></div><canvas id="wireDisk"></canvas></div>';
    drawCpuChart();
    drawLineChart($("wireMem"), cpu, [
      { key: "used", color: "#f0a020" },
      { key: "avail", color: "#31c48d" },
    ]);
    drawDiskChart();
    bindChart($("wireCpu"), cpu, showCpuRead, drawCpuChart);
    bindChart($("wireMem"), cpu, showMemRead, () =>
      drawLineChart($("wireMem"), cpu, [
        { key: "used", color: "#f0a020" },
        { key: "avail", color: "#31c48d" },
      ])
    );
    bindChart($("wireDisk"), disk, showDiskRead, drawDiskChart);
  }

  async function loadWireCharts(ip) {
    const seq = wireChartSeq;
    const box = $("wireCharts");
    if (!box || !ip) return;
    try {
      const data = await requestJson("/api/puc-version/wire/series?ip=" + encodeURIComponent(ip));
      if (seq !== wireChartSeq || ip !== wireIp) return;
      renderWireCharts(data);
    } catch (error) {
      if (seq !== wireChartSeq || ip !== wireIp) return;
      box.innerHTML = '<div class="wire-chart wide"><h3>性能曲线</h3><div class="wire-readout">' + escapeHtml(error.message) + "</div></div>";
    }
  }

  async function loadWire() {
    if (!wireIp) return;
    const seq = ++wireSeq;
    const ip = wireIp;
    try {
      const data = await requestJson('/api/puc-version/wire?ip=' + encodeURIComponent(ip));
      if (seq !== wireSeq || ip !== wireIp) return;
      renderWire(data);
      loadWireCharts(ip);
      loadAnalysisFileRanges(ip, seq, 0, 1, true);
    } catch (error) {
      if (seq !== wireSeq || ip !== wireIp) return;
      wireBody.innerHTML = '<div class="empty">' + escapeHtml(error.message) + '</div>';
      $('analysisFiles').textContent = '日志列表读取失败：' + error.message;
      $('analysisFilesStatus').textContent = '';
    }
  }

  function getVisibleResults() {
    const keyword = getSearchKeyword();
    let rows = currentResults.slice();
    rows = rows.filter((row) => matchesKeyword(row, keyword));
    if (currentSort.field === "ip") {
      const direction = currentSort.direction === "asc" ? 1 : -1;
      rows.sort((a, b) => compareIp(a.ip, b.ip) * direction);
    } else if (currentSort.field === "version") {
      const direction = currentSort.direction === "asc" ? 1 : -1;
      rows.sort((a, b) => compareText(a.version, b.version) * direction);
    }
    return rows;
  }

  function renderResults() {
    const rows = getVisibleResults();
    if (!rows.length) {
      resultBody.innerHTML = '<tr><td colspan="9" class="empty">暂无版本数据</td></tr>';
      return;
    }
    resultBody.innerHTML = rows
      .map((row) => {
        const isOk = row.status === "OK";
        const expiresAt = visibleExpiresAt(row);
        return `
        <tr class="${isOk ? "" : "error-row"}">
          <td class="ip">${ipLink(row.ip)}</td>
          <td class="ver">${escapeHtml(row.version)}</td>
          <td class="owner">${escapeHtml(row.owner)}</td>
          <td class="desc">${escapeHtml(row.description || "")}</td>
          <td class="vfile">${escapeHtml(row.version_file)}</td>
          <td class="ptype">${escapeHtml(row.product_type)}</td>
          <td class="status ${isOk ? "status-ok" : "status-error"}">${escapeHtml(row.status)}</td>
          <td class="error">${escapeHtml(row.error || "")}</td>
          <td class="expires">${escapeHtml(expiresAt)}</td>
        </tr>`;
      })
      .join("");
  }

  function syncResultMetadataFromServers(servers) {
    const metadata = new Map(servers.map((server) => [server.ip, normalizeServer(server)]));
    currentResults = currentResults.map((row) => {
      const server = metadata.get(row.ip);
      if (!server) return row;
      return {
        ...row,
        description: server.description,
        owner: server.owner,
        expires_at: server.expires_at,
      };
    });
    renderResults();
  }

  async function refreshNav() {
    try {
      const st = await requestJson("/api/status");
      const authEnabled = !!(st.auth && st.auth.enabled);
      const user = st.auth && st.auth.user;
      const navSettings = $("navSettings");
      if (navSettings) {
        const showSettings = !authEnabled || !!(user && user.is_admin);
        navSettings.style.display = showSettings ? "" : "none";
      }
    } catch (_) {
      /* ignore */
    }
  }

  async function loadServers() {
    const data = await requestJson("/api/puc-version/servers");
    renderServers(data.servers || []);
  }

  function finishPageLoad() {
    if (pageLoad) pageLoad.classList.add("hidden");
  }

  function setScanUi(running) {
    const cover = !!pendingIp;
    refreshBtn.disabled = running;
    if (addBtn) addBtn.disabled = running;
    document.body.classList.toggle("is-scanning", running);
    statusBadge.className = `status-badge ${running ? "running" : "idle"}`;
    scanOverlay.classList.toggle("hidden", !cover);
    if (!cover) return;
    if (scanTitle) scanTitle.textContent = overlayNote || "正在查询服务器版本";
    statusText.textContent = overlayNote || "正在查询服务器版本";
  }

  function showPendingRow(ip) {
    if (currentResults.some((row) => row.ip === ip)) return;
    currentResults = currentResults.concat([
      {
        ip,
        version: "",
        owner: "",
        description: "",
        version_file: "",
        product_type: "",
        status: "…",
        error: "正在查询",
        expires_at: "",
      },
    ]);
    renderResults();
  }

  function finishPending(row) {
    const ip = pendingIp;
    pendingIp = "";
    clearTimeout(pendingTimer);
    overlayNote = "";
    if (!ip) return;
    if (row && row.status === "OK") {
      pageMsg.textContent = "已添加 " + ip + "，版本 " + (row.version || "已读取");
      pageMsg.className = "msg ok";
      return;
    }
    pageMsg.textContent = row
      ? "已添加 " + ip + "，没有读到版本：" + (row.error || row.status || "")
      : "已添加 " + ip + "，没有读到版本";
    pageMsg.className = "msg err";
  }

  function applyPush(payload) {
    const status = payload.status || "";
    const running = status === "running";
    if (payload.result && payload.result.ip) {
      const byIp = new Map(currentResults.map((row) => [row.ip, row]));
      byIp.set(payload.result.ip, payload.result);
      currentResults = Array.from(byIp.values());
      renderResults();
    }
    if (running && !pendingIp) {
      const total = Number(payload.total) || 0;
      const done = Number(payload.done) || 0;
      statusText.textContent = total ? `正在刷新 ${done}/${total}` : "正在刷新";
    }
    if (!running) {
      const row = payload.result;
      if (pendingIp && row && row.ip === pendingIp) finishPending(row);
      else if (pendingIp && !row) {
        const found = currentResults.find((item) => item.ip === pendingIp);
        finishPending(found || null);
      } else {
        overlayNote = "";
        pendingIp = "";
        clearTimeout(pendingTimer);
      }
      statusText.textContent = payload.finished_at
        ? `上次完成 ${formatCst(payload.finished_at)}`
        : statusText.textContent;
      if (payload.message) {
        pageMsg.textContent = payload.message;
        pageMsg.className = "msg err";
      }
    }
    setScanUi(running || !!pendingIp);
  }

  function armPendingTimeout() {
    clearTimeout(pendingTimer);
    pendingTimer = setTimeout(() => {
      if (!pendingIp) return;
      loadScanState()
        .catch((error) => {
          pageMsg.textContent = error.message;
          pageMsg.className = "msg err";
        })
        .finally(() => {
          if (!pendingIp) return;
          finishPending(null);
          pageMsg.textContent = "查询超过 90 秒，请稍后再点刷新版本";
          pageMsg.className = "msg err";
          setScanUi(false);
        });
    }, 90000);
  }

  function connectScan() {
    if (scanSocket && scanSocket.readyState <= 1) return;
    const proto = location.protocol === "https:" ? "wss://" : "ws://";
    scanSocket = new WebSocket(proto + location.host + "/ws");
    scanSocket.onopen = () => {
      scanSocket.send(JSON.stringify({ type: "auth", watch: true }));
      if (pendingIp || overlayNote) {
        loadScanState().catch(() => {});
      }
    };
    scanSocket.onmessage = (ev) => {
      let frame = {};
      try {
        frame = JSON.parse(ev.data);
      } catch (e) {
        return;
      }
      if (frame.type === "puc-version.scan") applyPush(frame.payload || {});
    };
    scanSocket.onclose = () => {
      scanSocket = null;
      clearTimeout(scanRetry);
      scanRetry = setTimeout(connectScan, 2000);
    };
  }

  async function loadScanState() {
    const data = await requestJson("/api/puc-version/scan?t=" + Date.now());
    const running = !!data.running || !!pendingIp;
    const scanNote = data.message || data.error || "";
    if (!data.running && !pendingIp) overlayNote = "";
    setScanUi(running);
    statusBadge.className = `status-badge ${running ? "running" : scanNote ? "failed" : "idle"}`;
    if (outputPath) {
      const shown = formatOutputPath(data.output_path);
      outputPath.innerHTML = shown
        ? `结果文件：<code>${escapeHtml(shown)}</code>（相对部署目录）`
        : "";
    }

    const incoming = data.results || [];
    const scanned = incoming.length;
    const totalServers = currentServers.length || scanned;
    statusText.textContent = running
      ? pendingIp
        ? overlayNote || "正在查询服务器版本"
        : `正在刷新 ${scanned}/${totalServers || "-"}`
      : scanNote
        ? scanNote
        : data.last_finished
          ? `上次完成 ${formatCst(data.last_finished)}`
          : "等待刷新";
    if (data.error && !running && !incoming.length) {
      currentResults = [];
      resultBody.innerHTML = `<tr><td colspan="9" class="empty">${escapeHtml(data.error)}</td></tr>`;
    } else if (pendingIp) {
      const found = incoming.find((row) => row.ip === pendingIp);
      if (found && !data.running) {
        currentResults = incoming;
        renderResults();
        finishPending(found);
      } else {
        const byIp = new Map(currentResults.map((row) => [row.ip, row]));
        incoming.forEach((row) => byIp.set(row.ip, row));
        currentResults = Array.from(byIp.values());
        renderResults();
      }
    } else if (data.running) {
      const byIp = new Map(currentResults.map((row) => [row.ip, row]));
      incoming.forEach((row) => byIp.set(row.ip, row));
      currentResults = Array.from(byIp.values());
      renderResults();
    } else {
      currentResults = incoming;
      renderResults();
    }
  }

  async function startScan() {
    await requestJson("/api/puc-version/scan", { method: "POST" });
  }

  $("wireBack").addEventListener("click", hideWire);
  refreshBtn.addEventListener("click", async () => {
    pageMsg.textContent = "";
    overlayNote = "";
    scanOverlay.classList.add("hidden");
    statusText.textContent = "正在刷新";
    statusBadge.className = "status-badge running";
    refreshBtn.disabled = true;
    try {
      await startScan();
      await loadScanState();
    } catch (error) {
      overlayNote = "";
      pageMsg.textContent = error.message;
      pageMsg.className = "msg err";
      scanOverlay.classList.add("hidden");
      document.body.classList.remove("is-scanning");
      refreshBtn.disabled = false;
    }
  });

  addForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    const ip = ipInput.value.trim();
    if (!ip) return;
    if (pendingIp) return;
    pageMsg.textContent = "正在连接 " + ip + " 并读取版本";
    pageMsg.className = "msg";
    overlayNote = "正在连接 " + ip + " 并读取版本";
    pendingIp = ip;
    armPendingTimeout();
    if (addBtn) addBtn.disabled = true;
    refreshBtn.disabled = true;
    scanOverlay.classList.remove("hidden");
    if (scanTitle) scanTitle.textContent = overlayNote;
    document.body.classList.add("is-scanning");
    showPendingRow(ip);
    try {
      const data = await requestJson("/api/puc-version/servers", {
        method: "POST",
        body: JSON.stringify({
          ip,
          description: descriptionInput.value.trim(),
          owner: ownerInput.value.trim(),
          expires_at: expiresAtInput.value.trim(),
        }),
      });
      ipInput.value = "";
      descriptionInput.value = "";
      ownerInput.value = "";
      expiresAtInput.value = "";
      renderServers(data.servers || []);
      if (data.result && data.result.ip) {
        currentResults = currentResults.filter((row) => row.ip !== data.result.ip).concat([data.result]);
        renderResults();
      }
      if (!data.created) {
        pendingIp = "";
        clearTimeout(pendingTimer);
        overlayNote = "";
        pageMsg.textContent = "已更新服务器信息";
        pageMsg.className = "msg ok";
        setScanUi(false);
      }
    } catch (error) {
      pendingIp = "";
      clearTimeout(pendingTimer);
      overlayNote = "";
      if (addBtn) addBtn.disabled = false;
      refreshBtn.disabled = false;
      scanOverlay.classList.add("hidden");
      document.body.classList.remove("is-scanning");
      pageMsg.textContent = error.message;
      pageMsg.className = "msg err";
    }
  });

  serverList.addEventListener("click", async (event) => {
    const editButton = event.target.closest("button[data-edit-ip]");
    if (editButton) {
      editingIp = editButton.dataset.editIp;
      renderServers(currentServers);
      return;
    }
    const cancelButton = event.target.closest("button[data-cancel-edit]");
    if (cancelButton) {
      editingIp = "";
      renderServers(currentServers);
      return;
    }
    const deleteButton = event.target.closest("button[data-ip]");
    if (!deleteButton) return;
    if (!confirm("确认删除服务器 " + deleteButton.dataset.ip + "？")) return;
    try {
      const data = await requestJson(
        "/api/puc-version/servers/" + encodeURIComponent(deleteButton.dataset.ip),
        { method: "DELETE" }
      );
      renderServers(data.servers || []);
    } catch (error) {
      pageMsg.textContent = error.message;
      pageMsg.className = "msg err";
    }
  });

  serverList.addEventListener("submit", async (event) => {
    const form = event.target.closest("form[data-edit-form]");
    if (!form) return;
    event.preventDefault();
    const ip = form.dataset.editForm;
    const formData = new FormData(form);
    try {
      const data = await requestJson("/api/puc-version/servers/" + encodeURIComponent(ip), {
        method: "PATCH",
        body: JSON.stringify({
          description: String(formData.get("description") || "").trim(),
          owner: String(formData.get("owner") || "").trim(),
          expires_at: String(formData.get("expires_at") || "").trim(),
        }),
      });
      editingIp = "";
      renderServers(data.servers || []);
      if (data.results) {
        currentResults = data.results;
        renderResults();
      } else {
        syncResultMetadataFromServers(data.servers || []);
      }
      await loadScanState();
    } catch (error) {
      pageMsg.textContent = error.message;
      pageMsg.className = "msg err";
    }
  });

  searchInput.addEventListener("input", () => {
    renderServers(currentServers);
    renderResults();
  });

  tablePanel.addEventListener("click", (event) => {
    const button = event.target.closest("button[data-sort-field][data-sort-direction]");
    if (!button) return;
    currentSort = {
      field: button.dataset.sortField,
      direction: button.dataset.sortDirection,
    };
    document.querySelectorAll(".sort-arrows button").forEach((item) => {
      item.classList.toggle(
        "active",
        item.dataset.sortField === currentSort.field &&
          item.dataset.sortDirection === currentSort.direction
      );
    });
    renderResults();
  });

  bindIpMenuEvents();

  connectScan();
  Promise.all([refreshNav(), loadServers(), loadScanState()])
    .catch((error) => {
      pageMsg.textContent = error.message;
      pageMsg.className = "msg err";
      statusBadge.className = "status-badge failed";
      statusText.textContent = "加载失败";
    })
    .finally(finishPageLoad);
// 作者：连茂森（AI）。文件、指标与时间范围独立选择，按机器恢复分析结果。
let analysisTimer = null;
let analysisTask = '';
let analysisHost = '';
let analysisAutoFiles = new Set();
let analysisCatalogPage = 1;
let analysisCatalogPages = 1;
let analysisCatalogTotal = 0;
let analysisCandidateCount = 0;
let analysisCatalogBusy = false;
let analysisLocateTimer = null;
let analysisTimeTouched = false;
let analysisTaskRunning = false;
let analysisRangeDirty = false;
let analysisConfirmedRange = null;
let analysisGeneration = 0;
let analysisWaiting = true;
let analysisCatalogTimer = null;
let analysisCatalogSequence = 0;
let analysisPollErrors = 0;
let analysisPollSequence = 0;
const analysisRun = $('analysisRun');
const analysisOutput = $('analysisOutput');
// 作者：连茂森（AI）。兼容已打开的旧页面，按需恢复报告资源，失败必须可见。
let analysisReportPromise = null;
async function ensureAnalysisReport(base = '/') {
  if (typeof document.createElement !== 'function') return null;
  if (analysisReportPromise) return analysisReportPromise;
  analysisReportPromise = (async () => {
    if (!document.querySelector('link[data-analysis-report-style]')) {
      const style = document.createElement('link');
      style.rel = 'stylesheet'; style.href = base + 'analysis-report.css?v=2';
      style.setAttribute('data-analysis-report-style', 'true');
      document.head.appendChild(style);
    }
    async function load(path, ready) {
      if (ready()) return;
      await new Promise((resolve, reject) => {
        const script = document.createElement('script');
        script.src = base + path; script.async = false;
        const timer = setTimeout(() => { script.remove(); reject(new Error('报告资源加载超时')); }, 4000);
        script.onload = () => { clearTimeout(timer); ready() ? resolve() : reject(new Error('报告资源未初始化')); };
        script.onerror = () => { clearTimeout(timer); script.remove(); reject(new Error('报告资源加载失败')); };
        document.head.appendChild(script);
      });
    }
    await load('vendor/analysis-markdown/marked.umd.js?v=18.1.2', () => typeof window.marked?.Marked === 'function');
    await load('vendor/analysis-markdown/purify.min.js?v=3.4.17', () => !!window.DOMPurify?.isSupported);
    await load('analysis-report.js?v=2', () => typeof window.PucAnalysisReport?.render === 'function');
    return window.PucAnalysisReport;
  })();
  try { return await analysisReportPromise; }
  catch (_) { analysisReportPromise = null; return null; }
}
if (typeof window !== 'undefined') window.PucEnsureAnalysisReport = ensureAnalysisReport;
function beijingInput(date) {
  return new Date(date.getTime() + 8 * 3600000).toISOString().slice(0, 19);
}
function setAnalysisRange(minutes, end = new Date(), locate = false) {
  $('analysisTo').value = beijingInput(end);
  $('analysisFrom').value = beijingInput(new Date(end.getTime() - minutes * 60000));
  confirmAnalysisRange(locate);
}
function analysisDraftRange() {
  const start = $('analysisFrom').value, end = $('analysisTo').value;
  if (!start || !end) return {error:'请选择开始时间和结束时间。'};
  const startAt = new Date(start + '+08:00').getTime(), endAt = new Date(end + '+08:00').getTime();
  if (!Number.isFinite(startAt) || !Number.isFinite(endAt)) return {error:'请选择有效的日期和时间。'};
  if (startAt > endAt) return {error:'开始时间不能晚于结束时间。'};
  if (endAt - startAt > 86400000) return {error:'时间跨度不能超过24小时，请缩小范围。'};
  return {start,end};
}
function confirmAnalysisRange(locate = true) {
  const draft = analysisDraftRange();
  if (draft.error) {
    $('analysisTimeStatus').textContent = draft.error;
    $('analysisTimeStatus').className = 'analysis-hint analysis-time-pending';
    return false;
  }
  if (locate) analysisTimeTouched = true;
  analysisConfirmedRange = {start:draft.start,end:draft.end};
  analysisRangeDirty = false;
  analysisRun.disabled = analysisTaskRunning || analysisWaiting;
  $('analysisTimeStatus').textContent = '已确认：' + draft.start.replace('T',' ') + ' — ' + draft.end.replace('T',' ') + '（北京时间）';
  $('analysisTimeStatus').className = 'analysis-hint';
  renderAnalysisPaging();
  if (locate) scheduleAnalysisLocation(0);
  return true;
}
function analysisRangeQuery() {
  if (!analysisConfirmedRange) return '';
  return '&start_time=' + encodeURIComponent(analysisConfirmedRange.start) + '&end_time=' + encodeURIComponent(analysisConfirmedRange.end);
}
function markAnalysisRangePending() {
  analysisTimeTouched = true;
  analysisRangeDirty = true;
  analysisRun.disabled = true;
  clearTimeout(analysisLocateTimer);
  clearTimeout(analysisCatalogTimer);
  analysisCatalogSequence += 1;
  analysisCatalogBusy = false;
  $('analysisTimeStatus').textContent = '时间已修改，点击“确认时间范围”后生效。';
  $('analysisTimeStatus').className = 'analysis-hint analysis-time-pending';
  $('analysisFilesStatus').textContent = '时间范围待确认，文件列表仍对应上次已确认的时间。';
  renderAnalysisPaging();
}
function renderAnalysisPaging() {
  $('analysisPageInfo').textContent = '第 ' + analysisCatalogPage + ' / ' + analysisCatalogPages + ' 页 · 每页20份 · 按文件名后缀时间倒序 · 共 ' + analysisCatalogTotal + ' 份';
  $('analysisPrevious').disabled = analysisRangeDirty || analysisCatalogBusy || analysisCatalogPage <= 1;
  $('analysisNext').disabled = analysisRangeDirty || analysisCatalogBusy || analysisCatalogPage >= analysisCatalogPages;
  $('analysisFileCount').textContent = analysisRangeDirty ? '时间范围待确认' : '自动匹配 ' + analysisCandidateCount + ' 份';
}
function applyAnalysisCatalog(data) {
  wireFiles = Array.isArray(data.files) ? data.files : [];
  analysisCatalogPage = Math.max(1, Number(data.current_page) || 1);
  analysisCatalogTotal = Math.max(0, Number(data.total_files) || wireFiles.length);
  analysisCatalogPages = Math.max(1, Number(data.total_pages) || Math.ceil(analysisCatalogTotal / 20));
  analysisAutoFiles = new Set(Array.isArray(data.auto_files) ? data.auto_files : []);
  analysisCandidateCount = Math.max(0, Number(data.candidate_count) || analysisAutoFiles.size);
  renderAnalysisFiles();
  renderAnalysisPaging();
}
function scheduleAnalysisLocation(delay = 350) {
  clearTimeout(analysisLocateTimer);
  clearTimeout(analysisCatalogTimer);
  analysisCatalogSequence += 1;
  analysisCatalogBusy = false;
  renderAnalysisPaging();
  if (analysisRangeDirty || !wireIp || !analysisRangeQuery()) return;
  const host = wireIp, generation = wireSeq;
  $('analysisFilesStatus').textContent = '正在按文件名采样起点定位相关页…';
  analysisLocateTimer = setTimeout(() => {
    if (host === wireIp && generation === wireSeq) loadAnalysisFileRanges(host, generation, 0, 1, true);
  }, delay);
}
function resetAnalysisPanel() {
  analysisGeneration += 1;
  clearTimeout(analysisTimer);
  analysisHost = wireIp;
  analysisTask = '';
  $('analysisResume').hidden = true;
  analysisTaskRunning = false;
  analysisAutoFiles.clear();
  analysisCatalogPage = 1;
  analysisCatalogPages = 1;
  analysisCatalogTotal = 0;
  analysisCandidateCount = 0;
  analysisCatalogBusy = false;
  clearTimeout(analysisLocateTimer);
  analysisTimeTouched = false;
  analysisWaiting = true;
  analysisRun.disabled = true;
  $('analysisFiles').textContent = '正在加载日志列表…';
  renderAnalysisPaging();
  analysisOutput.textContent = '正在加载监控信息…';
  $('analysisProgress').textContent = '';
  analysisPollErrors = 0;
  setAnalysisRange(10);
}
function renderAnalysisFiles() {
  if (analysisWaiting || analysisHost !== wireIp) {
    analysisWaiting = false;
    clearTimeout(analysisTimer);
    analysisHost = wireIp;
    analysisTask = sessionStorage.getItem('pucaibotAnalysisTask:' + wireIp) || '';
    analysisRun.disabled = analysisRangeDirty || analysisTaskRunning;
    analysisOutput.textContent = '设置时间范围后开始分析，系统会自动匹配相关日志。';
    if (analysisTask) pollAnalysis(analysisTask, wireIp, analysisGeneration);
    else restoreLatestAnalysis(wireIp, analysisGeneration);
  }
  const box = $('analysisFiles');
  const files = wireFiles.filter(item => /\.log(?:\.zst)?$/.test(item.name || ''));
  box.innerHTML = files.map(item => '<article class="analysis-file-card' + (analysisAutoFiles.has(item.name) ? ' is-matched' : '') + '"><div class="analysis-file-heading"><span class="analysis-file-name">' + escapeHtml(item.name) + '</span><a class="analysis-file-download" target="_blank" rel="noopener" href="/api/puc-version/wire/download?ip=' + encodeURIComponent(wireIp) + '&amp;file=' + encodeURIComponent(item.name) + '" download="' + escapeHtml(item.name) + '" title="下载原文件（采集中按当前大小下载），zst保持压缩格式" aria-label="下载原日志文件"><svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3v12m-5-5 5 5 5-5M5 16v4h14v-4"/></svg></a></div>' + (analysisAutoFiles.has(item.name) ? '<span class="analysis-match-badge">本次自动匹配</span>' : '') + '<span class="analysis-file-times">' + analysisFileRangeHtml(item) + '</span></article>').join('') || '这台机器没有可分析的日志。';
}
function analysisFileRangeHtml(item) {
  const start = item.start_time || '';
  const end = item.sampling ? '' : (item.end_time || '');
  const pending = !item.range_status || item.range_status === 'pending';
  let message = '';
  if (pending) message = '正在识别日志内容时间…';
  else if (item.range_status === 'error') message = '时间识别失败：' + (item.error || '未知原因');
  const beginning = start || (pending ? '识别中' : '未识别');
  const ending = item.sampling ? '采集中' : (end || (pending ? '识别中' : '未识别'));
  return '开始：' + escapeHtml(beginning) + '<br>结束：' + escapeHtml(ending) +
    (message ? '<br><span class="analysis-file-range-note">' + escapeHtml(message) + '</span>' : '');
}
async function loadAnalysisFileRanges(ip, wireGeneration, retries = 0, page = analysisCatalogPage, locate = false) {
  if (analysisRangeDirty) return;
  const sequence = ++analysisCatalogSequence;
  const rangeQuery = analysisRangeQuery();
  clearTimeout(analysisCatalogTimer);
  analysisCatalogBusy = true;
  renderAnalysisPaging();
  try {
    const url = '/api/puc-version/wire/files?ip=' + encodeURIComponent(ip) + '&page=' + Math.max(1, page) + rangeQuery + (locate ? '&locate=1' : '');
    const data = await analysisStatusRequest(url);
    if (sequence !== analysisCatalogSequence || wireGeneration !== wireSeq || ip !== wireIp || rangeQuery !== analysisRangeQuery()) return;
    analysisCatalogBusy = false;
    applyAnalysisCatalog(data);
    const pending = wireFiles.filter(item => !item.range_status || item.range_status === 'pending').length;
    const match = rangeQuery ? '按文件名估算匹配 ' + analysisCandidateCount + ' 份；实际分析会核对内容时间。' : '设置时间范围后自动匹配日志。';
    $('analysisFilesStatus').textContent = data.range_error || (match + (data.complete ? ' 本页时间已识别。' : ' 正在识别本页内容时间，剩余 ' + pending + ' 份…'));
    if (!data.complete) {
      const returnedPage = analysisCatalogPage;
      analysisCatalogTimer = setTimeout(() => loadAnalysisFileRanges(ip, wireGeneration, 0, returnedPage, false), 2500);
    }
  } catch (error) {
    if (sequence !== analysisCatalogSequence || wireGeneration !== wireSeq || ip !== wireIp || rangeQuery !== analysisRangeQuery()) return;
    analysisCatalogBusy = false;
    renderAnalysisPaging();
    $('analysisFilesStatus').textContent = '日志时间识别暂不可用：' + error.message + (retries < 5 ? '，正在重试…' : '，请点击定位相关页重试。');
    if (retries < 5) analysisCatalogTimer = setTimeout(() => loadAnalysisFileRanges(ip, wireGeneration, retries + 1, page, locate), 5000);
  }
}

async function analysisStatusRequest(url) {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 15000);
  try {
    return await requestJson(url, {signal: controller.signal});
  } catch (error) {
    if (error.name === 'AbortError') throw new Error('状态请求超过15秒未响应');
    throw error;
  } finally {
    clearTimeout(timeout);
  }
}
async function restoreLatestAnalysis(host, generation) {
  try {
    const state = await analysisStatusRequest('/api/puc-version/wire/analysis/latest?ip=' + encodeURIComponent(host));
    if (generation !== analysisGeneration || host !== wireIp || analysisTask || !state.id) return;
    analysisTask = state.id;
    sessionStorage.setItem('pucaibotAnalysisTask:' + host, state.id);
    await pollAnalysis(state.id, host, generation);
  } catch (error) {
    if (generation === analysisGeneration && host === wireIp) $('analysisProgress').textContent = '历史任务状态暂不可用，可点击刷新任务状态重试。';
  }
}
function analysisStatusText(state) {
  const labels = {collecting: '正在采集', queued: '等待分析', running: '正在分析', completed: '分析完成', partial: '分析未全部完成', failed: '分析失败', interrupted: '任务中断'};
  const status = labels[state.status] || state.status;
  const last = state.updated_at ? new Date(state.updated_at * 1000).toLocaleTimeString('zh-CN', {timeZone: 'Asia/Shanghai', hour12: false}) : '';
  const seconds = Math.round(Number(state.elapsed_seconds || 0));
  const steps = state.steps || [];
  const runs = steps.filter(x => x.action === 'python');
  const executed = runs.filter(x => !x.result?.not_executed);
  const prechecked = runs.length - executed.length;
  const failures = runs.filter(x => x.result && x.result.exit_code !== 0);
  const errorTypes = new Map();
  for (const item of failures) {
    const result = item.result || {};
    const trace = String(result.stderr || result.error || '');
    const type = result.error_type || (trace.includes('SyntaxError') ? 'SyntaxError' : trace.includes('StatisticsError') ? 'StatisticsError' : '其他执行错误');
    const label = type === 'SyntaxError' ? '脚本语法' : type.includes('StatisticsError') ? '空样本统计' : type;
    errorTypes.set(label, (errorTypes.get(label) || 0) + 1);
  }
  const errorText = [...errorTypes].map(([name,count]) => name + count + '次').join('、');
  const progress = state.current_round ? '第 ' + state.current_round + ' / ' + state.max_rounds + ' 轮 · ' : '';
  return status + ' · ' + progress + (seconds ? '已分析 ' + Math.floor(seconds / 60) + '分' + seconds % 60 + '秒 · ' : '') +
    'Python 执行 ' + executed.length + ' 次' + (prechecked ? '，语法预检拦截 ' + prechecked + ' 次（未启动执行）' : '') + (failures.length ? '；脚本检查/执行未通过 ' + failures.length + ' 次（' + errorText + '，不代表主机故障次数）' : '') +
    (last ? ' · 后台更新 ' + last : '') + ' · 状态检查 ' + new Date().toLocaleTimeString('zh-CN', {hour12: false});
}
async function pollAnalysis(task, host, generation) {
  const sequence = ++analysisPollSequence;
  clearTimeout(analysisTimer);
  try {
    const state = await analysisStatusRequest('/api/puc-version/wire/analysis/' + encodeURIComponent(task));
    if (sequence !== analysisPollSequence || generation !== analysisGeneration || host !== wireIp || task !== analysisTask) return;
    analysisPollErrors = 0;
    const windowText = state.time_range ? '\n请求范围：' + state.time_range.start + ' — ' + state.time_range.end + '（北京时间）' : '';
    const coverage = (state.manifest || []).map(x => x.name + '：' + (x.observed_start || '未识别开始时间') + ' — ' + (x.observed_end || '未识别结束时间') + (x.truncated ? '（历史任务：已截断，请重新发起）' : '（完整采集 ' + Number(x.lines || 0).toLocaleString() + ' 行）')).join('\n');
    const notes = (state.collection_notes || []).map(x => x.name + '：' + x.message).join('\n');
    let error = state.error || '';
    if (error.includes('Analysis round limit reached')) error = '该历史任务达到旧版15轮上限，未能生成报告。日志已完整保留；新任务会预留报告收尾轮次。';
    if (error.includes('Task heartbeat expired')) error = '后台任务心跳超时，请重新发起分析。';
    const reportRenderer = await ensureAnalysisReport();
    if (sequence !== analysisPollSequence || generation !== analysisGeneration || host !== wireIp || task !== analysisTask) return;
    if (reportRenderer) reportRenderer.render(analysisOutput, state, error);
    else analysisOutput.textContent = state.stage + windowText + '\n' + (state.report || '') + (error ? '\n' + error : '') + '\n' + coverage + (notes ? '\n采集提示：\n' + notes : '');
    $('analysisProgress').textContent = analysisStatusText(state) + (!reportRenderer && typeof document.createElement === 'function' ? ' · 报告展示组件加载失败，暂以纯文本显示；请点击刷新任务状态重试。' : '');
    const running = ['collecting', 'queued', 'running'].includes(state.status);
    $('analysisResume').hidden = !state.resume_available || running;
    $('analysisResume').disabled = running;
    analysisTaskRunning = running;
    analysisRun.disabled = running || analysisRangeDirty;
    if (running) analysisTimer = setTimeout(() => pollAnalysis(task, host, generation), 2500);
  } catch (error) {
    if (sequence !== analysisPollSequence || generation !== analysisGeneration || host !== wireIp || task !== analysisTask) return;
    analysisPollErrors += 1;
    $('analysisProgress').textContent = '状态连接暂时中断，正在重试（' + analysisPollErrors + '）：' + error.message;
    if (analysisPollErrors <= 6) analysisTimer = setTimeout(() => pollAnalysis(task, host, generation), 5000);
    else { analysisTaskRunning = false; analysisRun.disabled = analysisRangeDirty; $('analysisProgress').textContent += '。后台任务可能仍在运行，请点击刷新任务状态查询。'; }
  }
}
$('analysisResume').addEventListener('click', async () => {
  if (!analysisTask || analysisTaskRunning || !wireIp) return;
  const task=analysisTask,host=wireIp,generation=analysisGeneration;
  $('analysisResume').disabled=true;
  $('analysisProgress').textContent='正在使用已保存的统计结果继续生成报告，不重新采集日志…';
  try {
    await requestJson('/api/puc-version/wire/analysis/'+encodeURIComponent(task)+'/resume',{method:'POST'});
    if (host!==wireIp || task!==analysisTask || generation!==analysisGeneration) return;
    analysisTaskRunning=true;
    await pollAnalysis(task,host,generation);
  } catch (error) { if(host===wireIp && task===analysisTask){$('analysisResume').disabled=false;$('analysisProgress').textContent=error.message;} }
});
$('analysisRefresh').addEventListener('click', () => {
  analysisPollErrors = 0;
  if (!wireIp) return;
  if (analysisTask) pollAnalysis(analysisTask, wireIp, analysisGeneration);
  else restoreLatestAnalysis(wireIp, analysisGeneration);
});
$('analysisPrevious').addEventListener('click', () => {
  clearTimeout(analysisLocateTimer);
  if (wireIp && analysisCatalogPage > 1) loadAnalysisFileRanges(wireIp, wireSeq, 0, analysisCatalogPage - 1, false);
});
$('analysisNext').addEventListener('click', () => {
  clearTimeout(analysisLocateTimer);
  if (wireIp && analysisCatalogPage < analysisCatalogPages) loadAnalysisFileRanges(wireIp, wireSeq, 0, analysisCatalogPage + 1, false);
});
$('analysisLocate').addEventListener('click', () => confirmAnalysisRange(true));
$('analysisConfirmTime').addEventListener('click', () => confirmAnalysisRange(true));
$('analysisPresets').addEventListener('click', event => {
  const button = event.target.closest('button[data-minutes]');
  if (button) { analysisTimeTouched = true; setAnalysisRange(Number(button.dataset.minutes), new Date(), true); }
});
for (const id of ['analysisFrom', 'analysisTo']) $(id).addEventListener('input', markAnalysisRangePending);
analysisRun.addEventListener('click', async () => {
  if (!wireIp) { analysisOutput.textContent = '请先打开一台机器的性能监控。'; return; }
  if (analysisRangeDirty || !analysisConfirmedRange) { $('analysisTimeStatus').textContent = '请先点击“确认时间范围”，再开始分析。'; return; }
  const start = analysisConfirmedRange.start, end = analysisConfirmedRange.end;
  if (!start || !end || start > end) { analysisOutput.textContent = '请选择有效的开始、结束时间，开始时间不能晚于结束时间。'; return; }
  if (new Date(end + '+08:00') - new Date(start + '+08:00') > 86400000) { analysisOutput.textContent = '时间跨度不能超过24小时，请缩小范围。'; return; }
  const focus = [...document.querySelectorAll('#analysisFocus input:checked')].map(x => x.value);
  if (!focus.length) { analysisOutput.textContent = '请至少选择一个分析指标。'; return; }
  clearTimeout(analysisTimer);
  analysisTask = '';
  const host = wireIp;
  analysisGeneration += 1;
  const generation = analysisGeneration;
  analysisTaskRunning = true;
  analysisRun.disabled = true;
  analysisOutput.textContent = '正在自动匹配相关日志并创建完整窗口采集任务…';
  try {
    const state = await requestJson('/api/puc-version/wire/analysis', {method: 'POST', body: JSON.stringify({
      ip: host, start_time: start, end_time: end,
      focus, question: $('analysisQuestion').value
    })});
    sessionStorage.setItem('pucaibotAnalysisTask:' + host, state.id);
    if (generation !== analysisGeneration || host !== wireIp) return;
    analysisTask = state.id;
    analysisPollErrors = 0;
    await pollAnalysis(state.id, host, generation);
  } catch (error) {
    if (generation !== analysisGeneration || host !== wireIp) return;
    analysisOutput.textContent = error.message;
    analysisTaskRunning = false;
    analysisRun.disabled = analysisRangeDirty;
  }
});
setAnalysisRange(10);

})();
