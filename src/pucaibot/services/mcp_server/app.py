"""Public MCP Server (/mcp) and MCP Control Plane API (/api/mcp/*, /api/admin/mcp/*)."""
from __future__ import annotations

import asyncio
import json
import os
import secrets
import threading
from datetime import datetime
from typing import Any

import grpc
from fastapi import FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from pucaibot.common.rpc import channel
from pucaibot.pb.iam.v1 import iam_pb2, iam_pb2_grpc

from .backend import ToolBackend
from .client_probe import parse_mcp_json_import, probe_mcp_server
from .store import Store

app = FastAPI(title="pucaibot-mcp-server", version="2.1.0")
store = Store()
backend = ToolBackend()
_SSE_LOCK = threading.Lock()
_SSE_SUBSCRIBERS: dict[str, set[tuple[asyncio.AbstractEventLoop, asyncio.Queue[dict[str, Any]]]]] = {}
_SSE_INITIAL_SYNC_DELAY = float(os.getenv("MCP_SSE_INITIAL_SYNC_DELAY", "0.35"))
_SSE_KEEPALIVE_INTERVAL = float(os.getenv("MCP_SSE_KEEPALIVE_INTERVAL", "15.0"))
_TOOLS_LIST_CHANGED_NOTIF = {"jsonrpc": "2.0", "method": "notifications/tools/list_changed"}


def _notify_tools_list_changed(user_id: str) -> int:
    """Broadcast MCP notifications/tools/list_changed to active SSE streams of this user."""
    uid = str(user_id or "").strip()
    if not uid:
        return 0
    with _SSE_LOCK:
        subs = list(_SSE_SUBSCRIBERS.get(uid) or ())
    if not subs:
        return 0
    sent = 0
    for loop, q in subs:
        try:
            loop.call_soon_threadsafe(q.put_nowait, _TOOLS_LIST_CHANGED_NOTIF)
            sent += 1
        except Exception:
            pass
    return sent


def _visible_tools_for_identity(r: dict[str, Any]) -> list[dict[str, Any]]:
    """Compute the exact tools list currently visible to this user via /mcp."""
    prefs = store.get_user_prefs(r["user_id"])
    auto_mount = bool(prefs.get("auto_mount_sim_tools", True))
    disabled_sims = set(prefs.get("disabled_sim_tools") or [])
    disabled_funcs = set(prefs.get("disabled_functions") or [])
    result = backend.tools(r, include_sim=auto_mount)
    raw_items = result.get("items") or result.get("tools") or []
    perm_map = store.permissions_map(r["user_id"])
    visible: list[dict[str, Any]] = []
    for x in raw_items:
        name = x["name"]
        if name in disabled_funcs:
            continue
        if x.get("source") == "sim":
            if not auto_mount or str(x.get("sim_tool_id") or "") in disabled_sims:
                continue
        if not store.resolve_permission(
            perm_map,
            name,
            role=r["role"],
            default_allow=backend.is_default_allowed(name, raw_items),
        ):
            continue
        visible.append({
            "name": name,
            "description": x.get("description", ""),
            "inputSchema": x.get("inputSchema") or x.get("parameters") or {"type": "object", "properties": {}},
        })
    return visible


def _visible_tools_signature(r: dict[str, Any]) -> tuple[str, ...] | None:
    try:
        return tuple(t["name"] for t in _visible_tools_for_identity(r))
    except Exception:
        return None


class UserMcpConfigIn(BaseModel):
    auto_mount_sim_tools: bool | None = None
    disabled_sim_tools: list[str] | None = None
    disabled_functions: list[str] | None = None


class NotifyToolsChangedIn(BaseModel):
    user_id: str = Field(min_length=1, max_length=128)

_SUPPORTED_PROTOCOLS = {"2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"}
_DEFAULT_PROTOCOL = "2025-03-26"
_NO_STORE = {"Cache-Control": "no-store, private", "Pragma": "no-cache"}
_CORS_HEADERS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Headers": "Content-Type, Authorization, X-API-Key, Mcp-Session-Id, Accept, MCP-Protocol-Version",
    "Access-Control-Allow-Methods": "GET, POST, DELETE, OPTIONS",
    "Access-Control-Expose-Headers": "Mcp-Session-Id, MCP-Protocol-Version",
}


class TokenIn(BaseModel):
    name: str = Field(default="Cursor / IDE", min_length=1, max_length=128)
    expires_at: datetime | None = None
    rotate_existing: bool = False


class AdminTokenIn(BaseModel):
    username: str | None = None
    display_name: str | None = None
    role: str = "user"
    name: str = Field(default="管理员签发 Token", min_length=1, max_length=128)
    expires_at: datetime | None = None
    rotate_existing: bool = False


class PermissionIn(BaseModel):
    permissions: list[dict[str, Any]]


