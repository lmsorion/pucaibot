"""author:AI_orion 现网页面的知识文档、标签、检索和预览。"""
from __future__ import annotations

import base64
import json
import uuid
from urllib.parse import quote

import grpc
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response, StreamingResponse

from pucaibot.common.rpc import dumps, split_status
from pucaibot.common.tickets import put
from pucaibot.pb.agent.v1 import agent_pb2
from pucaibot.pb.common.v1 import common_pb2
from pucaibot.pb.knowledge.v1 import knowledge_pb2
from pucaibot.services.has.clients import _body, _call, _http, _md, _user, agent, knowledge
from pucaibot.services.has.v1.knowledge import (
    audit_doc,
    create_tag,
    delete_doc,
    delete_tag,
    list_tags,
    search_docs,
)

router = APIRouter()


def _chunks(stream) -> tuple[bytes, str, str]:
    buf = bytearray()
    filename = ""
    kind = ""
    for chunk in stream:
        if chunk.filename:
            filename = chunk.filename
        if chunk.content_type:
            kind = chunk.content_type
        if chunk.data:
            buf.extend(chunk.data)
    return bytes(buf), filename, kind


@router.get("/api/knowledge/docs")
async def legacy_docs(request: Request):
    user = await _user(request)
    q = request.query_params
    kind = q.get("kind") or ""
    if kind == "all":
        kind = ""
    data = _body(_call(knowledge().ListDocuments, knowledge_pb2.ListDocumentsRequest(
        filename=q.get("filename", ""),
        uploader=q.get("uploader", ""),
        kind=kind,
        page=int(q.get("page") or 1),
        page_size=int(q.get("page_size") or 10),
    ), user))
    return {
        "ok": True,
        "docs": data.get("items") or [],
        "count": data.get("total") or 0,
        "total": data.get("total") or 0,
        "page": data.get("page") or 1,
        "page_size": data.get("page_size") or 10,
        "pages": data.get("pages") or 1,
        "filters": {"filename": q.get("filename", ""), "uploader": q.get("uploader", ""), "kind": q.get("kind") or "document"},
        "storage": data.get("storage") or "local",
        "ftp_configured": bool(data.get("ftp_configured")),
    }


@router.post("/api/knowledge/download-tickets")
async def legacy_download_ticket(request: Request):
    # author:AI_orion 申请阶段只返回临时文件编号，浏览器再直接向 frs 取文件
    user = await _user(request)
    body = await request.json()
    return _body(_call(knowledge().PrepareDownload, knowledge_pb2.Json(payload=json.dumps(body, ensure_ascii=False)), user))


@router.post("/api/knowledge/upload-tickets")
async def legacy_upload_ticket(request: Request):
    # author:AI_orion 申请阶段不带文件字节，浏览器随后直接把文件交给 frs
    user = await _user(request)
    body = await request.json()
    return _body(_call(knowledge().PrepareUpload, knowledge_pb2.Json(payload=json.dumps(body, ensure_ascii=False)), user))


@router.get("/api/knowledge/upload-tickets/{guid}")
async def legacy_upload_status(guid: str, request: Request):
    user = await _user(request)
    return _body(_call(knowledge().UploadStatus, knowledge_pb2.Json(payload=json.dumps({"guid": guid})), user))


@router.post("/api/knowledge/upload")
async def legacy_upload(request: Request):
    await _user(request)
    raise HTTPException(400, detail="请先申请上传，文件直接交给文件服务，入库完成后再显示成功")


def _purpose_stream(user: dict, payload: dict):
    # author:AI_orion 进度事件先攒着；正文或失败到达前仍按 JSON 返回错误
    try:
        stream = agent().Run(agent_pb2.Json(payload=dumps(payload)), metadata=_md(user))
        iterator = iter(stream)
        staged = []
        first = None
        while first is None:
            event = next(iterator)
            if (event.kind or "") == "stage":
                staged.append(event)
                continue
            first = event
    except grpc.RpcError as exc:
        _http(exc)
    except StopIteration:
        raise HTTPException(502, detail="没有返回用途预览") from None

    def generate():
        for event in staged:
            yield _sse(event)
        yield _sse(first)
        try:
            for event in iterator:
                yield _sse(event)
        except grpc.RpcError as exc:
            _name, message = split_status(exc.details() or "")
            yield _sse_error(message or "生成失败")

    return StreamingResponse(generate(), media_type="text/event-stream")


