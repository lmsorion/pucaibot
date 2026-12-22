"""author:AI_orion 现网页面的状态、版本、配置、MCP 和对话流。"""
from __future__ import annotations

import json
import os

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, StreamingResponse

from pucaibot.common.rpc import channel
from pucaibot.pb.agent.v1 import agent_pb2, agent_pb2_grpc
from pucaibot.pb.common.v1 import common_pb2
from pucaibot.services.has.clients import _body, _call, _user, sessions
from pucaibot.services.has.compat.auth import _public

router = APIRouter()


def _sse(frame: dict) -> str:
    return f"event: {frame['event']}\ndata: {json.dumps(frame, ensure_ascii=False)}\n\n"


def _ftp_status() -> dict:
    # author:AI_orion 镜像页的黄字看 config.toml，不看内存里的探针
    path = os.environ.get("LEGACY_AIBOT_CONFIG") or "/etc/legacy-aibot/config.toml"
    ftp: dict = {}
    onsite: dict = {}
    try:
        import tomllib

        with open(path, "rb") as handle:
            data = tomllib.load(handle)
        ftp = data.get("ftp") or {}
        onsite = data.get("onsite") or {}
    except OSError:
        ftp = {}
    host = str(ftp.get("host") or "").strip()
    enabled = bool(ftp.get("enabled")) and bool(host) and bool(str(ftp.get("user") or "").strip())
    prefix = str(onsite.get("images_ftp_prefix") or "onsite-images").strip().strip("/") or "onsite-images"
    return {"ok": enabled, "enabled": bool(ftp.get("enabled")), "host": host, "base_path": str(ftp.get("base_path") or ""), "images_ftp_prefix": prefix}


@router.get("/api/status")
async def legacy_status(request: Request):
    try:
        user = await _user(request)
    except Exception:
        user = None
    work = {}
    if user:
        try:
            work = _body(_call(sessions().GetStatus, common_pb2.Empty(), user))
        except Exception:
            work = {}
    stores = {item.get("name"): item for item in work.get("stores") or []}
    model = work.get("model") or {}
    public = _public(user)
    ftp = _ftp_status()
    return {
        "build": {},
        "build_label": "",
        "llm": {"ok": model.get("status") == "up", "model": "", "endpoint": "", "api_key_set": model.get("status") == "up"},
        "postgres": {"ok": (stores.get("postgres") or {}).get("status") == "up", "schema": "pucaibot"},
        "redis": {"ok": (stores.get("redis") or {}).get("status") == "up"},
        "knowledge": {"ok": True},
        "onsite": {"ok": True, "schema": "pucaibot_onsite", "collection": "pucaibot_onsite_images", "images_ftp_prefix": ftp["images_ftp_prefix"], "qdrant": {"ok": True, "collection": "pucaibot_onsite_images"}},
        "ftp": {"ok": ftp["ok"], "enabled": ftp["enabled"], "host": ftp["host"], "base_path": ftp["base_path"]},
        "sim": {"ok": True, "enabled": True},
        "auth": {"enabled": True, "user": public},
        "agent_user": None if not public else {"username": public.get("username") or "", "display_name": public.get("display_name") or ""},
    }


@router.get("/api/version")
async def legacy_version():
    return {"label": "pucaibot", "built_at": "", "code_ui_revision": "legacy-ui"}


@router.post("/chat/stream")
async def legacy_chat(request: Request):
    return await _stream(request, "knowledge")


@router.post("/onsite/chat/stream")
async def legacy_onsite_chat(request: Request):
    return await _stream(request, "onsite")


@router.post("/confirm")
async def legacy_confirm(request: Request):
    await _user(request)
    body = await request.json()
    cid = str(body.get("conversation_id") or "")

    def gen():
        frame = {"event": "message", "conversation_id": cid, "answer": "已记录确认。"}
        yield f"event: message\ndata: {json.dumps(frame, ensure_ascii=False)}\n\n"
        done = {"event": "done", "conversation_id": cid}
        yield f"event: done\ndata: {json.dumps(done, ensure_ascii=False)}\n\n"

    return StreamingResponse(gen(), media_type="text/event-stream")


async def _stream(request: Request, agent: str):
    await _user(request)
    body = await request.json()
    message = str(body.get("message") or "").strip()
    if not message:
        return JSONResponse({"detail": "Missing required message"}, status_code=400)
    cid = str(body.get("conversation_id") or "") or "conv"
    stub = agent_pb2_grpc.AgentStub(channel("agent-server"))

    def gen():
        # author:AI_orion 外场要把思考和命中条目推给页面；知识库仍在结束时交整段回答
        parts: list[str] = []
        answered = False
        payload = {"agent": agent, "text": message, "session_id": cid}
        for event in stub.Run(agent_pb2.Json(payload=json.dumps(payload, ensure_ascii=False))):
            data = json.loads(event.json or "{}") if event.json else {}
            kind = event.kind or ""
            if kind == "thinking":
                frame = {"event": "thinking", "conversation_id": cid, "text": data.get("text") or ""}
                yield _sse(frame)
            elif kind == "tool":
                frame = {"event": "tool", "conversation_id": cid, **data}
                yield _sse(frame)
            elif kind == "message":
                answered = True
                frame = {"event": "message", "conversation_id": cid, "answer": data.get("answer") or data.get("text") or ""}
                yield _sse(frame)
            elif kind == "error":
                frame = {"event": "error", "conversation_id": cid, "message": data.get("message") or "检索失败"}
                yield _sse(frame)
            elif kind == "delta":
                parts.append(data.get("text") or "")
        if parts and not answered:
            frame = {"event": "message", "conversation_id": cid, "answer": "".join(parts)}
            yield _sse(frame)
        done = {"event": "done", "conversation_id": cid}
        yield _sse(done)

    return StreamingResponse(gen(), media_type="text/event-stream")