class ClientServerIn(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    transport: str = "http"
    url: str = Field(min_length=1, max_length=2048)
    headers: dict[str, str] | None = None
    remove_headers: list[str] | None = None
    enabled: bool = True
    description: str = ""
    test_after_save: bool = False


class ClientToggleIn(BaseModel):
    enabled: bool


class ClientImportIn(BaseModel):
    raw_json: Any


class RevealHeaderIn(BaseModel):
    key: str = Field(min_length=1, max_length=128)


@app.on_event("startup")
def startup() -> None:
    try:
        store.init()
    except Exception:
        pass


def _client_ip(request: Request) -> str | None:
    forwarded = request.headers.get("x-forwarded-for") or request.headers.get("x-real-ip") or ""
    if forwarded:
        return forwarded.split(",")[0].strip()[:64] or None
    return request.client.host if request.client else None


def mcp_url_for(request: Request) -> str:
    explicit = os.getenv("MCP_PUBLIC_URL", "").strip()
    if explicit:
        return explicit.rstrip("/")
    proto = (request.headers.get("x-forwarded-proto") or request.url.scheme or "http").split(",")[0].strip()
    host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or "").split(",")[0].strip()
    if not host:
        host = os.getenv("PUBLIC_HOST", "127.0.0.1")
    return f"{proto}://{host}/mcp"


def build_mcp_json(mcp_url: str, token: str | None = None) -> dict[str, Any]:
    secret_value = token or "<YOUR_MCP_TOKEN>"
    return {
        "mcpServers": {
            "pucaibot": {
                "url": mcp_url,
                "headers": {
                    "Authorization": f"Bearer {secret_value}",
                },
            }
        }
    }


def _extract_bearer(authorization: str | None, api_key: str | None = None) -> str:
    if authorization:
        low = authorization.lower()
        if low.startswith("bearer "):
            return authorization[7:].strip()
        if authorization.strip().startswith("puc_mcp_"):
            return authorization.strip()
    if api_key and api_key.strip():
        return api_key.strip()
    return ""


def token_identity(request: Request, authorization: str | None, api_key: str | None = None) -> dict[str, Any]:
    raw = _extract_bearer(authorization, api_key)
    if not raw:
        raise HTTPException(
            401,
            "缺少有效的 Bearer MCP Token",
            headers={"WWW-Authenticate": "Bearer", **_CORS_HEADERS},
        )
    row = store.verify(raw, _client_ip(request))
    if not row:
        raise HTTPException(
            401,
            "MCP Token 无效、已过期或已吊销",
            headers={"WWW-Authenticate": "Bearer", **_CORS_HEADERS},
        )
    request.state.identity = row
    return row


def web_identity(request: Request) -> dict[str, Any]:
    if request.method in {"POST", "PUT", "PATCH", "DELETE"} and request.headers.get("x-pucaibot-action") != "manage-mcp":
        raise HTTPException(403, "MCP 管理写操作缺少安全校验头")
    header = request.headers.get("authorization", "")
    token = header[7:].strip() if header.lower().startswith("bearer ") else request.cookies.get("aibot_session", "")
    if not token:
        raise HTTPException(401, "请先登录 PUC AI Bot")
    try:
        user = iam_pb2_grpc.IamStub(channel("iam")).Introspect(iam_pb2.TokenRequest(token=token), timeout=5)
    except grpc.RpcError as exc:
        if exc.code() in {
            grpc.StatusCode.UNAUTHENTICATED,
            grpc.StatusCode.PERMISSION_DENIED,
            grpc.StatusCode.NOT_FOUND,
        }:
            raise HTTPException(401, "登录会话已失效，请重新登录") from exc
        raise HTTPException(503, "认证服务暂不可用，请稍后重试") from exc
    if not user.id:
        raise HTTPException(401, "请先登录 PUC AI Bot")
    return {
        "user_id": user.id,
        "username": user.username or user.id,
        "display_name": getattr(user, "display_name", "") or user.username or user.id,
        "role": user.role or "user",
    }


def require_admin(row: dict[str, Any]) -> None:
    if row.get("role") != "admin":
        raise HTTPException(403, "该操作仅限管理员执行")


def audit(
    request: Request,
    row: dict[str, Any],
    operation: str,
    result: str = "ok",
    tool: str | None = None,
    error: str | None = None,
) -> None:
    try:
        store.audit(
            user_id=row.get("user_id"),
            username=row.get("username"),
            token_id=row.get("id"),
            operation=operation,
            tool_name=tool,
            result=result,
            client_ip=_client_ip(request),
            error_code=error,
        )
    except Exception:
        pass


# ---------- Health ----------

@app.get("/healthz")
def health() -> dict[str, Any]:
    return {"ok": True, "service": "pucaibot-mcp-server"}


@app.get("/readyz")
def ready() -> dict[str, Any]:
    try:
        if not store._initialized_targets:
            store.init()
        return {"ok": True}
    except Exception as exc:
        raise HTTPException(503, f"数据库暂不可用：{exc}") from exc


