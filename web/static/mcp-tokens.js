"use strict";

(function () {
  const $ = (id) => document.getElementById(id);

  const state = {
    tab: "server",
    profile: null,
    mcpUrl: window.location.origin + "/mcp",
    myTokens: [],
    revealedToken: "",
    revealedTokenName: "",
    myClients: [],
    globalClients: null,
    adminTokens: [],
    adminSummary: null,
    adminAuditLoaded: false,
    clientEditId: null,
    clientDialogMode: "form",
    clientRemovedHeaders: [],
    permTargetUserId: "",
  };

  let toastTimer = null;

  function toast(message, isError = false) {
    const el = $("mcpToast");
    if (!el) return;
    el.textContent = String(message || "");
    el.className = "mcp-toast show" + (isError ? " err" : "");
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(() => {
      el.classList.remove("show");
    }, 3200);
  }

  function setMsg(id, message, tone = "") {
    const el = $(id);
    if (!el) return;
    el.textContent = String(message || "");
    el.className = "mcp-inline-msg" + (tone ? " " + tone : "");
  }

  async function copyText(text) {
    const value = String(text || "");
    if (!value) throw new Error("没有可复制的内容");
    if (navigator.clipboard && window.isSecureContext) {
      try {
        await navigator.clipboard.writeText(value);
        return;
      } catch (_) {
        // fallback below
      }
    }
    const ta = document.createElement("textarea");
    ta.value = value;
    ta.setAttribute("readonly", "");
    ta.style.position = "fixed";
    ta.style.top = "-9999px";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.focus();
    ta.select();
    let ok = false;
    try {
      ok = document.execCommand("copy");
    } finally {
      ta.remove();
    }
    if (!ok) throw new Error("浏览器限制自动复制，请手动选中复制");
  }

  function fmtTime(iso) {
    if (!iso) return "—";
    const ts = Date.parse(iso);
    if (!Number.isFinite(ts)) return String(iso);
    const d = new Date(ts);
    const pad = (n) => String(n).padStart(2, "0");
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
  }

  function buildMcpJsonObject(tokenValue) {
    return {
      mcpServers: {
        pucaibot: {
          url: state.mcpUrl,
          headers: {
            Authorization: "Bearer " + (tokenValue || "<YOUR_MCP_TOKEN>"),
          },
        },
      },
    };
  }

  async function api(path, method = "GET", body = undefined) {
    const options = {
      method,
      credentials: "same-origin",
      cache: "no-store",
      headers: {
        "X-Pucaibot-Action": "manage-mcp",
      },
    };
    if (body !== undefined) {
      options.headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(body);
    }
    const resp = await fetch("/api/mcp-control" + path, options);
    if (resp.status === 401) {
      location.replace("/login.html");
      throw new Error("请先登录 PUC AI Bot");
    }
    const data = await resp.json().catch(() => null);
    if (!resp.ok || !data) {
      const detail = (data && (data.detail || (data.error && data.error.message))) || `请求失败（HTTP ${resp.status}）`;
      throw new Error(detail);
    }
    return data;
  }

  function renderMcpJsonBox() {
    const hasReal = !!state.revealedToken;
    const obj = buildMcpJsonObject(hasReal ? state.revealedToken : null);
    $("mcpJsonPreview").value = JSON.stringify(obj, null, 2);
    const pill = $("mcpJsonStatePill");
    if (hasReal) {
      pill.textContent = "已填入真实 Token" + (state.revealedTokenName ? " · " + state.revealedTokenName : "");
      pill.className = "mcp-pill ok";
    } else {
      pill.textContent = "占位符模板（一键复制将自动填入）";
      pill.className = "mcp-pill";
    }
  }

  function setRevealedToken(token, name = "") {
    state.revealedToken = token || "";
    state.revealedTokenName = name || "";
    const input = $("mcpTokenPlain");
    if (input) {
      input.value = state.revealedToken;
      if (state.revealedToken) input.type = "text";
      else input.type = "password";
    }
    const label = $("mcpTokenActiveLabel");
    if (label) label.textContent = state.revealedToken && name ? `当前显示：${name}` : "";
    renderMcpJsonBox();
  }

  function statusPill(item) {
    const span = document.createElement("span");
    const eff = item.effective_status || (item.status === "active" && item.expired ? "expired" : item.status);
    if (eff === "active") {
      span.className = "mcp-pill ok";
      span.textContent = "有效";
    } else if (eff === "expired") {
      span.className = "mcp-pill warn";
      span.textContent = "已过期";
    } else {
      span.className = "mcp-pill danger";
      span.textContent = "已吊销";
    }
    return span;
  }

  function switchTab(tab) {
    state.tab = tab;
    const panels = { server: "panelServer", client: "panelClient", admin: "panelAdmin" };
    document.querySelectorAll(".mcp-tab").forEach((btn) => {
      const active = btn.dataset.tab === tab;
      btn.classList.toggle("active", active);
      btn.setAttribute("aria-selected", String(active));
    });
    Object.entries(panels).forEach(([key, id]) => {
      const el = $(id);
      if (el) el.hidden = key !== tab;
    });
    if (tab === "client") {
      void loadMyClients();
      void loadGlobalClients();
    } else if (tab === "admin" && state.profile && state.profile.role === "admin") {
      void loadAdminTokens();
    }
  }

  // ==================== TAB 1: MCP SERVER ====================

  function renderProfile() {
    const p = state.profile;
    if (!p) return;
    state.mcpUrl = window.location.origin + "/mcp";
    $("mcpUrlInput").value = state.mcpUrl;
    $("stServerEnabled").textContent = p.mcp_enabled ? "已启用" : "未启用";
    $("stServerProtocol").textContent = p.protocol || "Streamable HTTP";
    $("stMyTokenCount").textContent = String(p.my_active_token_count ?? 0);
    $("stToolCount").textContent = String(p.tools_count ?? (p.tools || []).length);
    $("badgeMyTokens").textContent = String(p.my_active_token_count ?? 0);

    const roleLabel = p.role === "admin" ? "超级管理员" : "普通用户";
    const display = p.display_name && p.display_name !== p.username
      ? `${p.display_name} (${p.username})`
      : p.username;
    $("mcpSessionBadge").textContent = `已登录：${display} · ${roleLabel}`;

    const isAdmin = p.role === "admin";
    $("tabBtnAdmin").hidden = !isAdmin;
    $("stAdminTokenStat").hidden = !isAdmin;
    $("linkGlobalMcpSettings").hidden = !isAdmin;
    if (isAdmin) {
      $("stTotalTokenCount").textContent = String(p.total_active_token_count ?? 0);
      $("badgeAdminTokens").textContent = `${p.total_active_token_count ?? 0} 有效`;
    }

    renderServerTools(p.tools || []);
    renderMcpJsonBox();
  }

  function renderServerTools(tools) {
    const grid = $("serverToolsGrid");
    grid.replaceChildren();
    if (!tools.length) {
      const empty = document.createElement("p");
      empty.className = "muted";
      empty.textContent = "暂无可展示的工具。";
      grid.append(empty);
      return;
    }
    tools.forEach((tool) => {
      const card = document.createElement("div");
      card.className = "mcp-tool-card";
      const head = document.createElement("div");
      head.className = "mcp-tool-card-head";
      const name = document.createElement("span");
      name.className = "mcp-tool-name";
      name.textContent = tool.name;
      const badge = document.createElement("span");
      badge.className = "mcp-pill " + (tool.allowed ? "ok" : "danger");
      badge.textContent = tool.allowed ? "可用" : "已禁用";
      head.append(name, badge);
      const desc = document.createElement("p");
      desc.className = "mcp-tool-desc";
      desc.textContent = tool.description || "无说明";
      card.append(head, desc);
      grid.append(card);
    });
  }

  function renderMyTokens() {
    const tbody = $("myTokensBody");
    tbody.replaceChildren();
    const items = state.myTokens || [];
    const activeCount = items.filter((t) => t.effective_status === "active").length;
    $("stMyTokenCount").textContent = String(activeCount);
    $("badgeMyTokens").textContent = String(activeCount);
    $("btnRevokeAllMine").disabled = activeCount === 0;
    $("btnRevealMyToken").disabled = !items.some((t) => t.effective_status === "active" && t.recoverable);

    if (!items.length) {
      const tr = tbody.insertRow();
      const td = tr.insertCell();
      td.colSpan = 7;
      td.className = "muted";
      td.textContent = "暂无个人 MCP Token，点击上方「签发我的 Token」即可生成。";
      return;
    }

    items.forEach((item) => {
      const tr = tbody.insertRow();
      const tdName = tr.insertCell();
      const nameStrong = document.createElement("strong");
      nameStrong.textContent = item.name || "未命名";
      tdName.append(nameStrong);
      if (item.recoverable) {
        const sub = document.createElement("span");
        sub.className = "mcp-cell-sub";
        sub.textContent = "服务端加密保存 · 可找回";
        tdName.append(sub);
      }

      const tdMask = tr.insertCell();
      const code = document.createElement("code");
      code.textContent = item.token_masked || item.token_prefix;
      tdMask.append(code);

      const tdStatus = tr.insertCell();
      tdStatus.append(statusPill(item));

      tr.insertCell().textContent = fmtTime(item.created_at);
      tr.insertCell().textContent = item.expires_at ? fmtTime(item.expires_at) : "永不过期";

      const tdUsed = tr.insertCell();
      tdUsed.textContent = item.last_used_at ? fmtTime(item.last_used_at) : "尚未使用";
      if (item.last_used_ip) {
        const ip = document.createElement("span");
        ip.className = "mcp-cell-sub mcp-mono";
        ip.textContent = item.last_used_ip;
        tdUsed.append(ip);
      }

      const tdAct = tr.insertCell();
      const acts = document.createElement("div");
      acts.className = "mcp-cell-acts";
      if (item.effective_status === "active") {
        if (item.recoverable) {
          const btnShow = document.createElement("button");
          btnShow.type = "button";
          btnShow.className = "ui-btn ui-btn-sm";
          btnShow.textContent = "显示";
          btnShow.onclick = () => revealTokenById(item.id);
          acts.append(btnShow);

          const btnCopyJson = document.createElement("button");
          btnCopyJson.type = "button";
          btnCopyJson.className = "ui-btn ui-btn-sm";
          btnCopyJson.textContent = "复制 mcp.json";
          btnCopyJson.onclick = () => copyMcpJsonForToken(item.id);
          acts.append(btnCopyJson);
        }
        const btnRevoke = document.createElement("button");
        btnRevoke.type = "button";
        btnRevoke.className = "ui-btn ui-btn-sm ui-btn-danger-outline";
        btnRevoke.textContent = "吊销";
        btnRevoke.onclick = async () => {
          if (!confirm(`确认吊销 Token「${item.name}」？吊销后使用该 Token 的外部工具将立即断开。`)) return;
          btnRevoke.disabled = true;
          try {
            await api(`/api/mcp/me/tokens/${encodeURIComponent(item.id)}`, "DELETE");
            setRevealedToken("");
            toast("已吊销 Token：" + item.name);
            await refreshServerTab();
          } catch (err) {
            toast(err.message, true);
          } finally {
            btnRevoke.disabled = false;
          }
        };
        acts.append(btnRevoke);
      } else {
        const btnDel = document.createElement("button");
        btnDel.type = "button";
        btnDel.className = "ui-btn ui-btn-sm";
        btnDel.textContent = "删除记录";
        btnDel.onclick = async () => {
          btnDel.disabled = true;
          try {
            await api(`/api/mcp/me/tokens/${encodeURIComponent(item.id)}/record`, "DELETE");
            toast("已清理失效记录");
            await refreshServerTab();
          } catch (err) {
            toast(err.message, true);
          } finally {
            btnDel.disabled = false;
          }
        };
        acts.append(btnDel);
      }
      tdAct.append(acts);
    });
  }

  async function revealTokenById(tokenId = null) {
    try {
      setMsg("mcpTokenMsg", "正在解密找回 Token…");
      const path = tokenId ? `/api/mcp/me/tokens/${encodeURIComponent(tokenId)}/reveal` : "/api/mcp/me/tokens/reveal";
      const data = await api(path, "POST", {});
      setRevealedToken(data.token, data.name);
      setMsg("mcpTokenMsg", `已找回 Token「${data.name}」，下方 mcp.json 已自动填入真实 Token。`, "ok");
      toast("已显示我的 Token 并更新 mcp.json");
      return data;
    } catch (err) {
      setMsg("mcpTokenMsg", err.message, "err");
      toast(err.message, true);
      return null;
    }
  }

  async function copyMcpJsonForToken(tokenId = null) {
    let token = state.revealedToken;
    if (tokenId) {
      const data = await revealTokenById(tokenId);
      if (!data) return;
      token = data.token;
    } else if (!token) {
      const hasRecoverable = state.myTokens.some((t) => t.effective_status === "active" && t.recoverable);
      if (hasRecoverable) {
        const data = await revealTokenById(null);
        if (!data) return;
        token = data.token;
      } else {
        setMsg("mcpTokenMsg", "当前还没有有效 Token，请先点击「签发我的 Token」。", "warn");
        toast("请先签发个人 MCP Token", true);
        return;
      }
    }
    try {
      await copyText(JSON.stringify(buildMcpJsonObject(token), null, 2));
      setMsg("mcpTokenMsg", "已复制含个人真实 Token 的 mcp.json，可直接粘贴到 Cursor / Antigravity。", "ok");
      toast("已复制 mcp.json（含个人真实 Token）");
    } catch (err) {
      toast(err.message, true);
    }
  }

  async function refreshServerTab() {
    try {
      setMsg("mcpGlobalStatus", "");
      const [profile, tokensRes] = await Promise.all([
        api("/api/mcp/me"),
        api("/api/mcp/me/tokens"),
      ]);
      state.profile = profile;
      state.myTokens = tokensRes.items || [];
      renderProfile();
      renderMyTokens();
    } catch (err) {
      setMsg("mcpGlobalStatus", err.message, "err");
      toast(err.message, true);
    }
  }

  // ==================== TAB 2: MCP CLIENT ====================

  function createHeaderRow(key = "", value = "", savedKey = false) {
    const row = document.createElement("div");
    row.className = "mcp-kv-row";
    row.dataset.savedKey = savedKey ? key : "";

    const kInput = document.createElement("input");
    kInput.type = "text";
    kInput.className = "ui-field";
    kInput.placeholder = "Header 名，如 Authorization";
    kInput.value = key;
    kInput.autocomplete = "off";

    const vInput = document.createElement("input");
    vInput.type = "text";
    vInput.className = "ui-field mcp-mono";
    vInput.placeholder = "Bearer ... 或 pucut_...";
    vInput.value = value;
    vInput.autocomplete = "off";

    const visBtn = document.createElement("button");
    visBtn.type = "button";
    visBtn.className = "ui-btn ui-btn-sm";
    visBtn.textContent = "显示";
    visBtn.hidden = !savedKey || !state.clientEditId;
    let revealed = false;
    visBtn.onclick = async () => {
      if (!state.clientEditId) return;
      if (revealed) {
        vInput.value = "********";
        visBtn.textContent = "显示";
        revealed = false;
        return;
      }
      visBtn.disabled = true;
      try {
        const res = await api(`/api/mcp/me/clients/${encodeURIComponent(state.clientEditId)}/reveal-header`, "POST", { key: kInput.value.trim() || key });
        vInput.value = res.value || "";
        visBtn.textContent = "隐藏";
        revealed = true;
      } catch (err) {
        toast(err.message, true);
      } finally {
        visBtn.disabled = false;
      }
    };

    const rmBtn = document.createElement("button");
    rmBtn.type = "button";
    rmBtn.className = "ui-btn ui-btn-sm ui-btn-danger-outline";
    rmBtn.textContent = "×";
    rmBtn.title = "移除此 Header";
    rmBtn.onclick = () => {
      const orig = row.dataset.savedKey;
      if (orig && !state.clientRemovedHeaders.includes(orig)) {
        state.clientRemovedHeaders.push(orig);
      }
      row.remove();
    };

    row.append(kInput, vInput, visBtn, rmBtn);
    $("cfHeadersList").append(row);
  }

  function setClientDialogMode(mode) {
    state.clientDialogMode = mode;
    $("clientModeFormBtn").classList.toggle("on", mode === "form");
    $("clientModeJsonBtn").classList.toggle("on", mode === "json");
    $("clientFormPane").hidden = mode !== "form";
    $("clientJsonPane").hidden = mode !== "json";
    setMsg("clientDialogMsg", "");
  }

  function openClientDialog(server = null, mode = "form") {
    state.clientEditId = server ? server.id : null;
    state.clientRemovedHeaders = [];
    $("clientDialogTitle").textContent = server ? `编辑个人 MCP Server：${server.name}` : (mode === "json" ? "导入 Cursor mcp.json" : "添加个人 MCP Server");
    $("clientModeSeg").hidden = !!server;

    $("cfName").value = server ? server.name : "";
    $("cfTransport").value = server ? (server.transport || "http") : "http";
    $("cfUrl").value = server ? server.url : "";
    $("cfDesc").value = server ? (server.description || "") : "";
    $("cfEnabled").checked = server ? server.enabled !== false : true;
    $("cfTestAfterSave").checked = true;

    const list = $("cfHeadersList");
    list.replaceChildren();
    const hdrs = (server && server.headers) || {};
    const entries = Object.entries(hdrs);
    if (entries.length) {
      entries.forEach(([k, v]) => createHeaderRow(k, v, true));
    } else if (!server) {
      createHeaderRow("Authorization", "", false);
    }

    $("cfJsonInput").value = mode === "json"
      ? JSON.stringify({
          mcpServers: {
            "puc-deployment": {
              url: "http://192.168.59.163:8791/mcp",
              headers: { Authorization: "Bearer <YOUR_TOKEN>" },
            },
          },
        }, null, 2)
      : "";

    setClientDialogMode(server ? "form" : mode);
    $("clientDialog").showModal();
  }

  function renderMyClients() {
    const list = $("myClientsList");
    const empty = $("myClientsEmpty");
    list.replaceChildren();
    const items = state.myClients || [];
    $("badgeMyClients").textContent = String(items.length);
    empty.hidden = items.length > 0;

    items.forEach((srv) => {
      const card = document.createElement("div");
      card.className = "mcp-client-card";

      const main = document.createElement("div");
      main.className = "mcp-client-main";

      const dot = document.createElement("span");
      const st = !srv.enabled ? "off" : (srv.last_status === "connected" ? "ok" : (srv.last_status === "error" ? "warn" : "off"));
      dot.className = "dot " + st;

      const info = document.createElement("div");
      info.className = "mcp-client-info";

      const nameRow = document.createElement("div");
      nameRow.className = "mcp-client-name";
      const nm = document.createElement("span");
      nm.textContent = srv.name;
      const proto = document.createElement("span");
      proto.className = "mcp-pill info";
      proto.textContent = (srv.transport || "http").toUpperCase();
      nameRow.append(nm, proto);
      if (srv.header_keys && srv.header_keys.length) {
        const hdrPill = document.createElement("span");
        hdrPill.className = "mcp-pill";
        hdrPill.textContent = `Headers: ${srv.header_keys.join(", ")}`;
        nameRow.append(hdrPill);
      }

      const urlDiv = document.createElement("div");
      urlDiv.className = "mcp-client-url";
      urlDiv.textContent = srv.url;

      const metaDiv = document.createElement("div");
      metaDiv.className = "mcp-client-meta" + (srv.enabled && srv.last_status === "error" ? " err" : "");
      if (!srv.enabled) {
        metaDiv.textContent = "已停用";
      } else if (srv.last_status === "connected") {
        metaDiv.textContent = `已连接 · 发现 ${srv.tools_count || 0} 个工具 · 检测时间 ${fmtTime(srv.last_checked_at)}`;
      } else if (srv.last_status === "error") {
        metaDiv.textContent = `连接失败：${srv.last_error || "未知错误"}（${fmtTime(srv.last_checked_at)}）`;
      } else {
        metaDiv.textContent = "尚未测试连接，点击右侧「测试连接」验证连通性与工具清单";
      }
      if (srv.description) {
        metaDiv.textContent = srv.description + " · " + metaDiv.textContent;
      }

      info.append(nameRow, urlDiv, metaDiv);

      const acts = document.createElement("div");
      acts.className = "mcp-client-acts";

      const btnTest = document.createElement("button");
      btnTest.type = "button";
      btnTest.className = "ui-btn ui-btn-sm";
      btnTest.textContent = "测试连接";
      btnTest.disabled = !srv.enabled;
      btnTest.onclick = async () => {
        btnTest.disabled = true;
        btnTest.textContent = "测试中…";
        try {
          const res = await api(`/api/mcp/me/clients/${encodeURIComponent(srv.id)}/test`, "POST", {});
          const probe = res.probe || {};
          if (probe.ok) {
            toast(`${srv.name} 连接成功 · 发现 ${(probe.tools || []).length} 个工具（${probe.latency_ms || 0}ms）`);
          } else {
            toast(`${srv.name} 连接失败：${probe.error || "未知错误"}`, true);
          }
          await loadMyClients();
        } catch (err) {
          toast(err.message, true);
        } finally {
          btnTest.disabled = !srv.enabled;
          btnTest.textContent = "测试连接";
        }
      };

      const btnEdit = document.createElement("button");
      btnEdit.type = "button";
      btnEdit.className = "ui-btn ui-btn-sm";
      btnEdit.textContent = "编辑";
      btnEdit.onclick = () => openClientDialog(srv, "form");

      const btnDel = document.createElement("button");
      btnDel.type = "button";
      btnDel.className = "ui-btn ui-btn-sm ui-btn-danger-outline";
      btnDel.textContent = "删除";
      btnDel.onclick = async () => {
        if (!confirm(`确认删除个人 MCP Server「${srv.name}」？`)) return;
        try {
          await api(`/api/mcp/me/clients/${encodeURIComponent(srv.id)}`, "DELETE");
          toast("已删除：" + srv.name);
          await loadMyClients();
        } catch (err) {
          toast(err.message, true);
        }
      };

      const sw = document.createElement("label");
      sw.className = "mcp-sw";
      sw.title = srv.enabled ? "已启用，点击停用" : "已停用，点击启用";
      const chk = document.createElement("input");
      chk.type = "checkbox";
      chk.checked = srv.enabled;
      chk.onchange = async () => {
        try {
          await api(`/api/mcp/me/clients/${encodeURIComponent(srv.id)}/toggle`, "POST", { enabled: chk.checked });
          await loadMyClients();
        } catch (err) {
          chk.checked = !chk.checked;
          toast(err.message, true);
        }
      };
      sw.append(chk, document.createElement("i"));

      acts.append(btnTest, btnEdit, btnDel, sw);
      main.append(dot, info, acts);
      card.append(main);

      if (srv.enabled && Array.isArray(srv.tools) && srv.tools.length) {
        const details = document.createElement("details");
        details.className = "mcp-client-tools";
        const summary = document.createElement("summary");
        summary.textContent = `已发现 ${srv.tools.length} 个工具（点击展开查看）`;
        const tags = document.createElement("div");
        tags.className = "mcp-client-tool-tags";
        srv.tools.forEach((t) => {
          const tag = document.createElement("span");
          tag.className = "mcp-client-tool-tag";
          tag.textContent = t.name;
          tag.title = (t.description || "") + "\n" + JSON.stringify(t.inputSchema || {}, null, 2);
          tags.append(tag);
        });
        details.append(summary, tags);
        card.append(details);
      }

      list.append(card);
    });
  }

  async function loadMyClients() {
    try {
      const res = await api("/api/mcp/me/clients");
      state.myClients = res.items || [];
      renderMyClients();
    } catch (err) {
      setMsg("mcpClientMsg", err.message, "err");
    }
  }

  async function loadGlobalClients() {
    const box = $("globalClientsList");
    try {
      const [statusResp, toolsResp] = await Promise.all([
        fetch("/api/mcp/status", { credentials: "same-origin", cache: "no-store" }),
        fetch("/api/mcp/tools", { credentials: "same-origin", cache: "no-store" }),
      ]);
      if (!statusResp.ok) throw new Error(`平台公共 MCP 状态暂不可用（HTTP ${statusResp.status}）`);
      const st = await statusResp.json();
      const tl = toolsResp.ok ? await toolsResp.json() : { tools: [] };
      const grouped = Object.create(null);
      (tl.tools || tl.items || []).forEach((t) => {
        const k = t.server || t.server_name || "";
        if (k) (grouped[k] ||= []).push(t);
      });
      const servers = st.servers || st.items || [];
      box.replaceChildren();
      if (!servers.length) {
        const p = document.createElement("p");
        p.className = "muted";
        p.textContent = st.enabled ? "平台当前未配置公共 MCP Server。" : "平台公共 MCP 总开关未开启。";
        box.append(p);
        return;
      }
      servers.forEach((srv) => {
        const card = document.createElement("div");
        card.className = "mcp-client-card";
        const main = document.createElement("div");
        main.className = "mcp-client-main";
        const dot = document.createElement("span");
        const ok = srv.connected === true || srv.status === "connected";
        dot.className = "dot " + (ok ? "ok" : (srv.status === "disabled" ? "off" : "warn"));

        const info = document.createElement("div");
        info.className = "mcp-client-info";
        const nameRow = document.createElement("div");
        nameRow.className = "mcp-client-name";
        const nm = document.createElement("span");
        nm.textContent = srv.name || "未命名";
        const proto = document.createElement("span");
        proto.className = "mcp-pill";
        proto.textContent = String(srv.transport || srv.resolved_transport || "http").toUpperCase();
        nameRow.append(nm, proto);

        const meta = document.createElement("div");
        meta.className = "mcp-client-meta" + (srv.error ? " err" : "");
        const count = Number(srv.tools_count ?? srv.tool_count ?? (grouped[srv.name] || []).length);
        meta.textContent = ok
          ? `已连接 · ${count} 个工具${srv.url ? " · " + srv.url : ""}`
          : (srv.error ? `连接失败：${srv.error}` : (srv.status === "disabled" ? "已停用" : "未连接"));

        info.append(nameRow, meta);
        main.append(dot, info);
        card.append(main);

        const srvTools = grouped[srv.name] || [];
        if (ok && srvTools.length) {
          const details = document.createElement("details");
          details.className = "mcp-client-tools";
          const summary = document.createElement("summary");
          summary.textContent = `公共工具 ${srvTools.length} 个（点击展开）`;
          const tags = document.createElement("div");
          tags.className = "mcp-client-tool-tags";
          srvTools.slice(0, 80).forEach((t) => {
            const tag = document.createElement("span");
            tag.className = "mcp-client-tool-tag";
            tag.textContent = t.name;
            tag.title = t.description || "";
            tags.append(tag);
          });
          details.append(summary, tags);
          card.append(details);
        }
        box.append(card);
      });
    } catch (err) {
      box.replaceChildren();
      const p = document.createElement("p");
      p.className = "muted";
      p.textContent = err.message;
      box.append(p);
    }
  }

  // ==================== TAB 3: ADMIN GOVERNANCE ====================

  function renderAdminTokens() {
    const sum = state.adminSummary || {};
    $("admStatActive").textContent = String(sum.active ?? 0);
    $("admStatUsers").textContent = String(sum.active_users_count ?? 0);
    $("admStatRevoked").textContent = String(sum.revoked ?? 0);
    $("admStatExpired").textContent = String(sum.expired ?? 0);
    $("admStatTotal").textContent = String(sum.total ?? 0);
    $("stTotalTokenCount").textContent = String(sum.active ?? 0);
    $("badgeAdminTokens").textContent = `${sum.active ?? 0} 有效`;

    const tbody = $("adminTokensBody");
    tbody.replaceChildren();
    const items = state.adminTokens || [];
    if (!items.length) {
      const tr = tbody.insertRow();
      const td = tr.insertCell();
      td.colSpan = 8;
      td.className = "muted";
      td.textContent = "没有匹配的用户 MCP Token 记录。";
      return;
    }

    items.forEach((item) => {
      const tr = tbody.insertRow();

      const tdUser = tr.insertCell();
      const strong = document.createElement("strong");
      strong.textContent = item.display_name || item.username || item.user_id;
      tdUser.append(strong);
      if (item.role === "admin") {
        const badge = document.createElement("span");
        badge.className = "mcp-pill accent";
        badge.style.marginLeft = "6px";
        badge.textContent = "管理员";
        tdUser.append(badge);
      }
      const sub = document.createElement("span");
      sub.className = "mcp-cell-sub mcp-mono";
      sub.textContent = item.username === item.user_id ? item.user_id : `${item.username} · ${item.user_id}`;
      tdUser.append(sub);

      tr.insertCell().textContent = item.name || "未命名";

      const tdMask = tr.insertCell();
      const code = document.createElement("code");
      code.textContent = item.token_masked || item.token_prefix;
      tdMask.append(code);

      const tdSt = tr.insertCell();
      tdSt.append(statusPill(item));
      if (item.revoked_by) {
        const rb = document.createElement("span");
        rb.className = "mcp-cell-sub";
        rb.textContent = `吊销人：${item.revoked_by}`;
        tdSt.append(rb);
      }

      tr.insertCell().textContent = fmtTime(item.created_at);
      tr.insertCell().textContent = item.expires_at ? fmtTime(item.expires_at) : "永不过期";

      const tdUsed = tr.insertCell();
      tdUsed.textContent = item.last_used_at ? fmtTime(item.last_used_at) : "尚未使用";
      if (item.last_used_ip) {
        const ip = document.createElement("span");
        ip.className = "mcp-cell-sub mcp-mono";
        ip.textContent = item.last_used_ip;
        tdUsed.append(ip);
      }

      const tdAct = tr.insertCell();
      const acts = document.createElement("div");
      acts.className = "mcp-cell-acts";

      if (item.effective_status === "active") {
        const btnRevoke = document.createElement("button");
        btnRevoke.type = "button";
        btnRevoke.className = "ui-btn ui-btn-sm ui-btn-danger-outline";
        btnRevoke.textContent = "吊销";
        btnRevoke.onclick = async () => {
          if (!confirm(`确认吊销用户「${item.display_name || item.username}」的 Token「${item.name}」？`)) return;
          btnRevoke.disabled = true;
          try {
            await api(`/api/admin/mcp/users/${encodeURIComponent(item.user_id)}/tokens/${encodeURIComponent(item.id)}/revoke`, "POST", {});
            toast("已吊销该用户 Token");
            await loadAdminTokens();
            await refreshServerTab();
          } catch (err) {
            toast(err.message, true);
          } finally {
            btnRevoke.disabled = false;
          }
        };
        acts.append(btnRevoke);
      } else {
        const btnDel = document.createElement("button");
        btnDel.type = "button";
        btnDel.className = "ui-btn ui-btn-sm";
        btnDel.textContent = "删除";
        btnDel.onclick = async () => {
          btnDel.disabled = true;
          try {
            await api(`/api/admin/mcp/users/${encodeURIComponent(item.user_id)}/tokens/${encodeURIComponent(item.id)}`, "DELETE");
            toast("已删除失效记录");
            await loadAdminTokens();
          } catch (err) {
            toast(err.message, true);
          } finally {
            btnDel.disabled = false;
          }
        };
        acts.append(btnDel);
      }

      const btnPerm = document.createElement("button");
      btnPerm.type = "button";
      btnPerm.className = "ui-btn ui-btn-sm";
      btnPerm.textContent = "工具权限";
      btnPerm.onclick = () => openAdminPermDialog(item.user_id, item.display_name || item.username);
      acts.append(btnPerm);

      tdAct.append(acts);
    });
  }

  async function loadAdminTokens() {
    try {
      setMsg("mcpAdminMsg", "");
      const q = ($("adminSearchInput").value || "").trim();
      const status = $("adminStatusFilter").value || "";
      const params = new URLSearchParams();
      if (q) params.set("q", q);
      if (status) params.set("status", status);
      const qs = params.toString() ? "?" + params.toString() : "";
      const res = await api("/api/admin/mcp/tokens" + qs);
      state.adminTokens = res.items || [];
      state.adminSummary = res.summary || null;
      renderAdminTokens();
    } catch (err) {
      setMsg("mcpAdminMsg", err.message, "err");
    }
  }

  async function loadAdminAudits() {
    const tbody = $("adminAuditBody");
    try {
      const res = await api("/api/admin/mcp/audit-logs?limit=100");
      const items = res.items || [];
      tbody.replaceChildren();
      if (!items.length) {
        const td = tbody.insertRow().insertCell();
        td.colSpan = 6;
        td.className = "muted";
        td.textContent = "暂无审计记录。";
        return;
      }
      items.forEach((row) => {
        const tr = tbody.insertRow();
        tr.insertCell().textContent = fmtTime(row.created_at);
        tr.insertCell().textContent = row.username || row.user_id || "—";
        const opCell = tr.insertCell();
        const opCode = document.createElement("code");
        opCode.textContent = row.operation || "";
        opCell.append(opCode);
        tr.insertCell().textContent = row.tool_name || "—";
        const resCell = tr.insertCell();
        const pill = document.createElement("span");
        pill.className = "mcp-pill " + (row.result === "ok" ? "ok" : (row.result === "denied" ? "danger" : "warn"));
        pill.textContent = row.result || "ok";
        resCell.append(pill);
        tr.insertCell().textContent = row.client_ip || "—";
      });
      state.adminAuditLoaded = true;
    } catch (err) {
      tbody.replaceChildren();
      const td = tbody.insertRow().insertCell();
      td.colSpan = 6;
      td.className = "muted";
      td.textContent = "加载失败：" + err.message;
    }
  }

  async function openAdminPermDialog(userId, displayName) {
    state.permTargetUserId = userId;
    $("adminPermTitle").textContent = `工具权限 · ${displayName || userId}`;
    $("adminPermSub").textContent = `配置用户 ${userId} 调用本工作台 MCP Server 工具的权限策略（默认只读工具对所有登录用户开放，可按需禁用）。`;
    setMsg("adminPermMsg", "");
    const list = $("adminPermList");
    list.replaceChildren();
    list.textContent = "正在加载…";
    $("adminPermDialog").showModal();

    try {
      const res = await api(`/api/admin/mcp/users/${encodeURIComponent(userId)}/permissions`);
      list.replaceChildren();
      const tools = res.tools || [];
      if (!tools.length) {
        list.textContent = "暂无可配置工具。";
        return;
      }
      tools.forEach((tool) => {
        const row = document.createElement("div");
        row.className = "mcp-perm-row";

        const left = document.createElement("div");
        const nm = document.createElement("div");
        nm.className = "mcp-tool-name";
        nm.textContent = tool.tool_name;
        const desc = document.createElement("div");
        desc.className = "mcp-tool-desc";
        desc.textContent = tool.description || "";
        left.append(nm, desc);

        const sel = document.createElement("select");
        sel.className = "ui-field";
        sel.dataset.toolName = tool.tool_name;
        sel.style.minWidth = "150px";
        const defaultText = tool.default_allow ? "跟随默认（允许）" : "跟随默认（拒绝）";
        [
          ["default", defaultText],
          ["allow", "强制允许"],
          ["deny", "明确禁止"],
        ].forEach(([val, lbl]) => {
          const opt = document.createElement("option");
          opt.value = val;
          opt.textContent = lbl;
          sel.append(opt);
        });
        sel.value = tool.override === true ? "allow" : (tool.override === false ? "deny" : "default");

        row.append(left, sel);
        list.append(row);
      });
    } catch (err) {
      list.replaceChildren();
      setMsg("adminPermMsg", err.message, "err");
    }
  }

  // ==================== EVENT BINDINGS ====================

  function bindEvents() {
    document.querySelectorAll(".mcp-tab").forEach((btn) => {
      btn.addEventListener("click", () => switchTab(btn.dataset.tab));
    });

    $("mcpRefreshAll").onclick = async () => {
      await refreshServerTab();
      if (state.tab === "client") {
        await loadMyClients();
        await loadGlobalClients();
      } else if (state.tab === "admin") {
        await loadAdminTokens();
        if ($("adminAuditDetails").open) await loadAdminAudits();
      }
      toast("已刷新状态");
    };

    $("btnRefreshServer").onclick = () => refreshServerTab();

    $("btnCopyMcpUrl").onclick = async () => {
      try {
        await copyText($("mcpUrlInput").value);
        toast("已复制 MCP URL");
      } catch (err) {
        toast(err.message, true);
      }
    };

    $("tokenCreateForm").onsubmit = async (ev) => {
      ev.preventDefault();
      const name = ($("tokenNameInput").value || "").trim() || "Cursor / IDE";
      const expiresRaw = $("tokenExpiresInput").value;
      const rotate = $("tokenRotateCheck").checked;
      $("btnIssueToken").disabled = true;
      try {
        setMsg("mcpTokenMsg", "正在签发个人 MCP Token…");
        const result = await api("/api/mcp/me/tokens", "POST", {
          name,
          expires_at: expiresRaw ? new Date(expiresRaw).toISOString() : null,
          rotate_existing: rotate,
        });
        setRevealedToken(result.token, result.name);
        $("tokenExpiresInput").value = "";
        setMsg("mcpTokenMsg", `已签发 Token「${result.name}」，可直接点击下方「一键复制 mcp.json」。`, "ok");
        toast("个人 MCP Token 已签发");
        await refreshServerTab();
      } catch (err) {
        setMsg("mcpTokenMsg", err.message, "err");
        toast(err.message, true);
      } finally {
        $("btnIssueToken").disabled = false;
      }
    };

    $("btnRevealMyToken").onclick = () => revealTokenById(null);

    $("btnRevokeAllMine").onclick = async () => {
      if (!confirm("确认吊销当前账号的全部有效 MCP Token？外部客户端将立即失去访问权限。")) return;
      $("btnRevokeAllMine").disabled = true;
      try {
        const res = await api("/api/mcp/me/tokens/revoke-all", "POST", {});
        setRevealedToken("");
        setMsg("mcpTokenMsg", `已吊销 ${res.revoked || 0} 个有效 Token。`, "warn");
        toast(`已吊销 ${res.revoked || 0} 个 Token`);
        await refreshServerTab();
      } catch (err) {
        setMsg("mcpTokenMsg", err.message, "err");
        toast(err.message, true);
      } finally {
        $("btnRevokeAllMine").disabled = false;
      }
    };

    $("btnToggleTokenVis").onclick = () => {
      const input = $("mcpTokenPlain");
      input.type = input.type === "password" ? "text" : "password";
    };

    $("btnCopyTokenPlain").onclick = async () => {
      let val = state.revealedToken;
      if (!val) {
        const hasRec = state.myTokens.some((t) => t.effective_status === "active" && t.recoverable);
        if (hasRec) {
          const data = await revealTokenById(null);
          if (!data) return;
          val = data.token;
        } else {
          toast("暂无有效 Token，请先签发", true);
          return;
        }
      }
      try {
        await copyText(val);
        toast("已复制个人 MCP Token");
      } catch (err) {
        toast(err.message, true);
      }
    };

    $("btnCopyMcpJson").onclick = () => copyMcpJsonForToken(null);

    $("btnCopyMcpJsonTemplate").onclick = async () => {
      try {
        await copyText(JSON.stringify(buildMcpJsonObject(null), null, 2));
        toast("已复制空白 mcp.json 模板");
      } catch (err) {
        toast(err.message, true);
      }
    };

    // Tab 2: Personal MCP Client
    $("btnAddMyClient").onclick = () => openClientDialog(null, "form");
    $("btnEmptyAddClient").onclick = () => openClientDialog(null, "form");
    $("btnImportMyClients").onclick = () => openClientDialog(null, "json");
    $("btnEmptyImportClient").onclick = () => openClientDialog(null, "json");
    $("btnCloseClientDialog").onclick = () => $("clientDialog").close();
    $("btnCancelClientDialog").onclick = () => $("clientDialog").close();
    $("clientModeFormBtn").onclick = () => setClientDialogMode("form");
    $("clientModeJsonBtn").onclick = () => setClientDialogMode("json");
    $("btnAddHeaderRow").onclick = () => createHeaderRow("", "", false);

    $("btnExportMyClients").onclick = async () => {
      try {
        const res = await api("/api/mcp/me/clients/export?include_secrets=true");
        const count = Object.keys((res.mcp_json && res.mcp_json.mcpServers) || {}).length;
        if (!count) {
          toast("尚未配置个人 MCP Client", true);
          return;
        }
        await copyText(JSON.stringify(res.mcp_json, null, 2));
        toast(`已复制个人 MCP Client 的 mcp.json（${count} 个服务）`);
      } catch (err) {
        toast(err.message, true);
      }
    };

    $("clientForm").onsubmit = async (ev) => {
      ev.preventDefault();
      $("btnSaveClientDialog").disabled = true;
      setMsg("clientDialogMsg", "");
      try {
        if (state.clientDialogMode === "json" && !state.clientEditId) {
          const raw = ($("cfJsonInput").value || "").trim();
          if (!raw) throw new Error("请粘贴 mcp.json 内容");
          const res = await api("/api/mcp/me/clients/import", "POST", { raw_json: raw });
          $("clientDialog").close();
          toast(`已导入 ${res.count || 0} 个个人 MCP Server`);
          await loadMyClients();
          return;
        }

        const headers = {};
        document.querySelectorAll("#cfHeadersList .mcp-kv-row").forEach((row) => {
          const inputs = row.querySelectorAll("input");
          const k = (inputs[0].value || "").trim();
          const v = inputs[1].value || "";
          if (k) headers[k] = v;
        });

        const payload = {
          name: ($("cfName").value || "").trim(),
          transport: $("cfTransport").value,
          url: ($("cfUrl").value || "").trim(),
          description: ($("cfDesc").value || "").trim(),
          headers,
          remove_headers: state.clientRemovedHeaders,
          enabled: $("cfEnabled").checked,
          test_after_save: $("cfTestAfterSave").checked,
        };
        if (!payload.name) throw new Error("请填写 Server 名称");
        if (!payload.url) throw new Error("请填写 MCP URL");

        const path = state.clientEditId
          ? `/api/mcp/me/clients/${encodeURIComponent(state.clientEditId)}`
          : "/api/mcp/me/clients";
        const method = state.clientEditId ? "PUT" : "POST";
        const res = await api(path, method, payload);
        $("clientDialog").close();
        if (res.probe) {
          if (res.probe.ok) {
            toast(`已保存并连接成功 · 发现 ${(res.probe.tools || []).length} 个工具`);
          } else {
            toast(`配置已保存，但连接测试失败：${res.probe.error || "未知错误"}`, true);
          }
        } else {
          toast("个人 MCP Server 已保存");
        }
        await loadMyClients();
      } catch (err) {
        setMsg("clientDialogMsg", err.message, "err");
      } finally {
        $("btnSaveClientDialog").disabled = false;
      }
    };

    // Tab 3: Admin
    $("btnAdminRefresh").onclick = () => loadAdminTokens();
    $("btnAdminSearch").onclick = () => loadAdminTokens();
    $("adminStatusFilter").onchange = () => loadAdminTokens();
    $("adminSearchInput").addEventListener("keydown", (ev) => {
      if (ev.key === "Enter") {
        ev.preventDefault();
        void loadAdminTokens();
      }
    });

    $("adminAuditDetails").addEventListener("toggle", () => {
      if ($("adminAuditDetails").open) {
        void loadAdminAudits();
      }
    });

    $("btnAdminIssueOpen").onclick = () => {
      $("adminIssueForm").reset();
      $("admTokenNameInput").value = "管理员签发 Token";
      $("adminIssuedBox").hidden = true;
      setMsg("adminIssueMsg", "");
      $("adminIssueDialog").showModal();
    };
    $("btnCloseAdminIssue").onclick = () => $("adminIssueDialog").close();
    $("btnCancelAdminIssue").onclick = () => $("adminIssueDialog").close();

    $("adminIssueForm").onsubmit = async (ev) => {
      ev.preventDefault();
      const uid = ($("admUserIdInput").value || "").trim();
      if (!uid) {
        setMsg("adminIssueMsg", "请填写目标用户工号 / ID", "err");
        return;
      }
      $("btnSubmitAdminIssue").disabled = true;
      try {
        const expRaw = $("admTokenExpiresInput").value;
        const res = await api(`/api/admin/mcp/users/${encodeURIComponent(uid)}/tokens`, "POST", {
          username: uid,
          display_name: ($("admDisplayInput").value || "").trim() || uid,
          name: ($("admTokenNameInput").value || "").trim() || "管理员签发 Token",
          expires_at: expRaw ? new Date(expRaw).toISOString() : null,
          rotate_existing: $("admTokenRotateCheck").checked,
        });
        $("adminIssuedSecret").value = res.token;
        $("adminIssuedJson").value = JSON.stringify(buildMcpJsonObject(res.token), null, 2);
        $("adminIssuedBox").hidden = false;
        setMsg("adminIssueMsg", `已为用户 ${uid} 签发 Token。`, "ok");
        toast(`已为用户 ${uid} 签发 MCP Token`);
        await loadAdminTokens();
        await refreshServerTab();
      } catch (err) {
        setMsg("adminIssueMsg", err.message, "err");
      } finally {
        $("btnSubmitAdminIssue").disabled = false;
      }
    };

    $("btnCopyAdminSecret").onclick = async () => {
      try {
        await copyText($("adminIssuedSecret").value);
        toast("已复制 Token");
      } catch (err) {
        toast(err.message, true);
      }
    };

    $("btnCopyAdminJson").onclick = async () => {
      try {
        await copyText($("adminIssuedJson").value);
        toast("已复制 mcp.json");
      } catch (err) {
        toast(err.message, true);
      }
    };

    $("btnCloseAdminPerm").onclick = () => $("adminPermDialog").close();
    $("btnCancelAdminPerm").onclick = () => $("adminPermDialog").close();

    $("adminPermForm").onsubmit = async (ev) => {
      ev.preventDefault();
      if (!state.permTargetUserId) return;
      const permissions = [];
      document.querySelectorAll("#adminPermList select[data-tool-name]").forEach((sel) => {
        const val = sel.value;
        permissions.push({
          tool_name: sel.dataset.toolName,
          action: "call",
          granted: val === "default" ? null : val === "allow",
        });
      });
      $("btnSaveAdminPerm").disabled = true;
      try {
        await api(`/api/admin/mcp/users/${encodeURIComponent(state.permTargetUserId)}/permissions`, "PUT", { permissions });
        $("adminPermDialog").close();
        toast("用户工具权限已保存");
        await refreshServerTab();
      } catch (err) {
        setMsg("adminPermMsg", err.message, "err");
      } finally {
        $("btnSaveAdminPerm").disabled = false;
      }
    };
  }

  async function init() {
    bindEvents();
    await refreshServerTab();
    // 后台预加载个人 MCP Client 数量，让 Tab 徽标立即显示真实数量
    try {
      const res = await api("/api/mcp/me/clients");
      state.myClients = res.items || [];
      $("badgeMyClients").textContent = String(state.myClients.length);
    } catch (_) {
      // ignore on initial prefetch
    }
  }

  init();
})();
