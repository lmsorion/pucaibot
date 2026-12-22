from __future__ import annotations

import json

import grpc

from pucaibot.common.errors import AppError
from pucaibot.common.rpc import abort, iter_chunks
from pucaibot.pb.common.v1 import common_pb2
from pucaibot.pb.data_center.v1 import data_center_pb2
from pucaibot.pb.database_gateway.v1 import database_gateway_pb2_grpc
from pucaibot.services.database_gateway.store import STORE


class DatabaseGatewayServicer(database_gateway_pb2_grpc.DatabaseGatewayServicer):
    def CheckAll(self, request, context):
        return common_pb2.StoreStatus(
            stores=[common_pb2.StoreItem(**item) for item in STORE.check_all()]
        )

    def Exec(self, request, context):
        try:
            payload = json.loads(request.payload_json or "{}")
            result = STORE.exec(request.op, payload, request.txn)
            return common_pb2.ExecResponse(payload_json=json.dumps(result, ensure_ascii=False, default=str))
        except AppError as err:
            abort(context, err)

    def FtpPut(self, request_iterator, context):
        key = ""
        buf = bytearray()
        for msg in request_iterator:
            if msg.key:
                key = msg.key
            buf.extend(msg.data)
        try:
            STORE.ftp_put(key, bytes(buf))
        except AppError as err:
            abort(context, err)
        return data_center_pb2.FtpObject(key=key, size=len(buf))

    def FtpGet(self, request, context):
        try:
            blob = STORE.ftp_get(request.key)
        except AppError as err:
            abort(context, err)
            return
        for chunk in iter_chunks(blob):
            yield chunk

    def FtpDelete(self, request, context):
        STORE.ftp_delete(request.key)
        return common_pb2.Empty()

    def ReplaceVectors(self, request, context):
        items = [
            {
                "pk": item.pk,
                "doc_id": item.doc_id,
                "ordinal": item.ordinal,
                "filename": item.filename,
                "kind": item.kind,
                "section": item.section,
                "text": item.text,
                "image_key": item.image_key,
                "project": item.project,
                "site_version": item.site_version,
                "guid": item.guid,
            }
            for item in request.items
        ]
        try:
            count = STORE.replace_vectors(request.collection, request.doc_id, request.filename, items)
        except AppError as err:
            abort(context, err)
        return data_center_pb2.Count(count=count)

    def SearchVectors(self, request, context):
        try:
            rows = STORE.search_vectors(request.collection, request.query_text, request.top_k or 4, request.kind)
        except AppError as err:
            abort(context, err)
        return data_center_pb2.VectorHits(
            items=[
                data_center_pb2.VectorItem(
                    pk=row.get("pk", ""),
                    doc_id=row.get("doc_id", ""),
                    ordinal=int(row.get("ordinal") or 0),
                    filename=row.get("filename", ""),
                    kind=row.get("kind", ""),
                    section=row.get("section", ""),
                    text=row.get("text", ""),
                    image_key=row.get("image_key", ""),
                )
                for row in rows
            ]
        )

    def DeleteVectors(self, request, context):
        try:
            STORE.delete_vectors(request.collection, request.doc_id, request.filename)
        except AppError as err:
            abort(context, err)
        return common_pb2.Empty()


def register(server: grpc.Server) -> None:
    database_gateway_pb2_grpc.add_DatabaseGatewayServicer_to_server(DatabaseGatewayServicer(), server)
