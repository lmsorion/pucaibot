from __future__ import annotations

import json
import threading
import uuid
from datetime import datetime, timezone

from pucaibot.pb.agent.v1 import agent_pb2, agent_pb2_grpc
from pucaibot.common.dc import exec_op, publish
from pucaibot.common.errors import conflict, forbidden, invalid, missing
from pucaibot.common.rpc import channel
from pucaibot.pb.common.v1 import common_pb2
from pucaibot.services.authorization import catalog


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def create_session(user: dict, agent: str, title: str) -> dict:
    row = {
        "id": uuid.uuid4().hex,
        "agent": agent,
        "owner_id": user["id"],
        "title": title or "",
        "created_at": _now(),
        "updated_at": _now(),
    }
    exec_op("agent.sessions.insert", row)
    return row


def list_sessions(user: dict, agent: str) -> dict:
    return exec_op("agent.sessions.list", {"owner_id": user["id"], "agent": agent}) or {"items": [], "total": 0}


def _owned_session(user: dict, session_id: str, agent: str = "") -> dict:
    row = exec_op("agent.sessions.get", {"id": session_id})
    if not row or (agent and row["agent"] != agent):
        raise missing("会话不存在")
    if not user["id"] or (row["owner_id"] != user["id"] and not catalog.has_permission(user, catalog.AGENT_SESSIONS_MANAGE)):
        raise forbidden("不能查看他人会话")
    return row


def get_session(user: dict, session_id: str, agent: str) -> dict:
    row = _owned_session(user, session_id, agent)
    turns = (exec_op("agent.turns.list", {"session_id": session_id}) or {"items": []})["items"]
    return {**row, "turns": turns, "pending_confirm": None}


def delete_session(user: dict, session_id: str) -> dict:
    _owned_session(user, session_id)
    return exec_op("agent.sessions.delete", {"id": session_id})


def start_turn(user: dict, body: dict) -> dict:
    session = _owned_session(user, body["session_id"])
    text = (body.get("text") or "").strip()
    if not text or len(text) > 8000:
        raise invalid("问题需要 1 到 8000 字")
    turns = (exec_op("agent.turns.list", {"session_id": session["id"]}) or {"items": []})["items"]
    if any(t["role"] == "assistant" and t["status"] == "running" for t in turns):
        raise conflict("已有进行中的轮次")
    user_turn = {"id": uuid.uuid4().hex, "session_id": session["id"], "role": "user", "text": text, "status": "completed", "created_at": _now()}
    asst = {"id": uuid.uuid4().hex, "session_id": session["id"], "role": "assistant", "text": "", "status": "running", "created_at": _now()}
    exec_op("agent.turns.insert", user_turn)
    exec_op("agent.turns.insert", asst)
    threading.Thread(target=_run, args=(user, session, asst["id"], text), daemon=True).start()
    return {"turn_id": asst["id"], "status": "running"}


def _run(user: dict, session: dict, turn_id: str, text: str) -> None:
    stub = agent_pb2_grpc.AgentStub(channel("agent-server"))
    parts: list[str] = []
    try:
        for event in stub.Run(agent_pb2.Json(payload=json.dumps({
            "session_id": session["id"], "turn_id": turn_id, "agent": session["agent"], "text": text
        }))):
            payload = json.loads(event.json or "{}")
            payload.update({"agent": session["agent"], "session_id": session["id"], "turn_id": turn_id})
            if event.kind == "delta":
                parts.append(payload.get("text", ""))
            publish(user["id"], f"session.{event.kind}" if event.kind != "done" else "session.done", payload)
        exec_op("agent.turns.update", {"id": turn_id, "fields": {"status": "completed", "text": "".join(parts)}})
        if not session.get("title"):
            exec_op("agent.sessions.update", {"id": session["id"], "fields": {"title": text[:30], "updated_at": _now()}})
    except Exception as exc:
        exec_op("agent.turns.update", {"id": turn_id, "fields": {"status": "failed", "text": str(exc)}})
        publish(user["id"], "session.done", {"agent": session["agent"], "session_id": session["id"], "turn_id": turn_id, "status": "failed", "message": str(exc)})


def status() -> dict:
    stores = []
    model = {"status": "down", "message": ""}
    try:
        from pucaibot.pb.data_center.v1 import data_center_pb2_grpc

        found = data_center_pb2_grpc.DataCenterStub(channel("data-center")).GetStoreStatus(common_pb2.Empty())
        stores = [{"name": item.name, "status": item.status, "message": item.message} for item in found.stores]
    except Exception as exc:
        stores = [{"name": "postgres", "status": "down", "message": str(exc)}]
    try:
        probed = agent_pb2_grpc.AgentStub(channel("agent-server")).ProbeModel(common_pb2.Empty())
        model = {"status": probed.status, "message": probed.message}
    except Exception as exc:
        model = {"status": "down", "message": str(exc)}
    return {"ok": True, "stores": stores, "model": model}
