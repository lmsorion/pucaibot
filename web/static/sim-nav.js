// author:AI_orion 其它页面的左侧「模拟工具」子菜单，按标签分组后链到模拟页
(function () {
  var box = document.getElementById("simNavKids");
  if (!box) return;
  var catalog = [];

  function esc(text) {
    return String(text || "").replace(/[&<>"']/g, function (ch) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch];
    });
  }

  function toolTags(tool) {
    var raw = tool && tool.tags;
    var list = Array.isArray(raw) ? raw : raw ? String(raw).split(/[,，]/) : [];
    var found = [];
    list.forEach(function (item) {
      var text = String(item || "").trim();
      if (text && found.indexOf(text) < 0) found.push(text);
    });
    return found.length ? found : ["未分类"];
  }

  function sortTags(tags) {
    var order = catalog.map(function (item) { return item && item.name; });
    return tags.slice().sort(function (a, b) {
      var ia = order.indexOf(a);
      var ib = order.indexOf(b);
      if (ia < 0 && ib < 0) return a.localeCompare(b, "zh");
      if (ia < 0) return 1;
      if (ib < 0) return -1;
      return ia - ib;
    });
  }

  function tagGroups(tools) {
    var map = {};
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

  function navHay(tool) {
    // author:AI_orion 只匹配名称和标识，简介里的协议词不应点亮别的标签
    var id = String((tool && tool.id) || "");
    return [tool && tool.name, id, id.replace(/[_-]+/g, " ")].concat(toolTags(tool)).filter(Boolean).join(" ");
  }

  function openSet() {
    if (!openSet.saved) {
      openSet.saved = {};
      try {
        JSON.parse(sessionStorage.getItem("sim-nav-open") || "[]").forEach(function (tag) {
          openSet.saved[tag] = true;
        });
      } catch (_) {}
    }
    return openSet.saved;
  }

  function saveOpen() {
    try {
      sessionStorage.setItem("sim-nav-open", JSON.stringify(Object.keys(openSet()).filter(function (tag) {
        return openSet()[tag];
      })));
    } catch (_) {}
  }

  function ensureNavSearch() {
    var group = box.closest(".rail-group");
    if (!group) return null;
    var input = group.querySelector(".sim-nav-search");
    if (!input) {
      input = document.createElement("input");
      input.type = "search";
      input.className = "sim-nav-search";
      input.placeholder = "搜索关键字";
      input.setAttribute("aria-label", "搜索模拟工具");
      input.autocomplete = "off";
      group.insertBefore(input, box);
      input.addEventListener("input", function () { paintNavSearch(input.value); });
    }
    return input;
  }

  function paintNavSearch(raw) {
    var tokens = String(raw || "").trim().toLowerCase().split(/\s+/).filter(Boolean);
    var group = box.closest(".rail-group");
    if (tokens.length && group) group.classList.add("open");
    var saved = openSet();
    box.querySelectorAll(".tag-node").forEach(function (node) {
      var tag = node.getAttribute("data-tag") || "";
      var hits = 0;
      node.querySelectorAll("a.tool-link").forEach(function (link) {
        var hay = (link.getAttribute("data-hay") || link.textContent || "").toLowerCase();
        var hit = tokens.length > 0 && tokens.every(function (token) { return hay.indexOf(token) >= 0; });
        link.classList.toggle("hit", hit);
        link.classList.toggle("dim", tokens.length > 0 && !hit);
        link.hidden = tokens.length > 0 && !hit;
        if (!tokens.length || hit) hits += 1;
      });
      node.hidden = tokens.length > 0 && hits === 0;
      node.classList.toggle("open", tokens.length ? hits > 0 : !!saved[tag]);
    });
  }

  function render(tools) {
    var tree = tagGroups(tools).map(function (group) {
      var kids = group.tools.map(function (tool) {
        return '<a class="link sub tool-link" data-hay="' + esc(navHay(tool)) + '" href="/sim.html?tool=' + encodeURIComponent(tool.id) + '">' + esc(tool.name || tool.id) + "</a>";
      }).join("");
      var opened = openSet()[group.tag] ? " open" : "";
      return (
        '<div class="tag-node' + opened + '" data-tag="' + esc(group.tag) + '">' +
        '<div class="tag-head"><button type="button" class="tag-twist" aria-label="展开或收起' + esc(group.tag) + '"></button>' +
        '<button type="button" class="link sub tag-link">' + esc(group.tag) + "</button></div>" +
        '<div class="tag-kids">' + kids + "</div></div>"
      );
    }).join("");
    box.innerHTML = '<a class="link sub tag-all" href="/sim.html">全部</a>' + tree;
    box.querySelectorAll(".tag-node").forEach(function (node) {
      var tag = node.getAttribute("data-tag") || "";
      function toggleBranch(ev) {
        ev.preventDefault();
        ev.stopPropagation();
        node.classList.toggle("open");
        openSet()[tag] = node.classList.contains("open");
        saveOpen();
      }
      var twist = node.querySelector(".tag-twist");
      var link = node.querySelector(".tag-link");
      if (twist) twist.addEventListener("click", toggleBranch);
      if (link) link.addEventListener("click", toggleBranch);
    });
  }

  fetch("/api/sim/overview", { credentials: "same-origin" })
    .then(function (resp) { return resp.ok ? resp.json() : null; })
    .then(function (data) {
      if (!data) {
        box.textContent = "暂时无法读取模拟工具";
        return;
      }
      catalog = data.tag_catalog || [];
      render(data.tools || []);
      var input = ensureNavSearch();
      paintNavSearch(input ? input.value : "");
    })
    .catch(function () {
      box.textContent = "暂时无法读取模拟工具";
    });
})();
