from __future__ import annotations

from pucaibot.common.errors import invalid
from pucaibot.common.parse_progress import bind, reset
from pucaibot.common.rpc import guard
from pucaibot.pb.deepdoc.v1 import deepdoc_pb2, deepdoc_pb2_grpc
from pucaibot.services.deepdoc.engine import parse_document
from pucaibot.services.deepdoc.limits import MAX_MESSAGE


class DeepdocServicer(deepdoc_pb2_grpc.DeepdocServicer):
    def Parse(self, request, context):
        key = ""
        for item in context.invocation_metadata():
            if item.key == "x-progress-key":
                key = item.value or ""

        def run():
            # author:AI_orion 进度键只在这一次解析里有效，解析结束就清掉
            token = bind(key)
            try:
                blob = request.content or b""
                if len(blob) > MAX_MESSAGE:
                    raise invalid("文件超过解析服务单次大小限制")
                text = parse_document(request.filename or "", blob)
                return deepdoc_pb2.ParseResponse(text=text)
            finally:
                reset(token)

        return guard(context, run)


def register(server) -> None:
    deepdoc_pb2_grpc.add_DeepdocServicer_to_server(DeepdocServicer(), server)
