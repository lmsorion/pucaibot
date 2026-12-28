"""Internal bridge from the public MCP server to pucaibot native tool execution."""
from __future__ import annotations

import json
import logging
import os
from typing import Any
from urllib.parse import quote

import httpx

_log = logging.getLogger("pucaibot.mcp.backend")


def _header_value(value: Any) -> str:
    text = "" if value is None else str(value)
    if text.isascii() and all(32 <= ord(ch) <= 126 for ch in text):
        return text
    return quote(text, safe="")

WHOAMI_TOOL = {
    "name": "pucaibot_whoami",
    "description": "返回当前 MCP Token 绑定的 PUC AI Bot 用户身份与角色信息，用于快速验证 MCP 连接和鉴权。",
    "default_allow": True,
    "inputSchema": {"type": "object", "properties": {}, "required": []},
}

DEFAULT_READONLY_TOOLS = frozenset({
    "pucaibot_whoami",
    "knowledge_search",
    "protocols_search",
    "notes_list",
    "sim_list_tools",
    "sim_list_sessions",
    "sim_start_session",
    "sim_stop_session",
    "sim_inspect_tools",
    "sim_call_tool",
})


class ToolBackend:
    """Bridge from mcp-control-server to native-tools internal HTTP service."""

    def __init__(self, base_url: str | None = None) -> None:
        self.base_url = (base_url if base_url is not None else os.getenv("PUCAIBOT_TOOL_BACKEND_URL", "")).rstrip("/")
        self.timeout = float(os.getenv("PUCAIBOT_TOOL_BACKEND_TIMEOUT", "60"))
        self.shared_secret = os.getenv("PUCAIBOT_TOOL_BACKEND_SECRET", "")

    def _headers(self, identity: dict[str, Any]) -> dict[str, str]:
        return {
            "X-Pucaibot-Internal-Secret": _header_value(self.shared_secret),
            "X-Pucaibot-User-ID": _header_value(identity["user_id"]),
            "X-Pucaibot-Username": _header_value(identity.get("username") or identity["user_id"]),
            "X-Pucaibot-Display-Name": _header_value(
                identity.get("display_name") or identity.get("username") or identity["user_id"]
            ),
            "X-Pucaibot-Role": _header_value(identity.get("role", "user")),
        }

    def tools(self, identity: dict[str, Any], *, include_sim: bool = True) -> dict[str, Any]:
        items: list[dict[str, Any]] = [{**WHOAMI_TOOL, "source": "platform", "category": "platform", "server": "native"}]
        active_sim_sessions: list[dict[str, Any]] = []
        if self.base_url:
            try:
                response = httpx.get(
                    self.base_url + "/internal/tools",
                    params={"include_sim": "true" if include_sim else "false"},
                    headers=self._headers(identity),
                    timeout=min(self.timeout, 10.0),
                )
                response.raise_for_status()
                data = response.json()
                raw_items = data.get("items") or data.get("tools") or []
                active_sim_sessions = data.get("active_sim_sessions") or []
                seen = {WHOAMI_TOOL["name"]}
                for item in raw_items:
                    if not isinstance(item, dict):
                        continue
                    name = str(item.get("name") or "").strip()
                    if not name or name in seen:
                        continue
                    seen.add(name)
                    entry: dict[str, Any] = {
                        "name": name,
                        "description": str(item.get("description") or ""),
                        "inputSchema": item.get("inputSchema") or item.get("parameters") or {"type": "object", "properties": {}},
                        "default_allow": bool(item.get("default_allow", name in DEFAULT_READONLY_TOOLS)),
                        "server": str(item.get("server") or "native"),
                        "source": str(item.get("source") or "platform"),
                        "category": str(item.get("category") or ("sim_control" if name.startswith("sim_") else "platform")),
                    }
                    if item.get("sim_tool_id"):
                        entry["sim_tool_id"] = str(item["sim_tool_id"])
                        entry["sim_tool_name"] = str(item.get("sim_tool_name") or item["sim_tool_id"])
                        entry["sim_session_id"] = str(item.get("sim_session_id") or "")
                        entry["sim_session_ids"] = list(item.get("sim_session_ids") or [])
                    items.append(entry)
            except Exception as exc:
                _log.warning("native-tools /internal/tools fetch failed: %s", exc)
        return {"items": items, "tools": items, "active_sim_sessions": active_sim_sessions}

    def is_default_allowed(self, tool_name: str, tools_list: list[dict[str, Any]] | None = None) -> bool:
        if tool_name in DEFAULT_READONLY_TOOLS:
            return True
        for item in tools_list or []:
            if item.get("name") == tool_name and item.get("default_allow"):
                return True
        return False

    def call(
        self,
        identity: dict[str, Any],
        name: str,
        arguments: dict[str, Any],
        server: str = "",
        timeout_seconds: float = 45,
    ) -> dict[str, Any]:
        if name == WHOAMI_TOOL["name"]:
            info = {
                "user_id": identity["user_id"],
                "username": identity.get("username") or identity["user_id"],
                "display_name": identity.get("display_name") or identity.get("username") or identity["user_id"],
                "role": identity.get("role", "user"),
                "token_name": identity.get("name", ""),
                "service": "pucaibot-mcp-server",
            }
            return {
                "ok": True,
                "content": [{"type": "text", "text": json.dumps(info, ensure_ascii=False, indent=2)}],
                "structuredContent": info,
                "isError": False,
            }
        if not self.base_url:
            return {"ok": False, "error": "PUCAIBOT_TOOL_BACKEND_URL 未配置，无法调用工具"}
        try:
            response = httpx.post(
                self.base_url + "/internal/tools/call",
                headers=self._headers(identity),
                json={
                    "name": name,
                    "arguments": arguments,
                    "server": server,
                    "user_id": str(identity["user_id"]),
                },
                timeout=min(max(timeout_seconds, 1), 300),
            )
            if response.status_code >= 400:
                try:
                    detail = response.json().get("detail") or response.text[:300]
                except Exception:
                    detail = response.text[:300]
                return {"ok": False, "error": f"工具执行失败（HTTP {response.status_code}）：{detail}"}
            return response.json()
        except httpx.TimeoutException:
            return {"ok": False, "error": "工具执行超时"}
        except Exception as exc:
            return {"ok": False, "error": f"工具服务调用失败：{exc}"}
