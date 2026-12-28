"""Internal tool execution service backing PUC AI Bot's public MCP Server."""
from __future__ import annotations

import copy
import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from urllib.parse import unquote, urlsplit

import httpx
from fastapi import FastAPI, Header, HTTPException, Query
from pydantic import BaseModel

from pucaibot.common.config import addr, public_host
from pucaibot.common.dc import exec_op
from pucaibot.common.rpc import channel, dumps, loads, metadata_of
from pucaibot.pb.common.v1 import common_pb2
from pucaibot.pb.knowledge.v1 import knowledge_pb2, knowledge_pb2_grpc
from pucaibot.pb.note.v1 import note_pb2, note_pb2_grpc
from pucaibot.pb.rag.v1 import rag_pb2, rag_pb2_grpc
from pucaibot.pb.sim_control.v1 import sim_control_pb2, sim_control_pb2_grpc

app = FastAPI(title="pucaibot-native-tools", version="2.2.0")
INTERNAL_SECRET = os.getenv("PUCAIBOT_TOOL_BACKEND_SECRET", "")
MCP_CONTROL_URL = os.getenv("PUCAIBOT_MCP_CONTROL_URL", "http://mcp-control-server:18080").rstrip("/")
_SESSION_MCP_CACHE_TTL = 15.0
_SESSION_MCP_CACHE: dict[tuple[str, int], tuple[float, dict[str, Any]]] = {}
_SESSION_MCP_CACHE_LOCK = threading.Lock()
_CATALOG_NAME_CACHE: tuple[str, dict[str, str]] = ("", {})

TOOLS: list[dict[str, Any]] = [
    {
        "name": "knowledge_search",
        "description": "检索 PUC AI Bot 知识库文档与片段，返回最相关的匹配结果。",
        "default_allow": True,
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "搜索问题或关键词"},
                "top_k": {"type": "integer", "description": "返回条数（1-20，默认 6）", "default": 6},
                "kind": {"type": "string", "description": "可选文档类型过滤"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "protocols_search",
        "description": "按服务名或关键词检索 PUC AI Bot「协议速览」中的 HTML 协议文档列表。",
        "default_allow": True,
        "inputSchema": {
            "type": "object",
            "properties": {
                "q": {"type": "string", "description": "关键词（匹配服务名、标题、说明或文件名）", "default": ""},
                "service": {"type": "string", "description": "可选所属服务精确筛选", "default": ""},
            },
            "required": [],
        },
    },
    {
        "name": "notes_list",
        "description": "查询当前 MCP Token 绑定用户在 PUC AI Bot 中的个人小记列表。",
        "default_allow": True,
        "inputSchema": {
            "type": "object",
            "properties": {
                "q": {"type": "string", "description": "可选搜索关键词", "default": ""},
            },
            "required": [],
        },
    },
    {
        "name": "sim_list_tools",
        "description": "列出 PUC AI Bot 平台全部可用的模拟工具（均已封装 MCP），包含名称、用途、独占属性及当前运行占用状态。",
        "default_allow": True,
        "inputSchema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "sim_list_sessions",
        "description": "查看当前用户（或管理员全站）正在运行的模拟工具实例列表，返回 session_id、tool_id、端口与访问地址。",
        "default_allow": True,
        "inputSchema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "sim_start_session",
        "description": "启动指定 tool_id 的模拟工具实例（受用户配额与独占策略约束），并返回该实例暴露的全部 MCP 工具列表与参数定义。",
        "default_allow": True,
        "inputSchema": {
            "type": "object",
            "properties": {
                "tool_id": {"type": "string", "description": "模拟工具 ID，如 poc_ue、shjw_gps、bd_serial、hk_mqtt_alarm、fcr1400_viewer 等"},
            },
            "required": ["tool_id"],
        },
    },
    {
        "name": "sim_stop_session",
        "description": "关闭指定的模拟工具运行实例并释放端口资源。",
        "default_allow": True,
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {"type": "string", "description": "要关闭的模拟会话 ID"},
            },
            "required": ["session_id"],
        },
    },
    {
        "name": "sim_inspect_tools",
        "description": "查看某个模拟工具实例暴露的全部子 MCP 工具名称、功能说明与入参 JSON Schema；若只传 tool_id 且尚未启动，默认可自动拉起实例。",
        "default_allow": True,
        "inputSchema": {
            "type": "object",
            "properties": {
                "tool_id": {"type": "string", "description": "模拟工具 ID（与 session_id 二选一）", "default": ""},
                "session_id": {"type": "string", "description": "已运行的模拟会话 ID（优先使用）", "default": ""},
                "auto_start": {"type": "boolean", "description": "未运行时是否自动拉起该模拟工具实例", "default": True},
            },
            "required": [],
        },
    },
    {
        "name": "sim_call_tool",
        "description": "通过平台统一 MCP 网关直接调用任意模拟工具内部的任意 MCP 工具（自动鉴权、自动续期心跳，未启动时支持 auto_start 自动拉起）。",
        "default_allow": True,
        "inputSchema": {
            "type": "object",
            "properties": {
                "tool_id": {"type": "string", "description": "模拟工具 ID（与 session_id 二选一，如 shjw_gps、poc_ue、cctcq_parse）", "default": ""},
                "session_id": {"type": "string", "description": "已运行的模拟会话 ID", "default": ""},
                "mcp_tool": {"type": "string", "description": "目标模拟工具内部的子 MCP 工具名（先通过 sim_inspect_tools 获取）"},
                "arguments": {"type": "object", "description": "传给子 MCP 工具的参数对象", "default": {}},
                "auto_start": {"type": "boolean", "description": "若当前用户未启动该工具实例，是否自动拉起后再调用", "default": True},
            },
            "required": ["mcp_tool"],
        },
    },
]