def _build_tools_view(
    r: dict[str, Any],
    raw_tools: list[dict[str, Any]],
    perm_map: dict[str, bool],
    prefs: dict[str, Any],
) -> list[dict[str, Any]]:
    auto_mount = bool(prefs.get("auto_mount_sim_tools", True))
    disabled_sims = set(prefs.get("disabled_sim_tools") or [])
    disabled_funcs = set(prefs.get("disabled_functions") or [])
    view: list[dict[str, Any]] = []
    for t in raw_tools:
        name = t["name"]
        source = str(t.get("source") or "platform")
        sim_tid = str(t.get("sim_tool_id") or "")
        admin_allowed = store.resolve_permission(
            perm_map,
            name,
            role=r["role"],
            default_allow=backend.is_default_allowed(name, raw_tools),
        )
        if source == "sim":
            sim_enabled = auto_mount and (sim_tid not in disabled_sims)
            user_enabled = sim_enabled and (name not in disabled_funcs)
        else:
            sim_enabled = True
            user_enabled = name not in disabled_funcs
        entry: dict[str, Any] = {
            "name": name,
            "description": t.get("description", ""),
            "inputSchema": t.get("inputSchema") or t.get("parameters") or {},
            "source": source,
            "category": str(t.get("category") or ("sim" if source == "sim" else "platform")),
            "server": str(t.get("server") or "native"),
            "default_allow": backend.is_default_allowed(name, raw_tools),
            "admin_allowed": admin_allowed,
            "user_enabled": user_enabled,
            "sim_enabled": sim_enabled,
            "allowed": bool(admin_allowed and user_enabled),
        }
        if sim_tid:
            entry["sim_tool_id"] = sim_tid
            entry["sim_tool_name"] = str(t.get("sim_tool_name") or sim_tid)
            entry["sim_session_id"] = str(t.get("sim_session_id") or "")
            entry["sim_session_ids"] = list(t.get("sim_session_ids") or [])
        view.append(entry)
    return view


@app.post("/internal/notify/tools-changed")
def internal_notify_tools_changed(
    body: NotifyToolsChangedIn,
    x_pucaibot_internal_secret: str | None = Header(default=None),
):
    expected = backend.shared_secret
    if expected and (x_pucaibot_internal_secret or "") != expected:
        raise HTTPException(403, "invalid internal secret")
    delivered = _notify_tools_list_changed(body.user_id)
    return {"ok": True, "delivered": delivered}


# ---------- Personal MCP-Server Profile & Tokens ----------

@app.get("/api/mcp/me")
def me(request: Request):
    r = web_identity(request)
    url = mcp_url_for(request)
    tools_payload = backend.tools(r, include_sim=True)
    raw_tools = tools_payload.get("items") or tools_payload.get("tools") or []
    active_sim_sessions = tools_payload.get("active_sim_sessions") or []
    snap = store.me_snapshot(r["user_id"], is_admin=(r["role"] == "admin"))
    perm_map = snap["perm_map"]
    prefs = snap["prefs"]
    tools_view = _build_tools_view(r, raw_tools, perm_map, prefs)
    my_tokens = snap["my_tokens"]
    my_active = [t for t in my_tokens if t["effective_status"] == "active"]
    enabled_tools_count = sum(1 for t in tools_view if t["allowed"])
    sim_tools_count = sum(1 for t in tools_view if t["source"] == "sim" and t["allowed"])
    payload: dict[str, Any] = {
        "user_id": r["user_id"],
        "username": r["username"],
        "display_name": r["display_name"],
        "role": r["role"],
        "mcp_enabled": True,
        "protocol": "Streamable HTTP",
        "mcp_url": url,
        "my_active_token_count": len(my_active),
        "my_recoverable_token_count": sum(1 for t in my_active if t["recoverable"]),
        "prefs": prefs,
        "active_sim_sessions": active_sim_sessions,
        "tools": tools_view,
        "tools_count": enabled_tools_count,
        "total_tools_count": len(tools_view),
        "sim_tools_count": sim_tools_count,
        "mcp_json_template": build_mcp_json(url, None),
    }
    if r["role"] == "admin":
        payload["total_active_token_count"] = snap["total_active"] or 0
    return JSONResponse(payload, headers=_NO_STORE)


@app.get("/api/mcp/me/config")
def get_my_mcp_config(request: Request):
    r = web_identity(request)
    prefs = store.get_user_prefs(r["user_id"])
    perm_map = store.permissions_map(r["user_id"])
    tools_payload = backend.tools(r, include_sim=True)
    raw_tools = tools_payload.get("items") or []
    active_sim_sessions = tools_payload.get("active_sim_sessions") or []
    tools_view = _build_tools_view(r, raw_tools, perm_map, prefs)
    return JSONResponse(
        {
            "ok": True,
            "prefs": prefs,
            "active_sim_sessions": active_sim_sessions,
            "tools": tools_view,
            "tools_count": sum(1 for t in tools_view if t["allowed"]),
            "sim_tools_count": sum(1 for t in tools_view if t["source"] == "sim" and t["allowed"]),
        },
        headers=_NO_STORE,
    )


@app.put("/api/mcp/me/config")
def update_my_mcp_config(request: Request, body: UserMcpConfigIn):
    r = web_identity(request)
    prefs = store.set_user_prefs(
        r["user_id"],
        auto_mount_sim_tools=body.auto_mount_sim_tools,
        disabled_sim_tools=body.disabled_sim_tools,
        disabled_functions=body.disabled_functions,
    )
    delivered = _notify_tools_list_changed(r["user_id"])
    audit(request, r, "mcp.config.update")
    perm_map = store.permissions_map(r["user_id"])
    tools_payload = backend.tools(r, include_sim=True)
    raw_tools = tools_payload.get("items") or []
    active_sim_sessions = tools_payload.get("active_sim_sessions") or []
    tools_view = _build_tools_view(r, raw_tools, perm_map, prefs)
    return JSONResponse(
        {
            "ok": True,
            "prefs": prefs,
            "active_sim_sessions": active_sim_sessions,
            "tools": tools_view,
            "tools_count": sum(1 for t in tools_view if t["allowed"]),
            "sim_tools_count": sum(1 for t in tools_view if t["source"] == "sim" and t["allowed"]),
            "notified_clients": delivered,
        },
        headers=_NO_STORE,
    )


