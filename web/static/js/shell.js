// author:AI_orion 全站外壳：生成左侧导航、用户区和窄屏抽屉。
// author:AI_orion 用法：<body class="app-shell" data-nav="页面标识"> 的第一个子节点放 <script src="/js/shell.js"></script>；新增页面在下面 NAV 里加一项即可。
(function () {
  var body = document.body;
  if (!body || document.getElementById("shellNav")) return;

  // author:AI_orion 图标只写路径，统一 24 网格、1.8 线宽
  var ICONS = {
    home: '<path d="M3 10.5 12 3l9 7.5"/><path d="M5 9.5V20h14V9.5"/><path d="M10 20v-6h4v6"/>',
    chat: '<path d="M21 12a8 8 0 0 1-8 8H4l2.2-3A8 8 0 1 1 21 12Z"/><path d="M8.5 10.5h7M8.5 14h4.5"/>',
    book: '<path d="M4 5a2 2 0 0 1 2-2h13v15H6a2 2 0 0 0-2 2Z"/><path d="M4 20a2 2 0 0 0 2 2h13v-4"/><path d="M9 8h6"/>',
    box: '<path d="m12 3 8 4.5v9L12 21l-8-4.5v-9Z"/><path d="m4 7.5 8 4.5 8-4.5M12 12v9"/>',
    note: '<path d="M5 3h14v12l-6 6H5Z"/><path d="M19 15h-6v6M9 8h6M9 12h3"/>',
    scan: '<rect x="3" y="4" width="18" height="6" rx="1.5"/><rect x="3" y="14" width="18" height="6" rx="1.5"/><path d="M7 7h.01M7 17h.01M11 7h6M11 17h6"/>',
    pin: '<path d="M12 21s7-6.1 7-11.5A7 7 0 0 0 5 9.5C5 14.9 12 21 12 21Z"/><circle cx="12" cy="9.5" r="2.5"/>',
    layers: '<path d="m12 3 9 5-9 5-9-5Z"/><path d="m3 12.5 9 5 9-5M3 17l9 5 9-5" opacity=".75"/>',
    flask: '<path d="M9 3h6M10 3v6.5L4.5 19a1.5 1.5 0 0 0 1.3 2.2h12.4A1.5 1.5 0 0 0 19.5 19L14 9.5V3"/><path d="M7.5 15h9"/>',
    bulb: '<path d="M9 18h6M10 21h4"/><path d="M12 3a6 6 0 0 0-3.8 10.6c.5.5.8 1.1.8 1.9h6c0-.8.3-1.4.8-1.9A6 6 0 0 0 12 3Z"/>',
    sliders: '<path d="M4 7h10M18 7h2M4 17h2M10 17h10"/><circle cx="16" cy="7" r="2"/><circle cx="8" cy="17" r="2"/>',
    lock: '<rect x="5" y="10.5" width="14" height="10" rx="2"/><path d="M8 10.5V7.5a4 4 0 0 1 8 0v3"/>',
    logout: '<path d="M14 4h4a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2h-4"/><path d="M10 16l-4-4 4-4M6 12h10"/>',
    login: '<path d="M10 4H6a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h4"/><path d="M14 8l4 4-4 4M18 12H9"/>',
    menu: '<path d="M4 6.5h16M4 12h16M4 17.5h16"/>',
    bicycle: '<circle cx="5.5" cy="16.5" r="3.5"/><circle cx="18.5" cy="16.5" r="3.5"/><path d="m5.5 16.5 4-7 3.5 7H5.5l7.5-5.5h3.6m-7.9-1.5h2.6m7.2 7-3-9h2.2"/>',
    fold: '<rect x="3" y="4" width="18" height="16" rx="2.5"/><path d="M9 4v16M15.5 9.5 13 12l2.5 2.5"/>',
    protocol: '<path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9Z"/><path d="M14 3v6h6"/><path d="m9.5 13.5-2 2 2 2M14.5 13.5l2 2-2 2"/>',
    mcp: '<path d="M12 22v-5"/><path d="M9 8V2"/><path d="M15 8V2"/><path d="M18 8v5a4 4 0 0 1-4 4h-4a4 4 0 0 1-4-4V8Z"/>',
    chevron: '<path d="m9 6 6 6-6 6"/>'
  };

  // author:AI_orion 导航配置：title 为分组名；kids 表示带可展开子菜单的项；elId 供各页脚本按原 id 控制显隐
  var NAV = [
    { items: [{ id: "home", label: "工作台", href: "/", icon: "home" }] },
    {
      title: "知识问答",
      items: [
        { id: "chat", label: "知识问答", href: "/index.html", icon: "chat" },
        { id: "knowledge", label: "知识库文档", href: "/knowledge.html", icon: "book" },
        { id: "tools", label: "工具上传", href: "/tools.html", icon: "box" },
        { id: "notes", label: "小记", href: "/notes.html", icon: "note" }
      ]
    },
    {
      title: "外场",
      items: [
        { id: "onsite", label: "外场助手", href: "/onsite.html", icon: "pin" },
        { id: "onsite-images", label: "镜像管理", href: "/onsite-images.html", icon: "layers" }
      ]
    },
    {
      title: "交付运维",
      items: [
        { id: "manuals", label: "配置手册", href: "/manuals.html", icon: "book" },
        { id: "designs", label: "方案设计", href: "/designs.html", icon: "book" },
        { id: "protocols", label: "协议速览", href: "/protocols.html", icon: "protocol" },
        { id: "version-management", label: "版本与项目管理", href: "/version-management.html", icon: "layers" },
        { id: "sim", label: "模拟工具", href: "/sim.html", icon: "flask", kids: "simNavKids" },
        { id: "puc-version", label: "PUC 版本巡检", href: "/puc-version.html", icon: "scan", elId: "navPucVersion" }
      ]
    },
    {
      title: "其它",
      items: [
        { id: "suggestions", label: "建议收集", href: "/suggestions.html", icon: "bulb" },
        { id: "settings", label: "设置", href: "/settings.html", icon: "sliders", elId: "navSettings", adminOnly: true },
        { id: "authorization", label: "授权管理", href: "/authorization.html?v=6", icon: "lock", elId: "navAuthorization", adminOnly: true },
        { id: "mcp-tokens", label: "MCP 配置", href: "/mcp-tokens.html", icon: "mcp", elId: "navMcpTokens" }
      ]
    }
  ];

  var MINI_KEY = "aibot_rail_mini";
  var USER_KEY = "aibot_shell_user";
  var PET_KEY = "aibot_pelican_hidden";
  var current = body.getAttribute("data-nav") || "";
  var currentLabel = "";

  function icon(name) {
    return '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + (ICONS[name] || "") + "</svg>";
  }

  function read(store, key) {
    try { return store.getItem(key); } catch (_) { return null; }
  }

  function write(store, key, value) {
    try { store.setItem(key, value); } catch (_) {}
  }

  function itemHtml(item) {
    var on = item.id === current;
    if (on) currentLabel = item.label;
    var link =
      '<a class="shell-item link' + (on ? " on" : "") + '" href="' + item.href + '"' +
      (item.elId ? ' id="' + item.elId + '"' : "") +
      (on ? ' aria-current="page"' : "") +
      (item.adminOnly ? ' style="display:none"' : "") +
      ' title="' + item.label + '"><span class="shell-item-row">' + icon(item.icon) +
      '<span class="lb">' + item.label + "</span></span></a>";
    if (!item.kids) return link;
    return (
      '<div class="shell-group rail-group" data-key="' + item.id + '">' +
      '<div class="shell-group-head rail-head">' + link +
      '<button type="button" class="shell-twist rail-twist" aria-expanded="false" aria-controls="' + item.kids + '" aria-label="展开或收起' + item.label + '子菜单">' + icon("chevron") + "</button></div>" +
      '<div class="shell-kids rail-kids" id="' + item.kids + '"></div></div>'
    );
  }

  var navHtml = NAV.map(function (section) {
    return (section.title ? '<div class="shell-section">' + section.title + "</div>" : "") + section.items.map(itemHtml).join("");
  }).join("");

  var nav = document.createElement("aside");
  nav.className = "shell-nav rail";
  nav.id = "shellNav";
  nav.setAttribute("aria-label", "功能导航");
  nav.innerHTML =
    '<div class="shell-head">' +
    '<a class="shell-brand brand" href="/" title="PUC AI Bot 工作台"><img src="/favicon.png" alt="" width="28" height="28" /><span>PUC AI Bot</span></a>' +
    '<button type="button" class="shell-fold" id="railFold" aria-controls="shellNav">' + icon("fold") + "</button></div>" +
    '<nav class="shell-scroll">' + navHtml + "</nav>" +
    '<div class="shell-foot">' +
    '<button type="button" class="shell-item shell-pet-toggle" id="shellPetToggle" aria-label="鹈鹕宠物" aria-controls="shellPet" aria-pressed="false">' +
    '<span class="shell-item-row">' + icon("bicycle") + '<span class="lb">鹈鹕宠物</span><span class="shell-pet-switch" aria-hidden="true"></span></span></button>' +
    '<div class="shell-user">' +
    '<span class="shell-avatar" id="shellAvatar" aria-hidden="true">·</span>' +
    '<span class="shell-user-text"><span class="shell-user-name" id="shellUserName">—</span><span class="shell-user-role" id="shellUserRole"></span></span>' +
    '<a class="shell-act link" href="#" id="navChangePwd" role="button" title="修改密码" aria-label="修改密码" style="display:none">' + icon("lock") + "</a>" +
    '<a class="shell-act link" href="#" id="navLogout" role="button" title="退出登录" aria-label="退出登录" style="display:none">' + icon("logout") + "</a>" +
    "</div>" +
    '<a class="shell-item link" href="/login.html" id="navLogin" title="登录" style="display:none"><span class="shell-item-row">' + icon("login") + '<span class="lb">登录</span></span></a>' +
    '<div class="shell-build" id="buildVer"></div>' +
    "</div>";

  var strip = document.createElement("header");
  strip.className = "shell-strip";
  strip.innerHTML =
    '<button type="button" class="shell-menu" id="shellMenu" aria-controls="shellNav" aria-expanded="false" aria-label="打开菜单">' + icon("menu") + "</button>" +
    '<img src="/favicon.png" alt="" width="26" height="26" />' +
    '<span class="shell-strip-title">' + (currentLabel || "PUC AI Bot") + "</span>";

  var scrim = document.createElement("div");
  scrim.className = "shell-scrim";

  var anchor = document.currentScript && document.currentScript.parentNode === body ? document.currentScript : body.firstChild;
  body.insertBefore(strip, anchor);
  body.insertBefore(nav, anchor);
  body.insertBefore(scrim, anchor);

  function byId(id) { return document.getElementById(id); }

  var petToggle = byId("shellPetToggle");
  var pet = document.createElement("div");
  pet.className = "shell-pet";
  pet.id = "shellPet";
  pet.hidden = true;
  pet.innerHTML =
    '<div class="shell-pet-visual" role="img" aria-label="骑车的鹈鹕">' +
    '<canvas id="workbenchPelicanCanvas" aria-hidden="true"></canvas>' +
    '<img class="shell-pet-poster" src="/images/workbench-pelican.webp?v=9" alt="" width="320" height="264" loading="lazy" />' +
    "</div>";
  var petLayout = window.matchMedia("(max-width: 900px)");
  var petSceneRequested = false;

  function placePet() {
    if (petLayout.matches) strip.appendChild(pet);
    else petToggle.before(pet);
  }

  function setPetVisible(visible) {
    pet.hidden = !visible;
    petToggle.setAttribute("aria-pressed", String(visible));
    petToggle.title = visible ? "隐藏鹈鹕宠物" : "显示鹈鹕宠物";
    if (visible && !petSceneRequested) {
      petSceneRequested = true;
      var script = document.createElement("script");
      script.src = "/js/pelican-scene.js?v=12";
      script.addEventListener("error", function () {
        petSceneRequested = false;
        script.remove();
      });
      document.head.appendChild(script);
    }
    document.dispatchEvent(new Event("pelican:pet-visibility"));
  }

  placePet();
  if (petLayout.addEventListener) petLayout.addEventListener("change", placePet);
  else petLayout.addListener(placePet);
  setPetVisible(read(localStorage, PET_KEY) !== "1");
  petToggle.addEventListener("click", function () {
    var visible = pet.hidden;
    write(localStorage, PET_KEY, visible ? "0" : "1");
    setPetVisible(visible);
  });
  window.addEventListener("storage", function (event) {
    if (event.key === PET_KEY || event.key === null) {
      setPetVisible(read(localStorage, PET_KEY) !== "1");
    }
  });
  window.addEventListener("pageshow", function (event) {
    if (event.persisted) setPetVisible(read(localStorage, PET_KEY) !== "1");
  });

  // author:AI_orion 页面里写 <span data-icon="chat"></span> 即可复用同一套图标
  function fillIcons(root) {
    Array.prototype.forEach.call((root || document).querySelectorAll("[data-icon]:empty"), function (el) {
      el.innerHTML = icon(el.getAttribute("data-icon"));
    });
  }
  window.AppShell = { icon: icon, fillIcons: fillIcons };
  document.addEventListener("DOMContentLoaded", function () { fillIcons(document); });

  // author:AI_orion 宽屏收起状态记在本机，各页共用
  var fold = byId("railFold");
  function applyMini(on) {
    body.classList.toggle("nav-mini", on);
    fold.title = on ? "展开菜单" : "收起菜单";
    fold.setAttribute("aria-label", fold.title);
    fold.setAttribute("aria-expanded", String(!on));
  }
  applyMini(read(localStorage, MINI_KEY) === "1");
  fold.addEventListener("click", function () {
    var on = !body.classList.contains("nav-mini");
    applyMini(on);
    write(localStorage, MINI_KEY, on ? "1" : "0");
    window.dispatchEvent(new Event("resize"));
  });

  // author:AI_orion 窄屏抽屉
  var menu = byId("shellMenu");
  function setDrawer(open) {
    body.classList.toggle("nav-open", open);
    menu.setAttribute("aria-expanded", String(open));
  }
  menu.addEventListener("click", function () { setDrawer(!body.classList.contains("nav-open")); });
  scrim.addEventListener("click", function () { setDrawer(false); });
  document.addEventListener("keydown", function (ev) {
    if (ev.key === "Escape" && body.classList.contains("nav-open")) setDrawer(false);
  });
  nav.addEventListener("click", function (ev) {
    var link = ev.target && ev.target.closest ? ev.target.closest("a[href]") : null;
    if (link && (link.getAttribute("href") || "#") !== "#") setDrawer(false);
  });

  // author:AI_orion 子菜单：当前页默认展开；其它页按上次选择，展开时才去取工具清单
  var simNavLoaded = false;
  function loadSimNav() {
    if (simNavLoaded || current === "sim") return;
    simNavLoaded = true;
    var box = document.getElementById("simNavKids");
    if (box && !box.childElementCount) {
      box.innerHTML = '<span class="link sub shell-kids-wait">正在加载…</span>';
    }
    var script = document.createElement("script");
    script.src = "/sim-nav.js";
    document.head.appendChild(script);
  }
  Array.prototype.forEach.call(nav.querySelectorAll(".shell-group"), function (group) {
    var key = group.getAttribute("data-key") || "";
    var twist = group.querySelector(".shell-twist");
    var saved = read(localStorage, "aibot-rail-open:" + key);
    function setOpen(open) {
      group.classList.toggle("open", open);
      twist.setAttribute("aria-expanded", String(open));
      if (open && key === "sim") loadSimNav();
    }
    setOpen(saved === "1" || (saved !== "0" && key === current));
    twist.addEventListener("click", function (ev) {
      ev.preventDefault();
      ev.stopPropagation();
      var kids = document.getElementById(twist.getAttribute("aria-controls") || "");
      var hasContent = !!(kids && kids.querySelector(".tag-node, a.tool-link, a.link"));
      var open = !group.classList.contains("open");
      // author:AI_orion 名单还没画出来时再点一次不能把它合上，否则要等加载完再点第二下才看得到
      if (!open && !hasContent) open = true;
      setOpen(open);
      write(localStorage, "aibot-rail-open:" + key, open ? "1" : "0");
    });
  });

  // author:AI_orion 用户区：先用上次的结果画出来，再向服务核对
  var loginLink = byId("navLogin");
  var logoutLink = byId("navLogout");
  var settingsLink = byId("navSettings");
  var authorizationLink = byId("navAuthorization");

  function paintUser(info) {
    if (!info) return;
    var name = info.name || (info.auth ? "未登录" : "本地模式");
    byId("shellUserName").textContent = name;
    byId("shellUserName").title = name;
    byId("shellUserRole").textContent = info.name ? (info.admin ? "超级管理员" : "普通用户") : (info.auth ? "" : "未开启登录");
    byId("shellAvatar").textContent = name.trim().charAt(0) || "·";
    logoutLink.style.display = info.auth && info.name ? "" : "none";
    loginLink.style.display = info.auth && !info.name ? "" : "none";
    if (settingsLink) settingsLink.style.display = !info.auth || info.admin ? "" : "none";
    authorizationLink.style.display = info.admin ? "" : "none";
  }

  try { paintUser(JSON.parse(read(sessionStorage, USER_KEY) || "null")); } catch (_) {}

  fetch("/api/auth/me", { credentials: "same-origin", cache: "no-store" })
    .then(function (resp) { return resp.json(); })
    .then(function (data) {
      var user = (data && data.user) || null;
      var info = {
        auth: !!(data && data.auth_enabled),
        name: user ? user.display_name || user.username || "" : "",
        admin: !!(user && user.is_admin)
      };
      write(sessionStorage, USER_KEY, JSON.stringify(info));
      paintUser(info);
    })
    .catch(function () {});

  logoutLink.addEventListener("click", function (ev) {
    ev.preventDefault();
    try { sessionStorage.removeItem(USER_KEY); } catch (_) {}
    // author:AI_orion 页面自带退出流程（如对话进行中先确认）时交给页面
    if (typeof window.logoutApp === "function") {
      window.logoutApp();
      return;
    }
    fetch("/api/auth/logout", { method: "POST", credentials: "same-origin" })
      .catch(function () {})
      .then(function () {
        write(sessionStorage, "aibot_auth_nav", "login");
        location.href = "/login.html";
      });
  });

  byId("navChangePwd").addEventListener("click", function (ev) {
    ev.preventDefault();
    if (typeof window.openChangePassword === "function") window.openChangePassword();
  });
})();