class CallInput(BaseModel):
    name: str
    arguments: dict[str, Any] = {}
    server: str = ""
    user_id: str = ""


def check_secret(secret: str | None) -> None:
    if INTERNAL_SECRET and secret != INTERNAL_SECRET:
        raise HTTPException(403, "internal tool identity rejected")


def _decode_header(value: str) -> str:
    return unquote(value) if "%" in value else value


def _build_identity(user_id: str, username: str, display_name: str, role: str) -> dict[str, str]:
    uid = _decode_header(user_id) or _decode_header(username) or ""
    uname = _decode_header(username) or uid
    dname = _decode_header(display_name) or uname
    return {
        "id": uid,
        "username": uname,
        "display_name": dname,
        "role": _decode_header(role) or "user",
    }


def _ok_result(payload: Any) -> dict[str, Any]:
    return {
        "ok": True,
        "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, indent=2, default=str)}],
        "structuredContent": payload if isinstance(payload, dict) else {"value": payload},
        "isError": False,
    }


def _call_knowledge_search(arguments: dict[str, Any], identity: dict[str, str]) -> dict[str, Any]:
    query = str(arguments.get("query") or "").strip()
    if not query:
        raise HTTPException(400, "query 不能为空")
    try:
        top_k = max(1, min(int(arguments.get("top_k") or 6), 20))
    except (TypeError, ValueError):
        top_k = 6
    kind = str(arguments.get("kind") or "").strip()

    try:
        found = loads(
            rag_pb2_grpc.RagStub(channel("rag-server")).Search(
                rag_pb2.Json(
                    payload=dumps({
                        "collection": "pucaibot_chunks",
                        "query": query,
                        "top_k": top_k,
                        "include_context": False,
                    })
                ),
                metadata=metadata_of(identity),
                timeout=25,
            ).payload
            or "{}"
        )
        items = found.get("items") or []
        compact = [
            {
                "doc_id": item.get("doc_id", ""),
                "filename": item.get("filename", ""),
                "section": item.get("section", ""),
                "score": item.get("score"),
                "text": str(item.get("text") or "")[:1200],
            }
            for item in items[:top_k]
        ]
        return _ok_result({"query": query, "source": "rag-server", "count": len(compact), "items": compact})
    except Exception:
        pass

    result = knowledge_pb2_grpc.KnowledgeStub(channel("knowledge-server")).Search(
        knowledge_pb2.SearchRequest(query=query, top_k=top_k, kind=kind),
        metadata=metadata_of(identity),
        timeout=25,
    )
    return _ok_result(json.loads(result.payload or "{}"))