@app.get("/api/mcp/me/tools")
def my_tools(request: Request):
    r = web_identity(request)
    prefs = store.get_user_prefs(r["user_id"])
    tools_payload = backend.tools(r, include_sim=True)
    raw_tools = tools_payload.get("items") or []
    perm_map = store.permissions_map(r["user_id"])
    items = _build_tools_view(r, raw_tools, perm_map, prefs)
    return JSONResponse(
        {
            "items": items,
            "prefs": prefs,
            "active_sim_sessions": tools_payload.get("active_sim_sessions") or [],
        },
        headers=_NO_STORE,
    )


@app.get("/api/mcp/me/tokens")
def my_tokens(request: Request):
    r = web_identity(request)
    return JSONResponse({"items": store.list_tokens(r["user_id"])}, headers=_NO_STORE)


@app.post("/api/mcp/me/tokens")
def create_token(request: Request, body: TokenIn):
    r = web_identity(request)
    try:
        result = store.create_token(r, body.name, body.expires_at, rotate_existing=body.rotate_existing)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    url = mcp_url_for(request)
    result["mcp_url"] = url
    result["mcp_json"] = build_mcp_json(url, result["token"])
    audit(request, {**r, "id": result["id"]}, "token.create")
    return JSONResponse(result, headers=_NO_STORE)


@app.post("/api/mcp/me/tokens/reveal")
def reveal_latest_token(request: Request):
    r = web_identity(request)
    found = store.reveal_token(r["user_id"])
    if not found:
        raise HTTPException(404, "当前账号暂无可找回的有效 MCP Token，请先点击「签发我的 Token」")
    url = mcp_url_for(request)
    found["mcp_url"] = url
    found["mcp_json"] = build_mcp_json(url, found["token"])
    audit(request, {**r, "id": found["id"]}, "token.reveal")
    return JSONResponse(found, headers=_NO_STORE)


@app.post("/api/mcp/me/tokens/{token_id}/reveal")
def reveal_specific_token(request: Request, token_id: str):
    r = web_identity(request)
    found = store.reveal_token(r["user_id"], token_id=token_id)
    if not found:
        raise HTTPException(404, "该 Token 不存在、已失效或不支持明文找回")
    url = mcp_url_for(request)
    found["mcp_url"] = url
    found["mcp_json"] = build_mcp_json(url, found["token"])
    audit(request, {**r, "id": found["id"]}, "token.reveal")
    return JSONResponse(found, headers=_NO_STORE)


@app.post("/api/mcp/me/tokens/revoke-all")
def revoke_all_my_tokens(request: Request):
    r = web_identity(request)
    count = store.revoke_all_for_user(r["user_id"], r["user_id"])
    audit(request, r, "token.revoke_all", "ok" if count else "noop")
    return JSONResponse({"ok": True, "revoked": count}, headers=_NO_STORE)


@app.delete("/api/mcp/me/tokens/{token_id}")
def revoke_token(request: Request, token_id: str):
    r = web_identity(request)
    ok = store.revoke(token_id, r["user_id"], r["user_id"])
    audit(request, {**r, "id": token_id}, "token.revoke", "ok" if ok else "missing")
    return JSONResponse({"ok": ok}, headers=_NO_STORE)


@app.delete("/api/mcp/me/tokens/{token_id}/record")
def delete_my_token_record(request: Request, token_id: str):
    r = web_identity(request)
    try:
        ok = store.delete_token(token_id, owner=r["user_id"])
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    audit(request, {**r, "id": token_id}, "token.delete", "ok" if ok else "missing")
    return JSONResponse({"ok": ok}, headers=_NO_STORE)


@app.get("/api/mcp/me/permissions")
def my_permissions(request: Request):
    r = web_identity(request)
    return JSONResponse({"items": store.permissions(r["user_id"])}, headers=_NO_STORE)


@app.get("/api/mcp/me/audit-logs")
def my_audits(request: Request, limit: int = 100):
    r = web_identity(request)
    return JSONResponse({"items": store.audits(r["user_id"], limit)}, headers=_NO_STORE)


# ---------- Personal MCP-Client Configurations ----------

@app.get("/api/mcp/me/clients")
def list_my_clients(request: Request):
    r = web_identity(request)
    return JSONResponse({"items": store.list_client_servers(r["user_id"])}, headers=_NO_STORE)


@app.get("/api/mcp/me/clients/export")
def export_my_clients(request: Request, include_secrets: bool = False):
    r = web_identity(request)
    data = store.export_client_mcp_json(r["user_id"], include_secrets=include_secrets)
    return JSONResponse({"mcp_json": data}, headers=_NO_STORE)


