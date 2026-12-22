// author:AI_orion 登录页：Jenkins 工号直登（自动建号），本地账号由超管在设置页创建

function $(id) {
  return document.getElementById(id);
}

const loginForm = $("loginForm");
const loginShell = loginForm.closest(".login-shell");
const submitButton = $("submitBtn");

function setSceneState(state) {
  if (loginShell.dataset.sceneState === state) return;
  loginShell.dataset.sceneState = state;
  document.dispatchEvent(new CustomEvent("login:scene", { detail: state }));
}

function updateSceneFocus(target) {
  if (submitButton.disabled) return;
  if (target === $("username")) {
    setSceneState("account");
  } else if (target === $("password") || target === loginForm.querySelector(".pw-toggle")) {
    setSceneState("password");
  } else {
    setSceneState("idle");
  }
}

function shouldShowArrival() {
  const canvas = $("pelicanScene");
  if (canvas.dataset.ready !== "true" || document.hidden
      || window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
    return false;
  }
  const bounds = document.querySelector(".login-visual").getBoundingClientRect();
  return bounds.top < window.innerHeight && bounds.bottom > 0;
}

function setMsg(text, ok) {
  const el = $("msg");
  el.textContent = text || "";
  el.className = "msg" + (ok === true ? " ok" : ok === false ? " err" : "");
}

function bindPasswordToggles() {
  document.querySelectorAll(".pw-toggle").forEach((btn) => {
    btn.addEventListener("click", () => {
      const id = btn.getAttribute("data-target");
      const input = $(id);
      if (!input) return;
      const show = input.type === "password";
      input.type = show ? "text" : "password";
      btn.textContent = show ? "隐藏" : "显示";
      btn.setAttribute("aria-label", show ? "隐藏密码" : "显示密码");
    });
  });
}

async function bootstrap() {
  try {
    const resp = await fetch("/api/auth/me", {
      credentials: "same-origin",
      cache: "no-store",
    });
    const data = await resp.json();
    if (data.user) {
      try {
        sessionStorage.setItem("aibot_auth_nav", "logout");
      } catch (_) {}
      location.href = "/";
      return;
    }
    if (data.jenkins_login) {
      const sub = $("loginSub");
      if (sub) sub.textContent = "用 Jenkins 工号与密码登录；仅 orion 可用本地超管口令。";
      const user = $("username");
      if (user) user.placeholder = "Jenkins 工号";
      const hint = $("loginHint");
      if (hint) hint.textContent = "首次用 Jenkins 账号登录会自动开通。已关闭本地建号。";
    }
    const gateOff = $("gateOff");
    if (data.auth_enabled === false && gateOff) {
      gateOff.style.display = "block";
      setMsg("未配置 PostgreSQL，账号门禁未启用。", true);
    }
  } catch (_) {}
}

async function submit(event) {
  event.preventDefault();
  if (submitButton.disabled) return;
  const username = ($("username").value || "").trim();
  const password = $("password").value || "";
  if (!username || !password) {
    setMsg("请填写账号和密码", false);
    setSceneState("error");
    return;
  }
  submitButton.disabled = true;
  setMsg("登录中…");
  setSceneState("submitting");
  try {
    const resp = await fetch("/api/auth/login", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username, password }),
    });
    const data = await resp.json();
    if (!resp.ok) {
      const detail =
        typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail || data);
      throw new Error(detail);
    }
  } catch (e) {
    submitButton.disabled = false;
    setMsg(e.message || String(e), false);
    setSceneState("error");
    return;
  }
  setMsg("成功，正在进入…", true);
  setSceneState("success");
  try {
    sessionStorage.setItem("aibot_auth_nav", "logout");
  } catch (_) {}
  if (shouldShowArrival()) await new Promise((resolve) => setTimeout(resolve, 320));
  location.href = "/";
}

loginForm.addEventListener("submit", submit);
loginForm.addEventListener("focusin", (event) => updateSceneFocus(event.target));
loginForm.addEventListener("focusout", (event) => {
  if (!loginForm.contains(event.relatedTarget)) updateSceneFocus(null);
});
loginForm.addEventListener("input", (event) => updateSceneFocus(event.target));
window.addEventListener("pageshow", (event) => {
  if (!event.persisted) return;
  submitButton.disabled = false;
  updateSceneFocus(document.activeElement);
  setMsg("");
  bootstrap();
});
bindPasswordToggles();
bootstrap();