def _call_protocols_search(arguments: dict[str, Any]) -> dict[str, Any]:
    from pucaibot.services.protocols import repo as protocols_repo

    q = str(arguments.get("q") or "").strip()[:200]
    service = str(arguments.get("service") or "").strip()[:120]
    items, services = protocols_repo.list_protocols(q=q, service=service)
    compact = [
        {
            "id": row["id"],
            "service_name": row["service_name"],
            "title": row["title"],
            "description": row.get("description", ""),
            "filename": row["filename"],
            "uploader": row["uploader"],
            "updated_at": row["updated_at"],
            "size": row["size"],
        }
        for row in items[:100]
    ]
    return _ok_result({"count": len(compact), "services": services, "items": compact})


def _call_notes_list(arguments: dict[str, Any], identity: dict[str, str]) -> dict[str, Any]:
    q = str(arguments.get("q") or "").strip()[:200]
    res = note_pb2_grpc.NoteStub(channel("note-server")).ListPersonal(
        note_pb2.Json(payload=dumps({"owner": identity["id"], "q": q})),
        metadata=metadata_of(identity),
        timeout=15,
    )
    return _ok_result(json.loads(res.payload or "{}"))


# ---------- Simulation Tool MCP Orchestration ----------

def _sim_stub():
    return sim_control_pb2_grpc.SimControlStub(channel("sim-control"))


def _sim_worker_host() -> str:
    host = urlsplit("//" + addr("sim-worker")).hostname
    if not host:
        raise HTTPException(502, "模拟工具 worker 地址未配置")
    return host


def _session_direct_mcp_url(row: dict[str, Any]) -> str:
    if row.get("tool_access_key"):
        return ""
    port = row.get("port")
    if not isinstance(port, int) or not 19200 <= port < 19300:
        return ""
    return f"http://{public_host()}:{port}/mcp"


def _fetch_instance_mcp_info(row: dict[str, Any]) -> dict[str, Any]:
    port = row.get("port")
    if not isinstance(port, int) or not 19200 <= port < 19300:
        raise HTTPException(502, "模拟会话端口不合法")
    headers = {"Accept": "application/json"}
    if row.get("tool_access_key"):
        headers["X-Sim-Tool-Access"] = str(row["tool_access_key"])
    url = f"http://{_sim_worker_host()}:{port}/api/mcp/info"
    with httpx.Client(timeout=12.0, trust_env=False) as client:
        resp = client.get(url, headers=headers)
        if resp.status_code == 200:
            data = resp.json()
            if isinstance(data, dict):
                return data
        # 兜底直接调 POST /mcp tools/list
        rpc_resp = client.post(
            f"http://{_sim_worker_host()}:{port}/mcp",
            headers={**headers, "Content-Type": "application/json"},
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        )
        rpc_resp.raise_for_status()
        tools = ((rpc_resp.json().get("result") or {}).get("tools")) or []
        return {"ok": True, "tools_count": len(tools), "tools": tools}


def _invoke_instance_mcp(row: dict[str, Any], mcp_tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
    port = row.get("port")
    if not isinstance(port, int) or not 19200 <= port < 19300:
        raise HTTPException(502, "模拟会话端口不合法")
    headers = {"Accept": "application/json", "Content-Type": "application/json"}
    if row.get("tool_access_key"):
        headers["X-Sim-Tool-Access"] = str(row["tool_access_key"])
    url = f"http://{_sim_worker_host()}:{port}/mcp"
    call_timeout = 240.0 if mcp_tool == "poc_run_script" else 90.0
    with httpx.Client(timeout=call_timeout, trust_env=False) as client:
        resp = client.post(
            url,
            headers=headers,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": mcp_tool, "arguments": arguments or {}},
            },
        )
        resp.raise_for_status()
        return resp.json()


