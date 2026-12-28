// author:AI_orion 模拟工具页：目录卡片、启停、心跳、iframe 嵌 worker
(function () {
  const $ = (id) => document.getElementById(id);
  let overview = null;
  let heartbeatTimer = null;
  let mineSessionId = "";
  let linkedDocs = [];
  let previewDocId = "";
  let toolFrameUrl = "";
  let stagePref = "";
  let editingToolId = "";
  let pickedTag = "";
  let mcpCacheSessionId = "";
  let mcpCacheInfo = null;
  let mcpSelectedTool = null;

  async function copyText(text, okMsg) {
    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(text);
      } else {
        const ta = document.createElement("textarea");
        ta.value = text;
        ta.style.position = "fixed";
        ta.style.opacity = "0";
        document.body.appendChild(ta);
        ta.select();
        document.execCommand("copy");
        ta.remove();
      }
      setBanner(okMsg || "已复制到剪贴板");
    } catch (err) {
      alert("复制失败：" + err.message);
    }
  }

  async function copyPlatformMcpJson() {
    const mcpUrl = location.origin + "/mcp";
    let tokenText = "<你的个人 MCP Token（在「MCP 配置」页签发）>";
    try {
      const rev = await fetch("/api/mcp-control/api/mcp/me/tokens/reveal", {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json", "X-Pucaibot-Action": "manage-mcp" },
        body: "{}",
      });
      if (rev.ok) {
        const data = await rev.json();
        if (data && data.token) tokenText = data.token;
      }
    } catch (_) {}
    const cfg = {
      mcpServers: {
        pucaibot: {
          url: mcpUrl,
          headers: { Authorization: "Bearer " + tokenText },
        },
      },
    };
    await copyText(
      JSON.stringify(cfg, null, 2),
      tokenText.indexOf("puc_mcp_") === 0
        ? "已复制平台统一 mcp.json（已自动填入你的个人 Token，支持调用全部模拟工具）"
        : "已复制平台统一 mcp.json 模板（请到「MCP 配置」签发个人 Token 后替换）"
    );
  }

  function setBanner(text) {
    const el = $("banner");
    if (el) el.textContent = text;
  }

  function pill(id, ok, label) {
    const el = $(id);
    if (!el) return;
    el.innerHTML = '<span class="dot ' + (ok ? "ok" : "warn") + '"></span>' + (ok ? label : label + " 未配");
  }

  async function api(path, opts) {
    const resp = await fetch(path, Object.assign({ credentials: "same-origin", cache: "no-store" }, opts || {}));
    let data = {};
    try {
      data = await resp.json();
    } catch (_) {}
    if (!resp.ok) {
      const detail = data.detail || data.message || ("HTTP " + resp.status);
      throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
    }
    return data;
  }

  // author:AI_orion 只向当前 RabbitMQ 工具页返回巡检 IP，不传递登录凭据。
  window.addEventListener("message", async function (event) {
    const frame = $("simFrame");
    const data = event.data || {};
    if (toolQuery() !== "puc_rabbitmq" || !frame || event.source !== frame.contentWindow ||
        !toolFrameUrl || frame.getAttribute("data-base") !== toolFrameUrl ||
        event.origin !== new URL(toolFrameUrl, location.href).origin ||
        data.type !== "puc-rabbitmq.servers.request" || typeof data.id !== "string" || data.id.length > 100) return;
    const reply = {type: "puc-rabbitmq.servers.response", id: data.id};
    try {
      const result = await api("/api/puc-version/servers");
      reply.servers = (result.servers || []).map(function (row) {
        return {ip: row.ip, name: row.name || row.label || row.description || ""};
      });
    } catch (error) { reply.error = error.message; }
    if (event.source === frame.contentWindow && frame.getAttribute("data-base") === toolFrameUrl) event.source.postMessage(reply, event.origin);
  });

  function toolQuery() {
    return new URLSearchParams(location.search).get("tool") || "";
  }

  function esc(text) {
    return String(text || "").replace(/[&<>"']/g, function (ch) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch];
    });
  }

  function toolTags(tool) {
    const raw = tool && tool.tags;
    const list = Array.isArray(raw) ? raw : raw ? String(raw).split(/[,，]/) : [];
    const found = [];
    list.forEach(function (item) {
      const text = String(item || "").trim();
      if (text && found.indexOf(text) < 0) found.push(text);
    });
    return found.length ? found : ["未分类"];
  }

  function sortTags(tags) {
    const order = ((overview && overview.tag_catalog) || []).map(function (item) { return item.name; });
    return tags.slice().sort(function (a, b) {
      const ia = order.indexOf(a);
      const ib = order.indexOf(b);
      if (ia < 0 && ib < 0) return a.localeCompare(b, "zh");
      if (ia < 0) return 1;
      if (ib < 0) return -1;
      return ia - ib;
    });
  }

  function tagQuery() {
    return new URLSearchParams(location.search).get("tag") || "";
  }

  function fuzzyHit(text, query) {
    // author:AI_orion 关键字按空白拆开，每一段都要出现在目标里
    const raw = String(query || "").trim().toLowerCase();
    if (!raw) return true;
    const hay = String(text || "").toLowerCase();
    return raw.split(/\s+/).every(function (token) { return hay.indexOf(token) >= 0; });
  }

  function navHay(tool) {
    // author:AI_orion 名称、标识和标签一起参与检索，简介不参与，避免协议词误点亮
    const id = String((tool && tool.id) || "");
    return [tool && tool.name, id, id.replace(/[_-]+/g, " ")].concat(toolTags(tool)).filter(Boolean).join(" ");
  }

  function toolHref(id) {
    let href = "sim.html?tool=" + encodeURIComponent(id);
    const tag = tagQuery();
    if (tag) href += "&tag=" + encodeURIComponent(tag);
    return href;
  }

  function navOpenSet() {
    if (!navOpenSet.saved) {
      navOpenSet.saved = new Set();
      try {
        JSON.parse(sessionStorage.getItem("sim-nav-open") || "[]").forEach(function (tag) {
          navOpenSet.saved.add(tag);
        });
      } catch (_) {}
    }
    return navOpenSet.saved;
  }

  function saveNavOpen() {
    try {
      sessionStorage.setItem("sim-nav-open", JSON.stringify(Array.from(navOpenSet())));
    } catch (_) {}
  }

  function paintNavSearch(box) {
    // author:AI_orion 只有从「搜索标签」选中后才收起其它标签
    if (!box) return;
    const opened = navOpenSet();
    box.querySelectorAll(".tag-node").forEach(function (node) {
      const tag = node.getAttribute("data-tag") || "";
      const show = !pickedTag || tag === pickedTag;
      node.style.display = show ? "" : "none";
      node.querySelectorAll("a.tool-link").forEach(function (link) { link.style.display = ""; });
      node.classList.toggle("open", pickedTag ? tag === pickedTag : opened.has(tag));
    });
  }

  function mySession(data, toolId) {
    const me = (data && data.me) || {};
    const sessions = (data && data.sessions) || [];
    return sessions.find(function (item) {
      const mine = item.owner && item.owner.user_id === me.user_id;
      const live = item.status === "running" || item.status === "starting";
      if (!mine || !live) return false;
      return !toolId || item.tool_id === toolId;
    }) || null;
  }

  function tagGroups(tools) {
    const map = {};
    (tools || []).forEach(function (tool) {
      toolTags(tool).forEach(function (tag) {
        if (!map[tag]) map[tag] = [];
        map[tag].push(tool);
      });
    });
    return sortTags(Object.keys(map)).map(function (tag) {
      return { tag: tag, tools: map[tag] };
    });
  }

  function renderNav(tools) {
    const box = $("simNavKids");
    if (!box) return;
    const current = toolQuery();
    const active = tagQuery();
    const groups = tagGroups(tools);
    const tree = groups.map(function (group) {
      const kids = group.tools.map(function (tool) {
        const on = tool.id === current ? " on" : "";
        return '<a class="link sub tool-link' + on + '" data-tool="' + esc(tool.id) + '" data-hay="' + esc(navHay(tool)) + '" href="' + toolHref(tool.id) + '">' + esc(tool.name || tool.id) + "</a>";
      }).join("");
      const opened = navOpenSet().has(group.tag) ? " open" : "";
      return (
        '<div class="tag-node' + opened + '" data-tag="' + esc(group.tag) + '">' +
        '<div class="tag-head"><button type="button" class="tag-twist" aria-label="展开或收起' + esc(group.tag) + '"></button>' +
        '<button type="button" class="link sub tag-link">' + esc(group.tag) + "</button></div>" +
        '<div class="tag-kids">' + kids + "</div></div>"
      );
    }).join("");
    box.innerHTML = '<a class="link sub tag-all' + (active ? "" : " on") + '" href="sim.html">全部</a>' + tree;
    box.querySelectorAll(".tag-node").forEach(function (node) {
      const tag = node.getAttribute("data-tag") || "";
      function toggleBranch(ev) {
        ev.preventDefault();
        ev.stopPropagation();
        node.classList.toggle("open");
        if (node.classList.contains("open")) navOpenSet().add(tag);
        else navOpenSet().delete(tag);
        saveNavOpen();
      }
      const twist = node.querySelector(".tag-twist");
      const link = node.querySelector(".tag-link");
      if (twist) twist.onclick = toggleBranch;
      if (link) link.onclick = toggleBranch;
    });
    paintNavSearch(box);
    paintNavSelection();
  }

  function paintNavSelection() {
    // author:AI_orion 切换工具只改高亮，不重画左侧树
    const box = $("simNavKids");
    if (!box) return;
    const current = toolQuery();
    box.querySelectorAll("a.tool-link").forEach(function (link) {
      const on = (link.getAttribute("data-tool") || "") === current;
      link.classList.toggle("on", on);
      if (!on) return;
      const node = link.closest(".tag-node");
      if (!node || node.classList.contains("open")) return;
      node.classList.add("open");
      const tag = node.getAttribute("data-tag") || "";
      if (tag) navOpenSet().add(tag);
      saveNavOpen();
    });
    const all = box.querySelector(".tag-all");
    if (all) all.classList.toggle("on", !current);
  }

  function sameToolUrl(id) {
    const next = id ? toolHref(id) : "sim.html";
    const here = location.pathname.replace(/.*\//, "") + location.search;
    return here === next;
  }

  function showTool(id) {
    // author:AI_orion 点左侧工具不整页跳转，避免资源树先被清掉
    if (!id) {
      pickedTag = "";
      paintNavSearch($("simNavKids"));
    }
    if (!sameToolUrl(id)) history.pushState({ tool: id || "" }, "", id ? toolHref(id) : "sim.html");
    if (!overview) {
      refresh().catch(function (err) { setBanner("无法加载模拟工具：" + err.message); });
      return;
    }
    renderTools(overview, { keepNav: true });
    syncToolStage();
  }

  let docsSerial = 0;
  let shownDocTool = "";

  function cachedDocs(toolId) {
    if (!toolId || !overview) return null;
    const tool = (overview.tools || []).find(function (item) { return item.id === toolId; });
    if (!tool || !Array.isArray(tool.docs)) return null;
    return tool.docs;
  }

  function syncToolStage() {
    const mine = mySession(overview, toolQuery());
    const toolId = toolQuery();
    toolFrameUrl = mine && mine.access_url ? mine.access_url : "";
    if (stagePref === "tool" && !toolFrameUrl) stagePref = "";
    if (shownDocTool !== toolId) {
      // author:AI_orion 文档名单随总览下来，切换时直接画出来
      shownDocTool = toolId;
      const cached = cachedDocs(toolId);
      linkedDocs = cached || [];
      const first = linkedDocs.find(function (doc) { return doc.preview_url; });
      previewDocId = first ? first.id : "";
      if (stagePref === "doc" && !previewDocId) stagePref = toolFrameUrl ? "tool" : "";
      renderLinkedDocs();
      if (!cached) loadLinkedDocs(toolId);
    } else {
      applyStage();
    }
    syncHeartbeat(mine);
  }

  function occupancyText(tool, me) {
    const owners = tool.occupancy || [];
    const mine = owners.some(function (o) { return o.user_id === (me && me.user_id); });
    const others = owners.filter(function (o) { return o.user_id !== (me && me.user_id); });
    const names = Array.from(new Set(others.map(function (o) { return o.display_name || o.username || o.user_id; })));
    if (tool.exclusive) {
      if (mine) return "我的实例运行中";
      return names.length ? names.join("、") + " 正在使用，请等待对方关闭后再开启。" : "当前空闲，可开启我的实例。";
    }
    const own = mine ? "我的实例运行中。" : "可开启我的实例。";
    return names.length ? own + names.join("、") + " 也在使用，支持同时开启。" : own + "各用户可独立开启。";
  }

  function cardHtml(tool, me, current) {
    const occ = occupancyText(tool, me);
    // author:AI_orion 按所属用户找到自己的会话，其他人的实例只影响独占工具。
    const owners = tool.occupancy || [];
    const mine = owners.find(function (o) { return o.user_id === me.user_id; });
    const others = owners.filter(function (o) { return o.user_id !== me.user_id; });
    const blocked = !!(tool.exclusive && owners.length && !mine);
    let btns = "";
    if (!current) {
      btns = '<button class="primary" type="button" data-open="' + esc(tool.id) + '">进入</button>';
    } else if (mine) {
      btns = '<button class="danger" type="button" data-stop="' + esc(mine.session_id) + '">关闭我的实例</button>';
    } else if (blocked) {
      btns = '<button type="button" disabled>独占使用中，等待关闭</button>';
    } else {
      btns = '<button class="primary" type="button" data-start="' + esc(tool.id) + '">开启我的实例</button>';
    }
    const managed = current && (me.can_manage_sessions ?? me.is_admin)
      ? others.filter(function (o) { return o.session_id; })
      : [];
    const management = managed.length ? '<details class="session-admin"><summary>管理其他实例（' + managed.length + '）</summary>' + managed.map(function (owner) {
      const name = esc(owner.display_name || owner.username || owner.user_id);
      return '<div class="session-owner"><span>' + name + '</span><button class="danger" type="button" data-stop="' + esc(owner.session_id) + '" data-stop-owner="' + name + '">强制关闭</button></div>';
    }).join("") + '</details>' : "";
    const chips = toolTags(tool).filter(function (tag) { return tag !== "未分类"; }).map(function (tag) {
      return '<span class="tagchip">' + esc(tag) + "</span>";
    }).join("");
    const canEdit = canManageTags(overview);
    const editBtn = canEdit ? '<button type="button" data-tags="' + esc(tool.id) + '">配置标签</button>' : "";
    const mcpBtn = current ? '<button type="button" data-open-mcp="' + esc(tool.id) + '">MCP 接入与调试</button>' : "";
    return (
      '<div class="tcard" data-id="' + tool.id + '" data-hay="' + esc(navHay(tool)) + '">' +
      "<h3><span>" + esc(tool.name || tool.id) + '</span><span class="mcp-pill" title="已封装标准 MCP 协议，支持 AI 与网页双模式运行">MCP Ready</span></h3>' +
      "<p>" + esc(tool.summary || "") + "</p>" +
      "<div>" + (chips || '<span class="muted">未挂标签</span>') + "</div>" +
      '<div class="sim-mode">' + (tool.exclusive ? "独占使用 · 同时仅允许一个实例" : "多人并行 · 每人独立实例") + '</div>' +
      '<div class="occ' + (blocked ? ' blocked' : mine ? ' mine' : '') + '">' + esc(occ) + "</div>" +
      '<div class="tool-actions">' + btns + mcpBtn + editBtn + '</div>' + management +
      "</div>"
    );
  }

  function bindCards(box) {
    box.querySelectorAll("[data-open]").forEach(function (btn) {
      btn.onclick = function () { showTool(btn.getAttribute("data-open")); };
    });
    box.querySelectorAll("[data-start]").forEach(function (btn) {
      btn.onclick = function () { startTool(btn.getAttribute("data-start")); };
    });
    box.querySelectorAll("[data-stop]").forEach(function (btn) {
      btn.onclick = function () { stopSession(btn.getAttribute("data-stop"), btn.getAttribute("data-stop-owner")); };
    });
    box.querySelectorAll("[data-tags]").forEach(function (btn) {
      btn.onclick = function () { openTagEditor(btn.getAttribute("data-tags")); };
    });
    box.querySelectorAll("[data-open-mcp]").forEach(function (btn) {
      btn.onclick = function () {
        stagePref = "mcp";
        applyStage();
      };
    });
  }

  function renderTools(data, opts) {
    const box = $("toolCards");
    if (!box) return;
    const me = data.me || {};
    const current = toolQuery();
    const all = data.tools || [];
    if (opts && opts.keepNav) paintNavSelection();
    else renderNav(all);
    const title = $("simTitle");
    const sub = $("simSub");
    const back = $("simBack");
    if (back) back.hidden = !current;
    if (current) {
      const tools = all.filter(function (tool) { return tool.id === current; });
      if (tools[0]) {
        if (title) title.textContent = tools[0].name || tools[0].id;
        if (sub) sub.textContent = tools[0].summary || "";
      }
      box.className = "cards";
      box.innerHTML = tools.map(function (tool) { return cardHtml(tool, me, current); }).join("");
      bindCards(box);
      syncFindButtons();
      syncTagLibrary();
      return;
    }
    const groups = tagGroups(all);
    if (title) title.textContent = "模拟工具";
    if (sub) sub.textContent = "「搜索标签」从下拉里选标签；「搜索工具」按名称进入。";
    box.className = "tag-board";
    box.innerHTML = groups.map(function (group) {
      return (
        '<section class="tag-section" data-tag="' + esc(group.tag) + '"><h4>' + esc(group.tag) + "<span>" + group.tools.length + "</span></h4>" +
        '<div class="cards">' + group.tools.map(function (tool) { return cardHtml(tool, me, ""); }).join("") + "</div></section>"
      );
    }).join("");
    bindCards(box);
    paintBoard();
  }

  function knownTags() {
    return tagGroups((overview && overview.tools) || []).map(function (group) { return group.tag; });
  }

  function closeFinds() {
    ["simFindTagDrop", "simFindToolDrop"].forEach(function (id) {
      const el = $(id);
      if (el) el.hidden = true;
    });
    const tagBtn = $("simFindTagBtn");
    const toolBtn = $("simFindToolBtn");
    if (tagBtn) tagBtn.setAttribute("aria-expanded", "false");
    if (toolBtn) toolBtn.setAttribute("aria-expanded", "false");
  }

  function syncFindButtons() {
    const bar = $("simFindBar");
    const onCatalog = !toolQuery();
    if (bar) bar.hidden = !onCatalog;
    if (!onCatalog) closeFinds();
    const tagBtn = $("simFindTagBtn");
    if (tagBtn) {
      tagBtn.textContent = pickedTag ? ("标签：" + pickedTag) : "搜索标签";
      tagBtn.classList.toggle("on", !!pickedTag);
    }
  }

  function applyPickedTag(name) {
    pickedTag = name || "";
    closeFinds();
    syncFindButtons();
    paintNavSearch($("simNavKids"));
    paintBoard();
  }

  function paintTagChoices() {
    const list = $("simFindTagList");
    const input = $("simFindTagInput");
    if (!list) return;
    const query = input ? input.value : "";
    const tags = knownTags().filter(function (name) { return fuzzyHit(name, query); });
    let html = '<button type="button" class="find-opt" data-pick-tag="">显示全部</button>';
    html += tags.map(function (name) {
      const on = name === pickedTag ? " on" : "";
      return '<button type="button" class="find-opt' + on + '" data-pick-tag="' + esc(name) + '">' + esc(name) + "</button>";
    }).join("");
    list.innerHTML = html || '<div class="find-empty">没有匹配的标签</div>';
    list.querySelectorAll("[data-pick-tag]").forEach(function (btn) {
      btn.onclick = function () { applyPickedTag(btn.getAttribute("data-pick-tag") || ""); };
    });
  }

  function paintToolChoices() {
    const list = $("simFindToolList");
    const input = $("simFindToolInput");
    if (!list) return;
    const query = input ? input.value : "";
    const tools = ((overview && overview.tools) || []).filter(function (tool) {
      return fuzzyHit(tool.name || tool.id, query) || fuzzyHit(tool.id, query);
    });
    list.innerHTML = tools.length
      ? tools.map(function (tool) {
          return '<button type="button" class="find-opt" data-pick-tool="' + esc(tool.id) + '">' + esc(tool.name || tool.id) + "</button>";
        }).join("")
      : '<div class="find-empty">没有匹配的工具</div>';
    list.querySelectorAll("[data-pick-tool]").forEach(function (btn) {
      btn.onclick = function () { showTool(btn.getAttribute("data-pick-tool")); };
    });
  }

  function toggleFind(which) {
    const tagDrop = $("simFindTagDrop");
    const toolDrop = $("simFindToolDrop");
    const tagWasOpen = !!(tagDrop && !tagDrop.hidden);
    const toolWasOpen = !!(toolDrop && !toolDrop.hidden);
    closeFinds();
    if (which === "tag" && !tagWasOpen && tagDrop) {
      tagDrop.hidden = false;
      $("simFindTagBtn").setAttribute("aria-expanded", "true");
      if ($("simFindTagInput")) $("simFindTagInput").value = "";
      paintTagChoices();
      if ($("simFindTagInput")) $("simFindTagInput").focus();
    }
    if (which === "tool" && !toolWasOpen && toolDrop) {
      toolDrop.hidden = false;
      $("simFindToolBtn").setAttribute("aria-expanded", "true");
      if ($("simFindToolInput")) $("simFindToolInput").value = "";
      paintToolChoices();
      if ($("simFindToolInput")) $("simFindToolInput").focus();
    }
  }

  function paintBoard() {
    // author:AI_orion 选中标签后，左右只留下这一组
    const box = $("toolCards");
    const onCatalog = !!(box && !toolQuery() && box.querySelector(".tag-section"));
    syncFindButtons();
    syncTagLibrary();
    if (!onCatalog) return;
    let shown = 0;
    box.querySelectorAll(".tag-section").forEach(function (section) {
      const tag = section.getAttribute("data-tag") || "";
      const show = !pickedTag || tag === pickedTag;
      section.style.display = show ? "" : "none";
      section.querySelectorAll(".tcard").forEach(function (card) { card.style.display = ""; });
      if (show) shown += 1;
    });
    let empty = box.querySelector(".tag-empty");
    if (!shown && pickedTag) {
      if (!empty) {
        empty = document.createElement("div");
        empty.className = "tag-empty";
        empty.textContent = "没有匹配的标签";
        box.appendChild(empty);
      }
      empty.hidden = false;
    } else if (empty) {
      empty.hidden = true;
    }
  }

  function htmlDocs() {
    return linkedDocs.filter(function (doc) { return doc && doc.preview_url; });
  }

  function currentPreviewDoc() {
    const docs = htmlDocs();
    if (!docs.length) return null;
    const hit = docs.find(function (doc) { return doc.id === previewDocId; });
    return hit || docs[0];
  }

  function setStageWait(on) {
    const wait = $("stageWait");
    if (wait) wait.classList.toggle("on", !!on);
  }

  function setFrame(url) {
    const frame = $("simFrame");
    const empty = $("simEmpty");
    if (!frame || !empty) return;
    if (!url) {
      frame.removeAttribute("data-base");
      if (frame.getAttribute("src")) frame.removeAttribute("src");
      frame.style.display = "none";
      empty.style.display = "flex";
      setStageWait(false);
      return;
    }
    // author:AI_orion 嵌入页地址不变时也重新打开，避免留着截断前的旧报文
    const stable = url.indexOf("/api/knowledge/docs/") === 0;
    if (frame.getAttribute("data-base") !== url) {
      frame.setAttribute("data-base", url);
      setStageWait(true);
      frame.onload = function () { setStageWait(false); };
      frame.src = stable ? url : url + (url.indexOf("?") >= 0 ? "&" : "?") + "t=" + Date.now();
    }
    frame.style.display = "block";
    empty.style.display = "none";
  }

  function previewOpen() {
    if (stagePref === "off" || stagePref === "tool") return false;
    if (!htmlDocs().length) return false;
    if (stagePref === "doc") return true;
    return !toolFrameUrl;
  }

  function closePreview() {
    // author:AI_orion 关掉文档预览；工具已开启时回到工具界面
    stagePref = toolFrameUrl ? "tool" : "off";
  }

  function renderStageBar(mode, hasTool, hasDoc) {
    const bar = $("stageBar");
    if (!bar) return;
    if (!toolQuery()) {
      bar.className = "stage-bar";
      bar.innerHTML = "";
      return;
    }
    const showDoc = mode === "doc" && hasDoc;
    bar.className = "stage-bar on";
    let html = "";
    html += '<button type="button" data-stage="tool"' + (mode === "tool" ? ' class="on"' : "") + ">工具界面</button>";
    html += '<button type="button" data-stage="mcp"' + (mode === "mcp" ? ' class="on"' : "") + ">MCP 接入与调试</button>";
    if (hasDoc) {
      html += '<button type="button" data-stage="doc"' + (mode === "doc" ? ' class="on"' : "") + ">文档预览</button>";
    }
    if (showDoc) html += '<button type="button" class="close" data-stage="off">关闭预览</button>';
    bar.innerHTML = html;
    bar.querySelectorAll("[data-stage]").forEach(function (btn) {
      btn.onclick = function () {
        const next = btn.getAttribute("data-stage") || "";
        if (next === "off") closePreview();
        else stagePref = next;
        renderLinkedDocs();
      };
    });
  }

  async function renderMcpPanel(toolId, mine) {
    const panel = $("simMcpPanel");
    if (!panel) return;
    const tool = ((overview && overview.tools) || []).find(function (t) { return t.id === toolId; }) || { id: toolId, name: toolId };
    const platformUrl = location.origin + "/mcp";
    const directUrl = mine && mine.direct_mcp_url ? mine.direct_mcp_url : "";
    const promptExample = "通过 pucaibot MCP 调用模拟工具 " + tool.id + "（" + (tool.name || tool.id) + "）：先 sim_inspect_tools(tool_id=\"" + tool.id + "\") 查看可用操作，再按需执行 sim_call_tool。";

    let instanceCardHtml = "";
    if (!mine) {
      instanceCardHtml =
        '<div class="smcp-card">' +
        '<h4><span>方式二：直连当前工具实例</span><span class="mcp-pill">未启动</span></h4>' +
        "<p>开启你的实例后，可在此直接探测该工具暴露的全部 MCP 工具并在线调试，也能复制单实例直连地址。</p>" +
        '<div class="tool-actions"><button type="button" class="primary" id="smcpStartBtn">开启我的实例并加载 MCP 工具</button></div>' +
        "</div>";
    } else if (directUrl) {
      instanceCardHtml =
        '<div class="smcp-card">' +
        '<h4><span>方式二：直连当前运行实例</span><span class="mcp-pill">运行中</span></h4>' +
        "<p>无需个人 Token，可直接把当前会话端口作为独立 Streamable HTTP MCP 接入（会话关闭后端口释放）。</p>" +
        '<div class="smcp-url-row">' +
        '<input id="smcpDirectUrl" readonly value="' + esc(directUrl) + '" />' +
        '<button type="button" id="smcpCopyDirectUrl">复制 URL</button>' +
        '<button type="button" class="primary" id="smcpCopyDirectJson">复制直连 mcp.json</button>' +
        "</div></div>";
    } else {
      instanceCardHtml =
        '<div class="smcp-card">' +
        '<h4><span>方式二：受保护工具实例</span><span class="mcp-pill">平台鉴权代理</span></h4>' +
        "<p>该工具启用了会话隔离密钥，外部 AI 客户端请直接通过左侧「方式一：平台统一 MCP」调用，服务端会自动补齐鉴权并续期心跳；下方仍可直接在线试调。</p>" +
        "</div>";
    }

    panel.innerHTML =
      '<div class="smcp-mount-bar" id="smcpMountBar">正在读取个人 MCP 动态挂载配置…</div>' +
      '<div class="smcp-cards">' +
      '<div class="smcp-card">' +
      '<h4><span>方式一：平台统一 MCP（推荐 · 随模拟源自动增减函数）</span><a href="/mcp-tokens.html#serverToolsSec" style="font-size:12px;">个人 MCP 函数配置 →</a></h4>' +
      "<p>一次配置个人 Token 到 Cursor / Antigravity / Claude：只要开启本模拟源，其全部函数会<strong>自动挂载为你的个人 MCP 一级函数</strong>（无需改配置，直接调用）；关闭实例后自动移除。</p>" +
      '<div class="smcp-url-row">' +
      '<input readonly value="' + esc(platformUrl) + '" />' +
      '<button type="button" class="primary" id="smcpCopyPlatformJson">一键复制 mcp.json（含我的 Token）</button>' +
      "</div>" +
      '<div class="smcp-prompt-row"><button type="button" class="smcp-chip" id="smcpCopyPrompt">复制 AI 调用提示词：' + esc(tool.id) + "</button></div>" +
      "</div>" +
      instanceCardHtml +
      "</div>" +
      '<div id="smcpDebugHost"></div>';

    // Load & bind per-simulator personal MCP mount toggle
    (async function loadMountBar() {
      const bar = $("smcpMountBar");
      if (!bar) return;
      try {
        const cfg = await api("/api/mcp/me/config");
        if (toolQuery() !== toolId || stagePref !== "mcp") return;
        const prefs = cfg.prefs || { auto_mount_sim_tools: true, disabled_sim_tools: [], disabled_functions: [] };
        const autoOn = prefs.auto_mount_sim_tools !== false;
        const disabledSims = new Set(prefs.disabled_sim_tools || []);
        const mounted = autoOn && !disabledSims.has(toolId);
        const mountedTools = (cfg.tools || []).filter(function (t) { return t.source === "sim" && t.sim_tool_id === toolId && t.allowed; });
        let statusText = "";
        if (!autoOn) {
          statusText = "你在个人 MCP 配置中关闭了「自动挂载模拟源函数」总开关";
        } else if (!mine) {
          statusText = mounted
            ? "已启用动态挂载：开启本模拟源后，它的函数会自动加入你的个人 MCP"
            : "已屏蔽本模拟源挂载（开启后也不会加入你的个人 MCP）";
        } else {
          statusText = mounted
            ? "已自动挂载到你的个人 MCP（本次新增 +" + mountedTools.length + " 个一级函数，客户端刷新或自动同步后可直接调用）"
            : "当前已暂停将本模拟源函数挂载到个人 MCP";
        }
        const fnPills = mounted && mountedTools.length
          ? '<div class="smcp-fn-tags">' + mountedTools.map(function (t) { return "<code>" + esc(t.name) + "</code>"; }).join("") + "</div>"
          : "";
        bar.className = "smcp-mount-bar " + (mounted && mine ? "live" : mounted ? "ready" : "off");
        bar.innerHTML =
          '<div class="smcp-mount-main">' +
          '<span class="smcp-mount-dot"></span>' +
          '<div><strong>' + esc(statusText) + "</strong>" + fnPills + "</div>" +
          "</div>" +
          '<div class="smcp-mount-actions">' +
          '<label class="smcp-mount-toggle"><input type="checkbox" id="smcpToggleMount"' + (mounted ? " checked" : "") + " /><span>挂载到我的 MCP</span></label>" +
          '<a class="smcp-mount-link" href="/mcp-tokens.html#serverToolsSec">精细配置 →</a>' +
          "</div>";
        const cb = $("smcpToggleMount");
        if (cb) {
          cb.onchange = async function () {
            cb.disabled = true;
            try {
              const nextAuto = cb.checked ? true : prefs.auto_mount_sim_tools !== false;
              const nextSet = new Set(prefs.disabled_sim_tools || []);
              if (cb.checked) nextSet.delete(toolId);
              else nextSet.add(toolId);
              await api("/api/mcp/me/config", {
                method: "PUT",
                headers: { "Content-Type": "application/json", "X-Pucaibot-Action": "manage-mcp" },
                body: JSON.stringify({
                  auto_mount_sim_tools: nextAuto,
                  disabled_sim_tools: Array.from(nextSet),
                  disabled_functions: prefs.disabled_functions || [],
                }),
              });
              await loadMountBar();
            } catch (e) {
              alert("更新个人 MCP 配置失败：" + e.message);
              cb.disabled = false;
            }
          };
        }
      } catch (_) {
        bar.hidden = true;
      }
    })();

    const copyPlat = $("smcpCopyPlatformJson");
    if (copyPlat) copyPlat.onclick = copyPlatformMcpJson;
    const copyPrompt = $("smcpCopyPrompt");
    if (copyPrompt) copyPrompt.onclick = function () { copyText(promptExample, "已复制 AI 调用提示词"); };
    const startBtn = $("smcpStartBtn");
    if (startBtn) {
      startBtn.onclick = async function () {
        startBtn.disabled = true;
        await startTool(toolId, "mcp");
      };
    }
    const copyDirectUrl = $("smcpCopyDirectUrl");
    if (copyDirectUrl) copyDirectUrl.onclick = function () { copyText(directUrl, "已复制直连 MCP URL"); };
    const copyDirectJson = $("smcpCopyDirectJson");
    if (copyDirectJson) {
      copyDirectJson.onclick = function () {
        const key = "sim-" + toolId;
        const cfg = { mcpServers: {} };
        cfg.mcpServers[key] = { url: directUrl };
        copyText(JSON.stringify(cfg, null, 2), "已复制单实例直连 mcp.json");
      };
    }

    const host = $("smcpDebugHost");
    if (!host) return;
    if (!mine) {
      host.innerHTML = '<div class="smcp-empty-box">当前工具实例尚未运行。开启实例后即可在此查看该工具暴露的全部 MCP 工具清单与入参 Schema，并支持一键在线调试。</div>';
      return;
    }

    host.innerHTML = '<div class="smcp-empty-box">正在探测当前实例的 MCP 工具清单…</div>';
    try {
      let info = (mcpCacheSessionId === mine.id && mcpCacheInfo) ? mcpCacheInfo : null;
      if (!info) {
        info = await api("/api/sim/sessions/" + encodeURIComponent(mine.id) + "/mcp-info");
        mcpCacheSessionId = mine.id;
        mcpCacheInfo = info;
      }
      if (toolQuery() !== toolId || stagePref !== "mcp") return;
      renderMcpDebugger(host, mine, info);
    } catch (err) {
      host.innerHTML = '<div class="smcp-empty-box">读取实例 MCP 信息失败：' + esc(err.message) + "</div>";
    }
  }

  function renderMcpDebugger(host, mine, info) {
    const tools = (info && info.tools) || [];
    const prompts = (info && info.sample_prompts) || [];
    const promptBar = prompts.length
      ? '<div class="smcp-prompt-row" style="margin:0 0 12px;">' + prompts.map(function (p) {
          return '<button type="button" class="smcp-chip" data-sample-prompt="' + esc(p) + '">' + esc(p) + "</button>";
        }).join("") + "</div>"
      : "";
    host.innerHTML =
      promptBar +
      '<div class="smcp-debug">' +
      '<div class="smcp-card"><h4><span>实例 MCP 工具清单</span><span class="mcp-pill">' + tools.length + ' 个</span></h4><div class="smcp-tool-list" id="smcpToolList"></div></div>' +
      '<div class="smcp-card">' +
      '<h4><span id="smcpSelName">请选择左侧工具</span><button type="button" class="primary" id="smcpRunBtn" disabled>在线调用测试</button></h4>' +
      '<p id="smcpSelDesc">点击左侧任意工具自动填充默认入参 JSON，实时通过 JSON-RPC 2.0 调试。</p>' +
      '<textarea class="smcp-args" id="smcpArgs" spellcheck="false">{}</textarea>' +
      '<pre class="smcp-out" id="smcpOut">等待调用…</pre>' +
      "</div></div>";

    host.querySelectorAll("[data-sample-prompt]").forEach(function (btn) {
      btn.onclick = function () { copyText(btn.getAttribute("data-sample-prompt") || "", "已复制示例指令"); };
    });

    const listEl = $("smcpToolList");
    const runBtn = $("smcpRunBtn");
    mcpSelectedTool = null;

    function pick(t, btn) {
      mcpSelectedTool = t;
      listEl.querySelectorAll(".smcp-tool-btn").forEach(function (el) { el.classList.remove("active"); });
      if (btn) btn.classList.add("active");
      $("smcpSelName").textContent = t.name;
      $("smcpSelDesc").textContent = t.description || "";
      $("smcpArgs").value = JSON.stringify(t.sampleArgs || {}, null, 2);
      runBtn.disabled = false;
    }

    tools.forEach(function (t, idx) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "smcp-tool-btn";
      btn.innerHTML = '<div class="tname">' + esc(t.name) + '</div><div class="tdesc">' + esc(t.description || "") + "</div>";
      btn.onclick = function () { pick(t, btn); };
      listEl.appendChild(btn);
      if (idx === 0) pick(t, btn);
    });

    if (runBtn) {
      runBtn.onclick = async function () {
        if (!mcpSelectedTool) return;
        let args = {};
        try {
          const raw = ($("smcpArgs").value || "").trim();
          args = raw ? JSON.parse(raw) : {};
        } catch (err) {
          alert("入参不是合法 JSON：" + err.message);
          return;
        }
        runBtn.disabled = true;
        $("smcpOut").textContent = "调用中…";
        try {
          const data = await api("/api/sim/sessions/" + encodeURIComponent(mine.id) + "/mcp", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              jsonrpc: "2.0",
              id: Date.now(),
              method: "tools/call",
              params: { name: mcpSelectedTool.name, arguments: args },
            }),
          });
          $("smcpOut").textContent = JSON.stringify(data, null, 2);
        } catch (err) {
          $("smcpOut").textContent = "调用失败：" + err.message;
        } finally {
          runBtn.disabled = false;
        }
      };
    }
  }

  function applyStage() {
    // author:AI_orion 支持工具界面 / MCP 接入与调试 / 文档预览三态切换
    const frame = $("simFrame");
    const empty = $("simEmpty");
    const mcpPanel = $("simMcpPanel");
    const stage = document.querySelector(".stage");
    if (!frame || !empty) return;
    if (!toolQuery()) {
      if (stage) stage.style.display = "none";
      if (mcpPanel) mcpPanel.hidden = true;
      renderStageBar("", false, false);
      return;
    }
    if (stage) stage.style.display = "flex";
    const doc = currentPreviewDoc();
    const hasTool = !!toolFrameUrl;
    const hasDoc = !!doc;
    let mode = stagePref;
    if (mode === "tool" && !hasTool) mode = "";
    if (mode === "doc" && !hasDoc) mode = "";
    if (mode === "off") mode = hasTool ? "tool" : "empty";
    else if (!mode) mode = hasTool ? "tool" : hasDoc ? "doc" : "empty";
    renderStageBar(mode, hasTool, hasDoc);
    if (mode === "mcp") {
      frame.style.display = "none";
      empty.style.display = "none";
      setStageWait(false);
      if (mcpPanel) {
        mcpPanel.hidden = false;
        renderMcpPanel(toolQuery(), mySession(overview, toolQuery()));
      }
      return;
    }
    if (mcpPanel) mcpPanel.hidden = true;
    if (mode === "doc" && doc) {
      setFrame(doc.preview_url);
      empty.textContent = "";
      return;
    }
    if (mode === "tool" && hasTool) {
      setFrame(toolFrameUrl);
      return;
    }
    setFrame("");
    const tool = ((overview && overview.tools) || []).find(function (item) { return item.id === toolQuery(); });
    if (tool && tool.exclusive && (tool.occupancy || []).length) {
      empty.textContent = "该工具为独占模式。" + occupancyText(tool, overview.me);
      return;
    }
    empty.textContent = stagePref === "off"
      ? "预览已关闭。可再次点击关联文档的「预览」，或开启工具。"
      : "点击「开启我的实例」后，操作界面会显示在这里；也可以直接切到上方「MCP 接入与调试」查看 AI 接入方式。";
  }

  function renderLinkedDocs() {
    const panel = $("linkedDocs");
    if (!panel) return;
    if (!toolQuery() || !linkedDocs.length) {
      panel.className = "linked";
      panel.innerHTML = "";
      applyStage();
      return;
    }
    const active = currentPreviewDoc();
    if (active) previewDocId = active.id;
    const rows = linkedDocs.map(function (doc) {
      const name = esc(doc.filename || doc.id);
      const fmt = esc(doc.format || (doc.is_html ? "html" : ""));
      if (doc.preview_url) {
        const on = previewOpen() && doc.id === previewDocId ? " on" : "";
        return (
          '<div class="doc-row"><span class="name" title="' + name + '">' + name + "</span>" +
          '<span class="fmt">' + (fmt || "html") + "</span>" +
          '<button type="button" data-preview="' + esc(doc.id) + '"' + on + ">预览</button></div>"
        );
      }
      return (
        '<div class="doc-row"><span class="name" title="' + name + '">' + name + "</span>" +
        '<span class="fmt">' + (fmt || "文件") + "</span>" +
        '<button type="button" class="dl" data-frs-doc="' + esc(doc.id || "") + '" data-filename="' + name + '">下载</button></div>'
      );
    }).join("");
    panel.className = "linked on";
    panel.innerHTML = "<h4>关联文档</h4>" + rows;
    panel.querySelectorAll("[data-preview]").forEach(function (btn) {
      btn.onclick = function () {
        const id = btn.getAttribute("data-preview") || "";
        if (previewOpen() && id === previewDocId) closePreview();
        else {
          previewDocId = id;
          stagePref = "doc";
        }
        renderLinkedDocs();
      };
    });
    applyStage();
  }

  async function loadLinkedDocs(toolId) {
    const serial = ++docsSerial;
    if (!toolId) {
      linkedDocs = [];
      previewDocId = "";
      renderLinkedDocs();
      return;
    }
    try {
      const data = await api("/api/sim/tools/" + encodeURIComponent(toolId) + "/docs");
      if (serial !== docsSerial || toolQuery() !== toolId) return;
      linkedDocs = data.docs || [];
      if (!linkedDocs.some(function (doc) { return doc.id === previewDocId; })) {
        const first = linkedDocs.find(function (doc) { return doc.preview_url; });
        previewDocId = first ? first.id : "";
      }
      renderLinkedDocs();
    } catch (_) {
      if (serial !== docsSerial || toolQuery() !== toolId) return;
      linkedDocs = [];
      renderLinkedDocs();
    }
  }

  function syncHeartbeat(session) {
    if (heartbeatTimer) {
      clearInterval(heartbeatTimer);
      heartbeatTimer = null;
    }
    mineSessionId = session && session.id ? session.id : "";
    if (!mineSessionId) return;
    const sec = Math.max(5, Number((overview && overview.policy && overview.policy.heartbeat_seconds) || 15));
    heartbeatTimer = setInterval(function () {
      fetch("/api/sim/sessions/" + encodeURIComponent(mineSessionId) + "/heartbeat", {
        method: "POST",
        credentials: "same-origin",
      }).catch(function () {});
    }, sec * 1000);
  }

  function tagIdsOf(toolId, catalog) {
    return (catalog || []).filter(function (tag) {
      return (tag.tool_ids || []).indexOf(toolId) >= 0;
    }).map(function (tag) { return tag.id; });
  }

  function closeTagEditor() {
    const mask = $("tagEditorMask");
    if (mask) mask.style.display = "none";
    editingToolId = "";
  }

  function openTagEditor(toolId) {
    // author:AI_orion 和知识文档一样，在工具卡片上打开弹层勾选标签
    const catalog = (overview && overview.tag_catalog) || [];
    const tool = ((overview && overview.tools) || []).find(function (item) { return item.id === toolId; });
    const picks = $("tagEditorPicks");
    const title = $("tagEditorTitle");
    const mask = $("tagEditorMask");
    if (!picks || !mask) return;
    editingToolId = toolId;
    if (title) title.textContent = "配置标签 · " + ((tool && tool.name) || toolId);
    const selected = new Set(tagIdsOf(toolId, catalog).map(String));
    if (!catalog.length) {
      picks.innerHTML = '<span class="muted">暂无标签，请先在上方新增</span>';
    } else {
      picks.innerHTML = catalog.map(function (tag) {
        const on = selected.has(String(tag.id));
        return '<label class="tag-pick' + (on ? " on" : "") + '"><input type="checkbox" value="' + tag.id + '"' + (on ? " checked" : "") + " /> " + esc(tag.name) + "</label>";
      }).join("");
      picks.querySelectorAll(".tag-pick").forEach(function (lab) {
        const input = lab.querySelector("input");
        input.addEventListener("change", function () { lab.classList.toggle("on", !!input.checked); });
      });
    }
    mask.style.display = "flex";
  }

  async function saveTagEditor() {
    if (!editingToolId) return;
    const ids = Array.from(document.querySelectorAll('#tagEditorPicks input[type="checkbox"]:checked')).map(function (el) {
      return Number(el.value);
    });
    const btn = $("tagEditorSave");
    if (btn) btn.disabled = true;
    try {
      await api("/api/sim/tools/" + encodeURIComponent(editingToolId) + "/tags", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ tag_ids: ids }),
      });
      closeTagEditor();
      await refresh();
    } catch (err) {
      alert("保存标签失败：" + err.message);
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  function catalogShowsAll() {
    // author:AI_orion 标签栏只在未筛选的全部目录出现
    return !toolQuery() && !pickedTag;
  }

  function canManageTags(data) {
    const me = data && data.me;
    return !!(me && (me.can_manage_tags ?? me.is_admin) && data.tag_store === "db");
  }

  function syncTagLibrary() {
    const box = $("simTagLib");
    if (!box) return;
    box.hidden = !(canManageTags(overview) && catalogShowsAll());
  }

  function renderTagLibrary(data) {
    // author:AI_orion 标签库维护入口集中显示，工具标签仍从工具卡片配置
    const box = $("simTagLib");
    const picks = $("simTagPicks");
    if (!box || !picks) return;
    if (!canManageTags(data)) {
      box.hidden = true;
      return;
    }
    const catalog = data.tag_catalog || [];
    picks.innerHTML = catalog.length
      ? catalog.map(function (tag) {
          const useN = (tag.tool_ids || []).length;
          const useHint = useN > 0 ? '<span class="tag-use" title="已关联 ' + useN + ' 个工具">' + useN + "</span>" : "";
          return (
            '<span class="tag-pick">' + esc(tag.name) + useHint +
            '<button type="button" class="tag-del" data-id="' + tag.id + '" data-name="' + esc(tag.name) + '" data-count="' + useN + '" title="删除标签" aria-label="删除标签">×</button></span>'
          );
        }).join("")
      : '<span class="muted">暂无标签</span>';
    const addBtn = $("addTagBtn");
    if (addBtn) {
      addBtn.onclick = async function () {
        const input = $("newTagName");
        const name = (input && input.value || "").trim();
        if (!name) return;
        try {
          await api("/api/sim/tags", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ name: name }),
          });
          if (input) input.value = "";
          await refresh();
        } catch (err) {
          alert("新增标签失败：" + err.message);
        }
      };
    }
    picks.querySelectorAll(".tag-del").forEach(function (button) {
      button.onclick = async function () {
        const name = button.getAttribute("data-name") || "";
        const count = Number(button.getAttribute("data-count") || 0);
        let tip = "确认删除标签「" + name + "」？";
        if (count > 0) tip += "\n已有 " + count + " 个模拟工具使用该标签，删除后这些工具将去掉该标签。";
        if (!window.confirm(tip)) return;
        try {
          await api("/api/sim/tags/" + encodeURIComponent(button.getAttribute("data-id")), { method: "DELETE" });
          await refresh();
        } catch (err) {
          alert("删除标签失败：" + err.message);
        }
      };
    });
    syncTagLibrary();
  }


  async function refresh() {
    overview = await api("/api/sim/overview");
    const who = $("whoAgent");
    if (who && overview.me) {
      who.textContent = "用户：" + (overview.me.display_name || overview.me.username || "—");
    }
    const workerOk = !!(overview.worker && overview.worker.ok);
    pill("pillSim", overview.enabled && workerOk, "模拟");
    if (!overview.enabled) {
      setBanner("模拟工具未启用：请在 config.toml 设置 [sim] enabled = true");
    } else if (!workerOk) {
      setBanner("模拟执行节点不可达：" + ((overview.worker && overview.worker.error) || "请检查 worker_url"));
    } else if (overview.tag_store === "cached") {
      setBanner("标签库暂时读不到，保留上次读取的标签。");
    } else {
      setBanner("PUC AI Bot · 模拟工具（端口与配额由执行节点管理）");
    }
    renderTools(overview);
    renderTagLibrary(overview);
    syncToolStage();
  }

  async function startTool(toolId, nextStage) {
    try {
      const data = await api("/api/sim/sessions", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ tool_id: toolId }),
      });
      const session = data.session || {};
      mcpCacheSessionId = "";
      mcpCacheInfo = null;
      stagePref = nextStage || "tool";
      toolFrameUrl = session.access_url || "";
      applyStage();
      await refresh();
    } catch (e) {
      alert("开启失败：" + e.message);
      try { await refresh(); } catch (_) {}
    }
  }

  async function stopSession(sessionId, ownerName) {
    if (!sessionId) return;
    if (ownerName !== null && ownerName !== undefined && !window.confirm("确认强制关闭「" + ownerName + "」的实例？这会中断对方正在进行的操作。")) return;
    try {
      await api("/api/sim/sessions/" + encodeURIComponent(sessionId), { method: "DELETE" });
      if (sessionId === mineSessionId) {
        mcpCacheSessionId = "";
        mcpCacheInfo = null;
        stagePref = "";
        toolFrameUrl = "";
        applyStage();
      }
      await refresh();
    } catch (e) {
      alert("关闭失败：" + e.message);
    }
  }

  document.addEventListener("visibilitychange", function () {
    if (document.visibilityState === "hidden" && mineSessionId) {
      try {
        navigator.sendBeacon("/api/sim/sessions/" + encodeURIComponent(mineSessionId) + "/heartbeat");
      } catch (_) {}
    }
  });
  window.addEventListener("pagehide", function () {
    if (!mineSessionId) return;
    try {
      navigator.sendBeacon("/api/sim/sessions/" + encodeURIComponent(mineSessionId) + "/heartbeat");
    } catch (_) {}
  });

  const tagMask = $("tagEditorMask");
  if (tagMask) tagMask.addEventListener("click", function (ev) { if (ev.target === tagMask) closeTagEditor(); });
  const tagCancel = $("tagEditorCancel");
  if (tagCancel) tagCancel.onclick = closeTagEditor;
  const tagSave = $("tagEditorSave");
  if (tagSave) tagSave.onclick = function () { saveTagEditor(); };
  const findTagBtn = $("simFindTagBtn");
  if (findTagBtn) findTagBtn.onclick = function () { toggleFind("tag"); };
  const findToolBtn = $("simFindToolBtn");
  if (findToolBtn) findToolBtn.onclick = function () { toggleFind("tool"); };
  const findTagInput = $("simFindTagInput");
  if (findTagInput) findTagInput.addEventListener("input", paintTagChoices);
  const findToolInput = $("simFindToolInput");
  if (findToolInput) findToolInput.addEventListener("input", paintToolChoices);
  document.addEventListener("click", function (ev) {
    const bar = $("simFindBar");
    if (!bar || bar.hidden || bar.contains(ev.target)) return;
    closeFinds();
  });
  const navKids = $("simNavKids");
  if (navKids) navKids.addEventListener("click", function (ev) {
    if (ev.button !== 0 || ev.metaKey || ev.ctrlKey || ev.shiftKey || ev.altKey) return;
    const toolLink = ev.target.closest("a.tool-link");
    if (toolLink) {
      ev.preventDefault();
      showTool(toolLink.getAttribute("data-tool") || "");
      return;
    }
    const all = ev.target.closest("a.tag-all");
    if (!all) return;
    ev.preventDefault();
    showTool("");
  });
  window.addEventListener("popstate", function () {
    if (!overview) return;
    renderTools(overview, { keepNav: true });
    syncToolStage();
  });
  const backBtn = $("simBack");
  if (backBtn) backBtn.onclick = function () { showTool(""); };
  refresh().catch(function (e) {
    setBanner("无法加载模拟工具：" + e.message);
    const box = $("toolCards");
    if (box) box.innerHTML = '<div class="sim-wait">' + esc(e.message) + "</div>";
  });
})();
