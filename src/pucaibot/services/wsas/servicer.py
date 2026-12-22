from __future__ import annotations

import grpc

from pucaibot.common.rpc import guard
from pucaibot.pb.common.v1 import common_pb2
from pucaibot.services.wsas import hub
from pucaibot.pb.wsas.v1 import wsas_pb2_grpc


class WsasServicer(wsas_pb2_grpc.WsasServicer):
    def Publish(self, request, context):
        return guard(context, lambda: (hub.publish(request.user_id, request.type, request.payload_json), common_pb2.Empty())[1])

    def Disconnect(self, request, context):
        hub.disconnect(request.conn_id, request.reason)
        return common_pb2.Empty()


def register(server: grpc.Server) -> None:
    wsas_pb2_grpc.add_WsasServicer_to_server(WsasServicer(), server)