@app.post("/api/mcp/me/clients")
async def create_my_client(request: Request, body: ClientServerIn):
    r = web_identity(request)
    try:
        saved = store.upsert_client_server(r, body.model_dump())
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    audit(request, r, "client.upsert", tool=saved["name"])
    probe_result = None
    if body.test_after_save and saved["enabled"]:
        secret_cfg = store.get_client_server_secret(r["user_id"], saved["id"])
        if secret_cfg:
            probe_result = await run_in_threadpool(
                probe_mcp_server, secret_cfg["url"], secret_cfg["transport"], secret_cfg["headers"]
            )
            saved = store.save_client_probe(
                r["user_id"],
                saved["id"],
                ok=bool(probe_result.get("ok")),
                error=str(probe_result.get("error") or ""),
                tools=probe_result.get("tools") or [],
            ) or saved
    return JSONResponse({"item": saved, "probe": probe_result}, headers=_NO_STORE)


@app.put("/api/mcp/me/clients/{server_id}")
async def update_my_client(request: Request, server_id: str, body: ClientServerIn):
    r = web_identity(request)
    try:
        saved = store.upsert_client_server(r, body.model_dump(), server_id=server_id)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    audit(request, r, "client.upsert", tool=saved["name"])
    probe_result = None
    if body.test_after_save and saved["enabled"]:
        secret_cfg = store.get_client_server_secret(r["user_id"], saved["id"])
        if secret_cfg:
            probe_result = await run_in_threadpool(
                probe_mcp_server, secret_cfg["url"], secret_cfg["transport"], secret_cfg["headers"]
            )
            saved = store.save_client_probe(
                r["user_id"],
                saved["id"],
                ok=bool(probe_result.get("ok")),
                error=str(probe_result.get("error") or ""),
                tools=probe_result.get("tools") or [],
            ) or saved
    return JSONResponse({"item": saved, "probe": probe_result}, headers=_NO_STORE)


@app.post("/api/mcp/me/clients/import")
def import_my_clients(request: Request, body: ClientImportIn):
    r = web_identity(request)
    try:
        entries = parse_mcp_json_import(body.raw_json)
        imported = [store.upsert_client_server(r, entry) for entry in entries]
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    audit(request, r, "client.import", tool=",".join(item["name"] for item in imported))
    return JSONResponse({"items": imported, "count": len(imported)}, headers=_NO_STORE)


@app.post("/api/mcp/me/clients/{server_id}/toggle")
def toggle_my_client(request: Request, server_id: str, body: ClientToggleIn):
    r = web_identity(request)
    updated = store.toggle_client_server(r["user_id"], server_id, body.enabled)
    if not updated:
        raise HTTPException(404, "未找到对应的个人 MCP Server")
    audit(request, r, "client.toggle", tool=updated["name"])
    return JSONResponse({"item": updated}, headers=_NO_STORE)


@app.post("/api/mcp/me/clients/{server_id}/test")
async def test_my_client(request: Request, server_id: str):
    r = web_identity(request)
    secret_cfg = store.get_client_server_secret(r["user_id"], server_id)
    if not secret_cfg:
        raise HTTPException(404, "未找到对应的个人 MCP Server")
    probe = await run_in_threadpool(
        probe_mcp_server,
        secret_cfg["url"],
        secret_cfg["transport"],
        secret_cfg["headers"],
    )
    updated = store.save_client_probe(
        r["user_id"],
        server_id,
        ok=bool(probe.get("ok")),
        error=str(probe.get("error") or ""),
        tools=probe.get("tools") or [],
    )
    audit(
        request,
        r,
        "client.test",
        "ok" if probe.get("ok") else "error",
        tool=secret_cfg["name"],
        error=None if probe.get("ok") else "probe_failed",
    )
    return JSONResponse({"item": updated, "probe": probe}, headers=_NO_STORE)


@app.post("/api/mcp/me/clients/{server_id}/reveal-header")
def reveal_my_client_header(request: Request, server_id: str, body: RevealHeaderIn):
    r = web_identity(request)
    value = store.reveal_client_header(r["user_id"], server_id, body.key)
    if value is None:
        raise HTTPException(404, "未找到已保存的 Header 字段")
    audit(request, r, "client.reveal_header", tool=body.key)
    return JSONResponse({"ok": True, "key": body.key, "value": value}, headers=_NO_STORE)


@app.delete("/api/mcp/me/clients/{server_id}")
def delete_my_client(request: Request, server_id: str):
    r = web_identity(request)
    ok = store.delete_client_server(r["user_id"], server_id)
    audit(request, r, "client.delete", "ok" if ok else "missing")
    return JSONResponse({"ok": ok}, headers=_NO_STORE)


# ---------- Admin Governance of All Users' MCP Tokens ----------

@app.get("/api/admin/mcp/tokens")
def admin_tokens(
    request: Request,
    status: str | None = Query(default=None),
    q: str | None = Query(default=None),
    user_id: str | None = Query(default=None),
):
    r = web_identity(request)
    require_admin(r)
    all_items = store.list_tokens()
    summary = {
        "total": len(all_items),
        "active": sum(1 for x in all_items if x["effective_status"] == "active"),
        "revoked": sum(1 for x in all_items if x["effective_status"] == "revoked"),
        "expired": sum(1 for x in all_items if x["effective_status"] == "expired"),
        "users_count": len({x["user_id"] for x in all_items}),
        "active_users_count": len({x["user_id"] for x in all_items if x["effective_status"] == "active"}),
    }
    filtered = all_items
    if user_id is not None:
        filtered = [x for x in filtered if x["user_id"] == user_id]
    if status in {"active", "revoked", "expired"}:
        filtered = [x for x in filtered if x["effective_status"] == status]
    elif status == "inactive":
        filtered = [x for x in filtered if x["effective_status"] != "active"]
    needle = (q or "").strip().casefold()
    if needle:
        filtered = [
            x for x in filtered
            if needle in x["user_id"].casefold()
            or needle in x["username"].casefold()
            or needle in x["display_name"].casefold()
            or needle in x["name"].casefold()
            or needle in x["token_prefix"].casefold()
        ]
    return JSONResponse({"items": filtered, "summary": summary}, headers=_NO_STORE)


