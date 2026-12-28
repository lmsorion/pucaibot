"""author:AI_orion 现网页面的模拟工具目录、标签和会话。"""
from __future__ import annotations

import os
import re
import threading
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, StreamingResponse

from pucaibot.common.config import addr
from pucaibot.common.dc import exec_op
from pucaibot.common.rpc import dumps
from pucaibot.pb.common.v1 import common_pb2
from pucaibot.pb.knowledge.v1 import knowledge_pb2
from pucaibot.pb.sim_control.v1 import sim_control_pb2
from pucaibot.services.has.clients import _body, _call, _user, knowledge, sims
from pucaibot.services.has.compat.auth import _public
from pucaibot.services.has.v1.sim import sim_start

router = APIRouter()


def _notify_mcp_tools_changed(user_id: str) -> None:
    uid = str(user_id or "").strip()
    if not uid:
        return
    base = os.getenv("PUCAIBOT_MCP_CONTROL_URL", "http://mcp-control-server:18080").rstrip("/")
    secret = os.getenv("PUCAIBOT_TOOL_BACKEND_SECRET", "pucaibot-internal-mcp-tools-v1")

    def _send() -> None:
        try:
            headers = {"X-Pucaibot-Internal-Secret": secret} if secret else {}
            with httpx.Client(timeout=1.5, trust_env=False) as client:
                client.post(f"{base}/internal/notify/tools-changed", headers=headers, json={"user_id": uid})
        except Exception:
            pass

    threading.Thread(target=_send, daemon=True).start()


def _sim_session(row: dict | None) -> dict:
    # author:AI_orion 页面对会话要 owner 和 access_url，库里存的是扁平字段
    if not row:
        return {}
    owner = row.get("owner") if isinstance(row.get("owner"), dict) else {}
    url = row.get("access_url") or row.get("public_url") or ""
    user_id = owner.get("user_id") or row.get("owner_id") or ""
    name = owner.get("display_name") or owner.get("username") or row.get("owner_name") or ""
    direct_mcp_url = ""
    if url.startswith(("http://", "https://")):
        direct_mcp_url = url.rstrip("/") + "/mcp"
    return {
        "id": row.get("id"),
        "tool_id": row.get("tool_id"),
        "status": row.get("status"),
        "port": row.get("port"),
        "access_url": url,
        "direct_mcp_url": direct_mcp_url,
        "owner": {"user_id": user_id, "username": owner.get("username") or name, "display_name": name},
    }


@router.get("/api/sim/overview")
async def legacy_sim(request: Request):
    user = await _user(request)
    catalog = _body(_call(sims().ListTools, common_pb2.Empty(), user))
    tools = catalog.get("items") or []
    session_data = _body(_call(sims().ListSessions, common_pb2.Empty(), user))
    sessions = [_sim_session(row) for row in (session_data.get("items") or [])]
    public = _public(user) or {}
    listed = []
    for tool in tools:
        owners = [
            {
                "user_id": (row.get("owner") or {}).get("user_id"),
                "username": (row.get("owner") or {}).get("username"),
                "display_name": (row.get("owner") or {}).get("display_name"),
                "session_id": row.get("id"),
                "mine": (row.get("owner") or {}).get("user_id") == user.get("id"),
            }
            for row in sessions
            if row.get("tool_id") == tool.get("id") and row.get("status") == "running"
        ]
        if "occupancy" in session_data:
            owners = [
                {**row, "mine": row.get("user_id") == user.get("id")}
                for row in session_data["occupancy"]
                if row.get("tool_id") == tool.get("id")
            ]
        listed.append({**tool, "mcp_ready": True, "occupancy": owners})
    tag_catalog = catalog.get("tag_catalog")
    tag_store = catalog.get("tag_store")
    # author:AI_orion 目录先返回，关联文档等进入某个工具后再查，避免打开页面空白等全库
    return JSONResponse(
        {
            "ok": True,
            "enabled": True,
            "me": {
                "user_id": public.get("id"),
                "username": public.get("username"),
                "display_name": public.get("display_name"),
                "is_admin": public.get("is_admin"),
                "can_manage_tags": session_data.get("can_manage_tags", bool(public.get("is_admin"))),
                "can_manage_sessions": session_data.get("can_manage_sessions", bool(public.get("is_admin"))),
            },
            "policy": {"idle_seconds": 600, "heartbeat_seconds": 15, "max_sessions_per_user": 3, "max_sessions_total": 16},
            "worker": {"ok": True, "mode": "local"},
            "tools": listed,
            "sessions": sessions,
            "tag_catalog": tag_catalog,
            "tag_store": tag_store,
        },
        headers={"Cache-Control": "no-store"},
    )


