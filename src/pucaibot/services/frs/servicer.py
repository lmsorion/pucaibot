from __future__ import annotations

import grpc

from pucaibot.common.errors import AppError
from pucaibot.common.rpc import abort
from pucaibot.pb.common.v1 import common_pb2
from pucaibot.pb.frs.v1 import frs_pb2, frs_pb2_grpc
from pucaibot.services.frs import ftp, service


def _ticket(row: dict):
    return frs_pb2.FileTicket(file_id=row["file_id"], filename=row["filename"], guid=row["guid"])


class FrsServicer(frs_pb2_grpc.FrsServicer):
    def PrepareDownload(self, request, context):
        try:
            return _ticket(service.prepare_download(request.user_id, request.guid, request.ftp_key, request.filename))
        except AppError as err:
            abort(context, err)

    def Stage(self, request_iterator, context):
        # author:AI_orion 先读说明，后面的分片直接落盘，不把整包收进内存
        iterator = iter(request_iterator)
        meta = None
        for msg in iterator:
            if msg.WhichOneof("part") == "meta":
                meta = msg.meta
                break

        def chunks():
            for msg in iterator:
                if msg.WhichOneof("part") == "chunk" and msg.chunk.data:
                    yield msg.chunk.data

        try:
            if meta is None:
                from pucaibot.common.errors import invalid

                raise invalid("缺少文件说明")
            return _ticket(service.stage(meta.user_id, meta.guid, meta.filename, meta.ftp_key, chunks()))
        except AppError as err:
            abort(context, err)

    def AllowUpload(self, request, context):
        try:
            service.allow_upload(request.guid)
            return common_pb2.Empty()
        except AppError as err:
            abort(context, err)

    def PutObject(self, request, context):
        try:
            ftp.store_bytes(request.ftp_key, request.data)
            return common_pb2.Empty()
        except AppError as err:
            abort(context, err)

    def DeleteMonitorPackage(self, request, context):
        from pucaibot.services.frs.monitor_cleanup import delete_monitor_package
        try:
            delete_monitor_package(request.package_id)
            return common_pb2.Empty()
        except AppError as err:
            abort(context, err)

    def DeleteManualFiles(self, request, context):
        from pucaibot.services.frs.manual_cleanup import delete_manual_files

        try:
            delete_manual_files(request.manual_id, request.keys)
            return common_pb2.Empty()
        except AppError as err:
            abort(context, err)

    def Pull(self, request, context):
        import uuid

        path = ftp.temp_dir() / ("pull-" + uuid.uuid4().hex)
        try:
            ftp.pull_to(request.ftp_key, path)
            first = True
            with path.open("rb") as handle:
                while True:
                    blob = handle.read(1024 * 1024)
                    if not blob and not first:
                        break
                    yield common_pb2.ByteChunk(data=blob, total=path.stat().st_size if first else 0)
                    first = False
                    if not blob:
                        break
        except AppError as err:
            abort(context, err)
        finally:
            path.unlink(missing_ok=True)


def register(server: grpc.Server) -> None:
    service.start_sweeper()
    frs_pb2_grpc.add_FrsServicer_to_server(FrsServicer(), server)
