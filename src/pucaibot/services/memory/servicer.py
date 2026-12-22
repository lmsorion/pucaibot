from __future__ import annotations

import json

import grpc

from pucaibot.common.dc import exec_op
from pucaibot.common.rpc import guard
from pucaibot.pb.memory.v1 import memory_pb2, memory_pb2_grpc
from pucaibot.pb.mcp.v1 import mcp_pb2, mcp_pb2_grpc


class MemoryServicer(memory_pb2_grpc.MemoryServicer):
    def Load(self, request, context):
        def run():
            body = json.loads(request.payload or "{}")
            short = exec_op("redis.list.get", {"key": f"memory-{body.get('session_id')}"}) or {"items": []}
            long = exec_op("memory.user.get", body) or {"summary": ""}
            return memory_pb2.Json(payload=json.dumps({"short_term": short["items"], "long_term": long.get("summary", "")}, ensure_ascii=False))
        return guard(context, run)

    def Save(self, request, context):
        def run():
            body = json.loads(request.payload or "{}")
            exec_op("redis.list.append", {"key": f"memory-{body['session_id']}", "value": {"role": "user", "text": body.get("user_text", "")}})
            exec_op("memory.user.upsert", {"user_id": body["user_id"], "agent": body["agent"], "summary": body.get("assistant_text", "")[:2000]})
            return memory_pb2.Json(payload=json.dumps({"summary_updated": True}))
        return guard(context, run)


def register_memory(server: grpc.Server) -> None:
    memory_pb2_grpc.add_MemoryServicer_to_server(MemoryServicer(), server)


# Compatibility registration must use the real MCP runtime, including test harnesses.
from pucaibot.services.mcp.main import McpServicer, register_mcp
