// author:AI_orion 每个页面先核对会话：没有用户就回登录，并记下导航用的登录态
(function () {
  if (location.pathname !== "/login.html") {
    var style = document.createElement("style");
    style.textContent = [
      "#pageEnter{position:fixed;inset:0;z-index:var(--layer-dialog,100);display:flex;align-items:center;justify-content:center;gap:10px;padding:16px;background:var(--bg,#f2f4f5);color:var(--muted,#5a6a71);font:14px var(--font-ui,'Segoe UI','Microsoft YaHei',sans-serif)}",
      "#pageEnter .spin{width:18px;height:18px;flex:none;border:2px solid var(--line,#e0e5e7);border-top-color:var(--accent,#0b7d78);border-radius:50%;animation:page-enter-spin .8s linear infinite}",
      "@keyframes page-enter-spin{to{transform:rotate(360deg)}}",
      "@media(prefers-reduced-motion:reduce){#pageEnter .spin{animation:none}}"
    ].join("");
    document.documentElement.appendChild(style);
    var veil = document.createElement("div");
    veil.id = "pageEnter";
    veil.setAttribute("role", "status");
    veil.innerHTML = '<span class="spin"></span><span>正在打开页面</span>';
    document.documentElement.appendChild(veil);
    window.hidePageEnter = function () {
      var el = document.getElementById("pageEnter");
      if (el) el.remove();
    };
    window.addEventListener("load", function () {
      setTimeout(function () {
        if (!window.__pageEnterHeld) window.hidePageEnter();
      }, 200);
    });
    setTimeout(window.hidePageEnter, 8000);
  }
  if (location.pathname === "/login.html") return;
  function authBeat() {
    fetch("/api/auth/heartbeat", { method: "POST", credentials: "same-origin" })
      .then(function (r) { if (r.status === 401) location.replace("/login.html"); })
      .catch(function () {});
  }
  fetch("/api/auth/me", { credentials: "same-origin", cache: "no-store" })
    .then(function (r) { return r.json(); })
    .then(function (data) {
      var user = data && data.user;
      var mode = user ? "logout" : (data && data.auth_enabled === false ? "none" : "login");
      try { sessionStorage.setItem("aibot_auth_nav", mode); } catch (e) {}
      if (data && data.auth_enabled && !user) location.replace("/login.html");
      if (user) {
        authBeat();
        setInterval(authBeat, 60000);
      }
    })
    .catch(function () {});
})();