def _sse(event) -> str:
    kind = event.kind or "message"
    data = event.json or "{}"
    return f"event: {kind}\ndata: {data}\n\n"


def _sse_error(message: str) -> str:
    return "event: error\ndata: " + json.dumps({"message": message}, ensure_ascii=False) + "\n\n"


@router.post("/api/knowledge/parse-tasks")
async def legacy_parse_task_create(request: Request):
    # author:AI_orion 解析任务立刻返回编号，页面轮询进度，不再把表单停在这一次请求上
    user = await _user(request)
    form = await request.form()
    upload = form.get("file")
    if upload is None or not getattr(upload, "filename", ""):
        raise HTTPException(400, detail="缺少文件")
    blob = await upload.read()
    if not blob:
        raise HTTPException(400, detail="文件为空")
    if len(blob) > 64 * 1024 * 1024:
        raise HTTPException(400, detail="文件超过 64MB")
    from pucaibot.services.has.parse_tasks import start_parse

    return start_parse(user, upload.filename, blob)


@router.get("/api/knowledge/parse-tasks")
async def legacy_parse_task_list(request: Request):
    from pucaibot.services.has.parse_tasks import list_tasks

    user = await _user(request)
    return {"items": list_tasks(str(user.get("id") or ""))}


@router.get("/api/knowledge/parse-tasks/{task_id}")
async def legacy_parse_task_get(task_id: str, request: Request):
    from pucaibot.services.has.parse_tasks import get_task

    user = await _user(request)
    row = get_task(str(user.get("id") or ""), task_id)
    if row is None:
        raise HTTPException(404, detail="解析任务不存在或已过期")
    return row


def _session_token(request: Request) -> str:
    header = request.headers.get("authorization", "")
    if header.startswith("Bearer "):
        return header[7:].strip()
    return request.cookies.get("aibot_session", "") or ""


def _task_call(action):
    try:
        return action()
    except RuntimeError as exc:
        raise HTTPException(400, detail=str(exc)) from exc


@router.post("/api/knowledge/parse-tasks/{task_id}/purpose")
async def legacy_parse_task_purpose(task_id: str, request: Request):
    from pucaibot.services.has.parse_tasks import start_purpose_step

    user = await _user(request)
    return _task_call(lambda: start_purpose_step(user, task_id))


@router.post("/api/knowledge/parse-tasks/{task_id}/tags")
async def legacy_parse_task_tags(task_id: str, request: Request):
    from pucaibot.services.has.parse_tasks import save_tags

    user = await _user(request)
    body = await request.json()
    ids = body.get("tag_ids") if isinstance(body, dict) else []
    return _task_call(lambda: save_tags(str(user.get("id") or ""), task_id, ids or []))


@router.post("/api/knowledge/parse-tasks/{task_id}/ingest")
async def legacy_parse_task_ingest(task_id: str, request: Request):
    from pucaibot.services.has.parse_tasks import start_ingest

    user = await _user(request)
    body = {}
    if request.headers.get("content-type", "").startswith("application/json"):
        body = await request.json()
    policy = str((body or {}).get("on_duplicate") or "replace")
    purpose = str((body or {}).get("purpose") or "")
    token = _session_token(request)
    return _task_call(lambda: start_ingest(user, task_id, token, policy, purpose))


@router.post("/api/knowledge/parse-tasks/{task_id}/continue")
async def legacy_parse_task_continue(task_id: str, request: Request):
    from pucaibot.services.has.parse_tasks import continue_task

    user = await _user(request)
    body = {}
    if request.headers.get("content-type", "").startswith("application/json"):
        body = await request.json()
    purpose = str((body or {}).get("purpose") or "")
    return _task_call(lambda: continue_task(user, task_id, _session_token(request), purpose))


