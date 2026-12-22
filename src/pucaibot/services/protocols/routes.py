"""协议速览的上传、服务分类管理、沙箱预览和原文件下载接口。"""
from __future__ import annotations

from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException

from pucaibot.common.errors import AppError, HTTP_STATUS
from pucaibot.services.has.clients import _user
from pucaibot.services.protocols import repo

router = APIRouter(prefix="/api/protocols")
_PRIVATE_HEADERS = {
    "Cache-Control": "private, no-store",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}
_PREVIEW_CSP = "sandbox allow-scripts allow-popups allow-downloads"
_MAX_BATCH_FILES = 20
_MAX_REQUEST_SIZE = 50 * 1024 * 1024
_UPLOAD_LIMIT_MESSAGE = "单次上传的协议文件合计不能超过 50 MiB"


async def _run(operation, *args, **kwargs):
    try:
        return await run_in_threadpool(operation, *args, **kwargs)
    except AppError as exc:
        raise HTTPException(HTTP_STATUS.get(exc.name, 502), exc.message) from exc


def _public(row: dict, actor: dict) -> dict:
    item = {key: row[key] for key in (
        "id", "service_name", "title", "description", "filename", "uploader", "updated_at", "size",
    )}
    return {**item, "can_manage": actor["id"] == row["created_by"] or actor["role"] == "admin"}


async def _parse_upload(request: Request, *, require_service: bool = False):
    max_body = _MAX_REQUEST_SIZE + 1024 * 1024
    try:
        if int(request.headers.get("content-length", "0")) > max_body:
            raise HTTPException(413, _UPLOAD_LIMIT_MESSAGE)
    except ValueError as exc:
        raise HTTPException(400, "上传表单无效") from exc

    received = 0
    too_large_flag = False

    async def receive():
        nonlocal received, too_large_flag
        message = await request.receive()
        if message["type"] == "http.request":
            received += len(message.get("body", b""))
            if received > max_body:
                too_large_flag = True
                raise MultiPartException(_UPLOAD_LIMIT_MESSAGE)
        return message

    limited = Request(request.scope, receive=receive)
    try:
        form = await limited.form(max_files=_MAX_BATCH_FILES, max_fields=8)
    except (HTTPException, MultiPartException, ValueError) as exc:
        if too_large_flag:
            raise HTTPException(413, _UPLOAD_LIMIT_MESSAGE) from exc
        raise HTTPException(400, "上传表单无效") from exc

    try:
        files = [item for item in form.getlist("file") if isinstance(item, UploadFile) and item.filename]
        if not files:
            raise HTTPException(400, "请选择要上传的 HTML 协议文件")
        if len(files) > _MAX_BATCH_FILES:
            raise HTTPException(413, f"单次最多上传 {_MAX_BATCH_FILES} 份协议文件")

        fields = {}
        for name in ("service_name", "title", "description"):
            values = form.getlist(name)
            if len(values) > 1 or (values and not isinstance(values[0], str)):
                raise HTTPException(400, "表单字段格式无效")
            if values:
                fields[name] = values[0]

        if require_service and not (fields.get("service_name") or "").strip():
            raise HTTPException(400, "请填写或选择所属服务")

        uploads: list[tuple[str, bytes]] = []
        total = 0
        for upload in files:
            data = await upload.read(repo.MAX_FILE_SIZE + 1)
            if len(data) > repo.MAX_FILE_SIZE:
                raise HTTPException(413, "单个协议文件不能超过 30 MiB")
            total += len(data)
            if total > _MAX_REQUEST_SIZE:
                raise HTTPException(413, _UPLOAD_LIMIT_MESSAGE)
            uploads.append((upload.filename, data))
        return uploads, fields
    finally:
        await form.close()


@router.get("")
async def list_protocols(request: Request, q: str = "", service: str = ""):
    user = await _user(request)
    items, services = await _run(repo.list_protocols, q, service)
    return {
        "items": [_public(row, user) for row in items],
        "services": services,
    }


@router.post("", status_code=201)
async def create_protocol(request: Request):
    user = await _user(request)
    uploads, fields = await _parse_upload(request, require_service=True)
    service_name = fields.get("service_name", "")
    title = fields.get("title", "") if len(uploads) == 1 else ""
    description = fields.get("description", "")
    rows = []
    for filename, original in uploads:
        row = await _run(
            repo.create_protocol,
            filename,
            original,
            service_name,
            user,
            title=title,
            description=description,
        )
        rows.append(_public(row, user))
    return rows[0] if len(rows) == 1 else {"items": rows}


@router.patch("/{protocol_id}")
async def update_protocol(protocol_id: str, request: Request):
    user = await _user(request)
    try:
        body = await request.json()
    except ValueError as exc:
        raise HTTPException(400, "协议信息格式无效") from exc
    allowed = {"title", "service_name", "description"}
    if not isinstance(body, dict) or not body or body.keys() - allowed or any(
        not isinstance(value, str) for value in body.values()
    ):
        raise HTTPException(400, "协议信息格式无效")
    row = await _run(repo.update_protocol, protocol_id, user, **body)
    return _public(row, user)


@router.put("/{protocol_id}/file")
async def replace_protocol(protocol_id: str, request: Request):
    user = await _user(request)
    uploads, _ = await _parse_upload(request)
    if len(uploads) != 1:
        raise HTTPException(400, "替换协议时只能上传一个 HTML 文件")
    filename, original = uploads[0]
    row = await _run(repo.replace_protocol, protocol_id, filename, original, user)
    return _public(row, user)


@router.delete("/{protocol_id}", status_code=204)
async def delete_protocol(protocol_id: str, request: Request):
    user = await _user(request)
    await _run(repo.delete_protocol, protocol_id, user)
    return Response(status_code=204)


@router.get("/{protocol_id}/preview")
async def preview_protocol(protocol_id: str, request: Request):
    await _user(request)
    _, html_text = await _run(repo.get_preview, protocol_id)
    headers = {**_PRIVATE_HEADERS, "Content-Security-Policy": _PREVIEW_CSP}
    return Response(html_text.encode("utf-8"), media_type="text/html; charset=utf-8", headers=headers)


@router.get("/{protocol_id}/download")
async def download_protocol(protocol_id: str, request: Request):
    await _user(request)
    filename, content = await _run(repo.get_download, protocol_id)
    headers = {
        **_PRIVATE_HEADERS,
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename, safe='')}",
    }
    return Response(content, media_type="application/octet-stream", headers=headers)
