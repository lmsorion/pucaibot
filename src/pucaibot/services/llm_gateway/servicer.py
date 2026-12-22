from __future__ import annotations

import json

import grpc

from pucaibot.common.errors import AppError, invalid, unavailable
from pucaibot.common.rpc import abort, loads
from pucaibot.pb.common.v1 import common_pb2
from pucaibot.pb.llm.v1 import llm_pb2, llm_pb2_grpc
from pucaibot.services.llm_gateway.chat import post_chat
from pucaibot.services.llm_gateway.settings import load_llm


class LlmServicer(llm_pb2_grpc.LlmServicer):
    def Probe(self, request, context):
        settings = load_llm()
        if settings is None:
            return common_pb2.ProbeResult(status="down", message="未配置大模型")
        return common_pb2.ProbeResult(status="up", message=settings.chat_model)

    def Complete(self, request, context):
        # author:AI_orion 按 task 选模型，一次补全后把全文交回调用方
        body = loads(request.payload or "")
        settings = load_llm()
        if settings is None:
            abort(context, unavailable("未配置大模型"))
            return
        messages = body.get("messages") or []
        if not messages:
            abort(context, invalid("缺少对话内容"))
            return
        try:
            text = post_chat(settings, settings.model_for(str(body.get("task") or "")), messages)
        except AppError as exc:
            abort(context, exc)
            return
        except Exception:
            abort(context, unavailable("大模型调用失败"))
            return
        if text:
            yield llm_pb2.CompleteEvent(kind="delta", text=text)
        yield llm_pb2.CompleteEvent(kind="done", text="")

    def Embed(self, request, context):
        from pucaibot.common.rpc import guard

        body = json.loads(request.payload or "{}")
        vectors = []
        for text in body.get("texts") or []:
            vectors.append([float((ord(ch) % 17) / 17) for ch in (text or " ")[:8]])
        return guard(context, lambda: llm_pb2.Json(payload=json.dumps({"vectors": vectors, "dim": 8})))


def register(server: grpc.Server) -> None:
    llm_pb2_grpc.add_LlmServicer_to_server(LlmServicer(), server)
