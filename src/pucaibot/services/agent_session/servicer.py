from __future__ import annotations

import json

import grpc

from pucaibot.pb.agent_session.v1 import agent_session_pb2, agent_session_pb2_grpc
from pucaibot.common.rpc import guard, user_from_context
from pucaibot.services.agent_session import service


def _json(obj):
    return agent_session_pb2.Json(payload=json.dumps(obj, ensure_ascii=False, default=str))


class AgentSessionServicer(agent_session_pb2_grpc.AgentSessionServicer):
    def CreateSession(self, request, context):
        user = user_from_context(context)
        body = json.loads(request.payload or "{}")
        return guard(context, lambda: _json(service.create_session(user, body["agent"], body.get("title", ""))))

    def ListSessions(self, request, context):
        user = user_from_context(context)
        body = json.loads(request.payload or "{}")
        return guard(context, lambda: _json(service.list_sessions(user, body["agent"])))

    def GetSession(self, request, context):
        user = user_from_context(context)
        return guard(context, lambda: _json(service.get_session(user, request.id, "")))

    def StartTurn(self, request, context):
        user = user_from_context(context)
        body = json.loads(request.payload or "{}")
        return guard(context, lambda: _json(service.start_turn(user, body)))

    def GetStatus(self, request, context):
        return guard(context, lambda: _json(service.status()))

    def Confirm(self, request, context):
        return _json({"turn_id": "", "status": "running"})

    def CancelTurn(self, request, context):
        return _json({"ok": True})

    def DeleteSession(self, request, context):
        user = user_from_context(context)
        return guard(context, lambda: _json(service.delete_session(user, request.id)))

    def _mcp(self, method, request, context):
        from pucaibot.common.rpc import channel, metadata_of
        from pucaibot.pb.mcp.v1 import mcp_pb2_grpc
        stub = mcp_pb2_grpc.McpStub(channel("mcp-server"))
        try:
            result = getattr(stub, method)(request, metadata=metadata_of(user_from_context(context)), timeout=10)
        except grpc.RpcError as exc:
            return context.abort(exc.code(), exc.details())
        return agent_session_pb2.Json(payload=result.payload)

    def ListMcpServers(self, request, context):
        return self._mcp("ListServers", request, context)

    def PutMcpServers(self, request, context):
        # Persisted configuration is owned by HAS; this RPC accepts reload/reconnect.
        from pucaibot.pb.mcp.v1 import mcp_pb2
        return self._mcp("PutServers", mcp_pb2.Json(payload=request.payload), context)

    def ListMcpTools(self, request, context):
        return self._mcp("ListTools", request, context)

    def UploadAttachment(self, request_iterator, context):
        return _json({"image_id": "pending"})

    def GetAttachment(self, request, context):
        from pucaibot.common.rpc import iter_chunks
        yield from iter_chunks(b"")


def register(server: grpc.Server) -> None:
    agent_session_pb2_grpc.add_AgentSessionServicer_to_server(AgentSessionServicer(), server)