def _resolve_user_session(
    identity: dict[str, str],
    *,
    tool_id: str = "",
    session_id: str = "",
    auto_start: bool = True,
) -> dict[str, Any]:
    sid = session_id.strip()
    tid = tool_id.strip()
    if sid:
        row = exec_op("sim.sessions.get", {"id": sid}) or {}
        if not row or row.get("status") != "running":
            raise HTTPException(404, f"模拟会话不存在或已关闭：{sid}")
        if row.get("owner_id") != identity["id"] and identity.get("role") != "admin":
            raise HTTPException(403, "只能访问自己的模拟会话")
        return row

    if not tid:
        raise HTTPException(400, "请至少提供 tool_id 或 session_id")

    mine = exec_op("sim.sessions.list", {"owner_id": identity["id"], "status": "running"}) or {"items": []}
    matched = [r for r in (mine.get("items") or []) if r.get("tool_id") == tid and r.get("status") == "running"]
    if matched:
        row = exec_op("sim.sessions.get", {"id": matched[0]["id"]}) or matched[0]
        return row

    if not auto_start:
        raise HTTPException(404, f"你当前没有运行中的「{tid}」模拟实例，请先调用 sim_start_session 或设置 auto_start=true")

    started = loads(
        _sim_stub().StartSession(
            sim_control_pb2.StartSessionRequest(tool_id=tid),
            metadata=metadata_of(identity),
            timeout=25,
        ).payload
        or "{}"
    )
    new_id = str(started.get("id") or "")
    if not new_id:
        raise HTTPException(502, f"启动模拟工具 {tid} 失败")
    row = exec_op("sim.sessions.get", {"id": new_id}) or started
    return row


def _touch_heartbeat(session_id: str, identity: dict[str, str]) -> None:
    try:
        _sim_stub().Heartbeat(
            common_pb2.IdRequest(id=session_id),
            metadata=metadata_of(identity),
            timeout=5,
        )
    except Exception:
        pass


def _public_session(row: dict[str, Any]) -> dict[str, Any]:
    clean = {k: v for k, v in row.items() if k != "tool_access_key"}
    clean["direct_mcp_url"] = _session_direct_mcp_url(row)
    return clean


def _call_sim_list_tools(identity: dict[str, str]) -> dict[str, Any]:
    md = metadata_of(identity)
    catalog = loads(_sim_stub().ListTools(common_pb2.Empty(), metadata=md, timeout=15).payload or "{}")
    sess_data = loads(_sim_stub().ListSessions(common_pb2.Empty(), metadata=md, timeout=15).payload or "{}")
    occ = sess_data.get("occupancy") or []
    items = []
    for tool in catalog.get("items") or []:
        tid = tool.get("id")
        mine_occ = [o for o in occ if o.get("tool_id") == tid and o.get("user_id") == identity["id"]]
        others_occ = [o for o in occ if o.get("tool_id") == tid and o.get("user_id") != identity["id"]]
        items.append({
            **tool,
            "mcp_ready": True,
            "my_session_id": mine_occ[0].get("session_id", "") if mine_occ else "",
            "running_by_me": bool(mine_occ),
            "running_by_others": len(others_occ),
        })
    return _ok_result({"count": len(items), "quota": sess_data.get("quota"), "tools": items})


def _call_sim_list_sessions(identity: dict[str, str]) -> dict[str, Any]:
    sess_data = loads(_sim_stub().ListSessions(common_pb2.Empty(), metadata=metadata_of(identity), timeout=15).payload or "{}")
    items = []
    for row in sess_data.get("items") or []:
        if row.get("status") != "running":
            continue
        full = exec_op("sim.sessions.get", {"id": row["id"]}) or row
        items.append(_public_session(full))
    return _ok_result({"count": len(items), "quota": sess_data.get("quota"), "sessions": items})


def _call_sim_start_session(arguments: dict[str, Any], identity: dict[str, str]) -> dict[str, Any]:
    tid = str(arguments.get("tool_id") or "").strip()
    if not tid:
        raise HTTPException(400, "tool_id 不能为空")
    row = _resolve_user_session(identity, tool_id=tid, auto_start=True)
    _invalidate_session_mcp_cache(str(row.get("id") or ""))
    mcp_info: dict[str, Any] = {}
    try:
        mcp_info = _fetch_instance_mcp_info(row)
    except Exception as exc:
        mcp_info = {"ok": False, "error": str(exc), "tools": []}
    _notify_mcp_tools_changed(identity["id"])
    return _ok_result({
        "ok": True,
        "session": _public_session(row),
        "mcp_tools_count": mcp_info.get("tools_count", len(mcp_info.get("tools") or [])),
        "mcp_tools": mcp_info.get("tools") or [],
        "sample_prompts": mcp_info.get("sample_prompts") or [],
    })


