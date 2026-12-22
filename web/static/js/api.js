const TOKEN_KEY = "pucaibot.token";

export function token() { return localStorage.getItem(TOKEN_KEY) || ""; }

export async function apiFetch(url, opts = {}) {
  const headers = new Headers(opts.headers || {});
  if (token()) headers.set("Authorization", "Bearer " + token());
  if (opts.json) {
    headers.set("Content-Type", "application/json");
    opts.body = JSON.stringify(opts.json);
  }
  const response = await fetch(url, { ...opts, headers });
  if (response.status === 401) {
    localStorage.removeItem(TOKEN_KEY);
    location.href = "/login.html";
    throw new Error("未登录");
  }
  const text = await response.text();
  const data = text ? JSON.parse(text) : {};
  if (!response.ok) throw new Error(data.error?.message || response.statusText);
  return data;
}

export async function login(username, password) {
  const data = await apiFetch("/api/v1/auth/login", { method: "POST", json: { username, password } });
  localStorage.setItem(TOKEN_KEY, data.token);
  return data;
}
