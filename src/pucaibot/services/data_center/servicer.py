from __future__ import annotations

import json

import grpc

from pucaibot.common.errors import AppError
from pucaibot.common.rpc import abort, channel
from pucaibot.pb.common.v1 import common_pb2
from pucaibot.pb.data_center.v1 import data_center_pb2, data_center_pb2_grpc
from pucaibot.pb.database_gateway.v1 import database_gateway_pb2_grpc


def _gw():
    return database_gateway_pb2_grpc.DatabaseGatewayStub(channel("database-gateway"))


class DataCenterServicer(data_center_pb2_grpc.DataCenterServicer):
    def GetStoreStatus(self, request, context):
        return _gw().CheckAll(common_pb2.Empty())

    def Exec(self, request, context):
        return _gw().Exec(request)

    def FtpPut(self, request_iterator, context):
        return _gw().FtpPut(request_iterator)

    def FtpGet(self, request, context):
        for chunk in _gw().FtpGet(request):
            yield chunk

    def FtpDelete(self, request, context):
        return _gw().FtpDelete(request)

    def SearchChunkText(self, request, context):
        # author:AI_orion 全文检索只读分块，经 gateway 的操作号，不回调 knowledge-server
        response = _gw().Exec(
            common_pb2.ExecRequest(
                op="knowledge.chunks.search",
                payload_json=json.dumps({"query": request.query, "top_k": request.top_k, "kind": request.kind}),
            )
        )
        rows = json.loads(response.payload_json).get("items", [])
        return data_center_pb2.ChunkHits(
            items=[
                data_center_pb2.ChunkHit(
                    document_id=row["document_id"],
                    ordinal=row["ordinal"],
                    filename=row.get("filename", ""),
                    section=row.get("section", ""),
                    text=row.get("text", ""),
                    image_key=row.get("image_key", ""),
                    kind=row.get("kind", ""),
                )
                for row in rows
            ]
        )

    def ReplaceVectors(self, request, context):
        return _gw().ReplaceVectors(request)

    def SearchVectors(self, request, context):
        return _gw().SearchVectors(request)

    def DeleteVectors(self, request, context):
        return _gw().DeleteVectors(request)


def register(server: grpc.Server) -> None:
    data_center_pb2_grpc.add_DataCenterServicer_to_server(DataCenterServicer(), server)
