from __future__ import annotations

import ast
import json
import operator
from datetime import datetime, timezone

import grpc

from pucaibot.common.errors import invalid, missing
from pucaibot.common.rpc import guard
from pucaibot.pb.function_tool.v1 import function_tool_pb2, function_tool_pb2_grpc

_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.USub: operator.neg,
}


def _eval(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_eval(node.left), _eval(node.right))
    if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_eval(node.operand))
    raise invalid("表达式不合法")


def _calc(arguments: dict) -> str:
    expr = str(arguments.get("expression") or "")
    if len(expr) > 200:
        raise invalid("表达式过长")
    return str(_eval(ast.parse(expr, mode="eval").body))


TOOLS = [
    {"name": "clock", "description": "当前 UTC 时间", "risk": "read"},
    {"name": "calc", "description": "四则运算", "risk": "read"},
]


class FunctionToolServicer(function_tool_pb2_grpc.FunctionToolServicer):
    def List(self, request, context):
        return function_tool_pb2.Json(payload=json.dumps({"items": TOOLS}, ensure_ascii=False))

    def Call(self, request, context):
        def run():
            body = json.loads(request.payload or "{}")
            name = body.get("name")
            args = json.loads(body.get("arguments_json") or "{}")
            if name == "clock":
                text = datetime.now(timezone.utc).isoformat()
            elif name == "calc":
                text = _calc(args)
            else:
                raise missing("未知工具")
            return function_tool_pb2.Json(payload=json.dumps({"text": text}))

        return guard(context, run)


def register(server: grpc.Server) -> None:
    function_tool_pb2_grpc.add_FunctionToolServicer_to_server(FunctionToolServicer(), server)