@router.post("/api/knowledge/parse-tasks/{task_id}/delete")
async def legacy_parse_task_delete(task_id: str, request: Request):
    from pucaibot.services.has.parse_tasks import delete_task

    user = await _user(request)
    if not delete_task(str(user.get("id") or ""), task_id):
        raise HTTPException(404, detail="解析任务不存在或已过期")
    return {"ok": True}


@router.post("/api/knowledge/purpose-preview")
async def legacy_purpose_preview(request: Request):
    # author:AI_orion 文件先放进会话，agent 再向预处理要头尾，知识服务不参与
    user = await _user(request)
    form = await request.form()
    upload = form.get("file")
    if upload is None or not getattr(upload, "filename", ""):
        raise HTTPException(400, detail="缺少文件")
    blob = await upload.read()
    if not blob:
        raise HTTPException(400, detail="文件为空")
    session_id = uuid.uuid4().hex
    put("agent:file:" + session_id, {
        "filename": upload.filename,
        "b64": base64.b64encode(blob).decode("ascii"),
    }, 600)
    return _purpose_stream(user, {
        "agent_type": "knowledge.purpose",
        "session_id": session_id,
        "filename": upload.filename,
    })


@router.post("/api/knowledge/docs/{doc_id}/purpose-preview")
async def legacy_doc_purpose_preview(doc_id: str, request: Request):
    # author:AI_orion 已入库文档只传编号，预处理自己重读原文，结果不写回
    user = await _user(request)
    return _purpose_stream(user, {
        "agent_type": "knowledge.purpose",
        "session_id": uuid.uuid4().hex,
        "doc_id": doc_id,
    })


@router.patch("/api/knowledge/docs/{doc_id}/purpose")
async def legacy_purpose(doc_id: str, request: Request):
    # author:AI_orion 编辑只提交用途和称呼，不重新上传文件
    user = await _user(request)
    body = await request.json()
    payload = {"id": doc_id, "purpose_prompt": body.get("purpose_prompt") or ""}
    if "aliases" in body:
        payload["aliases"] = body.get("aliases")
    return _body(_call(knowledge().UpdateDocument, knowledge_pb2.Json(payload=json.dumps(payload, ensure_ascii=False)), user))


@router.post("/api/knowledge/docs/{doc_id}/delete")
async def legacy_delete_doc(doc_id: str, request: Request):
    await delete_doc(doc_id, request)
    return {"ok": True, "id": doc_id}


@router.delete("/api/knowledge/docs/{doc_id}")
async def legacy_delete_doc_http(doc_id: str, request: Request):
    return await legacy_delete_doc(doc_id, request)


@router.patch("/api/knowledge/docs/{doc_id}/audit")
async def legacy_audit(doc_id: str, request: Request):
    return await audit_doc(doc_id, request)


@router.patch("/api/knowledge/docs/{doc_id}/tags")
async def legacy_doc_tags(doc_id: str, request: Request):
    # author:AI_orion 重打标签写现网 kb_doc_tags
    user = await _user(request)
    body = await request.json()
    payload = {"id": doc_id, "tag_ids": body.get("tag_ids") or []}
    return _body(_call(knowledge().UpdateDocument, knowledge_pb2.Json(payload=json.dumps(payload, ensure_ascii=False)), user))


@router.patch("/api/knowledge/docs/{doc_id}/sim-tools")
async def legacy_sim_tools(doc_id: str, request: Request):
    # author:AI_orion 关联模拟工具写现网文档的 sim_tool_ids
    user = await _user(request)
    body = await request.json()
    payload = {"id": doc_id, "tool_ids": body.get("tool_ids") or []}
    return _body(_call(knowledge().UpdateDocument, knowledge_pb2.Json(payload=json.dumps(payload, ensure_ascii=False)), user))


