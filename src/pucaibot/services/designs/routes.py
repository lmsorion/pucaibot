"""author:AI_orion 方案设计的上传、管理和原文预览接口。"""
from __future__ import annotations

from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException

from pucaibot.common.errors import AppError, HTTP_STATUS
from pucaibot.services.designs import bundle, export_jobs, repo
from pucaibot.services.has.clients import _user

router = APIRouter(prefix="/api/designs")
_PRIVATE_HEADERS = {
    "Cache-Control": "private, no-store",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}
_MAX_REQUEST_FILES_SIZE = 60 * 1024 * 1024
_UPLOAD_LIMIT_MESSAGE = "主方案和本次上传的附录合计不能超过 60 MiB"


async def _run(operation, *args, **kwargs):
    try:
        return await run_in_threadpool(operation, *args, **kwargs)
    except AppError as exc:
        raise HTTPException(HTTP_STATUS.get(exc.name, 502), exc.message) from exc


def _public(row: dict, actor: dict) -> dict:
    item = {key: row[key] for key in (
        "id", "title", "filename", "uploader", "updated_at", "size",
        "project_id", "project_name", "branch_id", "branch_name", "base_version_id", "base_version_name",
        "attachment_count",
    )}
    return {**item, "can_manage": actor["id"] == row["created_by"] or actor["role"] == "admin"}


async def _upload(request: Request, *, with_labels: bool = False):
    max_body = _MAX_REQUEST_FILES_SIZE + 1024 * 1024
    try:
        if int(request.headers.get("content-length", "0")) > max_body:
            raise HTTPException(413, _UPLOAD_LIMIT_MESSAGE)
    except ValueError as exc:
        raise HTTPException(400, "上传表单无效") from exc
    received = 0
    too_large = False

    async def receive():
        nonlocal received, too_large
        message = await request.receive()
        if message["type"] == "http.request":
            received += len(message.get("body", b""))
            if received > max_body:
                too_large = True
                raise MultiPartException(_UPLOAD_LIMIT_MESSAGE)
        return message

    limited = Request(request.scope, receive=receive)
    try:
        form = await limited.form(max_files=20 + repo.MAX_ATTACHMENT_COUNT, max_fields=8)
    except (HTTPException, MultiPartException, ValueError) as exc:
        if too_large:
            raise HTTPException(413, _UPLOAD_LIMIT_MESSAGE) from exc
        raise HTTPException(400, "上传表单无效") from exc
    try:
        files = [item for item in form.getlist("file") if isinstance(item, UploadFile) and item.filename]
        if not files:
            raise HTTPException(400, "请选择要上传的方案文件")
        labels = {}
        if with_labels:
            for field in ("project_id", "base_version_id", "branch_id", "title"):
                values = form.getlist(field)
                if len(values) > 1 or (values and not isinstance(values[0], str)):
                    raise HTTPException(400, "方案分类格式无效")
                if values:
                    labels[field] = values[0]
        uploads = []
        for file in files:
            filename = await _run(bundle.filename_for_upload, file.filename)
            original = await file.read(bundle.MAX_UPLOAD + 1)
            prepared = await _run(bundle.prepare_uploads, filename, original)
            uploads.extend((item, filename, original) for item in prepared)
        if len(uploads) > 20:
            raise HTTPException(413, "单次最多上传 20 份 Markdown")
        attachments = []
        total = sum(len(original) for _, _, original in uploads)
        for attachment in form.getlist("attachments"):
            if not isinstance(attachment, UploadFile) or not attachment.filename:
                raise HTTPException(400, "附录文件无效")
            name = attachment.filename.replace("\\", "/").rsplit("/", 1)[-1].strip()
            data = await attachment.read(repo.MAX_ATTACHMENT_SIZE + 1)
            if len(data) > repo.MAX_ATTACHMENT_SIZE:
                raise HTTPException(413, "单个附录不能超过 30 MiB")
            total += len(data)
            if total > _MAX_REQUEST_FILES_SIZE:
                raise HTTPException(413, _UPLOAD_LIMIT_MESSAGE)
            attachments.append((name, data))
        return uploads, labels, attachments
    finally:
        await form.close()


@router.get("")
async def list_designs(request: Request, q: str = ""):
    user = await _user(request)
    return {"items": [_public(row, user) for row in await _run(repo.list_designs, q)]}


