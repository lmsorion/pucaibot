"""author:AI_orion 浏览器直接向 frs 取临时文件、提交上传。令牌用登录 token，guid 放在头里。"""
from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import quote

import grpc
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, Response, StreamingResponse

from pucaibot.common.errors import AppError, HTTP_STATUS
from pucaibot.common.rpc import channel, dumps
from pucaibot.pb.iam.v1 import iam_pb2, iam_pb2_grpc
from pucaibot.pb.knowledge.v1 import knowledge_pb2, knowledge_pb2_grpc
from pucaibot.pb.onsite.v1 import onsite_pb2, onsite_pb2_grpc
from pucaibot.pb.toolpackage.v1 import toolpackage_pb2, toolpackage_pb2_grpc
from pucaibot.services.frs import ftp, service

_RANGE_RE = re.compile(r"bytes=(\d*)-(\d*)")


def disposition(filename: str, fallback: str = "download.bin") -> str:
    # author:AI_orion ASCII 用 filename，中文只用 filename*
    name = str(filename or fallback).replace("\\", "_").replace('"', "").replace("\r", "").replace("\n", "") or fallback
    encoded = quote(name)
    if encoded == name:
        return f'attachment; filename="{name}"'
    return f"attachment; filename*=utf-8''{encoded}"


def _byte_range(header: str, size: int) -> tuple[int, int] | None:
    # author:AI_orion 只认单段 bytes 范围，起止都含在内
    match = _RANGE_RE.fullmatch(str(header or "").strip())
    if match is None or size <= 0:
        return None
    start_raw, end_raw = match.group(1), match.group(2)
    if start_raw == "" and end_raw == "":
        return None
    if start_raw == "":
        suffix = int(end_raw)
        if suffix <= 0:
            return None
        start = max(0, size - suffix)
        return start, size - 1
    start = int(start_raw)
    end = int(end_raw) if end_raw else size - 1
    if start >= size or start < 0 or end < start:
        return None
    return start, min(end, size - 1)


def download_span(header: str | None, size: int) -> tuple[int, int, int, int]:
    # author:AI_orion 浏览器带了 Range 就必须回 206；回整包 200 时下载会停在 0 字节
    total = max(0, int(size or 0))
    if not str(header or "").strip():
        if total <= 0:
            return 200, 0, 0, 0
        return 200, 0, total - 1, total
    parsed = _byte_range(str(header), total)
    if parsed is None:
        return 416, 0, 0, 0
    start, end = parsed
    return 206, start, end, end - start + 1


app = FastAPI()
_MAX = 8 * 1024 ** 3


def install(target: FastAPI) -> None:
    target.mount("/frs", app)


@app.get("/health")
def health():
    return {"ok": True}


def _http(err: AppError) -> HTTPException:
    return HTTPException(status_code=HTTP_STATUS.get(err.name, 502), detail={"error": {"code": err.name, "message": err.message}})


def _token(request: Request) -> str:
    if request.query_params.get("token"):
        raise HTTPException(401, {"error": {"code": "unauthenticated", "message": "不接受查询参数令牌"}})
    header = request.headers.get("authorization", "")
    if header.startswith("Bearer "):
        return header[7:].strip()
    # author:AI_orion 页面拿不到 httponly cookie 的明文，同源请求会自己带上这份登录令牌
    return request.cookies.get("aibot_session", "")


def _user(request: Request) -> dict:
    token = _token(request)
    if not token:
        raise HTTPException(401, {"error": {"code": "unauthenticated", "message": "未登录"}})
    try:
        found = iam_pb2_grpc.IamStub(channel("iam")).Introspect(iam_pb2.TokenRequest(token=token))
    except grpc.RpcError as exc:
        raise HTTPException(401, {"error": {"code": "unauthenticated", "message": "令牌无效"}}) from exc
    return {"id": found.id, "username": found.username, "display_name": found.display_name, "role": found.role}


def _guid(request: Request, ticket: str = "") -> str:
    # author:AI_orion 浏览器点链接带不上自定义头，打包下载把编号放在路径里
    guid = (request.headers.get("x-pucaibot-guid") or ticket or "").strip()
    if not guid:
        raise HTTPException(400, {"error": {"code": "invalid_argument", "message": "缺少消息编号"}})
    return guid


