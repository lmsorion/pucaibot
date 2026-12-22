"""Internal tool execution service backing PUC AI Bot's public MCP Server."""
from __future__ import annotations

import json
import os
from typing import Any
from urllib.parse import unquote

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

from pucaibot.common.rpc import channel, dumps, loads, metadata_of
from pucaibot.pb.knowledge.v1 import knowledge_pb2, knowledge_pb2_grpc
from pucaibot.pb.note.v1 import note_pb2, note_pb2_grpc
from pucaibot.pb.rag.v1 import rag_pb2, rag_pb2_grpc

app = FastAPI(title="pucaibot-native-tools", version="2.0.0")
INTERNAL_SECRET = os.getenv("PUCAIBOT_TOOL_BACKEND_SECRET", "")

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
        payload = {"query": query, "source": "rag-server", "count": len(compact), "items": compact}
        return {
            "ok": True,
            "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, indent=2)}],
            "structuredContent": payload,
            "isError": False,
        }
    except Exception:
        pass

    result = knowledge_pb2_grpc.KnowledgeStub(channel("knowledge-server")).Search(
        knowledge_pb2.SearchRequest(query=query, top_k=top_k, kind=kind),
        metadata=metadata_of(identity),
        timeout=25,
    )
    parsed = json.loads(result.payload or "{}")
    return {
        "ok": True,
        "content": [{"type": "text", "text": json.dumps(parsed, ensure_ascii=False, indent=2)}],
        "structuredContent": parsed,
        "isError": False,
    }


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
    payload = {"count": len(compact), "services": services, "items": compact}
    return {
        "ok": True,
        "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, indent=2)}],
        "structuredContent": payload,
        "isError": False,
    }


def _call_notes_list(arguments: dict[str, Any], identity: dict[str, str]) -> dict[str, Any]:
    q = str(arguments.get("q") or "").strip()[:200]
    res = note_pb2_grpc.NoteStub(channel("note-server")).ListPersonal(
        note_pb2.Json(payload=dumps({"owner": identity["id"], "q": q})),
        metadata=metadata_of(identity),
        timeout=15,
    )
    parsed = json.loads(res.payload or "{}")
    return {
        "ok": True,
        "content": [{"type": "text", "text": json.dumps(parsed, ensure_ascii=False, indent=2)}],
        "structuredContent": parsed,
        "isError": False,
    }


@app.get("/healthz")
def health() -> dict[str, Any]:
    return {"ok": True, "service": "pucaibot-native-tools"}


@app.get("/internal/tools")
def tools(x_pucaibot_internal_secret: str | None = Header(default=None)) -> dict[str, Any]:
    check_secret(x_pucaibot_internal_secret)
    return {"items": TOOLS, "tools": TOOLS}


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
    except HTTPException:
        raise
    except Exception as exc:
        return {"ok": False, "error": f"执行工具 {body.name} 失败：{exc}", "isError": True}
    raise HTTPException(404, f"native tool not found: {body.name}")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("pucaibot.services.native_tools.main:app", host="0.0.0.0", port=8090)