@router.post("", status_code=201)
async def create_design(request: Request):
    user = await _user(request)
    uploads, labels, attachments = await _upload(request, with_labels=True)
    title = labels.pop("title", "")
    rows = []
    for item, filename, original in uploads:
        effective_title = title or filename.rsplit("/", 1)[-1].rsplit(".", 1)[0]
        row = await _run(repo.create_design, item.filename or filename, original, item.bundle.markdown,
                         item.bundle.assets, user, base_path=item.bundle.base_path,
                         attachments=attachments if len(uploads) == 1 else (), title=effective_title, **labels)
        rows.append(_public(row, user))
    return rows[0] if len(rows) == 1 else {"items": rows}


@router.post("/export-jobs", status_code=202)
async def start_export(request: Request):
    user = await _user(request)
    try:
        body = await request.json()
    except ValueError as exc:
        raise HTTPException(400, "导出参数无效") from exc
    ids, branch = await _run(export_jobs.selection, body)
    job = await _run(export_jobs.jobs.start, user["id"], ids, branch)
    return JSONResponse(job, status_code=202, headers=_PRIVATE_HEADERS)


@router.get("/export-jobs/{job_id}")
async def export_status(job_id: str, request: Request):
    user = await _user(request)
    job = await _run(export_jobs.jobs.status, job_id, user["id"])
    return JSONResponse(job, headers=_PRIVATE_HEADERS)


@router.get("/export-jobs/{job_id}/download")
async def export_download(job_id: str, request: Request):
    user = await _user(request)
    path, filename = await _run(export_jobs.jobs.file_path, job_id, user["id"])
    return FileResponse(path, filename=filename, media_type="application/zip",
                        headers={**_PRIVATE_HEADERS, "X-Accel-Buffering": "no"})


@router.patch("/{design_id}")
async def update_design(design_id: str, request: Request):
    user = await _user(request)
    try:
        body = await request.json()
    except ValueError as exc:
        raise HTTPException(400, "方案信息格式无效") from exc
    fields = {"title", "project_id", "base_version_id", "branch_id"}
    if not isinstance(body, dict) or not body or body.keys() - fields or any(
        not isinstance(value, str) for value in body.values()
    ):
        raise HTTPException(400, "方案信息格式无效")
    return _public(await _run(repo.update_design, design_id, user, **body), user)


@router.put("/{design_id}/file")
async def replace_design(design_id: str, request: Request):
    user = await _user(request)
    uploads, _, attachments = await _upload(request)
    if len(uploads) != 1:
        raise HTTPException(400, "替换方案时只能上传一个 Markdown 或 ZIP")
    item, filename, original = uploads[0]
    row = await _run(repo.replace_design, design_id, item.filename or filename, original,
                     item.bundle.markdown, item.bundle.assets, user,
                     base_path=item.bundle.base_path, attachments=attachments)
    return _public(row, user)


@router.delete("/{design_id}", status_code=204)
async def delete_design(design_id: str, request: Request):
    user = await _user(request)
    await _run(repo.delete_design, design_id, user)
    return Response(status_code=204)


@router.get("/{design_id}/preview")
async def preview(design_id: str, request: Request):
    await _user(request)
    markdown, paths, base_path, attachments = await _run(repo.get_preview, design_id, include_attachments=True)
    prefix = f"/api/designs/{quote(design_id, safe='')}"
    return {
        "markdown": markdown, "base_path": base_path,
        "assets": {path: prefix + "/assets/" + quote(path) for path in paths},
        "attachments": [
            {**item, "download_url": f"{prefix}/attachments/{quote(item['id'], safe='')}/download"}
            for item in attachments
        ],
    }


@router.get("/{design_id}/assets/{path:path}")
async def asset(design_id: str, path: str, request: Request):
    await _user(request)
    media, content = await _run(repo.get_asset, design_id, path)
    headers = {**_PRIVATE_HEADERS, "Content-Security-Policy": "sandbox; default-src 'none'; style-src 'unsafe-inline'"}
    return Response(content, media_type=media, headers=headers)


@router.get("/{design_id}/download")
async def download(design_id: str, request: Request):
    await _user(request)
    filename, content = await _run(export_jobs.download_design, design_id)
    if not isinstance(content, bytes):
        return FileResponse(content, filename=filename, media_type="application/zip",
                            headers={**_PRIVATE_HEADERS, "X-Accel-Buffering": "no"},
                            background=BackgroundTask(content.unlink, missing_ok=True))
    headers = {**_PRIVATE_HEADERS, "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename, safe='')}"}
    return Response(content, media_type="application/octet-stream", headers=headers)


@router.get("/{design_id}/attachments/{attachment_id}/download")
async def download_attachment(design_id: str, attachment_id: str, request: Request):
    await _user(request)
    filename, content = await _run(repo.get_attachment, design_id, attachment_id)
    headers = {**_PRIVATE_HEADERS, "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename, safe='')}"}
    return Response(content, media_type="application/octet-stream", headers=headers)