@router.get("/api/knowledge/tags")
async def legacy_tags(request: Request):
    data = await list_tags(request)
    return {"ok": True, "tags": data.get("items") or data.get("tags") or []}


@router.post("/api/knowledge/tags")
async def legacy_add_tag(request: Request):
    data = await create_tag(request)
    return {"ok": True, "tag": data.get("item") or data}


@router.delete("/api/knowledge/tags/{tag_id}")
async def legacy_del_tag(tag_id: str, request: Request):
    await delete_tag(tag_id, request)
    return {"ok": True, "id": tag_id}


@router.post("/api/knowledge/search")
async def legacy_search(request: Request):
    return await search_docs(request)


@router.get("/api/knowledge/media")
async def legacy_media(request: Request, path: str = ""):
    # author:AI_orion 检索命中的图片按库存路径回读，对话里才能再次显示
    await _user(request)
    from pucaibot.services.knowledge.live import LegacyKnowledgeError, media_bytes

    try:
        body, kind = media_bytes(path)
    except LegacyKnowledgeError as exc:
        raise HTTPException(status_code=int(getattr(exc, "status", 400) or 400), detail=str(exc)) from exc
    return Response(content=body, media_type=kind or "application/octet-stream", headers={"Cache-Control": "private, max-age=300"})


@router.get("/api/knowledge/docs/{doc_id}/chunks")
async def legacy_doc_chunks(doc_id: str, request: Request):
    # author:AI_orion 切块正文在现网 chunks，供列表点开查看
    await _user(request)
    from pucaibot.services.knowledge.live import LegacyKnowledgeError, list_chunks

    try:
        items = list_chunks(doc_id)
    except LegacyKnowledgeError as exc:
        raise HTTPException(status_code=int(getattr(exc, "status", 400) or 400), detail=str(exc)) from exc
    return {"ok": True, "items": items}


@router.get("/api/knowledge/docs/{doc_id}/preview")
async def legacy_doc_preview(doc_id: str, request: Request):
    # author:AI_orion 预览由 knowledge-server 读取，登录态沿用本站 cookie
    user = await _user(request)
    try:
        stream = knowledge().GetPreview(common_pb2.IdRequest(id=doc_id), metadata=_md(user))
    except grpc.RpcError as exc:
        _http(exc)
    body, _filename, kind = _chunks(stream)
    return Response(
        content=body,
        media_type=kind or "text/html; charset=utf-8",
        headers={"Cache-Control": "private, max-age=300"},
    )


@router.get("/api/knowledge/docs/{doc_id}/site/{asset_path:path}")
async def legacy_doc_site(doc_id: str, asset_path: str, request: Request):
    user = await _user(request)
    try:
        stream = knowledge().GetSiteFile(
            knowledge_pb2.SiteFileRequest(id=doc_id, path=asset_path),
            metadata=_md(user),
        )
    except grpc.RpcError as exc:
        _http(exc)
    body, _filename, kind = _chunks(stream)
    headers = {"Cache-Control": "private, max-age=300"}
    # author:AI_orion 手册里的 ?download=1 按附件下载，预览链接仍在浏览器里打开
    flag = str(request.query_params.get("download") or "").strip().lower()
    if flag in {"1", "true", "yes"}:
        name = asset_path.replace("\\", "/").rsplit("/", 1)[-1] or "file"
        headers["Content-Disposition"] = f"attachment; filename*=UTF-8''{quote(name)}"
    return Response(
        content=body,
        media_type=kind or "application/octet-stream",
        headers=headers,
    )


@router.get("/api/knowledge/docs/{doc_id}/download")
async def legacy_doc_download(doc_id: str, request: Request):
    user = await _user(request)
    try:
        stream = knowledge().GetFile(common_pb2.IdRequest(id=doc_id), metadata=_md(user))
    except grpc.RpcError as exc:
        _http(exc)
    body, filename, _kind = _chunks(stream)
    disposition = f"attachment; filename*=UTF-8''{quote(filename or doc_id)}"
    return Response(content=body, media_type="application/octet-stream", headers={"Content-Disposition": disposition})
