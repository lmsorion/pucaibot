"""author:AI_orion /api/v1 知识文档、标签和工具包。工具包走同一套文档接口。"""
from __future__ import annotations

import json

from fastapi import APIRouter, Request

from pucaibot.pb.common.v1 import common_pb2
from pucaibot.pb.knowledge.v1 import knowledge_pb2
from pucaibot.common.rpc import dumps
from pucaibot.services.has.clients import _body, _call, _user, knowledge

router = APIRouter()


async def _upload(request: Request, kind: str):
    user = await _user(request)
    form = await request.form()
    upload = form["file"]
    blob = await upload.read()
    kind = str(form.get("kind") or kind)
    purpose = str(form.get("purpose_prompt") or "")
    aliases = form.get("aliases") or "[]"
    if isinstance(aliases, str):
        try:
            aliases = json.loads(aliases)
        except json.JSONDecodeError:
            aliases = [part for part in aliases.split(",") if part]

    def chunks():
        yield knowledge_pb2.CreateDocumentRequest(meta=knowledge_pb2.CreateMeta(
            filename=upload.filename, kind=kind, purpose_prompt=purpose,
            on_duplicate=str(form.get("on_duplicate") or "replace"), aliases=list(aliases),
            tag_ids=[part for part in str(form.get("tag_ids") or "").split(",") if part],
        ))
        step = 1024 * 1024
        for i in range(0, len(blob), step):
            yield knowledge_pb2.CreateDocumentRequest(chunk=common_pb2.FileChunk(data=blob[i:i + step]))

    return _body(_call(knowledge().CreateDocument, chunks(), user))


@router.get("/api/v1/knowledge/documents")
async def list_docs(request: Request):
    user = await _user(request)
    q = request.query_params
    return _body(_call(knowledge().ListDocuments, knowledge_pb2.ListDocumentsRequest(
        filename=q.get("filename", ""), kind=q.get("kind") or "document", page=int(q.get("page") or 1), page_size=int(q.get("page_size") or 10)
    ), user))


@router.post("/api/v1/knowledge/documents")
async def create_doc(request: Request):
    return await _upload(request, "document")


@router.get("/api/v1/knowledge/documents/{doc_id}")
async def get_doc(doc_id: str, request: Request):
    user = await _user(request)
    return _body(_call(knowledge().GetDocument, common_pb2.IdRequest(id=doc_id), user))


@router.patch("/api/v1/knowledge/documents/{doc_id}")
async def patch_doc(doc_id: str, request: Request):
    user = await _user(request)
    body = await request.json()
    body["id"] = doc_id
    return _body(_call(knowledge().UpdateDocument, knowledge_pb2.Json(payload=dumps(body)), user))


@router.put("/api/v1/knowledge/documents/{doc_id}/audit")
async def audit_doc(doc_id: str, request: Request):
    user = await _user(request)
    body = await request.json()
    body["id"] = doc_id
    return _body(_call(knowledge().SetAudit, knowledge_pb2.Json(payload=dumps(body)), user))


@router.delete("/api/v1/knowledge/documents/{doc_id}")
async def delete_doc(doc_id: str, request: Request):
    user = await _user(request)
    return _body(_call(knowledge().DeleteDocument, common_pb2.IdRequest(id=doc_id), user))


@router.get("/api/v1/knowledge/tags")
async def list_tags(request: Request):
    user = await _user(request)
    return _body(_call(knowledge().ListTags, common_pb2.Empty(), user))


@router.post("/api/v1/knowledge/tags")
async def create_tag(request: Request):
    user = await _user(request)
    body = await request.json()
    return _body(_call(knowledge().CreateTag, common_pb2.NameRequest(name=body.get("name", "")), user))


@router.delete("/api/v1/knowledge/tags/{tag_id}")
async def delete_tag(tag_id: str, request: Request):
    user = await _user(request)
    return _body(_call(knowledge().DeleteTag, common_pb2.IdRequest(id=tag_id), user))


@router.post("/api/v1/knowledge/searches")
async def search_docs(request: Request):
    user = await _user(request)
    body = await request.json()
    return _body(_call(knowledge().Search, knowledge_pb2.SearchRequest(query=body.get("query", ""), top_k=int(body.get("top_k") or 8), kind=body.get("kind", "")), user))


@router.get("/api/v1/tools/packages")
async def list_tools(request: Request):
    from pucaibot.services.has.compat.toolpackage import list_packages

    return await list_packages(request)


@router.post("/api/v1/tools/packages")
async def create_tool(request: Request):
    from fastapi import HTTPException

    await _user(request)
    raise HTTPException(400, detail="工具包请先申请上传，文件直接交给文件服务")
