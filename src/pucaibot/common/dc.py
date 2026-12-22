from __future__ import annotations

import json

from pucaibot.common.config import addr
from pucaibot.common.rpc import channel, metadata_of
from pucaibot.pb.common.v1 import common_pb2
from pucaibot.pb.data_center.v1 import data_center_pb2, data_center_pb2_grpc


def stub():
    return data_center_pb2_grpc.DataCenterStub(channel("data-center"))


def exec_op(op: str, payload: dict | None = None, txn: bool = False):
    response = stub().Exec(
        common_pb2.ExecRequest(op=op, payload_json=json.dumps(payload or {}, ensure_ascii=False), txn=txn)
    )
    if not response.payload_json:
        return None
    return json.loads(response.payload_json)


def ftp_put(key: str, blob: bytes) -> None:
    def chunks():
        yield data_center_pb2.FtpPutRequest(key=key)
        step = 1024 * 1024
        for i in range(0, max(len(blob), 1), step):
            piece = blob[i : i + step]
            if piece:
                yield data_center_pb2.FtpPutRequest(data=piece)
        if not blob:
            return

    stub().FtpPut(chunks())


def ftp_get(key: str) -> bytes:
    out = bytearray()
    for chunk in stub().FtpGet(data_center_pb2.FtpGetRequest(key=key)):
        out.extend(chunk.data)
    return bytes(out)


def ftp_delete(key: str) -> None:
    stub().FtpDelete(data_center_pb2.FtpKey(key=key))


def publish(user_id: str, event_type: str, payload: dict) -> None:
    from pucaibot.pb.wsas.v1 import wsas_pb2, wsas_pb2_grpc

    try:
        wsas_pb2_grpc.WsasStub(channel("wsas")).Publish(
            wsas_pb2.PublishRequest(
                user_id=user_id,
                type=event_type,
                payload_json=json.dumps(payload, ensure_ascii=False),
            )
        )
    except grpc_error():
        return


def grpc_error():
    import grpc

    return grpc.RpcError


def user_md(user: dict):
    return metadata_of(user)
