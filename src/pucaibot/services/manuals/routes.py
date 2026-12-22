"""author:AI_orion 配置手册目录、上传、下载和隔离预览。"""
from __future__ import annotations

import re
import base64
import codecs
import hashlib
import hmac
import os
import time
from html.parser import HTMLParser
from io import BytesIO
from pathlib import PurePosixPath
from urllib.parse import quote
from uuid import uuid4

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException

from pucaibot.common.errors import AppError, HTTP_STATUS
from pucaibot.services.has.clients import _user
from pucaibot.services.knowledge.html_bundle import _decode, load_html_bundle_zip
from pucaibot.services.knowledge.live import media_type
from pucaibot.services.manuals import export_jobs, repo

router = APIRouter(prefix="/api/manuals")

_PREVIEW_PATH = "/api/manuals/preview-assets/"
_TICKET_TTL = 30 * 60
_TICKET_RE = re.compile(r"[a-zA-Z0-9_-]{20,160}\Z")
_HOST_RE = re.compile(r"(?:[a-zA-Z0-9.-]+|\[[a-fA-F0-9:]+\])(?::[0-9]{1,5})?\Z")
_HTML_TYPES = {".html", ".htm"}
_HTML_CHARSET = re.compile(rb"""charset\s*=\s*["']?([a-zA-Z0-9_-]{1,40})""", re.IGNORECASE)
_STATIC_TYPES = {
    ".bmp": "image/bmp", ".ico": "image/x-icon",
    ".woff": "font/woff", ".woff2": "font/woff2", ".ttf": "font/ttf",
    ".otf": "font/otf", ".eot": "application/vnd.ms-fontobject",
}
_PASSIVE_MEDIA = {"text/html", "text/css"}
_HIDDEN_TAGS = {"head", "script", "style", "template", "noscript", "textarea", "svg"}
_VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
_BLOCK_TAGS = {
    "address", "article", "aside", "blockquote", "br", "dd", "div", "dl", "dt", "fieldset",
    "figcaption", "figure", "footer", "form", "h1", "h2", "h3", "h4", "h5", "h6", "header",
    "hr", "li", "main", "nav", "ol", "p", "pre", "section", "table", "td", "th", "tr", "ul",
}
_HTML_TAGS = _BLOCK_TAGS | _HIDDEN_TAGS | _VOID_TAGS | {
    "a", "b", "body", "button", "code", "em", "html", "i", "label", "span", "strong", "title",
}
_SEARCH_LIMIT = 1024 * 1024
_PRIVATE_HEADERS = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer"}
_PREVIEW_HEADERS = {"Cache-Control": "private, max-age=1800", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer"}
def _ticket_secret() -> bytes:
    raw = os.environ.get("MANUAL_PREVIEW_SECRET") or os.environ.get("IAM_ORION_PASSWORD") or "pucaibot-manual-preview"
    return hashlib.sha256(("manual-preview:" + raw).encode()).digest()


def _preview_grant_put(manual_id: str) -> str:
    expires = int(time.time()) + _TICKET_TTL
    payload = f"{manual_id}.{expires}".encode()
    signature = hmac.new(_ticket_secret(), payload, hashlib.sha256).digest()[:18]
    return base64.urlsafe_b64encode(payload + b"." + signature).decode().rstrip("=")


def _preview_grant_get(ticket: str) -> str:
    try:
        raw = base64.urlsafe_b64decode(ticket + "=" * (-len(ticket) % 4))
        payload, separator, signature = raw[:-19], raw[-19:-18], raw[-18:]
        if separator != b".":
            return ""
        manual_id_raw, expires_raw = payload.rsplit(b".", 1)
        payload = manual_id_raw + b"." + expires_raw
        expected = hmac.new(_ticket_secret(), payload, hashlib.sha256).digest()[:18]
        if not hmac.compare_digest(signature, expected) or int(expires_raw) < int(time.time()):
            return ""
        return manual_id_raw.decode()
    except (ValueError, UnicodeDecodeError):
        return ""


class _ManualText(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.remaining = _SEARCH_LIMIT
        self.hidden: list[str] = []
        self.is_html = False

    def handle_decl(self, declaration: str) -> None:
        if declaration.lower().split()[:2] == ["doctype", "html"]:
            self.is_html = True

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _HTML_TAGS:
            self.is_html = True
        is_hidden = tag in _HIDDEN_TAGS or any(key == "hidden" for key, _ in attrs)
        if self.hidden or is_hidden:
            if tag not in _VOID_TAGS:
                self.hidden.append(tag)
        elif tag in _BLOCK_TAGS:
            self.handle_data(" ")

    def handle_endtag(self, tag: str) -> None:
        if self.hidden:
            if tag in self.hidden:
                while self.hidden.pop() != tag:
                    pass
        elif tag in _BLOCK_TAGS:
            self.handle_data(" ")

    def handle_data(self, text: str) -> None:
        if not self.hidden and self.remaining:
            part = text[:self.remaining].replace("\0", " ")
            self.parts.append(part)
            self.remaining -= len(part)


async def _run(operation, *args, **kwargs):
    try:
        return await run_in_threadpool(operation, *args, **kwargs)
    except AppError as exc:
        raise HTTPException(HTTP_STATUS.get(exc.name, 502), exc.message) from exc


def _public_version(row: dict) -> dict:
    return {key: row[key] for key in ("id", "name", "created_at")}


def _public_manual(row: dict, user: dict) -> dict:
    item = {key: row[key] for key in ("id", "title", "filename", "size", "created_at", "version_ids")}
    item["preview_has_text"] = bool(row.get("preview_has_text", True))
    creator = row.get("created_by") or ""
    own = bool(creator and creator == user["id"])
    creator_name = row.get("created_by_name") or (user.get("display_name") if own else "") or creator or "未知"
    item["uploaded_by"] = {"id": creator, "display_name": creator_name}
    item["can_manage"] = own or user.get("role") == "admin"
    url = f"/api/manuals/{quote(row['id'], safe='')}"
    ticket = _preview_grant_put(row["id"])
    entry = quote(row["preview_entry"], safe="/")
    return {**item, "preview_url": f"{_PREVIEW_PATH}{ticket}/{entry}", "preview_refresh_url": f"{url}/preview?resolve=1", "download_url": f"{url}/download"}


def _upload_filename(value: str) -> str:
    name = value.replace("\\", "/").rsplit("/", 1)[-1].strip()
    if not name or len(name) > 255 or any(ord(char) < 32 or ord(char) == 127 for char in name):
        raise HTTPException(400, "手册文件名无效")
    return name


def _attachment(filename: str) -> str:
    return f"attachment; filename*=UTF-8''{quote(filename, safe='')}"


def _decode_standalone_html(content: bytes) -> tuple[str, str]:
    if content.startswith(codecs.BOM_UTF16_LE):
        return content.decode("utf-16", errors="replace"), "utf-16le"
    if content.startswith(codecs.BOM_UTF16_BE):
        return content.decode("utf-16", errors="replace"), "utf-16be"
    match = _HTML_CHARSET.search(content[:2048])
    declared = match.group(1).decode("ascii").lower() if match else ""
    encodings = dict.fromkeys(("utf-8-sig", declared, "gb18030"))
    for encoding in encodings:
        if not encoding:
            continue
        try:
            decoded = content.decode(encoding)
        except (LookupError, UnicodeDecodeError):
            continue
        return decoded, "utf-8" if encoding == "utf-8-sig" else encoding
    return content.decode("utf-8", errors="replace"), "utf-8"


def _prepare_upload(filename: str, original: bytes, version_ids: list[str], user_id: str, uploader: str, replace_id: str = "", is_admin: bool = False) -> dict:
    extension = PurePosixPath(filename).suffix.lower()
    if extension == ".zip":
        try:
            bundle = load_html_bundle_zip(original)
        except AssertionError as exc:
            raise HTTPException(400, "ZIP 内的 HTML 格式无效") from exc
        entry, html = bundle.html_name, bundle.html_bytes
        assets = {
            name: (_STATIC_TYPES.get(PurePosixPath(name).suffix.lower()) or media_type(name), body)
            for name, body in bundle.assets.items()
        }
        content_type = "application/zip"
    elif extension in _HTML_TYPES:
        entry, html, assets = filename, original, {}
        content_type = "text/html"
    else:
        raise HTTPException(400, "仅支持上传 HTML、HTM 或含单份 HTML 手册的 ZIP")

    if extension in _HTML_TYPES:
        # author:AI_orion 仅正文索引解码，在线预览与下载沿用上传字节和对应字符集。
        decoded, charset = _decode_standalone_html(html)
        preview = html
    else:
        decoded = _decode(html)
        charset = "utf-8"
        preview = decoded.encode("utf-8")
    parser = _ManualText()
    try:
        parser.feed(decoded)
        parser.close()
    except AssertionError as exc:
        raise HTTPException(400, "手册 HTML 格式无效") from exc
    if not parser.is_html:
        raise HTTPException(400, "手册内容须为有效的 HTML 文档")
    assets[entry] = (f"text/html; charset={charset}", preview)
    return repo.create_manual(
        title=filename, filename=filename, content_type=content_type,
        original=original, preview_entry=entry, assets=assets, version_ids=version_ids,
        created_by=user_id, created_by_name=uploader, search_text="".join(parser.parts),
        replace_id=replace_id, is_admin=is_admin,
    )


def _preview_headers(request: Request, ticket: str) -> dict[str, str]:
    # author:AI_orion 不透明 iframe 的相对资源仅可访问同一张预览票据下的路径。
    host = request.headers.get("host", "")
    if not _HOST_RE.fullmatch(host):
        raise HTTPException(400, "预览地址无效")
    source = f"{host}{_PREVIEW_PATH}{ticket}/"
    csp = (
        "sandbox; default-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'self'; "
        f"img-src {source} data:; style-src {source} 'unsafe-inline'; font-src {source} data:; media-src {source} data:"
    )
    return {**_PREVIEW_HEADERS, "Content-Security-Policy": csp}


@router.get("/catalog")
async def catalog(request: Request, q: str = "", page: int = Query(1, ge=1)):
    user = await _user(request)
    if len(q) > 200:
        raise HTTPException(400, "搜索内容不能超过 200 个字符")
    result = await _run(repo.list_catalog, q=q, page=page)
    return {
        "versions": [_public_version(row) for row in result["versions"]],
        "manuals": [_public_manual(row, user) for row in result["manuals"]],
        "can_manage": True,
        "pagination": result["pagination"],
    }


@router.post("/versions", status_code=201)
async def create_version(request: Request):
    user = await _user(request)
    try:
        body = await request.json()
        name = body["name"]
    except (ValueError, TypeError, KeyError) as exc:
        raise HTTPException(400, "请填写版本名") from exc
    return _public_version(await _run(repo.create_version, name, created_by=user["id"]))


@router.post("/upload", status_code=201)
@router.post("/{manual_id}/replace")
async def upload(request: Request, manual_id: str = ""):
    user = await _user(request)
    max_body = repo.MAX_FILE_SIZE + 1024 * 1024
    overflow = False
    received = 0

    async def receive():
        nonlocal received, overflow
        message = await request.receive()
        if message["type"] == "http.request":
            received += len(message.get("body", b""))
            if received > max_body:
                overflow = True
                raise MultiPartException("上传文件超过 30 MiB")
        return message

    size = request.headers.get("content-length", "0")
    try:
        if int(size) > max_body:
            raise HTTPException(413, "上传文件超过 30 MiB")
    except ValueError as exc:
        raise HTTPException(400, "上传文件大小无效") from exc

    limited = Request(request.scope, receive=receive)
    try:
        form = await limited.form(max_files=1, max_fields=201)
    except (HTTPException, MultiPartException, ValueError) as exc:
        if overflow:
            raise HTTPException(413, "上传文件超过 30 MiB") from exc
        raise HTTPException(400, "上传表单无效") from exc
    try:
        file = form.get("file")
        if not isinstance(file, UploadFile) or not file.filename:
            raise HTTPException(400, "请选择配置手册文件")
        filename = _upload_filename(file.filename)
        if PurePosixPath(filename).suffix.lower() not in _HTML_TYPES:
            raise HTTPException(400, "仅支持上传 HTML 或 HTM 文件")
        version_ids = form.getlist("version_ids")
        if not manual_id and (not version_ids or any(not isinstance(item, str) or not item.strip() for item in version_ids)):
            raise HTTPException(400, "请至少选择一个适用版本")
        original = await file.read(repo.MAX_FILE_SIZE + 1)
        if len(original) > repo.MAX_FILE_SIZE:
            raise HTTPException(413, "上传文件超过 30 MiB")
        if not original:
            raise HTTPException(400, "手册文件为空")
        uploader = user.get("display_name") or user.get("username") or user["id"]
        row = await _run(_prepare_upload, filename, original, version_ids, user["id"], uploader, manual_id, user.get("role") == "admin")
        return _public_manual(row, user)
    finally:
        await form.close()


async def _export_selection(request: Request) -> tuple[list[str], str]:
    try:
        body = await request.json()
    except ValueError as exc:
        raise HTTPException(400, "导出参数无效") from exc
    return export_jobs.selection(body)


@router.post("/export")
async def export(request: Request):
    await _user(request)
    ids, version = await _export_selection(request)
    output = BytesIO()
    filename = await _run(export_jobs.write_archive, output, ids, version, uuid4().hex)
    return Response(output.getvalue(), media_type="application/zip", headers={
        **_PRIVATE_HEADERS, "Content-Disposition": _attachment(filename),
    })


@router.post("/export-jobs", status_code=202)
async def start_export(request: Request):
    user = await _user(request)
    ids, version = await _export_selection(request)
    job = await _run(export_jobs.start, user["id"], ids, version)
    return JSONResponse(job, status_code=202, headers=_PRIVATE_HEADERS)


@router.get("/export-jobs/{job_id}")
async def export_status(job_id: str, request: Request):
    user = await _user(request)
    job = await _run(export_jobs.status, job_id, user["id"])
    return JSONResponse(job, headers=_PRIVATE_HEADERS)


@router.get("/export-jobs/{job_id}/download")
async def export_download(job_id: str, request: Request):
    user = await _user(request)
    path, filename = await _run(export_jobs.file_path, job_id, user["id"])
    return FileResponse(path, media_type="application/zip", headers={
        **_PRIVATE_HEADERS, "Content-Disposition": _attachment(filename),
        "X-Accel-Buffering": "no",
    })


@router.patch("/{manual_id}")
async def rename_manual(manual_id: str, request: Request):
    user = await _user(request)
    try:
        body = await request.json()
        filename = body["filename"]
        version_ids = body.get("version_ids")
    except (ValueError, TypeError, KeyError) as exc:
        raise HTTPException(400, "请输入新文件名") from exc
    if not isinstance(filename, str) or "/" in filename or "\\" in filename:
        raise HTTPException(400, "手册文件名无效")
    if version_ids is None:
        row = await _run(repo.rename_manual, manual_id, _upload_filename(filename), actor_id=user["id"], is_admin=user.get("role") == "admin")
    else:
        if not isinstance(version_ids, list):
            raise HTTPException(400, "版本列表无效")
        row = await _run(repo.update_manual, manual_id, _upload_filename(filename), version_ids, actor_id=user["id"], is_admin=user.get("role") == "admin")
    return _public_manual(row, user)


@router.delete("/{manual_id}", status_code=204)
async def delete_manual(manual_id: str, request: Request, background_tasks: BackgroundTasks):
    user = await _user(request)
    object_keys = await _run(repo.delete_manual, manual_id, actor_id=user["id"], is_admin=user.get("role") == "admin")
    if object_keys:
        background_tasks.add_task(repo.cleanup_manual_files, manual_id, object_keys)
    return Response(status_code=204)


@router.get("/{manual_id}/download")
async def download(manual_id: str, request: Request):
    await _user(request)
    filename, _content_type, data = await _run(repo.get_original, manual_id)
    headers = {**_PRIVATE_HEADERS, "Content-Disposition": _attachment(filename)}
    return Response(data, media_type="application/octet-stream", headers=headers)


@router.get("/{manual_id}/preview")
async def preview(manual_id: str, request: Request, resolve: bool = False):
    await _user(request)
    row = await _run(repo.get_manual, manual_id)
    ticket = _preview_grant_put(manual_id)
    path = quote(row["preview_entry"], safe="/")
    if resolve:
        await _run(repo.get_preview_asset, manual_id, row["preview_entry"])
        return {"url": f"{_PREVIEW_PATH}{ticket}/{path}"}
    return RedirectResponse(f"{_PREVIEW_PATH}{ticket}/{path}", status_code=302, headers=_PRIVATE_HEADERS)


@router.get("/preview-assets/{ticket}/{asset_path:path}")
async def preview_asset(ticket: str, asset_path: str, request: Request):
    if not _TICKET_RE.fullmatch(ticket):
        raise HTTPException(404, "预览链接不存在或已过期")
    manual_id = _preview_grant_get(ticket)
    if not manual_id:
        raise HTTPException(404, "预览链接不存在或已过期")
    headers = _preview_headers(request, ticket)
    content_type, body = await _run(repo.get_preview_asset, manual_id, asset_path)
    media = content_type.split(";", 1)[0]
    is_font = media.startswith("font/") or media == "application/vnd.ms-fontobject"
    if is_font:
        headers["Access-Control-Allow-Origin"] = "null"
    elif media not in _PASSIVE_MEDIA and not media.startswith("image/"):
        headers["Content-Disposition"] = _attachment(PurePosixPath(asset_path).name)
    return Response(body, media_type=content_type, headers=headers)
