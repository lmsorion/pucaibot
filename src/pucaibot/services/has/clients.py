"""author:AI_orion 下游 gRPC 客户端，以及把 RpcError 转成 HTTP 的公共调用。"""
from __future__ import annotations

import json

import grpc
from fastapi import HTTPException, Request

from pucaibot.common.errors import HTTP_STATUS
from pucaibot.common.rpc import channel, log_rpc_error, metadata_of, split_status
from pucaibot.pb.agent_session.v1 import agent_session_pb2_grpc
from pucaibot.pb.iam.v1 import iam_pb2, iam_pb2_grpc
from pucaibot.pb.knowledge.v1 import knowledge_pb2_grpc
from pucaibot.pb.note.v1 import note_pb2_grpc
from pucaibot.pb.onsite.v1 import onsite_pb2_grpc
from pucaibot.pb.puc_version.v1 import puc_version_pb2_grpc
from pucaibot.pb.sim_control.v1 import sim_control_pb2_grpc
from pucaibot.pb.suggestion.v1 import suggestion_pb2_grpc
from pucaibot.pb.toolpackage.v1 import toolpackage_pb2_grpc


def iam():
    return iam_pb2_grpc.IamStub(channel("iam"))


def knowledge():
    return knowledge_pb2_grpc.KnowledgeStub(channel("knowledge-server"))


def agent():
    from pucaibot.pb.agent.v1 import agent_pb2_grpc

    return agent_pb2_grpc.AgentStub(channel("agent-server"))


def toolpackage():
    return toolpackage_pb2_grpc.ToolpackageStub(channel("toolpackage-server"))


def sessions():
    return agent_session_pb2_grpc.AgentSessionStub(channel("agent-session"))


def onsite():
    return onsite_pb2_grpc.OnsiteStub(channel("onsite-server"))


def notes():
    return note_pb2_grpc.NoteStub(channel("note-server"))


def suggestions():
    return suggestion_pb2_grpc.SuggestionStub(channel("suggestion-server"))


def versions():
    return puc_version_pb2_grpc.PucVersionStub(channel("puc-version-server"))


def sims():
    return sim_control_pb2_grpc.SimControlStub(channel("sim-control"))


def _http(exc: grpc.RpcError):
    name, message = split_status(exc.details() or "")
    raise HTTPException(status_code=HTTP_STATUS.get(name, 502), detail={"error": {"code": name, "message": message}})


def _md(user: dict):
    return metadata_of(user)


def _rpc_name(method) -> str:
    raw = getattr(method, "_method", "")
    if isinstance(raw, bytes):
        return raw.decode("ascii", "replace")
    return str(raw or "")


def _call(method, request, user=None):
    try:
        return method(request, metadata=_md(user) if user else [])
    except grpc.RpcError as exc:
        log_rpc_error(exc, method=_rpc_name(method))
        _http(exc)


def _body(message) -> dict:
    if hasattr(message, "payload"):
        return json.loads(message.payload or "{}")
    return {}


async def _user(request: Request) -> dict:
    if request.query_params.get("token"):
        raise HTTPException(401, {"error": {"code": "unauthenticated", "message": "不接受查询参数令牌"}})
    cached = getattr(request.state, "pucaibot_user", None)
    if cached:
        return cached
    header = request.headers.get("authorization", "")
    token = header[7:].strip() if header.startswith("Bearer ") else request.cookies.get("aibot_session", "")
    if not token:
        raise HTTPException(401, {"error": {"code": "unauthenticated", "message": "未登录"}})
    try:
        found = iam().Introspect(iam_pb2.TokenRequest(token=token))
    except grpc.RpcError as exc:
        _http(exc)
    return {"id": found.id, "username": found.username, "display_name": found.display_name, "role": found.role}


def _token(request: Request) -> str:
    header = request.headers.get("authorization", "")
    if not header.startswith("Bearer "):
        raise HTTPException(401, {"error": {"code": "unauthenticated", "message": "未登录"}})
    return header[7:].strip()