def _call_sim_stop_session(arguments: dict[str, Any], identity: dict[str, str]) -> dict[str, Any]:
    sid = str(arguments.get("session_id") or "").strip()
    if not sid:
        raise HTTPException(400, "session_id 不能为空")
    res = loads(_sim_stub().StopSession(common_pb2.IdRequest(id=sid), metadata=metadata_of(identity), timeout=15).payload or "{}")
    _invalidate_session_mcp_cache(sid)
    _notify_mcp_tools_changed(identity["id"])
    return _ok_result({"ok": True, "session": res})


def _call_sim_inspect_tools(arguments: dict[str, Any], identity: dict[str, str]) -> dict[str, Any]:
    row = _resolve_user_session(
        identity,
        tool_id=str(arguments.get("tool_id") or ""),
        session_id=str(arguments.get("session_id") or ""),
        auto_start=bool(arguments.get("auto_start", True)),
    )
    _touch_heartbeat(row["id"], identity)
    info = _fetch_instance_mcp_info(row)
    return _ok_result({
        "ok": True,
        "session": _public_session(row),
        "mcp_info": info,
    })


def _call_sim_call_tool(arguments: dict[str, Any], identity: dict[str, str]) -> dict[str, Any]:
    mcp_tool = str(arguments.get("mcp_tool") or "").strip()
    if not mcp_tool:
        raise HTTPException(400, "mcp_tool 不能为空")
    sub_args = arguments.get("arguments") or {}
    if not isinstance(sub_args, dict):
        raise HTTPException(400, "arguments 必须是 JSON 对象")
    row = _resolve_user_session(
        identity,
        tool_id=str(arguments.get("tool_id") or ""),
        session_id=str(arguments.get("session_id") or ""),
        auto_start=bool(arguments.get("auto_start", True)),
    )
    _touch_heartbeat(row["id"], identity)
    rpc_out = _invoke_instance_mcp(row, mcp_tool, sub_args)
    if "error" in rpc_out:
        err = rpc_out["error"]
        msg = err.get("message") if isinstance(err, dict) else str(err)
        return {"ok": False, "error": f"模拟工具 {row.get('tool_id')}/{mcp_tool} 返回错误：{msg}", "isError": True}
    res = rpc_out.get("result") or {}
    structured = res.get("structuredContent")
    if structured is None:
        texts = [c.get("text", "") for c in (res.get("content") or []) if isinstance(c, dict)]
        joined = "\n".join(t for t in texts if t)
        try:
            structured = json.loads(joined)
        except Exception:
            structured = {"text": joined}
    payload = {
        "ok": not bool(res.get("isError", False)),
        "tool_id": row.get("tool_id"),
        "session_id": row.get("id"),
        "mcp_tool": mcp_tool,
        "result": structured,
    }
    return {
        "ok": True,
        "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, indent=2, default=str)}],
        "structuredContent": payload,
        "isError": bool(res.get("isError", False)),
    }


def _sim_tool_names_map() -> dict[str, str]:
    global _CATALOG_NAME_CACHE
    raw = os.getenv("SIM_TOOLS_JSON", "")
    if _CATALOG_NAME_CACHE[0] == raw and _CATALOG_NAME_CACHE[1]:
        return _CATALOG_NAME_CACHE[1]
    mapping: dict[str, str] = {}
    if raw.strip():
        try:
            for item in json.loads(raw):
                if isinstance(item, dict) and item.get("id"):
                    mapping[str(item["id"])] = str(item.get("name") or item["id"])
        except Exception:
            pass
    _CATALOG_NAME_CACHE = (raw, mapping)
    return mapping


def _invalidate_session_mcp_cache(session_id: str) -> None:
    if not session_id:
        return
    with _SESSION_MCP_CACHE_LOCK:
        for key in [k for k in _SESSION_MCP_CACHE if k[0] == session_id]:
            _SESSION_MCP_CACHE.pop(key, None)