@router.post("/api/sim/tags")
async def legacy_add_sim_tag(request: Request):
    user = await _user(request)
    body = await request.json()
    return _body(_call(sims().CreateTag, sim_control_pb2.Json(payload=dumps(body)), user))


@router.patch("/api/sim/tags/{tag_id}")
async def legacy_rename_sim_tag(tag_id: str, request: Request):
    user = await _user(request)
    body = await request.json()
    body["id"] = tag_id
    return _body(_call(sims().RenameTag, sim_control_pb2.Json(payload=dumps(body)), user))


@router.delete("/api/sim/tags/{tag_id}")
async def legacy_delete_sim_tag(tag_id: str, request: Request):
    user = await _user(request)
    return _body(_call(sims().DeleteTag, common_pb2.IdRequest(id=tag_id), user))


@router.put("/api/sim/tools/{tool_id}/tags")
async def legacy_set_sim_tool_tags(tool_id: str, request: Request):
    user = await _user(request)
    body = await request.json()
    body["tool_id"] = tool_id
    return _body(_call(sims().SetToolTags, sim_control_pb2.Json(payload=dumps(body)), user))


@router.post("/api/sim/sessions")
async def legacy_sim_start(request: Request):
    data = await sim_start(request)
    session = data if data.get("id") else data.get("session") or data
    owner_id = (session.get("owner") or {}).get("user_id") or session.get("owner_id") or ""
    if owner_id:
        _notify_mcp_tools_changed(str(owner_id))
    return {"ok": True, "session": _sim_session(session)}


