"""author:AI_orion 工作台、知识库对话、外场对话和 MCP，都转到 agent-session。"""
from __future__ import annotations

from fastapi import APIRouter, Request

from pucaibot.common.rpc import dumps
from pucaibot.pb.agent_session.v1 import agent_session_pb2
from pucaibot.pb.common.v1 import common_pb2
from pucaibot.services.has.clients import _body, _call, _user, sessions

router = APIRouter()


@router.get("/api/v1/workbench/status")
async def workbench(request: Request):
    user = await _user(request)
    return _body(_call(sessions().GetStatus, common_pb2.Empty(), user))


@router.post("/api/v1/{chat}/sessions")
async def create_chat(chat: str, request: Request):
    user = await _user(request)
    body = await request.json()
    body["agent"] = "onsite" if chat == "onsite-chat" else "knowledge"
    return _body(_call(sessions().CreateSession, agent_session_pb2.Json(payload=dumps(body)), user))


@router.get("/api/v1/{chat}/sessions")
async def list_chat(chat: str, request: Request):
    user = await _user(request)
    agent = "onsite" if chat == "onsite-chat" else "knowledge"
    return _body(_call(sessions().ListSessions, agent_session_pb2.Json(payload=dumps({"agent": agent})), user))


@router.post("/api/v1/{chat}/sessions/{session_id}/turns")
async def start_turn(chat: str, session_id: str, request: Request):
    user = await _user(request)
    body = await request.json()
    body["session_id"] = session_id
    return _body(_call(sessions().StartTurn, agent_session_pb2.Json(payload=dumps(body)), user))


@router.get("/api/v1/mcp/servers")
async def mcp_get(request: Request):
    from pucaibot.services.has.compat.mcp import status
    return await status(request)


@router.put("/api/v1/mcp/servers")
async def mcp_put(request: Request):
    from pucaibot.services.has.compat.mcp import save_servers
    return await save_servers(request)