def _notify_mcp_tools_changed(user_id: str) -> None:
    uid = str(user_id or "").strip()
    if not uid or not MCP_CONTROL_URL:
        return

    def _push() -> None:
        try:
            headers = {}
            if INTERNAL_SECRET:
                headers["X-Pucaibot-Internal-Secret"] = INTERNAL_SECRET
            with httpx.Client(timeout=1.5, trust_env=False) as client:
                client.post(
                    f"{MCP_CONTROL_URL}/internal/notify/tools-changed",
                    headers=headers,
                    json={"user_id": uid},
                )
        except Exception:
            pass

    threading.Thread(target=_push, daemon=True).start()


def _fetch_session_mcp_info_cached(row: dict[str, Any]) -> dict[str, Any] | None:
    sid = str(row.get("id") or "")
    port = row.get("port")
    if not sid or not isinstance(port, int) or not 19200 <= port < 19300:
        return None
    cache_key = (sid, port)
    now = time.monotonic()
    with _SESSION_MCP_CACHE_LOCK:
        cached = _SESSION_MCP_CACHE.get(cache_key)
        if cached and now - cached[0] < _SESSION_MCP_CACHE_TTL:
            return cached[1]

    # Ensure tool_access_key is populated for protected tools
    full_row = row
    if "tool_access_key" not in row:
        try:
            fetched = exec_op("sim.sessions.get", {"id": sid})
            if isinstance(fetched, dict) and fetched:
                full_row = fetched
        except Exception:
            pass

    headers = {"Accept": "application/json"}
    if full_row.get("tool_access_key"):
        headers["X-Sim-Tool-Access"] = str(full_row["tool_access_key"])
    try:
        host = _sim_worker_host()
        with httpx.Client(timeout=3.5, trust_env=False) as client:
            resp = client.get(f"http://{host}:{port}/api/mcp/info", headers=headers)
            if resp.status_code == 200:
                data = resp.json()
                if isinstance(data, dict):
                    with _SESSION_MCP_CACHE_LOCK:
                        _SESSION_MCP_CACHE[cache_key] = (now, data)
                    return data
            rpc_resp = client.post(
                f"http://{host}:{port}/mcp",
                headers={**headers, "Content-Type": "application/json"},
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            )
            if rpc_resp.status_code == 200:
                tools_list = ((rpc_resp.json().get("result") or {}).get("tools")) or []
                data = {"ok": True, "tools_count": len(tools_list), "tools": tools_list}
                with _SESSION_MCP_CACHE_LOCK:
                    _SESSION_MCP_CACHE[cache_key] = (now, data)
                return data
    except Exception:
        return None
    return None


def _list_user_running_sessions(user_id: str) -> list[dict[str, Any]]:
    uid = str(user_id or "").strip()
    if not uid:
        return []
    try:
        data = exec_op("sim.sessions.list", {"owner_id": uid, "status": "running"}) or {}
        items = data.get("items") or []
        return [r for r in items if isinstance(r, dict) and r.get("status") == "running"]
    except Exception:
        return []