@router.api_route("/api/sim/sessions/{session_id}/tool/{path:path}", methods=["GET", "POST"])
async def mrpsproxy_session_tool(session_id: str, path: str, request: Request):
    user = await _user(request)
    row = await run_in_threadpool(exec_op, "sim.sessions.get", {"id": session_id}) or {}
    if row.get("owner_id") != user.get("id") or not user.get("id"):
        raise HTTPException(404, "工具会话不存在")
    key, port = row.get("tool_access_key"), row.get("port")
    tool_id = row.get("tool_id")
    if tool_id not in ("mrpsproxy", "puc_rabbitmq") or row.get("status") != "running" or not key:
        raise HTTPException(404, "请重新打开工具会话")
    if not isinstance(port, int) or not 19200 <= port < 19300:
        raise HTTPException(502, "工具会话端口不合法")
    is_file = tool_id == "mrpsproxy" and bool(re.fullmatch(r"api/(files|stream)/[A-Za-z0-9_-]+", path))
    if tool_id == "puc_rabbitmq":
        if request.method == "GET":
            allowed = path in ("", "index.html", "api/status", "api/defaults", "api/mcp/info", "mcp")
        else:
            allowed = path in (
                "api/probe", "api/connect", "api/disconnect", "api/publish",
                "api/history/body", "api/history/clear", "mcp",
            )
    elif request.method == "GET":
        allowed = path in ("", "index.html", "api/catalog", "api/mcp/info", "mcp") or is_file
    else:
        allowed = path in ("api/connect", "api/refresh", "api/disconnect", "api/request", "api/media", "mcp")
    if not allowed:
        raise HTTPException(404, "工具接口不存在")

    target_host = urlsplit("//" + addr("sim-worker")).hostname
    if not target_host:
        raise HTTPException(502, "模拟工具服务地址不合法")
    target = httpx.URL(scheme="http", host=target_host, port=port, path="/" + path)
    headers = {"X-Sim-Tool-Access": key}
    for name in ("Content-Type", "Range", "If-Range"):
        if name in request.headers:
            headers[name] = request.headers[name]
    body = None
    if request.method == "POST":
        if request.headers.get("Content-Type", "").split(";", 1)[0].strip().lower() != "application/json":
            raise HTTPException(415, "只接受 JSON 请求")
        data = bytearray()
        async for chunk in request.stream():
            if len(data) + len(chunk) > 16 * 1024 * 1024:
                raise HTTPException(413, "请求体过大")
            data.extend(chunk)
        body = bytes(data)
    client = httpx.AsyncClient(timeout=httpx.Timeout(180, connect=5), trust_env=False)
    try:
        upstream = await client.send(client.build_request(request.method, target, headers=headers, content=body), stream=True)
    except httpx.RequestError as exc:
        await client.aclose()
        raise HTTPException(502, "模拟工具连接失败") from exc

    async def content():
        try:
            async for chunk in upstream.aiter_raw():
                yield chunk
        finally:
            await upstream.aclose()
            await client.aclose()

    response_headers = {
        name: upstream.headers[name] for name in (
            "Content-Type", "Content-Length", "Content-Range", "Accept-Ranges", "ETag", "Last-Modified"
        ) if name in upstream.headers
    }
    response_headers.update({
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
        "X-Accel-Buffering": "no",
        "Referrer-Policy": "no-referrer",
    })
    if is_file:
        response_headers["Content-Security-Policy"] = "sandbox; default-src 'none'"
        if path.startswith("api/files/"):
            response_headers["Content-Disposition"] = "attachment"
    return StreamingResponse(content(), status_code=upstream.status_code, headers=response_headers)


@router.get("/api/sim/sessions/{session_id}/mcp-info")
async def sim_session_mcp_info(session_id: str, request: Request):
    user = await _user(request)
    row = await run_in_threadpool(exec_op, "sim.sessions.get", {"id": session_id}) or {}
    if not row or row.get("status") != "running":
        raise HTTPException(404, "模拟工具会话不存在或已关闭")
    if row.get("owner_id") != user.get("id") and user.get("role") != "admin":
        raise HTTPException(403, "只能访问自己的模拟会话")
    port = row.get("port")
    if not isinstance(port, int) or not 19200 <= port < 19300:
        raise HTTPException(502, "模拟工具会话端口不合法")
    target_host = urlsplit("//" + addr("sim-worker")).hostname
    if not target_host:
        raise HTTPException(502, "模拟工具服务地址不合法")
    headers = {"Accept": "application/json"}
    if row.get("tool_access_key"):
        headers["X-Sim-Tool-Access"] = str(row["tool_access_key"])
    try:
        async with httpx.AsyncClient(timeout=12.0, trust_env=False) as client:
            resp = await client.get(f"http://{target_host}:{port}/api/mcp/info", headers=headers)
            if resp.status_code == 200:
                info = resp.json()
            else:
                rpc = await client.post(
                    f"http://{target_host}:{port}/mcp",
                    headers={**headers, "Content-Type": "application/json"},
                    json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                )
                rpc.raise_for_status()
                tools = ((rpc.json().get("result") or {}).get("tools")) or []
                info = {"ok": True, "tools_count": len(tools), "tools": tools}
    except httpx.RequestError as exc:
        raise HTTPException(502, f"连接模拟工具 MCP 失败：{exc}") from exc
    proto = (request.headers.get("x-forwarded-proto") or request.url.scheme or "http").split(",")[0].strip()
    host_hdr = (request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc or "").split(",")[0].strip()
    if not host_hdr or host_hdr.startswith("has:") or host_hdr == "has":
        platform_mcp_url = "/mcp"
    else:
        platform_mcp_url = f"{proto}://{host_hdr}/mcp"
    pub = str(row.get("public_url") or "")
    direct_mcp_url = (pub.rstrip("/") + "/mcp") if pub.startswith(("http://", "https://")) and not row.get("tool_access_key") else ""
    info["session_id"] = session_id
    info["tool_id"] = row.get("tool_id")
    info["platform_mcp_url"] = platform_mcp_url
    info["direct_mcp_url"] = direct_mcp_url
    info["requires_platform_gateway"] = bool(row.get("tool_access_key"))
    return JSONResponse(info, headers={"Cache-Control": "no-store"})


