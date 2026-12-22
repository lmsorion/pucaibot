// author:AI_orion 从 /api/version 读取构建号，便于对比 FTP/本机是否同步成功

function formatBuildTimestamp(v) {
  if (v.built_at) return v.built_at;
  const id = String(v.build_id || "");
  if (id.length === 15 && id[8] === "-") {
    const y = id.slice(0, 4);
    const mo = id.slice(4, 6);
    const d = id.slice(6, 8);
    const h = id.slice(9, 11);
    const mi = id.slice(11, 13);
    const s = id.slice(13, 15);
    return `${y}-${mo}-${d} ${h}:${mi}:${s}`;
  }
  return id || "—";
}

async function loadBuildVersion() {
  const badge = document.getElementById("buildVer");
  const banner = document.getElementById("banner");
  try {
    const resp = await fetch("/api/version", { cache: "no-store" });
    if (!resp.ok) throw new Error(resp.statusText);
    const v = await resp.json();
    const ts = formatBuildTimestamp(v);
    const label = v.label || `Build ${ts} · v${v.app_version}`;
    if (badge) {
      badge.textContent = label;
      badge.title = `build_id=${v.build_id || "—"} · UI ${v.ui_revision || "—"} · 打包时间 ${ts}`;
    }
    if (banner && v.build_id) {
      const prefix = `[${ts}] `;
      if (!banner.textContent.startsWith("[")) {
        banner.textContent = prefix + banner.textContent;
      }
    }
    document.querySelectorAll("[data-build-ver]").forEach((el) => {
      el.textContent = ts;
    });
    return v;
  } catch (e) {
    if (badge) badge.textContent = "Build 未知（服务未就绪）";
    if (banner) banner.textContent = "[Build 未知] " + (banner.textContent || "");
    return null;
  }
}

document.addEventListener("DOMContentLoaded", () => {
  loadBuildVersion();
});