@app.post("/api/admin/mcp/users/{user_id}/tokens")
def admin_create_token(request: Request, user_id: str, body: AdminTokenIn):
    r = web_identity(request)
    require_admin(r)
    clean_uid = user_id.strip()
    if not clean_uid or len(clean_uid) > 128:
        raise HTTPException(400, "目标用户 ID 无效")
    target = {
        "user_id": clean_uid,
        "username": (body.username or clean_uid).strip(),
        "display_name": (body.display_name or body.username or clean_uid).strip(),
        "role": body.role if body.role in {"user", "admin"} else "user",
    }
    try:
        result = store.create_token(
            target,
            body.name,
            body.expires_at,
            rotate_existing=body.rotate_existing,
            actor_id=r["user_id"],
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    url = mcp_url_for(request)
    result["mcp_url"] = url
    result["mcp_json"] = build_mcp_json(url, result["token"])
    audit(request, {**r, "id": result["id"]}, "admin.token.create", tool=clean_uid)
    return JSONResponse(result, headers=_NO_STORE)


@app.post("/api/admin/mcp/users/{user_id}/tokens/{token_id}/revoke")
def admin_revoke(request: Request, user_id: str, token_id: str):
    r = web_identity(request)
    require_admin(r)
    ok = store.revoke(token_id, r["user_id"], user_id)
    audit(request, {**r, "id": token_id}, "admin.token.revoke", "ok" if ok else "missing", tool=user_id)
    return JSONResponse({"ok": ok}, headers=_NO_STORE)


@app.post("/api/admin/mcp/users/{user_id}/tokens/revoke-all")
def admin_revoke_all(request: Request, user_id: str):
    r = web_identity(request)
    require_admin(r)
    count = store.revoke_all_for_user(user_id, r["user_id"])
    audit(request, r, "admin.token.revoke_all", "ok" if count else "noop", tool=user_id)
    return JSONResponse({"ok": True, "revoked": count}, headers=_NO_STORE)


@app.delete("/api/admin/mcp/users/{user_id}/tokens/{token_id}")
def admin_delete_token(request: Request, user_id: str, token_id: str):
    r = web_identity(request)
    require_admin(r)
    try:
        ok = store.delete_token(token_id, owner=user_id)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    audit(request, {**r, "id": token_id}, "admin.token.delete", "ok" if ok else "missing", tool=user_id)
    return JSONResponse({"ok": ok}, headers=_NO_STORE)


@app.get("/api/admin/mcp/users/{user_id}/permissions")
def admin_permissions(request: Request, user_id: str):
    r = web_identity(request)
    require_admin(r)
    raw_tools = backend.tools(r).get("items") or []
    perm_rows = store.permissions(user_id)
    explicit = {item["tool_name"]: item for item in perm_rows}
    perm_map = {item["tool_name"]: item["granted"] for item in perm_rows if item.get("action", "call") == "call"}
    catalog_view = [
        {
            "tool_name": t["name"],
            "description": t.get("description", ""),
            "default_allow": backend.is_default_allowed(t["name"], raw_tools),
            "override": explicit[t["name"]]["granted"] if t["name"] in explicit else None,
            "effective": store.resolve_permission(
                perm_map,
                t["name"],
                role="user",
                default_allow=backend.is_default_allowed(t["name"], raw_tools),
            ),
        }
        for t in raw_tools
    ]
    return JSONResponse({"items": perm_rows, "tools": catalog_view}, headers=_NO_STORE)


@app.put("/api/admin/mcp/users/{user_id}/permissions")
def set_permissions(request: Request, user_id: str, body: PermissionIn):
    r = web_identity(request)
    require_admin(r)
    store.set_permissions(user_id, body.permissions, r["user_id"])
    _notify_tools_list_changed(user_id)
    audit(request, r, "admin.permission.update", tool=user_id)
    return JSONResponse({"ok": True}, headers=_NO_STORE)


@app.get("/api/admin/mcp/audit-logs")
def admin_audits(request: Request, user_id: str | None = None, limit: int = 100):
    r = web_identity(request)
    require_admin(r)
    return JSONResponse({"items": store.audits(user_id, limit)}, headers=_NO_STORE)


# ---------- Public Streamable HTTP MCP Endpoint (/mcp) ----------

def _prefer_sse(request: Request) -> bool:
    accept = (request.headers.get("accept") or "").lower()
    if "application/json" in accept:
        return False
    return "text/event-stream" in accept


def _rpc_response(request: Request, payload: Any, session_id: str, protocol_version: str = _DEFAULT_PROTOCOL) -> Response:
    headers = {
        **_CORS_HEADERS,
        "Cache-Control": "no-store",
        "Mcp-Session-Id": session_id,
        "MCP-Protocol-Version": protocol_version,
    }
    if _prefer_sse(request):
        body = f"event: message\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
        return Response(content=body.encode("utf-8"), status_code=200, media_type="text/event-stream", headers=headers)
    return JSONResponse(content=payload, status_code=200, headers=headers)


def _handle_rpc_message(request: Request, r: dict[str, Any], message: Any) -> tuple[dict[str, Any] | None, str]:
    if not isinstance(message, dict):
        return (
            {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}},
            _DEFAULT_PROTOCOL,
        )
    method = str(message.get("method") or "")
    request_id = message.get("id")
    params = message.get("params") or {}
    is_notification = "id" not in message

    if method == "initialize":
        requested = str(params.get("protocolVersion") or "").strip() if isinstance(params, dict) else ""
        negotiated = requested if requested in _SUPPORTED_PROTOCOLS else _DEFAULT_PROTOCOL
        audit(request, r, "mcp.initialize")
        return (
            {
                "jsonrpc": "2.0",
                "id": request_id,
                "result": {
                    "protocolVersion": negotiated,
                    "capabilities": {"tools": {"listChanged": True}},
                    "serverInfo": {"name": "pucaibot", "version": "2.1.0"},
                },
            },
            negotiated,
        )

    if method in {"notifications/initialized", "initialized"}:
        return None, _DEFAULT_PROTOCOL

    if method == "ping":
        return {"jsonrpc": "2.0", "id": request_id, "result": {}}, _DEFAULT_PROTOCOL

    if method == "tools/list":
        visible = _visible_tools_for_identity(r)
        audit(request, r, "mcp.tools.list")
        return {"jsonrpc": "2.0", "id": request_id, "result": {"tools": visible}}, _DEFAULT_PROTOCOL

    if method == "tools/call":
        if not isinstance(params, dict):
            return (
                {"jsonrpc": "2.0", "id": request_id, "error": {"code": -32602, "message": "Invalid params"}},
                _DEFAULT_PROTOCOL,
            )
        name = str(params.get("name") or "").strip()
        prefs = store.get_user_prefs(r["user_id"])
        auto_mount = bool(prefs.get("auto_mount_sim_tools", True))
        disabled_sims = set(prefs.get("disabled_sim_tools") or [])
        disabled_funcs = set(prefs.get("disabled_functions") or [])
        raw_items = backend.tools(r, include_sim=auto_mount).get("items") or []
        matched_tool = next((x for x in raw_items if x.get("name") == name), None)
        if name in disabled_funcs:
            audit(request, r, "mcp.tools.call", "denied", name, "disabled_by_user")
            return (
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "error": {"code": -32003, "message": f"你已在个人 MCP 配置中禁用函数「{name}」"},
                },
                _DEFAULT_PROTOCOL,
            )
        if matched_tool and matched_tool.get("source") == "sim":
            sim_tid = str(matched_tool.get("sim_tool_id") or "")
            if not auto_mount or sim_tid in disabled_sims:
                audit(request, r, "mcp.tools.call", "denied", name, "sim_disabled_by_user")
                return (
                    {
                        "jsonrpc": "2.0",
                        "id": request_id,
                        "error": {"code": -32003, "message": f"你已在个人 MCP 配置中关闭模拟源「{sim_tid}」的函数挂载"},
                    },
                    _DEFAULT_PROTOCOL,
                )
        default_allow = backend.is_default_allowed(name, raw_items)
        if not store.permission(r["user_id"], name, role=r["role"], default_allow=default_allow):
            audit(request, r, "mcp.tools.call", "denied", name, "permission_denied")
            return (
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "error": {"code": -32003, "message": f"没有调用工具「{name}」的权限"},
                },
                _DEFAULT_PROTOCOL,
            )
        arguments = params.get("arguments") or {}
        if not isinstance(arguments, dict):
            return (
                {"jsonrpc": "2.0", "id": request_id, "error": {"code": -32602, "message": "arguments 必须为对象"}},
                _DEFAULT_PROTOCOL,
            )
        server = str(params.get("server") or "")
        if not server and matched_tool:
            server = str(matched_tool.get("server") or "")
        default_timeout = 240 if name in {"poc_run_script", "sim_call_tool"} else 60
        timeout_seconds = float(params.get("timeout_seconds", default_timeout))
        result = backend.call(r, name, arguments, server, timeout_seconds)
        if name in {"sim_start_session", "sim_stop_session"} and result.get("ok"):
            _notify_tools_list_changed(r["user_id"])
        audit(
            request,
            r,
            "mcp.tools.call",
            "ok" if result.get("ok") else "error",
            name,
            None if result.get("ok") else "tool_failed",
        )
        if result.get("ok"):
            payload_res: dict[str, Any] = {
                "content": result.get("content", []),
                "isError": bool(result.get("isError", False)),
            }
            if "structuredContent" in result:
                payload_res["structuredContent"] = result["structuredContent"]
            return {"jsonrpc": "2.0", "id": request_id, "result": payload_res}, _DEFAULT_PROTOCOL
        return (
            {"jsonrpc": "2.0", "id": request_id, "error": {"code": -32000, "message": result.get("error", "工具调用失败")}},
            _DEFAULT_PROTOCOL,
        )

    if is_notification:
        return None, _DEFAULT_PROTOCOL
    return (
        {"jsonrpc": "2.0", "id": request_id, "error": {"code": -32601, "message": f"Method not found: {method}"}},
        _DEFAULT_PROTOCOL,
    )