@router.post("/api/sim/sessions/{session_id}/mcp")
async def sim_session_mcp_rpc(session_id: str, request: Request):
    user = await _user(request)
    row = await run_in_threadpool(exec_op, "sim.sessions.get", {"id": session_id}) or {}
    if not row or row.get("status") != "running":
        raise HTTPException(404, "模拟工具会话不存在或已关闭")
    if row.get("owner_id") != user.get("id") and user.get("role") != "admin":
        raise HTTPException(403, "只能调用自己的模拟会话")
    port = row.get("port")
    if not isinstance(port, int) or not 19200 <= port < 19300:
        raise HTTPException(502, "模拟工具会话端口不合法")
    target_host = urlsplit("//" + addr("sim-worker")).hostname
    if not target_host:
        raise HTTPException(502, "模拟工具服务地址不合法")
    raw_body = await request.body()
    if len(raw_body) > 16 * 1024 * 1024:
        raise HTTPException(413, "请求体过大")
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if row.get("tool_access_key"):
        headers["X-Sim-Tool-Access"] = str(row["tool_access_key"])
    try:
        async with httpx.AsyncClient(timeout=90.0, trust_env=False) as client:
            resp = await client.post(f"http://{target_host}:{port}/mcp", headers=headers, content=raw_body)
    except httpx.RequestError as exc:
        raise HTTPException(502, f"调用模拟工具 MCP 失败：{exc}") from exc
    if resp.status_code == 202:
        return JSONResponse({"ok": True}, status_code=202, headers={"Cache-Control": "no-store"})
    try:
        data = resp.json()
    except Exception:
        raise HTTPException(502, f"模拟工具返回非 JSON（HTTP {resp.status_code}）") from None
    return JSONResponse(data, status_code=resp.status_code, headers={"Cache-Control": "no-store"})


@router.delete("/api/sim/sessions/{session_id}")
async def legacy_sim_stop(session_id: str, request: Request):
    user = await _user(request)
    owner_id = user.get("id") or ""
    try:
        row = await run_in_threadpool(exec_op, "sim.sessions.get", {"id": session_id}) or {}
        if row.get("owner_id"):
            owner_id = row["owner_id"]
    except Exception:
        pass
    _call(sims().StopSession, common_pb2.IdRequest(id=session_id), user)
    _notify_mcp_tools_changed(str(owner_id))
    return {"ok": True, "session": {"id": session_id, "status": "stopped"}}


@router.post("/api/sim/sessions/{session_id}/heartbeat")
async def legacy_sim_beat(session_id: str, request: Request):
    user = await _user(request)
    row = _body(_call(sims().Heartbeat, common_pb2.IdRequest(id=session_id), user))
    return {"ok": True, "session": row}


@router.get("/api/sim/tools/{tool_id}/docs")
async def legacy_sim_docs(tool_id: str, request: Request):
    user = await _user(request)
    data = _body(_call(
        knowledge().ListDocuments,
        knowledge_pb2.ListDocumentsRequest(kind="sim_tool", sim_tool_id=tool_id),
        user,
    ))
    return {"ok": True, "tool_id": tool_id, "docs": data.get("docs") or []}