def _file_response(path: Path, filename: str, range_header: str | None):
    size = path.stat().st_size
    status, start, end, length = download_span(range_header, size)
    headers = {
        "Accept-Ranges": "bytes",
        "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff",
        "Content-Disposition": disposition(filename),
    }
    if status == 416:
        headers["Content-Range"] = f"bytes */{size}"
        return Response(status_code=416, headers=headers)
    headers["Content-Length"] = str(length)

    def chunks():
        with path.open("rb") as handle:
            handle.seek(start)
            left = length
            while left > 0:
                blob = handle.read(min(1024 * 1024, left))
                if not blob:
                    break
                left -= len(blob)
                yield blob

    if status == 206:
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
        return StreamingResponse(chunks(), status_code=status, media_type="application/octet-stream", headers=headers)
    # author:AI_orion 整包用文件响应带上 Content-Length，下载栏按真实字节走完才算完成
    headers.pop("Content-Length", None)
    return FileResponse(path, media_type="application/octet-stream", headers=headers)


def _send_file(file_id: str, request: Request, ticket: str = ""):
    user = _user(request)
    guid = _guid(request, ticket)
    try:
        path, filename = service.download_of(file_id, user["id"], guid)
    except AppError as err:
        raise _http(err) from err
    return _file_response(path, filename, request.headers.get("range"))


@app.get("/files/{file_id}")
def download_file(file_id: str, request: Request):
    return _send_file(file_id, request)


@app.get("/files/{file_id}/{ticket}")
def download_file_ticket(file_id: str, ticket: str, request: Request):
    return _send_file(file_id, request, ticket)


def _fail_upload(guid: str, message: str) -> None:
    # author:AI_orion FTP 没写成时，让知识服务把业务文档和索引标成失败
    from pucaibot.common.tickets import get

    row = get(service.up_key(guid))
    if not row or str(row.get("service") or "") != "knowledge-server":
        return
    try:
        knowledge_pb2_grpc.KnowledgeStub(channel("knowledge-server")).CommitUpload(
            knowledge_pb2.Json(payload=dumps({"guid": guid, "failed": True, "message": message}))
        )
    except Exception:
        return


def _commit_upload(guid: str, row: dict) -> None:
    # author:AI_orion 按票据上的业务服务回调；镜像上传仍交给 onsite
    target = str((row or {}).get("service") or "onsite-server")
    if target == "knowledge-server":
        knowledge_pb2_grpc.KnowledgeStub(channel("knowledge-server")).CommitUpload(
            knowledge_pb2.Json(payload=dumps({"guid": guid}))
        )
        return
    if target == "toolpackage-server":
        toolpackage_pb2_grpc.ToolpackageStub(channel("toolpackage-server")).CommitUpload(
            toolpackage_pb2.Json(payload=dumps({"guid": guid}))
        )
        return
    onsite_pb2_grpc.OnsiteStub(channel("onsite-server")).CommitImageUpload(
        onsite_pb2.Json(payload=dumps({"guid": guid}))
    )


@app.api_route("/uploads", methods=["PUT", "POST"])
async def upload_file(request: Request):
    user = _user(request)
    guid = _guid(request)
    offset = int(request.headers.get("x-pucaibot-offset") or "0")
    if offset < 0:
        raise HTTPException(400, {"error": {"code": "invalid_argument", "message": "续传位置无效"}})
    dest = ftp.temp_dir() / f"{guid}.part"
    if offset:
        if not dest.is_file() or dest.stat().st_size != offset:
            raise HTTPException(400, {"error": {"code": "invalid_argument", "message": "续传位置和已接收的长度不一致"}})
        mode = "ab"
    else:
        mode = "wb"
        if dest.exists():
            dest.unlink()
    size = offset
    try:
        with dest.open(mode) as handle:
            async for blob in request.stream():
                if not blob:
                    continue
                size += len(blob)
                if size > _MAX:
                    dest.unlink(missing_ok=True)
                    raise HTTPException(413, {"error": {"code": "too_large", "message": "文件过大"}})
                handle.write(blob)
        service.attach_upload(guid, user["id"], dest, size, offset)
        if request.headers.get("x-pucaibot-final", "1") == "0":
            return {"ok": True, "guid": guid, "status": "pending", "size": size}
        stored = service.finish_upload(guid)
        _commit_upload(guid, stored)
    except AppError as err:
        service.mark_upload(guid, "failed", err.message)
        _fail_upload(guid, err.message)
        raise _http(err) from err
    except grpc.RpcError as exc:
        service.mark_upload(guid, "failed", "入库失败")
        _fail_upload(guid, "入库失败")
        raise HTTPException(502, {"error": {"code": "bad_gateway", "message": "入库失败"}}) from exc
    return {"ok": True, "guid": guid, "status": "done", "size": size}