def _collect_user_sim_tools(user_id: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Dynamically discover all MCP tools exposed by this user's currently running simulator sessions."""
    running = _list_user_running_sessions(user_id)
    if not running:
        return [], []

    names_map = _sim_tool_names_map()
    info_by_sid: dict[str, dict[str, Any]] = {}
    with ThreadPoolExecutor(max_workers=min(6, len(running))) as pool:
        futures = {pool.submit(_fetch_session_mcp_info_cached, row): row for row in running}
        for fut, row in futures.items():
            try:
                info = fut.result()
                if info:
                    info_by_sid[str(row.get("id") or "")] = info
            except Exception:
                pass

    # Group running sessions by tool_id (preserving order)
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in running:
        tid = str(row.get("tool_id") or "").strip()
        if not tid:
            continue
        grouped.setdefault(tid, []).append(row)

    static_names = {t["name"] for t in TOOLS} | {"pucaibot_whoami"}
    claimed_names = set(static_names)
    dynamic_tools: list[dict[str, Any]] = []
    active_sessions_meta: list[dict[str, Any]] = []

    for tid, group_rows in grouped.items():
        first_info = None
        for r in group_rows:
            info = info_by_sid.get(str(r.get("id") or ""))
            if info:
                first_info = info
                break
        sim_name = names_map.get(tid) or (first_info.get("title") if isinstance(first_info, dict) else "") or tid
        sids = [str(r.get("id") or "") for r in group_rows if r.get("id")]
        primary = group_rows[0]
        primary_sid = str(primary.get("id") or "")
        raw_sub_tools = (first_info.get("tools") or []) if isinstance(first_info, dict) else []

        active_sessions_meta.append({
            "tool_id": tid,
            "tool_name": sim_name,
            "session_id": primary_sid,
            "session_ids": sids,
            "instance_count": len(group_rows),
            "port": primary.get("port"),
            "mcp_tools_count": len(raw_sub_tools),
        })

        for spec in raw_sub_tools:
            if not isinstance(spec, dict):
                continue
            orig_name = str(spec.get("name") or "").strip()
            if not orig_name:
                continue
            exposed_name = orig_name if orig_name not in claimed_names else f"{tid}__{orig_name}"
            if exposed_name in claimed_names:
                continue
            claimed_names.add(exposed_name)

            schema = copy.deepcopy(spec.get("inputSchema") or {"type": "object", "properties": {}})
            if not isinstance(schema, dict):
                schema = {"type": "object", "properties": {}}
            schema.setdefault("type", "object")
            props = schema.setdefault("properties", {})
            if len(sids) > 1 and isinstance(props, dict) and "sim_session_id" not in props:
                props["sim_session_id"] = {
                    "type": "string",
                    "enum": sids,
                    "default": primary_sid,
                    "description": f"可选：你当前开启了 {len(sids)} 个「{sim_name}」实例，可指定目标 session_id（默认首个实例）",
                }

            orig_desc = str(spec.get("description") or "").strip()
            desc = f"[模拟源·{sim_name}] {orig_desc}" if orig_desc else f"[模拟源·{sim_name}] {orig_name}"
            dynamic_tools.append({
                "name": exposed_name,
                "orig_name": orig_name,
                "description": desc,
                "inputSchema": schema,
                "default_allow": True,
                "server": f"sim:{tid}:{primary_sid}",
                "source": "sim",
                "sim_tool_id": tid,
                "sim_tool_name": sim_name,
                "sim_session_id": primary_sid,
                "sim_session_ids": sids,
            })

    return dynamic_tools, active_sessions_meta


def _call_dynamic_sim_tool(
    tool_name: str,
    arguments: dict[str, Any],
    identity: dict[str, str],
    server_hint: str = "",
) -> dict[str, Any] | None:
    """Route a first-class mounted simulator function directly to the user's running simulator session."""
    args_copy = dict(arguments or {})
    explicit_sid = str(args_copy.pop("sim_session_id", "") or "").strip()
    target_row: dict[str, Any] | None = None
    orig_mcp_tool = tool_name

    # 1. Explicit sim_session_id in arguments
    if explicit_sid:
        row = exec_op("sim.sessions.get", {"id": explicit_sid}) or {}
        if not row or row.get("status") != "running":
            raise HTTPException(404, f"指定的模拟会话不存在或已关闭：{explicit_sid}")
        if row.get("owner_id") != identity["id"] and identity.get("role") != "admin":
            raise HTTPException(403, "只能调用自己的模拟会话")
        target_row = row
        tid = str(row.get("tool_id") or "")
        if tid and tool_name.startswith(f"{tid}__"):
            orig_mcp_tool = tool_name[len(tid) + 2:]

    # 2. Server hint from mcp-control-server ("sim:<tool_id>:<session_id>")
    if target_row is None and server_hint.startswith("sim:"):
        parts = server_hint.split(":", 2)
        if len(parts) == 3 and parts[2]:
            row = exec_op("sim.sessions.get", {"id": parts[2]}) or {}
            if row and row.get("status") == "running" and (
                row.get("owner_id") == identity["id"] or identity.get("role") == "admin"
            ):
                target_row = row
                tid = str(row.get("tool_id") or "")
                if tid and tool_name.startswith(f"{tid}__"):
                    orig_mcp_tool = tool_name[len(tid) + 2:]

    # 3. Scan user's currently running sessions for a matching dynamic tool
    if target_row is None:
        dynamic_tools, _ = _collect_user_sim_tools(identity["id"])
        matched = next((t for t in dynamic_tools if t["name"] == tool_name), None)
        if matched:
            sid = str(matched.get("sim_session_id") or "")
            if sid:
                row = exec_op("sim.sessions.get", {"id": sid}) or {}
                if row and row.get("status") == "running":
                    target_row = row
                    orig_mcp_tool = str(matched.get("orig_name") or tool_name)

    if target_row is None:
        return None

    _touch_heartbeat(str(target_row["id"]), identity)
    rpc_out = _invoke_instance_mcp(target_row, orig_mcp_tool, args_copy)
    if "error" in rpc_out:
        err = rpc_out["error"]
        msg = err.get("message") if isinstance(err, dict) else str(err)
        return {"ok": False, "error": f"模拟源 {target_row.get('tool_id')}/{orig_mcp_tool} 返回错误：{msg}", "isError": True}
    res = rpc_out.get("result") or {}
    structured = res.get("structuredContent")
    if structured is None:
        texts = [c.get("text", "") for c in (res.get("content") or []) if isinstance(c, dict)]
        joined = "\n".join(t for t in texts if t)
        try:
            structured = json.loads(joined)
        except Exception:
            structured = {"text": joined}
    content = res.get("content")
    if not content:
        content = [{"type": "text", "text": json.dumps(structured, ensure_ascii=False, indent=2, default=str)}]
    return {
        "ok": True,
        "content": content,
        "structuredContent": structured,
        "isError": bool(res.get("isError", False)),
    }


@app.get("/healthz")
def health() -> dict[str, Any]:
    return {"ok": True, "service": "pucaibot-native-tools"}


@app.get("/internal/tools")
def tools(
    include_sim: bool = Query(default=True),
    x_pucaibot_internal_secret: str | None = Header(default=None),
    x_pucaibot_user_id: str = Header(default=""),
) -> dict[str, Any]:
    check_secret(x_pucaibot_internal_secret)
    static_items = [
        {
            **t,
            "source": "platform",
            "category": "sim_control" if str(t.get("name") or "").startswith("sim_") else "platform",
        }
        for t in TOOLS
    ]
    dynamic_items: list[dict[str, Any]] = []
    active_sim_sessions: list[dict[str, Any]] = []
    if include_sim and x_pucaibot_user_id.strip():
        dynamic_items, active_sim_sessions = _collect_user_sim_tools(x_pucaibot_user_id.strip())
    combined = static_items + dynamic_items
    return {
        "items": combined,
        "tools": combined,
        "active_sim_sessions": active_sim_sessions,
    }


@app.post("/internal/tools/call")
def call(
    body: CallInput,
    x_pucaibot_internal_secret: str | None = Header(default=None),
    x_pucaibot_user_id: str = Header(default=""),
    x_pucaibot_username: str = Header(default=""),
    x_pucaibot_display_name: str = Header(default=""),
    x_pucaibot_role: str = Header(default="user"),
) -> dict[str, Any]:
    check_secret(x_pucaibot_internal_secret)
    identity = _build_identity(
        x_pucaibot_user_id or body.user_id,
        x_pucaibot_username,
        x_pucaibot_display_name,
        x_pucaibot_role,
    )
    try:
        if body.name == "knowledge_search":
            return _call_knowledge_search(body.arguments, identity)
        if body.name == "protocols_search":
            return _call_protocols_search(body.arguments)
        if body.name == "notes_list":
            return _call_notes_list(body.arguments, identity)
        if body.name == "sim_list_tools":
            return _call_sim_list_tools(identity)
        if body.name == "sim_list_sessions":
            return _call_sim_list_sessions(identity)
        if body.name == "sim_start_session":
            return _call_sim_start_session(body.arguments, identity)
        if body.name == "sim_stop_session":
            return _call_sim_stop_session(body.arguments, identity)
        if body.name == "sim_inspect_tools":
            return _call_sim_inspect_tools(body.arguments, identity)
        if body.name == "sim_call_tool":
            return _call_sim_call_tool(body.arguments, identity)
        dynamic_result = _call_dynamic_sim_tool(body.name, body.arguments, identity, body.server)
        if dynamic_result is not None:
            return dynamic_result
    except HTTPException:
        raise
    except Exception as exc:
        return {"ok": False, "error": f"执行工具 {body.name} 失败：{exc}", "isError": True}
    raise HTTPException(404, f"未找到工具或对应模拟源未启动：{body.name}")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("pucaibot.services.native_tools.main:app", host="0.0.0.0", port=8090)
