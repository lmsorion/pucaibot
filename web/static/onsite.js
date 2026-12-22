// author:AI_orion 外场助手对话页：/onsite/chat/stream，会话键与知识库问答隔离
(function () {
  const CONV_KEY = "aibot-onsite:conv";
  const LOG_KEY = "aibot-onsite:log";
  let conversationId = sessionStorage.getItem(CONV_KEY) || "";
  let busy = false;
  let streamAbort = null;
  // author:AI_orion 本轮检索命中，回答时按条目卡片展示
  let turnHits = [];
  const PACK_JOB_KEY = "aibot-onsite-pack-job-v1";
  const PACK_WAIT_MS = 2 * 60 * 60 * 1000;
  let packSessionLive = false;

  function $(id) {
    return document.getElementById(id);
  }

  function renderMd(text) {
    const raw = String(text || "");
    try {
      if (window.marked && window.DOMPurify) {
        const html = window.marked.parse(raw, { breaks: true });
        return window.DOMPurify.sanitize(html);
      }
    } catch (_) {}
    return raw.replace(/[&<>]/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;" }[c];
    });
  }

  function escapeHtml(s) {
    return String(s || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function renderHit(it) {
    const sec = it.kind === "image_note" ? "镜像说明" : escapeHtml(it.section || "记录");
    const fields = it.fields && typeof it.fields === "object" ? it.fields : {};
    const keys = Object.keys(fields);
    let body = "";
    if (keys.length) {
      body =
        "<table>" +
        keys
          .map(function (k) {
            return (
              "<tr><th>" +
              escapeHtml(k) +
              "</th><td>" +
              escapeHtml(fields[k]).replace(/\n/g, "<br>") +
              "</td></tr>"
            );
          })
          .join("") +
        "</table>";
    } else {
      body = '<div class="hit-text">' + escapeHtml(it.text || "") + "</div>";
    }
    const images = Array.isArray(it.images) ? it.images : [];
    let imgs = "";
    if (images.length) {
      imgs =
        '<div class="imgs">' +
        images
          .map(function (img) {
            const name = escapeHtml(img.filename || "");
            if (img.available && img.filename) {
              return (
                '<div class="grow"><span class="name">' +
                name +
                '</span><button type="button" class="file-dl" data-frs-name="' +
                encodeURIComponent(img.filename) +
                '">下载</button></div>'
              );
            }
            return '镜像 <span class="miss">' + name + "（FTP 上未找到）</span>";
          })
          .join("<br>") +
        "</div>";
    }
    return (
      '<div class="hit-card"><div class="hit-sec">' +
      sec +
      "</div>" +
      body +
      imgs +
      "</div>"
    );
  }

  function appendUser(text) {
    const el = document.createElement("div");
    el.className = "msg user";
    el.textContent = text;
    $("stream").appendChild(el);
    el.scrollIntoView({ block: "end" });
  }

  function appendAi(text) {
    const el = document.createElement("div");
    el.className = "msg ai md";
    el.innerHTML = renderMd(text);
    $("stream").appendChild(el);
    el.scrollIntoView({ block: "end" });
  }

  // author:AI_orion 对话命中按条目卡片展示（同镜像列表页），多条可勾选打包下载
  const CHAT_NOTE_KEYS = ["项目", "描述", "现场版本", "操作时间"];
  const CHAT_FIELD_ORDER = ["项目", "现场版本", "操作时间", "guid"];
  const CHAT_FIELD_SKIP = { 描述: 1, 文件名: 1, 类型: 1, 日期: 1, 提供人: 1 };

  function chatOpTime(n) {
    return String((n || {})["操作时间"] || "").trim();
  }

  function entryGuid(it) {
    const n = (it && it.note) || {};
    return String(n.guid || (it && it.entry_guid) || (it && it.guid) || "").trim().toLowerCase();
  }

  function chatFieldValue(n, key) {
    if (key === "操作时间") return chatOpTime(n);
    if (key === "guid") return String((n || {}).guid || "").trim();
    const raw = (n || {})[key];
    if (Array.isArray(raw)) {
      return raw
        .map(function (item) {
          return String(item || "").trim();
        })
        .filter(Boolean)
        .join("、");
    }
    return String(raw || "").trim();
  }

  function chatHitFiles(it) {
    // author:AI_orion 后端按 guid 补全后的全部镜像；files 与旧字段 images 同源
    const out = [];
    const seen = {};
    function push(name, available, url) {
      const key = String(name || "").trim();
      if (!key || seen[key.toLowerCase()]) return;
      seen[key.toLowerCase()] = 1;
      out.push({
        filename: key,
        available: !!available,
        download_url: String(url || ""),
      });
    }
    const rows = Array.isArray(it.files)
      ? it.files
      : Array.isArray(it.images)
      ? it.images
      : [];
    rows.forEach(function (img) {
      push(img.filename, img.available && img.download_url, img.download_url);
    });
    if (!out.length && it.filename) {
      push(it.filename, !!it.download_url, it.download_url);
    }
    return out;
  }

  function chatGroupHits(items) {
    // author:AI_orion 一个 item 就是一个条目：前端不再按字段猜条目边界，也不再自己合并
    return (items || []).map(function (it) {
      const fields = it.fields && typeof it.fields === "object" ? it.fields : {};
      return {
        guid: String(fields.guid || it.entry_guid || "").trim().toLowerCase(),
        fields: fields,
        files: chatHitFiles(it),
      };
    });
  }

  function renderChatCard(g) {
    const f = g.fields || {};
    const title = String(
      f["描述"] || f["项目"] || (g.files[0] && g.files[0].filename) || "未填写说明"
    ).trim();
    const keys = CHAT_FIELD_ORDER.filter(function (k) {
      return chatFieldValue(f, k);
    });
    Object.keys(f).forEach(function (k) {
      if (CHAT_FIELD_SKIP[k] || CHAT_FIELD_ORDER.indexOf(k) >= 0) return;
      if (String(f[k] || "").trim()) keys.push(k);
    });
    const fieldsHtml = keys
      .map(function (k) {
        return (
          '<div class="gk">' +
          escapeHtml(k) +
          '</div><div class="gv">' +
          escapeHtml(chatFieldValue(f, k) || f[k]) +
          "</div>"
        );
      })
      .join("");
    const files = g.files
      .map(function (file) {
        const name = escapeHtml(file.filename);
        if (file.available && file.download_url) {
          return (
            '<div class="grow"><label class="pick"><input type="checkbox" data-chat-pick="' +
            encodeURIComponent(file.filename) +
            '" /></label><span class="name">' +
            name +
            '</span><button type="button" class="file-dl" data-frs-name="' +
            encodeURIComponent(file.filename) +
            '">下载</button></div>'
          );
        }
        return (
          '<div class="grow"><span class="name">' +
          name +
          '</span><span class="miss">FTP 上未找到</span></div>'
        );
      })
      .join("");
    return (
      '<div class="gcard"><div class="ghead"><div class="ghead-top"><div class="gtxt"><div class="gdesc">' +
      escapeHtml(title) +
      '</div></div><div class="gcount">' +
      g.files.length +
      " 个镜像</div></div></div>" +
      (fieldsHtml ? '<div class="gfields">' + fieldsHtml + "</div>" : "") +
      (files ? '<div class="gfiles">' + files + "</div>" : "") +
      "</div>"
    );
  }

  function bindChatBatch(el) {
    const picks = el.querySelectorAll("[data-chat-pick]");
    const all = el.querySelector("[data-chat-all]");
    const countEl = el.querySelector("[data-chat-count]");
    const dl = el.querySelector("[data-chat-dl]");
    const msg = el.querySelector("[data-chat-msg]");
    if (!picks.length) return;
    function names() {
      const out = [];
      picks.forEach(function (b) {
        if (b.checked) out.push(decodeURIComponent(b.getAttribute("data-chat-pick") || ""));
      });
      return out;
    }
    function sync() {
      const n = names().length;
      if (countEl) countEl.textContent = "已选 " + n;
      if (dl) dl.disabled = n < 1 || dl.getAttribute("data-busy") === "1";
      if (all) {
        all.checked = n === picks.length;
        all.indeterminate = n > 0 && n < picks.length;
      }
    }
    el.addEventListener("change", function (ev) {
      const t = ev.target;
      if (!t || t.type !== "checkbox") return;
      if (t.hasAttribute("data-chat-all")) {
        picks.forEach(function (b) {
          b.checked = !!t.checked;
        });
      }
      sync();
    });
    if (dl) {
      dl.onclick = async function () {
        const list = names();
        if (!list.length) return;
        if (packSessionLive) return;
        packSessionLive = true;
        dl.setAttribute("data-busy", "1");
        dl.disabled = true;
        dl.textContent = "打包中…";
        if (msg) msg.textContent = "正在拉取并打包 " + list.length + " 个镜像…";
        setPackToastTitle("正在打包");
        setPackToastVisible(true);
        setPackToastMsg("正在拉取并打包 " + list.length + " 个镜像…");
        setPackProgress(0, true, el);
        requestJobNotify();
        let keepToast = false;
        try {
          const result = await requestBatchZip(list, undefined, function (info) {
            const pct = Number((info && info.pct) || 0);
            setPackProgress(pct, true, el);
            dl.textContent = "打包中 " + Math.round(pct) + "%";
            if (info && info.message) {
              if (msg) msg.textContent = info.message;
              setPackToastMsg(info.message);
            }
          });
          const savedName = result && result.filename ? result.filename : result;
          const done = formatPackDoneMsg(
            list.length,
            packPartCount(list.length),
            savedName,
            result && result.size_bytes
          );
          setPackProgress(0, false, el);
          setPackToastTitle("打包完成");
          setPackToastVisible(true);
          keepToast = true;
          if (msg) msg.textContent = done;
          setPackToastMsg(done);
          notifyJobDone("压缩包已打好", done, true);
        } catch (e) {
          const fail = (e && e.message) || "打包失败";
          if (!(e && e.name === "AbortError")) clearPackJobState();
          if (msg) msg.textContent = fail;
          setPackToastTitle("打包失败");
          setPackToastVisible(true);
          setPackToastMsg(fail);
          notifyJobDone("镜像打包失败", fail, false);
        } finally {
          packSessionLive = false;
          if (!keepToast) {
            setPackProgress(0, false, el);
            setPackToastVisible(false);
          }
          dl.removeAttribute("data-busy");
          dl.textContent = "打包下载";
          sync();
        }
      };
    }
  }

  function hitNames(it) {
    const out = [];
    if (it.filename) out.push(String(it.filename));
    const rows = Array.isArray(it.files)
      ? it.files
      : Array.isArray(it.images)
      ? it.images
      : [];
    rows.forEach(function (img) {
      if (img && img.filename) out.push(String(img.filename));
    });
    return out;
  }

  function pickAnswerHits(text, hits) {
    // author:AI_orion 采纳判定在条目层：正文写了 guid 或该条目任一镜像名，就整条展示（含未被点名的镜像）
    const low = String(text || "").toLowerCase();
    const picked = (hits || []).filter(function (it) {
      const fields = it.fields && typeof it.fields === "object" ? it.fields : {};
      const guid = String(fields.guid || it.entry_guid || "").trim().toLowerCase();
      if (guid && low.indexOf(guid) >= 0) return true;
      return hitNames(it).some(function (name) {
        return name && low.indexOf(name.toLowerCase()) >= 0;
      });
    });
    return picked.length ? picked : hits || [];
  }

  function appendAiAnswer(answer) {
    const text = String(answer || "");
    const absence = text.trim().indexOf("当前资料中未查询到相关内容") === 0;
    const hits = absence ? [] : pickAnswerHits(text, turnHits);
    if (!hits.length) {
      appendAi(text);
      return;
    }
    const groups = chatGroupHits(hits);
    let pickable = 0;
    groups.forEach(function (g) {
      g.files.forEach(function (f) {
        if (f.available && f.download_url) pickable += 1;
      });
    });
    const bar =
      pickable > 1
        ? '<div class="chat-batch"><label class="pick-all"><input type="checkbox" data-chat-all /> 全选</label>' +
          '<span class="count" data-chat-count>已选 0</span>' +
          '<button type="button" data-chat-dl disabled>打包下载</button>' +
          '<span class="chat-batch-msg" data-chat-msg></span>' +
          '<div class="pack-progress" data-pack-progress><div class="pack-progress-track"><i data-pack-fill></i></div><span class="pack-progress-pct" data-pack-pct>0%</span></div></div>'
        : "";
    const el = document.createElement("div");
    el.className = "msg ai md has-hits";
    el.innerHTML =
      renderMd(text) +
      '<div class="chat-hits">' +
      groups.map(renderChatCard).join("") +
      bar +
      "</div>";
    bindChatBatch(el);
    $("stream").appendChild(el);
    el.scrollIntoView({ block: "end" });
  }

  function appendStep(text) {
    const el = document.createElement("div");
    el.className = "step";
    el.textContent = text;
    $("stream").appendChild(el);
  }

  function showThinking(on, text) {
    // author:AI_orion 思考条跟在当前问题后面，避免停在对话顶部被滚出视野
    const panel = $("thinkingPanel");
    if (!on) {
      panel.classList.remove("visible");
      $("thinkingBody").textContent = "";
      return;
    }
    if (text) $("thinkingBody").textContent = text;
    $("stream").appendChild(panel);
    panel.classList.add("visible");
    panel.scrollIntoView({ block: "end" });
  }

  function setBusy(on) {
    busy = on;
    $("sendBtn").disabled = on;
    $("stopBtn").hidden = !on;
  }

  function onsiteNewSession() {
    conversationId = "";
    turnHits = [];
    sessionStorage.removeItem(CONV_KEY);
    sessionStorage.removeItem(LOG_KEY);
    const stream = $("stream");
    Array.from(stream.children).forEach(function (n) {
      if (n.id !== "thinkingPanel") stream.removeChild(n);
    });
    $("candBox").innerHTML = '<div class="empty">提问后，检索命中会显示在这里</div>';
    const badge = $("hitBadge");
    if (badge) {
      badge.textContent = "0";
      badge.classList.remove("on");
    }
  }
  window.onsiteNewSession = onsiteNewSession;

  function parseHttpError(text, statusText) {
    if (!text) return statusText || "未知错误";
    try {
      const j = JSON.parse(text);
      if (j.detail) return typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail);
    } catch (_) {}
    return text.length > 200 ? text.slice(0, 200) + "…" : text;
  }

  async function consumeSse(url, body, onFrame, signal) {
    const resp = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      signal: signal || undefined,
      credentials: "same-origin",
    });
    if (!resp.ok) {
      throw new Error(parseHttpError(await resp.text(), resp.statusText));
    }
    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buf = "";
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buf += decoder.decode(value, { stream: true });
      let idx;
      while ((idx = buf.indexOf("\n\n")) >= 0) {
        const block = buf.slice(0, idx);
        buf = buf.slice(idx + 2);
        let event = "message";
        let data = "";
        block.split("\n").forEach(function (line) {
          if (line.startsWith("event:")) event = line.slice(6).trim();
          if (line.startsWith("data:")) data = line.slice(5).trim();
        });
        if (!data) continue;
        let frame;
        try {
          frame = JSON.parse(data);
        } catch (_) {
          frame = { raw: data };
        }
        frame.event = frame.event || event;
        onFrame(frame);
      }
    }
  }

  function handleFrame(frame) {
    if (frame.conversation_id) {
      conversationId = frame.conversation_id;
      sessionStorage.setItem(CONV_KEY, conversationId);
    }
    const ev = frame.event || "";
    if (ev === "thinking" && frame.text) {
      showThinking(true, String(frame.text));
    }
    if (ev === "tool") {
      appendStep((frame.ok ? "检索 " : "失败 ") + (frame.summary || frame.name || "search_onsite"));
      const data = frame.data || {};
      const items = data.items || [];
      if (items.length) {
        turnHits = items.slice();
        // author:AI_orion 覆盖度可见化：命中面板明确写出「共 N 个，本次 M 个」，不让 top-k 冒充全集
        const total = Number(data.total_matched || items.length);
        const cover =
          total > items.length
            ? '<div class="hit-cover">共匹配 ' +
              total +
              " 个条目，本次给出 " +
              items.length +
              " 个" +
              (data.next_cursor ? "，可继续翻页" : "，建议缩小条件") +
              "</div>"
            : "";
        $("candBox").innerHTML = cover + items.map(renderHit).join("");
        const badge = $("hitBadge");
        if (badge) {
          badge.textContent =
            total > items.length ? items.length + "/" + total : String(items.length);
          badge.classList.add("on");
        }
        setCtxTab("hits");
      }
    }
    if (ev === "message" && frame.answer) {
      showThinking(false);
      appendAiAnswer(frame.answer);
    }
    if (ev === "error") {
      showThinking(false);
      appendAi("出错：" + (frame.message || frame.detail || "未知错误"));
    }
  }

  async function send() {
    if (busy) return;
    const ta = $("composerInput");
    const text = (ta.value || "").trim();
    if (!text) return;
    appendUser(text);
    ta.value = "";
    turnHits = [];
    setBusy(true);
    showThinking(true, "分析问题…");
    streamAbort = new AbortController();
    try {
      const payload = { message: text };
      if (conversationId) payload.conversation_id = conversationId;
      await consumeSse("/onsite/chat/stream", payload, handleFrame, streamAbort.signal);
    } catch (e) {
      if (e && e.name === "AbortError") appendAi("已中断。");
      else appendAi("请求失败：" + e.message);
    } finally {
      showThinking(false);
      setBusy(false);
      streamAbort = null;
    }
  }

  $("sendBtn").onclick = send;
  $("stopBtn").onclick = function () {
    if (streamAbort) streamAbort.abort();
  };
  $("composerInput").addEventListener("keydown", function (e) {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      send();
    }
  });

  window.logoutApp = async function () {
    try {
      await fetch("/api/auth/logout", { method: "POST", credentials: "same-origin" });
    } catch (_) {}
    location.href = "/login.html";
  };

  fetch("/api/status", { credentials: "same-origin" })
    .then(function (r) {
      return r.json();
    })
    .then(function (st) {
      function pill(id, ok, label) {
        const el = $(id);
        if (!el) return;
        el.innerHTML =
          '<span class="dot ' + (ok ? "ok" : "warn") + '"></span>' + (ok ? label : label + " 未配");
      }
      pill("pillLlm", !!(st.llm && st.llm.ok), "LLM");
      pill("pillOnsite", !!(st.onsite && st.onsite.ok), "外场");
      if (st.agent_user) {
        $("whoAgent").textContent =
          "用户：" + (st.agent_user.display_name || st.agent_user.username || "—");
      }
      var authUser = st.auth && st.auth.user;
      var settings = $("navSettings");
      if (settings && authUser && authUser.is_admin) {
        settings.style.display = "block";
      }
      if (!(st.onsite && st.onsite.ok)) {
        $("banner").textContent = "外场未启用：请在 config.toml 设置 [onsite] enabled = true";
      }
    })
    .catch(function () {
      $("banner").textContent = "无法连接本地服务";
    });

  // author:AI_orion 对话页右侧：检索命中 / 镜像列表，可拖宽
  const PREVIEW_W_KEY = "aibot-onsite:preview-w";
  const PREVIEW_ON_KEY = "aibot-onsite:preview-on";

  function setCtxTab(pane) {
    document.querySelectorAll(".ctx-tab").forEach(function (btn) {
      btn.classList.toggle("on", btn.getAttribute("data-pane") === pane);
    });
    const hitsPane = $("hitsPane");
    const imagesPane = $("imagesPane");
    if (hitsPane) hitsPane.classList.toggle("on", pane === "hits");
    if (imagesPane) imagesPane.classList.toggle("on", pane === "images");
    const bar = $("ctxBar");
    const title = $("ctxTitle");
    if (bar) bar.classList.toggle("images-mode", pane === "images");
    if (title) title.textContent = pane === "images" ? "镜像列表" : "检索命中";
  }

  function previewOpen() {
    return localStorage.getItem(PREVIEW_ON_KEY) !== "0";
  }

  function applyPreviewOpen(on) {
    const grid = $("appGrid");
    if (grid) {
      grid.classList.toggle("preview-off", !on);
      // author:AI_orion 收起时清掉拖动写入的侧栏宽度，聊天区才能占满
      if (!on) {
        grid.style.removeProperty("--ctx-w");
      }
    }
    const btn = $("previewToggle");
    if (btn) btn.textContent = on ? "收起侧栏" : "展开侧栏";
    localStorage.setItem(PREVIEW_ON_KEY, on ? "1" : "0");
    if (on) {
      const savedW = Number(localStorage.getItem(PREVIEW_W_KEY) || 0);
      if (savedW) applyPreviewWidth(savedW);
    }
  }

  function applyPreviewWidth(px) {
    const grid = $("appGrid");
    if (!grid || grid.classList.contains("preview-off")) return;
    const narrow = window.innerWidth <= 1100;
    if (narrow) return;
    // author:AI_orion 只写侧栏宽度（--ctx-w），列的排布在 onsite.css；对话列至少留 320px，另加 6px 拖动条
    const min = 360;
    const max = Math.max(min, Math.floor(grid.getBoundingClientRect().width) - 326);
    const w = Math.min(max, Math.max(min, Math.round(px)));
    grid.style.setProperty("--ctx-w", w + "px");
    localStorage.setItem(PREVIEW_W_KEY, String(w));
  }

  // author:AI_orion 窗口变宽变窄或左侧导航收起后，按新的可用宽度重新限制侧栏宽度
  window.addEventListener("resize", function () {
    const grid = $("appGrid");
    if (!grid) return;
    if (grid.classList.contains("preview-off") || window.innerWidth <= 1100) {
      grid.style.removeProperty("--ctx-w");
      return;
    }
    const savedW = Number(localStorage.getItem(PREVIEW_W_KEY) || 0);
    if (savedW) applyPreviewWidth(savedW);
  });

  let ftpImages = [];
  let selectedNames = {};
  const BATCH_MAX = 30;
  const imgPagerCtl =
    window.AibotListPager &&
    window.AibotListPager.create({
      rootId: "imgPager",
      pageKeys: false,
      onChange: function () {
        loadImageList();
      },
    });
  let imgTotal = 0;
  let imgTotalFiles = 0;
  let imgBackend = "";
  let imgReq = 0;
  let imgPickReq = 0;
  let imgTagCatalog = {};
  let imgOptionCatalog = { 项目: [], 现场版本: [] };
  let imgFilterTags = {};
  let imgFilterConds = [];
  const IMG_MAX_SORT_KEYS = 8;
  let imgSortKeys = [];
  const IMG_OPTION_KEYS = ["项目", "现场版本"];
  const IMG_FILTER_FIELD_KEYS = ["项目", "现场版本", "操作人"];
  const IMG_FIELD_QUERY = { 项目: "project", 现场版本: "site_version", 操作人: "operator" };

  function setImgBadge(n) {
    const badge = $("imgBadge");
    if (!badge) return;
    badge.textContent = String(n);
    badge.classList.toggle("on", n > 0);
  }

  function normalizeTagMap(raw) {
    const out = {};
    const src = raw && typeof raw === "object" && !Array.isArray(raw) ? raw : {};
    Object.keys(src).forEach(function (kind) {
      const name = String(kind || "").trim();
      if (!name) return;
      const seen = {};
      const items = [];
      (Array.isArray(src[kind]) ? src[kind] : []).forEach(function (val) {
        const text = String(val || "").trim();
        const low = text.toLowerCase();
        if (!text || seen[low]) return;
        seen[low] = true;
        items.push(text);
      });
      if (items.length) out[name] = items;
    });
    return out;
  }

  function isOperatorStaffLabel(text) {
    // author:AI_orion 操作人下拉不要纯姓名
    return /^\d{6,}$/.test(String(text || "").trim().split(/\s+/)[0] || "");
  }

  function imgCatalogDims() {
    // author:AI_orion 检索维度跟清单走，新增标签类型不必改检索页
    const dims = [];
    const seen = {};
    IMG_FILTER_FIELD_KEYS.forEach(function (kind) {
      seen[kind] = 1;
      const values =
        kind === "操作人"
          ? (imgTagCatalog[kind] || []).filter(isOperatorStaffLabel)
          : imgOptionCatalog[kind] || [];
      dims.push({ kind: kind, values: values, field: true });
    });
    Object.keys(imgTagCatalog || {})
      .sort(function (a, b) {
        return a.localeCompare(b, "zh");
      })
      .forEach(function (kind) {
        if (seen[kind]) return;
        seen[kind] = 1;
        dims.push({ kind: kind, values: imgTagCatalog[kind] || [], field: false });
      });
    return dims;
  }

  function imgValuesForKind(kind) {
    const hit = imgCatalogDims().filter(function (d) {
      return d.kind === kind;
    })[0];
    return hit ? hit.values.slice() : [];
  }

  function collectImgFilterTags() {
    const out = {};
    imgFilterConds.forEach(function (cond) {
      if (!cond || cond.field) return;
      const kind = String(cond.kind || "").trim();
      const val = String(cond.value || "").trim();
      if (!kind || !val) return;
      if (!out[kind]) out[kind] = [];
      if (
        !out[kind].some(function (item) {
          return String(item).toLowerCase() === val.toLowerCase();
        })
      ) {
        out[kind].push(val);
      }
    });
    imgFilterTags = out;
    return out;
  }

  function collectImgDateRange() {
    const fromEl = $("imgDateFrom");
    const toEl = $("imgDateTo");
    return {
      from: fromEl ? String(fromEl.value || "").trim() : "",
      to: toEl ? String(toEl.value || "").trim() : "",
    };
  }

  function collectImgFieldFilters() {
    const grouped = {};
    imgFilterConds.forEach(function (cond) {
      if (!cond || !cond.field) return;
      const kind = String(cond.kind || "").trim();
      const val = String(cond.value || "").trim();
      if (IMG_FILTER_FIELD_KEYS.indexOf(kind) < 0 || !val) return;
      if (!grouped[kind]) grouped[kind] = [];
      if (
        !grouped[kind].some(function (item) {
          return String(item).toLowerCase() === val.toLowerCase();
        })
      ) {
        grouped[kind].push(val);
      }
    });
    const out = {};
    Object.keys(grouped).forEach(function (kind) {
      out[kind] = grouped[kind].join("、");
    });
    return out;
  }

  function renderImgFilterChips() {
    const box = $("imgTagSelects");
    if (!box) return;
    if (!imgFilterConds.length) {
      box.innerHTML = "";
      return;
    }
    box.innerHTML = imgFilterConds
      .map(function (cond, idx) {
        return (
          '<span class="tag-chip">' +
          escapeHtml(cond.kind) +
          " <b>" +
          escapeHtml(cond.value) +
          '</b><button type="button" class="x" data-drop-filter="' +
          idx +
          '" title="去掉条件">×</button></span>'
        );
      })
      .join("");
  }

  function renderImgFilterKind() {
    const sel = $("imgFilterKind");
    if (!sel) return;
    const prev = String(sel.value || "").trim();
    sel.innerHTML =
      '<option value="">请选择</option>' +
      imgCatalogDims()
        .map(function (d) {
          return (
            '<option value="' +
            escapeHtml(d.kind) +
            '"' +
            (d.kind === prev ? " selected" : "") +
            ">" +
            escapeHtml(d.kind) +
            "</option>"
          );
        })
        .join("");
  }

  function imgHighlightMatch(text, q) {
    const raw = String(text || "");
    const needle = String(q || "").trim();
    if (!needle) return escapeHtml(raw);
    const i = raw.toLowerCase().indexOf(needle.toLowerCase());
    if (i < 0) return escapeHtml(raw);
    return (
      escapeHtml(raw.slice(0, i)) +
      "<mark>" +
      escapeHtml(raw.slice(i, i + needle.length)) +
      "</mark>" +
      escapeHtml(raw.slice(i + needle.length))
    );
  }

  function renderImgFilterVal() {
    const wrap = $("imgFilterValCombo");
    const input = $("imgFilterVal");
    const kindEl = $("imgFilterKind");
    const kind = String((kindEl && kindEl.value) || "").trim();
    if (input) {
      input.disabled = !kind;
      input.placeholder = kind ? "搜索或选择取值" : "请先选择类型";
      if (!kind) input.value = "";
    }
    if (wrap) wrap.classList.toggle("off", !kind);
    if (wrap && wrap.querySelector(".combo-list") && !wrap.querySelector(".combo-list").hidden) {
      renderImgFilterComboList(wrap);
    }
  }

  function renderImgFilterComboList(wrap) {
    // author:AI_orion 检索取值下拉可搜索，跟镜像管理上传页同一套交互
    if (!wrap) return;
    const kind = String(($("imgFilterKind") && $("imgFilterKind").value) || "").trim();
    const input = $("imgFilterVal");
    const search = wrap.querySelector("[data-combo-search]");
    const q = String((search && search.value) || "").trim();
    const picked = String((input && input.value) || "").trim();
    const all = kind ? imgValuesForKind(kind) : [];
    const matched = all.filter(function (item) {
      return !q || String(item).toLowerCase().indexOf(q.toLowerCase()) >= 0;
    });
    let list = wrap.querySelector(".combo-list");
    if (!list) {
      list = document.createElement("div");
      list.className = "combo-list";
      list.innerHTML =
        '<div class="combo-search"><input type="search" data-combo-search placeholder="搜索选项…" autocomplete="off" /><span class="combo-count" data-combo-count></span></div><div class="combo-items" data-combo-items></div>';
      wrap.appendChild(list);
      const box = list.querySelector("[data-combo-search]");
      box.addEventListener("input", function () {
        renderImgFilterComboList(wrap);
      });
      box.addEventListener("compositionend", function () {
        renderImgFilterComboList(wrap);
      });
      box.addEventListener("mousedown", function (ev) {
        ev.stopPropagation();
      });
      box.addEventListener("keydown", function (ev) {
        if (ev.key === "Escape") {
          ev.preventDefault();
          list.hidden = true;
          return;
        }
        if (ev.key !== "Enter") return;
        ev.preventDefault();
        const first = list.querySelector("[data-filter-val]");
        if (input) input.value = first ? first.getAttribute("data-filter-val") || "" : "";
        list.hidden = true;
      });
    }
    const html = [];
    if (!kind) {
      html.push('<div class="combo-item muted">请先选择类型</div>');
    } else if (!all.length) {
      html.push('<div class="combo-item muted">暂无取值</div>');
    } else if (!matched.length) {
      html.push('<div class="combo-item muted">无匹配「' + escapeHtml(q) + '」</div>');
    }
    matched.forEach(function (item) {
      const on = picked.toLowerCase() === String(item).toLowerCase();
      html.push(
        '<div class="combo-item' +
          (on ? " on" : "") +
          '" data-filter-val="' +
          escapeHtml(item) +
          '"><span class="txt">' +
          imgHighlightMatch(item, q) +
          "</span></div>"
      );
    });
    const box = list.querySelector("[data-combo-items]");
    const count = list.querySelector("[data-combo-count]");
    if (box) box.innerHTML = html.join("");
    if (count) count.textContent = all.length ? matched.length + "/" + all.length : "";
    list.hidden = false;
  }

  function renderImgCatalogFilter() {
    renderImgFilterKind();
    renderImgFilterVal();
    renderImgFilterChips();
    renderImgSortSelects();
  }

  function imgSortFieldChoices(skip) {
    // author:AI_orion 排序芯片候选：固定字段 + 当前标签类型，已加入的不重复
    const seen = {};
    (skip || []).forEach(function (k) {
      const low = String(k || "").trim().toLowerCase();
      if (low) seen[low] = 1;
    });
    const out = [];
    function add(name) {
      const text = String(name || "").trim();
      if (!text || text === "操作时间") return;
      const low = text.toLowerCase();
      if (seen[low]) return;
      seen[low] = 1;
      out.push(text);
    }
    add("项目");
    add("现场版本");
    add("描述");
    add("文件名");
    imgCatalogDims().forEach(function (d) {
      add(d.kind);
    });
    return out;
  }

  function collectImgSortKeys() {
    return imgSortKeys.slice();
  }

  function renderImgSortChips() {
    const box = $("imgSortChips");
    if (!box) return;
    box.innerHTML = imgSortKeys
      .map(function (name, idx) {
        return (
          '<span class="tag-chip">' +
          "<b>" +
          (idx + 1) +
          "</b> " +
          escapeHtml(name) +
          '<button type="button" class="x" data-drop-sort="' +
          idx +
          '" title="去掉排序">×</button></span>'
        );
      })
      .join("");
  }

  function renderImgSortSelects() {
    const el = $("imgSortField");
    const addBtn = $("imgSortAdd");
    const choices = imgSortFieldChoices(imgSortKeys);
    const atMax = imgSortKeys.length >= IMG_MAX_SORT_KEYS;
    if (el) {
      const prev = String(el.value || "").trim();
      const keep = !atMax && choices.some(function (n) { return n === prev; }) ? prev : "";
      el.disabled = atMax || !choices.length;
      el.innerHTML =
        '<option value="">' +
        (atMax ? "已达上限" : choices.length ? "请选择" : "已全部加入") +
        "</option>" +
        (atMax
          ? ""
          : choices
              .map(function (name) {
                return (
                  '<option value="' +
                  escapeHtml(name) +
                  '"' +
                  (name === keep ? " selected" : "") +
                  ">" +
                  escapeHtml(name) +
                  "</option>"
                );
              })
              .join(""));
    }
    if (addBtn) addBtn.disabled = atMax || !choices.length;
    renderImgSortChips();
  }

  function addImgSortKey() {
    const el = $("imgSortField");
    const val = el ? String(el.value || "").trim() : "";
    if (!val || imgSortKeys.length >= IMG_MAX_SORT_KEYS) return;
    if (
      imgSortKeys.some(function (k) {
        return k.toLowerCase() === val.toLowerCase();
      })
    ) {
      return;
    }
    imgSortKeys.push(val);
    renderImgSortSelects();
    runImageSearch();
  }

  function dropImgSortKey(idx) {
    const i = parseInt(idx, 10);
    if (isNaN(i) || i < 0 || i >= imgSortKeys.length) return;
    imgSortKeys.splice(i, 1);
    renderImgSortSelects();
    runImageSearch();
  }

  function addImgFilterCond() {
    const kind = String(($("imgFilterKind") && $("imgFilterKind").value) || "").trim();
    const val = String(($("imgFilterVal") && $("imgFilterVal").value) || "").trim();
    if (!kind || !val) return;
    const field = IMG_FILTER_FIELD_KEYS.indexOf(kind) >= 0;
    const multiField = IMG_OPTION_KEYS.indexOf(kind) >= 0;
    if (field && !multiField) {
      imgFilterConds = imgFilterConds.filter(function (cond) {
        return !(cond.field && cond.kind === kind);
      });
    } else {
      const exists = imgFilterConds.some(function (cond) {
        return (
          String(cond.kind || "").toLowerCase() === kind.toLowerCase() &&
          String(cond.value).toLowerCase() === val.toLowerCase()
        );
      });
      if (exists) return;
    }
    imgFilterConds.push({ kind: kind, value: val, field: field });
    renderImgFilterChips();
    if ($("imgFilterVal")) $("imgFilterVal").value = "";
  }

  function dropImgFilterCond(idx) {
    const i = parseInt(idx, 10);
    if (isNaN(i) || i < 0 || i >= imgFilterConds.length) return;
    imgFilterConds.splice(i, 1);
    renderImgFilterChips();
  }

  function tagKey(note) {
    const tags = normalizeTagMap((note || {})["标签"]);
    return Object.keys(tags)
      .sort(function (a, b) {
        return a.localeCompare(b, "zh");
      })
      .map(function (kind) {
        return (
          kind.toLowerCase() +
          ":" +
          tags[kind]
            .map(function (v) {
              return v.toLowerCase();
            })
            .sort()
            .join(",")
        );
      })
      .join("|");
  }

  function tagFieldsHtml(note) {
    const tags = normalizeTagMap((note || {})["标签"]);
    return Object.keys(tags)
      .sort(function (a, b) {
        return a.localeCompare(b, "zh");
      })
      .map(function (kind) {
        return (
          '<div class="gk">' +
          escapeHtml(kind) +
          '</div><div class="gv">' +
          escapeHtml(tags[kind].join("、")) +
          "</div>"
        );
      })
      .join("");
  }

  function noteHasContent(it) {
    const n = (it && it.note) || {};
    if (Object.keys(normalizeTagMap(n["标签"])).length) return true;
    if (chatOpTime(n)) return true;
    return CHAT_NOTE_KEYS.some(function (k) {
      return String(n[k] || "").trim();
    });
  }

  function noteKey(it) {
    const n = (it && it.note) || {};
    const day = String(chatOpTime(n) || "").slice(0, 10);
    return (
      ["项目", "描述", "现场版本"]
        .map(function (k) {
          return String(n[k] || "").trim().toLowerCase();
        })
        .join("\n") +
      "\n" +
      day +
      "\n" +
      tagKey(n)
    );
  }

  function groupImages(images, ranked) {
    // author:AI_orion 同一条目 guid 下的多个 zip 合成一条；无 guid 时按说明+当天兜底
    const map = {};
    const order = [];
    (images || []).forEach(function (it) {
      const guid = entryGuid(it);
      const listGroup = String((it && it.list_group) || "").trim();
      const key = listGroup
        ? "__lg__:" + listGroup
        : guid
        ? "__guid__:" + guid
        : noteHasContent(it)
        ? noteKey(it)
        : "__file__:" + String(it.filename || "").toLowerCase();
      if (!map[key]) {
        map[key] = { key: key, note: it.note || {}, items: [], guid: guid };
        order.push(map[key]);
      }
      map[key].items.push(it);
      if (guid) map[key].guid = guid;
    });
    if (ranked) return order;
    return order;
  }

  function mergeGroupNote(group) {
    const out = Object.assign({}, (group && group.note) || {});
    const tagParts = [out["标签"]];
    ((group && group.items) || []).forEach(function (it) {
      const n = (it && it.note) || {};
      CHAT_NOTE_KEYS.forEach(function (k) {
        if (!String(out[k] || "").trim()) {
          const val = chatFieldValue(n, k);
          if (val) out[k] = val;
        }
      });
      if (!String(out.guid || "").trim()) {
        const g = String(n.guid || it.entry_guid || "").trim();
        if (g) out.guid = g;
      }
      tagParts.push(n["标签"]);
    });
    const mergedTags = {};
    tagParts.forEach(function (raw) {
      const tags = normalizeTagMap(raw);
      Object.keys(tags).forEach(function (kind) {
        if (!mergedTags[kind]) mergedTags[kind] = [];
        tags[kind].forEach(function (val) {
          const exists = mergedTags[kind].some(function (item) {
            return String(item).toLowerCase() === String(val).toLowerCase();
          });
          if (!exists) mergedTags[kind].push(val);
        });
      });
    });
    if (Object.keys(mergedTags).length) out["标签"] = mergedTags;
    return out;
  }

  function groupTitle(group) {
    const n = (group && group.note) || {};
    if (String(n["描述"] || "").trim()) return String(n["描述"]).trim();
    if (String(n["项目"] || "").trim()) return String(n["项目"]).trim();
    return "未填写说明";
  }

  function renderImgPager(data) {
    if (!imgPagerCtl) return;
    imgPagerCtl.syncFromResponse(data || {});
    imgPagerCtl.setHint(
      "共 " +
        (Number((data || {}).total) || imgTotal || 0) +
        " 条" +
        (imgTotalFiles ? " · " + imgTotalFiles + " 个镜像" : "")
    );
  }

  function selectedList() {
    return Object.keys(selectedNames).filter(function (k) {
      return selectedNames[k];
    });
  }

  function normPickName(name) {
    // author:AI_orion 勾选键去空白，避免全选接口与列表文件名对不上
    return String(name || "").trim();
  }

  function findPickedKey(name) {
    const key = normPickName(name);
    if (!key) return "";
    if (selectedNames[key]) return key;
    const low = key.toLowerCase();
    const keys = Object.keys(selectedNames);
    for (let i = 0; i < keys.length; i++) {
      if (selectedNames[keys[i]] && keys[i].toLowerCase() === low) return keys[i];
    }
    return "";
  }

  function isPicked(name) {
    return !!findPickedKey(name);
  }

  function setPicked(name, on) {
    const key = normPickName(name);
    if (!key) return false;
    const existing = findPickedKey(key);
    if (on) {
      if (!existing) selectedNames[key] = 1;
    } else if (existing) {
      delete selectedNames[existing];
    } else {
      delete selectedNames[key];
    }
    return true;
  }

  function pickNameFromBox(box) {
    const attr = (box && box.getAttribute("data-pick")) || "";
    try {
      return normPickName(decodeURIComponent(attr));
    } catch (_) {
      return normPickName(attr);
    }
  }

  function clearPicks(opts) {
    // author:AI_orion 换筛选或清空时丢掉上次全选，避免「已全选 N」还挂在新结果上
    imgPickReq += 1;
    selectedNames = {};
    const msg = $("imgBatchMsg");
    if (msg) msg.textContent = "";
    const pageBox = $("imgSelectPage");
    if (pageBox) {
      pageBox.checked = false;
      pageBox.indeterminate = false;
    }
    if (opts && opts.reload) return;
    const box = $("imgList");
    if (box) {
      box.querySelectorAll("input[data-pick],input[data-pick-group]").forEach(function (el) {
        el.checked = false;
        el.indeterminate = false;
      });
    }
    syncBatchBar();
  }

  function packPartCount(n) {
    const total = Math.max(0, Number(n) || 0);
    if (!total) return 0;
    return Math.ceil(total / BATCH_MAX);
  }

  function formatPackSize(n) {
    const bytes = Number(n) || 0;
    if (bytes <= 0) return "";
    if (bytes >= 1073741824) return (bytes / 1073741824).toFixed(2) + " GB";
    if (bytes >= 1048576) return (bytes / 1048576).toFixed(1) + " MB";
    return bytes + " B";
  }

  function formatPackDoneMsg(namesLen, parts, filename, sizeBytes) {
    // author:AI_orion 进度条只表示服务器打包；存盘进度在浏览器下载栏
    const name = String(filename || "").trim() || "onsite-images.zip";
    const count =
      parts > 1
        ? namesLen + " 个镜像，" + parts + " 个压缩包"
        : namesLen + " 个镜像";
    const size = formatPackSize(sizeBytes);
    return (
      "服务器打包完成，本页进度条到此结束。文件名：" +
      name +
      "（" +
      count +
      (size ? "，" + size : "") +
      "）。请到浏览器下载栏查看是否保存成功；未下完或失败可点「重新下载」。"
    );
  }

  function confirmPack(n, label, always) {
    const parts = packPartCount(n);
    const who = label || "镜像";
    if (parts <= 1 && !always) return true;
    if (parts <= 1) {
      return window.confirm("将打包 " + n + " 个" + who + "，是否继续？");
    }
    return window.confirm(
      "将打包 " +
        n +
        " 个" +
        who +
        "，按每包 " +
        BATCH_MAX +
        " 个拆成 " +
        parts +
        " 个压缩包后一次下载。是否继续？"
    );
  }

  function syncBatchBar() {
    const countEl = $("imgBatchCount");
    const dlBtn = $("imgBatchDl");
    const delBtn = $("imgBatchDel");
    const clearBtn = $("imgBatchClear");
    const pageBox = $("imgSelectPage");
    const n = selectedList().length;
    const busy =
      (dlBtn && dlBtn.getAttribute("data-busy") === "1") ||
      (delBtn && delBtn.getAttribute("data-busy") === "1") ||
      (pageBox && pageBox.getAttribute("data-busy") === "1");
    if (countEl) countEl.textContent = "已选 " + n;
    if (dlBtn) dlBtn.disabled = n < 1 || busy;
    if (delBtn) delBtn.disabled = n < 1 || n > BATCH_MAX || busy;
    if (clearBtn) clearBtn.disabled = n < 1 || busy;
    if (pageBox) {
      pageBox.checked = imgTotalFiles > 0 && n >= imgTotalFiles;
      pageBox.indeterminate = n > 0 && n < imgTotalFiles;
    }
    const box = $("imgList");
    if (!box) return;
    box.querySelectorAll(".gcard").forEach(function (card) {
      const groupBox = card.querySelector("input[data-pick-group]");
      const picks = card.querySelectorAll("input[data-pick]");
      if (!groupBox || !picks.length) return;
      let on = 0;
      picks.forEach(function (el) {
        if (el.checked) on += 1;
      });
      groupBox.checked = on === picks.length;
      groupBox.indeterminate = on > 0 && on < picks.length;
    });
  }

  function filenameFromDisposition(header, fallback) {
    const text = String(header || "");
    const star = /filename\*=UTF-8''([^;]+)/i.exec(text);
    if (star) {
      try {
        return decodeURIComponent(star[1]);
      } catch (_) {}
    }
    const plain = /filename="?([^";]+)"?/i.exec(text);
    if (plain) return plain[1];
    return fallback;
  }

  function savePackJobState(jobId, namesLen, extra) {
    try {
      const prev = readPackJobState() || {};
      const data = Object.assign({}, prev, extra || {}, {
        job_id: jobId,
        names_len: namesLen || prev.names_len || 0,
        t: Date.now(),
      });
      if (!data.phase) data.phase = "packing";
      sessionStorage.setItem(PACK_JOB_KEY, JSON.stringify(data));
    } catch (_) {}
  }

  function readPackJobState() {
    try {
      const raw = sessionStorage.getItem(PACK_JOB_KEY);
      const data = raw ? JSON.parse(raw) : null;
      if (!data || !data.job_id) return null;
      return data;
    } catch (_) {
      return null;
    }
  }

  function clearPackJobState() {
    try {
      sessionStorage.removeItem(PACK_JOB_KEY);
    } catch (_) {}
  }

  function setPackRetryVisible(show, jobId, filename, fileId, guid) {
    document.querySelectorAll("[data-pack-retry]").forEach(function (btn) {
      btn.hidden = !show;
      if (show) {
        btn.setAttribute("data-job-id", jobId || "");
        btn.setAttribute("data-filename", filename || "onsite-images.zip");
        btn.setAttribute("data-file-id", fileId || "");
        btn.setAttribute("data-guid", guid || "");
      } else {
        btn.removeAttribute("data-job-id");
        btn.removeAttribute("data-filename");
        btn.removeAttribute("data-file-id");
        btn.removeAttribute("data-guid");
      }
    });
  }

  function packFileUrl(jobId, filename) {
    // author:AI_orion 地址以真实文件名结尾，下载栏才会按这个名字保存
    const name = filename || "onsite-images.zip";
    return "/api/onsite/images/pack-jobs/" + encodeURIComponent(jobId) + "/" + encodeURIComponent(name);
  }

  function startNativePackDownload(jobId, filename) {
    // author:AI_orion 由当前页面带 download 发起，下载栏才能定位到本机文件
    const name = filename || "onsite-images.zip";
    const a = document.createElement("a");
    a.href = packFileUrl(jobId, name);
    a.setAttribute("download", name);
    document.body.appendChild(a);
    a.click();
    setTimeout(function () {
      a.remove();
    }, 60000);
  }

  function setPackToastMsg(text) {
    const el = document.querySelector("#imgPackToast [data-pack-toast-msg]");
    if (el) el.textContent = text || "";
  }

  function setPackToastTitle(text) {
    const el = document.querySelector("#imgPackToast [data-pack-toast-title]");
    if (el) el.textContent = text || "正在打包";
  }

  function setPackToastVisible(on) {
    const toast = document.getElementById("imgPackToast");
    if (toast) toast.classList.toggle("on", !!on);
  }

  function dismissPackToast() {
    // author:AI_orion 用户关过就记住，刷新不再把上次完成提示弹回来
    setPackToastVisible(false);
    const saved = readPackJobState();
    if (saved && saved.job_id) {
      savePackJobState(saved.job_id, saved.names_len, { toast_dismissed: true });
    }
  }

  function setPackProgress(pct, show, root) {
    // author:AI_orion 批量栏、悬浮条、对话卡片上的打包进度；不代表浏览器已存盘
    const n = Math.max(0, Math.min(100, Math.round(Number(pct) || 0)));
    const seen = [];
    function apply(scope) {
      if (!scope || !scope.querySelectorAll) return;
      scope.querySelectorAll("[data-pack-progress]").forEach(function (wrap) {
        if (seen.indexOf(wrap) >= 0) return;
        seen.push(wrap);
        wrap.classList.toggle("on", !!show);
        const fill = wrap.querySelector("[data-pack-fill]");
        const label = wrap.querySelector("[data-pack-pct]");
        if (fill) fill.style.width = n + "%";
        if (label) label.textContent = show ? "打包 " + n + "%" : "";
      });
    }
    if (root && root !== document) apply(root);
    apply(document);
  }

  function sleepMs(ms, signal) {
    return new Promise(function (resolve, reject) {
      const timer = setTimeout(resolve, ms);
      if (!signal) return;
      const onAbort = function () {
        clearTimeout(timer);
        reject(new DOMException("Aborted", "AbortError"));
      };
      if (signal.aborted) {
        onAbort();
        return;
      }
      signal.addEventListener("abort", onAbort, { once: true });
    });
  }

  async function readFetchError(resp, fallback) {
    let detail = fallback || resp.statusText || "请求失败";
    try {
      const data = JSON.parse(await resp.text());
      detail = data.detail || data.error || data.message || detail;
    } catch (_) {}
    return detail;
  }

  async function followPackJob(jobId, signal, onProgress) {
    // author:AI_orion 这里只跟打包进度；浏览器下载在创建任务时已经挂上
    let lastInfo = null;
    while (true) {
      const st = await fetch("/api/onsite/images/pack-jobs/" + encodeURIComponent(jobId), {
        credentials: "same-origin",
        signal: signal || undefined,
      });
      if (!st.ok) throw new Error(await readFetchError(st, "无法读取打包进度"));
      const info = await st.json();
      lastInfo = info;
      if (onProgress) onProgress(info);
      if (info.status === "error") throw new Error(info.error || info.message || "打包失败");
      if (info.status === "done") break;
      await sleepMs(400, signal);
    }
    const filename = (lastInfo && lastInfo.filename) || "onsite-images.zip";
    const sizeBytes = lastInfo && lastInfo.size_bytes;
    const fileId = (lastInfo && lastInfo.file_id) || "";
    const fileGuid = (lastInfo && lastInfo.guid) || "";
    if (!fileId) throw new Error("打包结果没有生成");
    savePackJobState(jobId, (lastInfo && lastInfo.total) || 0, {
      phase: "ready",
      filename: filename,
      size_bytes: sizeBytes || 0,
      file_id: fileId,
      guid: fileGuid,
      toast_dismissed: false,
    });
    setPackRetryVisible(true, jobId, filename, fileId, fileGuid);
    return { filename: filename, size_bytes: sizeBytes || 0 };
  }

  async function packJobDownload(names, signal, onProgress) {
    // author:AI_orion 任务一创建就发起浏览器下载，避免打包结束后再点链接被丢掉
    const start = await fetch("/api/onsite/images/pack-jobs", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ names: names, guid: frsNewGuid() }),
      signal: signal || undefined,
    });
    if (!start.ok) throw new Error(await readFetchError(start, "无法开始打包"));
    const launched = await start.json();
    const jobId = launched.job_id;
    if (!jobId) throw new Error("打包任务创建失败");
    startNativePackDownload(jobId, launched.filename || "onsite-images.zip");
    savePackJobState(jobId, Array.isArray(names) ? names.length : 0, {
      phase: "packing",
      toast_dismissed: false,
    });
    if (onProgress) onProgress(launched);
    try {
      return await followPackJob(jobId, signal, onProgress);
    } catch (e) {
      if (!(e && e.name === "AbortError")) clearPackJobState();
      throw e;
    }
  }

  let jobTitleTimer = null;
  let jobTitleOrig = "";
  let pendingJobAlert = "";

  function stopJobTitleFlash() {
    if (jobTitleTimer) {
      clearInterval(jobTitleTimer);
      jobTitleTimer = null;
    }
    if (jobTitleOrig) {
      document.title = jobTitleOrig;
      jobTitleOrig = "";
    }
  }

  function pageIsAway() {
    return (
      document.visibilityState !== "visible" ||
      (typeof document.hasFocus === "function" && !document.hasFocus())
    );
  }

  function requestJobNotify() {
    try {
      if ("Notification" in window && Notification.permission === "default") {
        Notification.requestPermission();
      }
    } catch (_) {}
  }

  function notifyJobDone(title, body, ok) {
    // author:AI_orion 切走窗口时用系统通知+标题闪烁，回来后再弹一次，避免打包完成没人看见
    const text = String(body || title || "");
    const head = String(title || (ok ? "打包完成" : "打包失败"));
    try {
      if (pageIsAway() && "Notification" in window && Notification.permission === "granted") {
        const note = new Notification(head, { body: text, tag: "aibot-onsite-pack" });
        setTimeout(function () {
          try {
            note.close();
          } catch (_) {}
        }, 15000);
      }
    } catch (_) {}
    if (!pageIsAway()) return;
    stopJobTitleFlash();
    jobTitleOrig = document.title;
    let n = 0;
    const prefix = ok ? "【打包完成】" : "【打包失败】";
    jobTitleTimer = setInterval(function () {
      document.title = n % 2 ? jobTitleOrig : prefix + jobTitleOrig;
      n += 1;
    }, 900);
    pendingJobAlert = head + (text ? "\n" + text : "");
    function fire() {
      if (document.visibilityState !== "visible") return;
      const msg = pendingJobAlert;
      pendingJobAlert = "";
      stopJobTitleFlash();
      document.removeEventListener("visibilitychange", fire);
      window.removeEventListener("focus", fire);
      if (msg) window.alert(msg);
    }
    document.addEventListener("visibilitychange", fire);
    window.addEventListener("focus", fire);
  }

  function saveBlobFile(blob, filename) {
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename || "download";
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(function () {
      URL.revokeObjectURL(url);
    }, 4000);
  }

  function currentImgFilterParams() {
    const params = new URLSearchParams();
    const q = (($("imgSearch") && $("imgSearch").value) || "").trim();
    const tags = collectImgFilterTags();
    const fields = collectImgFieldFilters();
    const dates = collectImgDateRange();
    if (q) params.set("q", q);
    if (Object.keys(tags).length) params.set("tags", JSON.stringify(tags));
    Object.keys(IMG_FIELD_QUERY).forEach(function (kind) {
      if (fields[kind]) params.set(IMG_FIELD_QUERY[kind], fields[kind]);
    });
    if (dates.from) params.set("date_from", dates.from);
    if (dates.to) params.set("date_to", dates.to);
    const sorts = collectImgSortKeys();
    if (sorts.length) params.set("sort", sorts.join(","));
    params.set("include_tags", "1");
    return params;
  }

  function refreshImgPagePicks() {
    const box = $("imgList");
    if (!box) return;
    box.querySelectorAll("input[data-pick]").forEach(function (el) {
      el.checked = isPicked(pickNameFromBox(el));
    });
  }

  async function exportFilteredExcel() {
    // author:AI_orion 按当前筛选条件导出全部命中，不跟当前页走
    const btn = $("imgExportBtn");
    if (!btn || btn.getAttribute("data-busy") === "1") return;
    const batchMsg = $("imgBatchMsg");
    btn.setAttribute("data-busy", "1");
    btn.disabled = true;
    btn.textContent = "导出中…";
    if (batchMsg) batchMsg.textContent = "正在按当前筛选导出 Excel…";
    const ctrl = new AbortController();
    const timer = setTimeout(function () {
      ctrl.abort();
    }, 120000);
    try {
      const fileGuid = frsNewGuid();
      const resp = await fetch("/api/onsite/images/export-tickets?" + currentImgFilterParams().toString(), {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ guid: fileGuid }),
        signal: ctrl.signal,
      });
      if (!resp.ok) {
        let detail = resp.statusText || "导出失败";
        try {
          const data = JSON.parse(await resp.text());
          detail = data.detail || detail;
        } catch (_) {}
        throw new Error(detail);
      }
      const ticket = await resp.json();
      await frsDownload(ticket.file_id, ticket.guid || fileGuid, ticket.filename || "镜像检索.xlsx");
      if (batchMsg) batchMsg.textContent = "已导出 Excel";
    } catch (e) {
      if (batchMsg) {
        batchMsg.textContent =
          e && e.name === "AbortError" ? "导出超时" : e.message || "导出失败";
      }
    } finally {
      clearTimeout(timer);
      btn.removeAttribute("data-busy");
      btn.disabled = false;
      btn.textContent = "导出 Excel";
    }
  }

  async function requestBatchZip(names, signal, onProgress) {
    // author:AI_orion 聊天卡片与镜像列表共用带进度的异步打包
    return await packJobDownload(names, signal, onProgress);
  }

  async function requestBatchDelete(names, signal) {
    // author:AI_orion 聊天检索与镜像管理共用批量删除
    const resp = await fetch("/api/onsite/images/delete-batch", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ names: names }),
      signal: signal || undefined,
    });
    const text = await resp.text();
    let data = {};
    try {
      data = text ? JSON.parse(text) : {};
    } catch (_) {
      data = { detail: text };
    }
    if (!resp.ok) {
      let detail = data.detail || resp.statusText || "批量删除失败";
      if (Array.isArray(detail)) detail = detail.join("; ");
      throw new Error(detail);
    }
    return data;
  }

  async function runImgPack(setBusyBtn, idleLabel, namesLen, work) {
    if (packSessionLive) return;
    const dlBtn = $("imgBatchDl");
    const delBtn = $("imgBatchDel");
    const batchMsg = $("imgBatchMsg");
    packSessionLive = true;
    setPackRetryVisible(false);
    if (setBusyBtn) {
      setBusyBtn.setAttribute("data-busy", "1");
      setBusyBtn.disabled = true;
      setBusyBtn.textContent = "打包中…";
    }
    if (dlBtn && dlBtn !== setBusyBtn) dlBtn.disabled = true;
    if (delBtn) delBtn.disabled = true;
    requestJobNotify();
    const parts = packPartCount(namesLen);
    setPackToastTitle("正在打包");
    setPackToastVisible(true);
    setPackProgress(0, true);
    const startMsg =
      parts > 1
        ? "正在拉取并打包 " + namesLen + " 个镜像（约 " + parts + " 包）…"
        : "正在拉取并打包 " + namesLen + " 个镜像…";
    if (batchMsg) batchMsg.textContent = startMsg;
    setPackToastMsg(startMsg);
    const ctrl = new AbortController();
    let timedOut = false;
    const timer = setTimeout(function () {
      timedOut = true;
      ctrl.abort();
    }, PACK_WAIT_MS);
    let keepToast = false;
    try {
      const result = await work(ctrl.signal, function (info) {
        const pct = Number((info && info.pct) || 0);
        setPackProgress(pct, true);
        if (setBusyBtn) setBusyBtn.textContent = "打包中 " + Math.round(pct) + "%";
        if (info && info.message) {
          if (batchMsg) batchMsg.textContent = info.message;
          setPackToastMsg(info.message);
        }
      });
      const savedName = result && result.filename ? result.filename : result;
      const done = formatPackDoneMsg(namesLen, parts, savedName, result && result.size_bytes);
      setPackProgress(0, false);
      setPackToastTitle("打包完成");
      setPackToastVisible(true);
      keepToast = true;
      if (batchMsg) batchMsg.textContent = done;
      setPackToastMsg(done);
      notifyJobDone("压缩包已打好", done, true);
    } catch (e) {
      if (e && e.name === "AbortError" && !timedOut) {
        setPackToastTitle("打包未完成");
        setPackToastVisible(true);
        if (batchMsg) batchMsg.textContent = "打包仍在后台进行。回到本页会自动继续，完成后可点「重新下载」。";
        setPackToastMsg("打包仍在后台进行");
        keepToast = true;
      } else {
        const fail = timedOut
          ? "打包等待超时。任务可能仍在服务器，可刷新后点「重新下载」或减少勾选后重试。"
          : (e && e.message) || "打包失败";
        if (!(e && e.name === "AbortError")) clearPackJobState();
        setPackProgress(0, false);
        setPackToastTitle("打包失败");
        setPackToastVisible(true);
        if (batchMsg) batchMsg.textContent = fail;
        setPackToastMsg(fail);
        notifyJobDone("镜像打包失败", fail, false);
      }
    } finally {
      clearTimeout(timer);
      packSessionLive = false;
      if (!keepToast) {
        setPackProgress(0, false);
        setPackToastVisible(false);
      }
      if (setBusyBtn) {
        setBusyBtn.removeAttribute("data-busy");
        setBusyBtn.textContent = idleLabel || "打包下载";
      }
      syncBatchBar();
    }
  }

  async function resumePackJobIfAny() {
    const saved = readPackJobState();
    if (!saved || packSessionLive) return;
    if (saved.phase === "ready") {
      // author:AI_orion 已完成的任务只保留「重新下载」，不再弹出上次完成提示
      setPackRetryVisible(true, saved.job_id, saved.filename || "onsite-images.zip", saved.file_id, saved.guid);
      setPackProgress(0, false);
      setPackToastVisible(false);
      return;
    }
    await runImgPack($("imgBatchDl"), "打包下载", saved.names_len || 0, function (signal, onProgress) {
      return followPackJob(saved.job_id, signal, onProgress);
    });
  }

  async function downloadPicked() {
    const names = selectedList();
    if (!names.length) return;
    if (packSessionLive) return;
    if (!confirmPack(names.length, "已选镜像")) return;
    await runImgPack($("imgBatchDl"), "打包下载", names.length, function (signal, onProgress) {
      return requestBatchZip(names, signal, onProgress);
    });
  }

  async function selectAllFiltered(want) {
    const pageBox = $("imgSelectPage");
    const batchMsg = $("imgBatchMsg");
    if (!want) {
      clearPicks();
      return;
    }
    const req = ++imgPickReq;
    if (pageBox) {
      pageBox.setAttribute("data-busy", "1");
      pageBox.disabled = true;
    }
    if (batchMsg) batchMsg.textContent = "正在勾选当前筛选的全部镜像…";
    try {
      const resp = await fetch("/api/onsite/images/filenames?" + currentImgFilterParams().toString(), {
        credentials: "same-origin",
      });
      const text = await resp.text();
      let data = {};
      try {
        data = text ? JSON.parse(text) : {};
      } catch (_) {}
      if (!resp.ok) throw new Error(data.detail || resp.statusText || "全选失败");
      if (req !== imgPickReq) return;
      selectedNames = {};
      (data.names || []).forEach(function (name) {
        setPicked(name, true);
      });
      (ftpImages || []).forEach(function (it) {
        const name = normPickName(it && it.filename);
        if (name && !isPicked(name)) setPicked(name, true);
      });
      imgTotalFiles = Number(data.total_files || (data.names || []).length || imgTotalFiles || 0);
      renderImageList();
      if (batchMsg) batchMsg.textContent = "已全选 " + selectedList().length + " 个镜像";
    } catch (e) {
      if (req !== imgPickReq) return;
      if (pageBox) pageBox.checked = false;
      if (batchMsg) batchMsg.textContent = (e && e.message) || "全选失败";
    } finally {
      if (req !== imgPickReq) return;
      if (pageBox) {
        pageBox.removeAttribute("data-busy");
        pageBox.disabled = false;
      }
      syncBatchBar();
    }
  }

  async function deletePicked() {
    const names = selectedList();
    if (!names.length) return;
    if (names.length > BATCH_MAX) {
      window.alert("删除一次最多 " + BATCH_MAX + " 个镜像，请缩小勾选或分批删除");
      return;
    }
    if (
      !confirm(
        "确定从 FTP 删除已选的 " +
          names.length +
          " 个镜像？同组未勾选的文件不受影响。此操作不可恢复。"
      )
    ) {
      return;
    }
    const dlBtn = $("imgBatchDl");
    const delBtn = $("imgBatchDel");
    const batchMsg = $("imgBatchMsg");
    if (delBtn) {
      delBtn.setAttribute("data-busy", "1");
      delBtn.disabled = true;
      delBtn.textContent = "删除中…";
    }
    if (dlBtn) dlBtn.disabled = true;
    if (batchMsg) batchMsg.textContent = "正在删除 " + names.length + " 个镜像…";
    const ctrl = new AbortController();
    const timer = setTimeout(function () {
      ctrl.abort();
    }, 180000);
    try {
      const data = await requestBatchDelete(names, ctrl.signal);
      const deleted = (data && data.deleted) || [];
      const missing = (data && data.missing) || [];
      names.forEach(function (name) {
        delete selectedNames[name];
      });
      let msg = "已删除 " + (data.count || deleted.length) + " 个镜像";
      if (missing.length) msg += "，未找到 " + missing.length + " 个";
      if (batchMsg) batchMsg.textContent = msg;
      await loadImageList();
    } catch (e) {
      if (batchMsg) {
        batchMsg.textContent =
          e && e.name === "AbortError"
            ? "删除超时，请减少勾选数量后重试"
            : (e && e.message) || "批量删除失败";
      }
    } finally {
      clearTimeout(timer);
      if (delBtn) {
        delBtn.removeAttribute("data-busy");
        delBtn.textContent = "批量删除";
      }
      syncBatchBar();
    }
  }

  function renderImageList() {
    const box = $("imgList");
    const meta = $("imgMeta");
    if (!box) return;
    const q = (($("imgSearch") && $("imgSearch").value) || "").trim();
    const hasTags = Object.keys(imgFilterTags).length > 0;
    const hasFields = Object.keys(collectImgFieldFilters()).length > 0;
    const dates = collectImgDateRange();
    const hasDates = !!(dates.from || dates.to);
    const filtered = !!(q || hasTags || hasFields || hasDates);
    const rows = ftpImages;
    const groups = groupImages(rows, true);
    if (meta) {
      // author:AI_orion 展示当前筛选命中总数，不跟当前页条数走
      const how = imgBackend === "qdrant" ? "混合检索" : "服务端检索";
      const counts = imgTotal + " 条 · " + imgTotalFiles + " 个镜像";
      if (filtered) {
        meta.textContent =
          how + (hasTags || hasFields || hasDates ? "（含筛选）" : "") + " · " + counts;
      } else {
        meta.textContent = "共 " + counts;
      }
    }
    if (!rows.length && !filtered) {
      box.innerHTML =
        '<div class="empty">还没有镜像。请到 <a href="onsite-images.html#upload">镜像管理</a> 批量上传</div>';
      syncBatchBar();
      return;
    }
    if (!rows.length) {
      box.innerHTML = '<div class="empty">没有匹配的镜像</div>';
      syncBatchBar();
      return;
    }
    box.innerHTML = groups
      .map(function (g) {
        const n = mergeGroupNote(g);
        const title = escapeHtml(groupTitle({ note: n }));
        const empty = !noteHasContent({ note: n });
        const fields =
          CHAT_FIELD_ORDER
            .filter(function (k) {
              return chatFieldValue(n, k);
            })
            .map(function (k) {
              const label = k === "guid" ? "GUID" : k;
              return (
                '<div class="gk">' +
                escapeHtml(label) +
                '</div><div class="gv">' +
                escapeHtml(chatFieldValue(n, k)) +
                "</div>"
              );
            })
            .join("") + tagFieldsHtml(n);
        const first = encodeURIComponent((g.items[0] && g.items[0].filename) || "");
        const groupOn =
          g.items.length &&
          g.items.every(function (it) {
            return isPicked(it.filename);
          })
            ? " checked"
            : "";
        const files = g.items
          .map(function (it) {
            const raw = String(it.filename || "");
            const encoded = encodeURIComponent(raw);
            const on = isPicked(raw) ? " checked" : "";
            return (
              '<div class="grow"><label class="pick"><input type="checkbox" data-pick="' +
              encoded +
              '"' +
              on +
              ' /></label><span class="name">' +
              escapeHtml(raw) +
              '</span><button type="button" class="file-dl" data-frs-name="' +
              encoded +
              '">下载</button></div>'
            );
          })
          .join("");
        return (
          '<div class="gcard"><div class="ghead"><div class="ghead-top"><label class="pick" title="勾选本组"><input type="checkbox" data-pick-group' +
          groupOn +
          ' /></label><div class="gtxt"><div class="gdesc' +
          (empty ? " empty" : "") +
          '">' +
          title +
          '</div></div><div class="gops"><div class="gcount">' +
          g.items.length +
          ' 个镜像</div><a class="gedit" href="onsite-images.html?edit=' +
          first +
          '">修改说明</a></div></div></div>' +
          (fields ? '<div class="gfields">' + fields + "</div>" : "") +
          '<div class="gfiles">' +
          files +
          "</div></div>"
        );
      })
      .join("");
    syncBatchBar();
  }

  async function loadImageList() {
    const box = $("imgList");
    const meta = $("imgMeta");
    const btn = $("imgSearchBtn");
    const exportBtn = $("imgExportBtn");
    const req = ++imgReq;
    const params = currentImgFilterParams();
    const q = params.get("q") || "";
    const hasFilter = !!(
      q ||
      params.get("tags") ||
      params.get("project") ||
      params.get("site_version") ||
      params.get("operator") ||
      params.get("date_from") ||
      params.get("date_to")
    );
    if (btn) {
      btn.disabled = true;
      btn.textContent = "检索中…";
    }
    if (exportBtn && exportBtn.getAttribute("data-busy") !== "1") exportBtn.disabled = true;
    if (meta) {
      meta.innerHTML =
        '<span class="search-busy"><i class="search-spin" aria-hidden="true"></i>' +
        (hasFilter ? "正在检索…" : "正在加载列表…") +
        "</span>";
    }
    if (box) box.style.opacity = "0.55";
    try {
      if (imgPagerCtl) {
        imgPagerCtl.applyQuery(params);
      } else {
        params.set("page", "1");
        params.set("page_size", "10");
      }
      params.set("options", "1");
      const resp = await fetch("/api/onsite/images?" + params.toString(), { credentials: "same-origin" });
      const text = await resp.text();
      let data = {};
      try {
        data = text ? JSON.parse(text) : {};
      } catch (_) {}
      if (!resp.ok) {
        throw new Error(data.detail || resp.statusText || "加载失败");
      }
      if (req !== imgReq) return;
      ftpImages = data.images || [];
      if (data.options) {
        IMG_OPTION_KEYS.forEach(function (key) {
          imgOptionCatalog[key] = Array.isArray(data.options[key]) ? data.options[key] : [];
        });
        imgTagCatalog = data.options.tags || {};
        if (imgTagCatalog["操作人"]) {
          imgTagCatalog["操作人"] = imgTagCatalog["操作人"].filter(isOperatorStaffLabel);
        }
        renderImgCatalogFilter();
      } else {
        renderImgCatalogFilter();
      }
      imgTotal = Number(data.total || 0);
      imgTotalFiles = Number(data.total_files || 0);
      imgBackend = data.backend || "";
      setImgBadge(imgTotal);
      renderImageList();
      renderImgPager(data);
    } catch (e) {
      if (req !== imgReq) return;
      ftpImages = [];
      imgTotal = 0;
      imgTotalFiles = 0;
      setImgBadge(0);
      if (meta) meta.textContent = "";
      if (box) {
        box.innerHTML =
          '<div class="empty">无法加载镜像列表：' +
          escapeHtml(e && e.message ? e.message : e) +
          ' · <a href="onsite-images.html#upload">去上传</a></div>';
      }
    } finally {
      if (req !== imgReq) return;
      if (btn) {
        btn.disabled = false;
        btn.textContent = "检索";
      }
      if (exportBtn && exportBtn.getAttribute("data-busy") !== "1") exportBtn.disabled = false;
      if (box) box.style.opacity = "";
    }
  }

  document.querySelectorAll(".ctx-tab").forEach(function (btn) {
    btn.onclick = function () {
      setCtxTab(btn.getAttribute("data-pane"));
    };
  });
  setCtxTab("images");

  const toggle = $("previewToggle");
  if (toggle) {
    toggle.onclick = function () {
      applyPreviewOpen(!previewOpen());
    };
  }
  applyPreviewOpen(previewOpen());
  const savedW = Number(localStorage.getItem(PREVIEW_W_KEY) || 0);
  if (savedW) applyPreviewWidth(savedW);

  const handle = $("splitHandle");
  if (handle) {
    handle.addEventListener("mousedown", function (e) {
      e.preventDefault();
      handle.classList.add("drag");
      const grid = $("appGrid");
      const ctx = $("ctxPane");
      if (!grid || !ctx) return;
      // author:AI_orion 窄屏下侧栏排在对话下方，拖动条不显示，这里只处理左右拖宽
      const start = e.clientX;
      const startSize = ctx.getBoundingClientRect().width;
      document.body.style.userSelect = "none";
      const frame = $("previewFrame");
      if (frame) frame.style.pointerEvents = "none";
      function move(ev) {
        applyPreviewWidth(startSize + (start - ev.clientX));
      }
      function up() {
        handle.classList.remove("drag");
        document.body.style.userSelect = "";
        if (frame) frame.style.pointerEvents = "";
        window.removeEventListener("mousemove", move);
        window.removeEventListener("mouseup", up);
      }
      window.addEventListener("mousemove", move);
      window.addEventListener("mouseup", up);
    });
  }

  const imgSearch = $("imgSearch");
  const imgSearchBtn = $("imgSearchBtn");
  function runImageSearch() {
    if (imgPagerCtl) imgPagerCtl.resetPage();
    clearPicks({ reload: true });
    loadImageList();
  }
  if (imgSearch) {
    imgSearch.addEventListener("keydown", function (ev) {
      if (ev.key !== "Enter") return;
      ev.preventDefault();
      runImageSearch();
    });
  }
  if (imgSearchBtn) {
    imgSearchBtn.onclick = function () {
      runImageSearch();
    };
  }
  const imgExportBtn = $("imgExportBtn");
  if (imgExportBtn) {
    imgExportBtn.onclick = function () {
      exportFilteredExcel();
    };
  }
  const imgListBox = $("imgList");
  if (imgListBox) {
    imgListBox.addEventListener("change", function (ev) {
      const t = ev.target;
      if (!t || t.type !== "checkbox") return;
      if (t.hasAttribute("data-pick-group")) {
        const card = t.closest(".gcard");
        const boxes = card ? card.querySelectorAll("input[data-pick]") : [];
        const want = !!t.checked;
        boxes.forEach(function (box) {
          const name = pickNameFromBox(box);
          if (want) {
            if (setPicked(name, true)) box.checked = true;
            else box.checked = isPicked(name);
          } else {
            setPicked(name, false);
            box.checked = false;
          }
        });
        syncBatchBar();
        return;
      }
      if (!t.hasAttribute("data-pick")) return;
      const name = pickNameFromBox(t);
      if (!setPicked(name, t.checked)) t.checked = isPicked(name);
      syncBatchBar();
    });
  }
  const selectPage = $("imgSelectPage");
  if (selectPage) {
    selectPage.addEventListener("change", function () {
      selectAllFiltered(!!selectPage.checked);
    });
  }
  const batchClear = $("imgBatchClear");
  if (batchClear) {
    batchClear.onclick = function () {
      clearPicks();
    };
  }
  const batchDl = $("imgBatchDl");
  if (batchDl) {
    batchDl.onclick = function () {
      downloadPicked();
    };
  }
  const packRetryBtns = document.querySelectorAll("[data-pack-retry]");
  packRetryBtns.forEach(function (btn) {
    btn.onclick = function () {
      const jobId = btn.getAttribute("data-job-id");
      if (!jobId) return;
      const fileId = btn.getAttribute("data-file-id");
      const fileGuid = btn.getAttribute("data-guid");
      if (!fileId || !fileGuid) return;
      frsDownload(fileId, fileGuid, btn.getAttribute("data-filename")).catch(function (err) {
        window.alert((err && err.message) || "重新下载失败");
      });
    };
  });
  const packToastClose = $("imgPackToastClose");
  if (packToastClose) {
    packToastClose.onclick = function () {
      dismissPackToast();
    };
  }
  const batchDel = $("imgBatchDel");
  if (batchDel) {
    batchDel.onclick = function () {
      deletePicked();
    };
  }
  ["imgDateFrom", "imgDateTo"].forEach(function (id) {
    const el = $(id);
    if (!el) return;
    el.addEventListener("change", function () {
      runImageSearch();
    });
  });
  const imgSortAdd = $("imgSortAdd");
  if (imgSortAdd) {
    imgSortAdd.addEventListener("click", function () {
      addImgSortKey();
    });
  }
  const imgSortField = $("imgSortField");
  if (imgSortField) {
    imgSortField.addEventListener("keydown", function (ev) {
      if (ev.key !== "Enter") return;
      ev.preventDefault();
      addImgSortKey();
    });
  }
  const imgSortChips = $("imgSortChips");
  if (imgSortChips) {
    imgSortChips.addEventListener("click", function (ev) {
      const btn = ev.target && ev.target.closest ? ev.target.closest("[data-drop-sort]") : null;
      if (!btn) return;
      dropImgSortKey(btn.getAttribute("data-drop-sort"));
    });
  }
  const imgFilterKind = $("imgFilterKind");
  if (imgFilterKind) {
    imgFilterKind.addEventListener("change", function () {
      renderImgFilterVal();
    });
  }
  const imgFilterVal = $("imgFilterVal");
  if (imgFilterVal) {
    imgFilterVal.addEventListener("keydown", function (ev) {
      if (ev.key !== "Enter") return;
      ev.preventDefault();
      addImgFilterCond();
    });
  }
  const imgFilterValCombo = $("imgFilterValCombo");
  if (imgFilterValCombo) {
    document.addEventListener("mousedown", function (ev) {
      if (ev.target && ev.target.closest && ev.target.closest(".combo")) return;
      const list = imgFilterValCombo.querySelector(".combo-list");
      if (list) list.hidden = true;
    });
    imgFilterValCombo.addEventListener("click", function (ev) {
      const item = ev.target && ev.target.closest ? ev.target.closest("[data-filter-val]") : null;
      if (item && imgFilterValCombo.contains(item)) {
        ev.preventDefault();
        if (imgFilterVal) imgFilterVal.value = item.getAttribute("data-filter-val") || "";
        const list = imgFilterValCombo.querySelector(".combo-list");
        if (list) list.hidden = true;
        return;
      }
      const caret = ev.target && ev.target.closest ? ev.target.closest("[data-combo-caret]") : null;
      if (caret && imgFilterValCombo.contains(caret)) {
        ev.preventDefault();
        if (!imgFilterKind || !imgFilterKind.value) return;
        const list = imgFilterValCombo.querySelector(".combo-list");
        const open = list && !list.hidden;
        if (open) {
          list.hidden = true;
          return;
        }
        const search = imgFilterValCombo.querySelector("[data-combo-search]");
        if (search) search.value = "";
        renderImgFilterComboList(imgFilterValCombo);
        const box = imgFilterValCombo.querySelector("[data-combo-search]");
        if (box) box.focus();
      }
    });
    imgFilterValCombo.addEventListener("focusin", function (ev) {
      if (ev.target !== imgFilterVal || imgFilterVal.disabled) return;
      const search = imgFilterValCombo.querySelector("[data-combo-search]");
      if (search) search.value = "";
      renderImgFilterComboList(imgFilterValCombo);
    });
  }
  const imgFilterAdd = $("imgFilterAdd");
  if (imgFilterAdd) {
    imgFilterAdd.addEventListener("click", function () {
      addImgFilterCond();
    });
  }
  const imgTagSelects = $("imgTagSelects");
  if (imgTagSelects) {
    imgTagSelects.addEventListener("click", function (ev) {
      const btn = ev.target && ev.target.closest ? ev.target.closest("[data-drop-filter]") : null;
      if (!btn) return;
      dropImgFilterCond(btn.getAttribute("data-drop-filter"));
    });
  }
  renderImgCatalogFilter();
  loadImageList();
  resumePackJobIfAny();
  const imgRefresh = $("imgRefresh");
  if (imgRefresh) {
    imgRefresh.onclick = function () {
      loadImageList();
    };
  }
})();
