"""author:AI_orion 业务服务调用 frs 的客户端。"""
from __future__ import annotations

from pathlib import Path

import grpc

from pucaibot.common.errors import AppError, bad_gateway
from pucaibot.common.rpc import channel, split_status
from pucaibot.pb.common.v1 import common_pb2
from pucaibot.pb.frs.v1 import frs_pb2, frs_pb2_grpc


def _stub():
    return frs_pb2_grpc.FrsStub(channel("frs"))


def _raise(exc: grpc.RpcError) -> None:
    name, message = split_status(exc.details() or "")
    raise AppError(name, message, exc.code() or grpc.StatusCode.INTERNAL)


def prepare_download(user_id: str, guid: str, ftp_key: str, filename: str) -> dict:
    try:
        found = _stub().PrepareDownload(
            frs_pb2.PrepareDownloadRequest(user_id=user_id, guid=guid, ftp_key=ftp_key, filename=filename)
        )
    except grpc.RpcError as exc:
        _raise(exc)
    return {"file_id": found.file_id, "filename": found.filename, "guid": found.guid}


def stage_file(user_id: str, guid: str, filename: str, ftp_key: str, path: Path) -> dict:
    def chunks():
        yield frs_pb2.StageRequest(
            meta=frs_pb2.StageMeta(user_id=user_id, guid=guid, filename=filename, ftp_key=ftp_key)
        )
        with path.open("rb") as handle:
            while True:
                blob = handle.read(1024 * 1024)
                if not blob:
                    break
                yield frs_pb2.StageRequest(chunk=common_pb2.FileChunk(data=blob))

    try:
        found = _stub().Stage(chunks())
    except grpc.RpcError as exc:
        _raise(exc)
    if not found.file_id:
        raise bad_gateway("临时文件没有生成")
    return {"file_id": found.file_id, "filename": found.filename, "guid": found.guid}


def allow_upload(guid: str) -> None:
    try:
        _stub().AllowUpload(frs_pb2.AllowUploadRequest(guid=guid))
    except grpc.RpcError as exc:
        _raise(exc)


def put_object(ftp_key: str, blob: bytes) -> None:
    try:
        _stub().PutObject(frs_pb2.PutObjectRequest(ftp_key=ftp_key, data=blob))
    except grpc.RpcError as exc:
        _raise(exc)


def pull_to(ftp_key: str, dest: Path, *, timeout: float | None = None) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        stream = _stub().Pull(frs_pb2.PullRequest(ftp_key=ftp_key), timeout=timeout)
        with dest.open("wb") as handle:
            for chunk in stream:
                if chunk.data:
                    handle.write(chunk.data)
    except grpc.RpcError as exc:
        dest.unlink(missing_ok=True)
        _raise(exc)
    if not dest.is_file():
        raise bad_gateway("没有拉到文件")


def delete_monitor_package(package_id: str) -> None:
    # 作者：连茂森（AI）。RPC只接受包编号，禁止调用方指定任意FTP路径。
    from pucaibot.services.frs.monitor_cleanup import _package_id
    package_id = _package_id(package_id)
    try:
        _stub().DeleteMonitorPackage(frs_pb2.MonitorPackageRequest(package_id=package_id), timeout=180)
    except grpc.RpcError as exc:
        _raise(exc)


def delete_manual_files(manual_id: str, keys: list[str]) -> None:
    try:
        _stub().DeleteManualFiles(frs_pb2.ManualFilesRequest(manual_id=manual_id, keys=keys), timeout=180)
    except grpc.RpcError as exc:
        _raise(exc)