@app.options("/mcp")
def mcp_options() -> Response:
    return Response(status_code=204, headers=_CORS_HEADERS)


@app.get("/mcp")
async def mcp_get(
    request: Request,
    authorization: str | None = Header(default=None),
    x_api_key: str | None = Header(default=None),
):
    identity = token_identity(request, authorization, x_api_key)
    uid = str(identity["user_id"])
    session_id = request.headers.get("mcp-session-id") or secrets.token_urlsafe(24)
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=32)
    entry = (loop, queue)
    with _SSE_LOCK:
        _SSE_SUBSCRIBERS.setdefault(uid, set()).add(entry)

    async def _stream():
        try:
            yield b": connected\n\n"
            last_sig = await run_in_threadpool(_visible_tools_signature, identity)
            # Push one initial tools/list_changed shortly after SSE connects so
            # clients with persistent tool snapshots (e.g. Cursor V2 reload /
            # wake-from-idle / post-upgrade reconnect) immediately re-fetch tools/list.
            if _SSE_INITIAL_SYNC_DELAY >= 0:
                try:
                    msg = await asyncio.wait_for(queue.get(), timeout=_SSE_INITIAL_SYNC_DELAY)
                except asyncio.TimeoutError:
                    msg = _TOOLS_LIST_CHANGED_NOTIF
                while not queue.empty():
                    try:
                        queue.get_nowait()
                    except asyncio.QueueEmpty:
                        break
                if await request.is_disconnected():
                    return
                yield f"event: message\ndata: {json.dumps(msg, ensure_ascii=False)}\n\n".encode("utf-8")
            while True:
                if await request.is_disconnected():
                    break
                try:
                    msg = await asyncio.wait_for(queue.get(), timeout=_SSE_KEEPALIVE_INTERVAL)
                    while not queue.empty():
                        try:
                            queue.get_nowait()
                        except asyncio.QueueEmpty:
                            break
                    last_sig = await run_in_threadpool(_visible_tools_signature, identity)
                    yield f"event: message\ndata: {json.dumps(msg, ensure_ascii=False)}\n\n".encode("utf-8")
                except asyncio.TimeoutError:
                    current_sig = await run_in_threadpool(_visible_tools_signature, identity)
                    if current_sig is not None and last_sig is not None and current_sig != last_sig:
                        last_sig = current_sig
                        yield f"event: message\ndata: {json.dumps(_TOOLS_LIST_CHANGED_NOTIF, ensure_ascii=False)}\n\n".encode("utf-8")
                    else:
                        if current_sig is not None:
                            last_sig = current_sig
                        yield b": keepalive\n\n"
        except asyncio.CancelledError:
            pass
        finally:
            with _SSE_LOCK:
                bucket = _SSE_SUBSCRIBERS.get(uid)
                if bucket:
                    bucket.discard(entry)
                    if not bucket:
                        _SSE_SUBSCRIBERS.pop(uid, None)

    return StreamingResponse(
        _stream(),
        media_type="text/event-stream",
        headers={
            **_CORS_HEADERS,
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
            "Mcp-Session-Id": session_id,
        },
    )


@app.delete("/mcp")
def mcp_delete() -> Response:
    return Response(status_code=204, headers=_CORS_HEADERS)


@app.post("/mcp")
async def mcp_post(
    request: Request,
    authorization: str | None = Header(default=None),
    x_api_key: str | None = Header(default=None),
):
    try:
        r = token_identity(request, authorization, x_api_key)
    except HTTPException as exc:
        return JSONResponse(
            status_code=exc.status_code,
            content={"jsonrpc": "2.0", "id": None, "error": {"code": -32000, "message": str(exc.detail)}},
            headers={**_CORS_HEADERS, "WWW-Authenticate": "Bearer"},
        )
    try:
        payload = await request.json()
    except Exception:
        return JSONResponse(
            status_code=400,
            content={"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error: 无效 JSON"}},
            headers=_CORS_HEADERS,
        )

    session_id = request.headers.get("mcp-session-id") or secrets.token_urlsafe(24)

    if isinstance(payload, list):
        responses = []
        negotiated = _DEFAULT_PROTOCOL
        for item in payload:
            res, proto = await run_in_threadpool(_handle_rpc_message, request, r, item)
            if proto:
                negotiated = proto
            if res is not None:
                responses.append(res)
        if not responses:
            return Response(status_code=202, headers={**_CORS_HEADERS, "Mcp-Session-Id": session_id})
        return _rpc_response(request, responses if len(responses) > 1 else responses[0], session_id, negotiated)

    if not isinstance(payload, dict):
        return JSONResponse(
            status_code=400,
            content={"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "JSON object required"}},
            headers=_CORS_HEADERS,
        )

    res, negotiated = await run_in_threadpool(_handle_rpc_message, request, r, payload)
    if res is None:
        return Response(status_code=202, headers={**_CORS_HEADERS, "Mcp-Session-Id": session_id})
    return _rpc_response(request, res, session_id, negotiated)
