"""author:AI_orion 工具上传页只访问工具包服务，不再把这些请求转到知识库。"""
from __future__ import annotations

import json

from fastapi import APIRouter, Request

from pucaibot.pb.common.v1 import common_pb2
from pucaibot.pb.toolpackage.v1 import toolpackage_pb2
from pucaibot.services.has.clients import _body, _call, _user, toolpackage

router = APIRouter()


def _catalog(data: dict, filename: str) -> dict:
    return {
        "ok": True,
        "docs": data.get("items") or data.get("docs") or [],
        "count": data.get("total") or data.get("count") or 0,
        "total": data.get("total") or 0,
        "page": data.get("page") or 1,
        "page_size": data.get("page_size") or 10,
        "pages": data.get("pages") or 1,
        "filters": {"filename": filename, "kind": "tool_package"},
        "storage": data.get("storage") or "local",
        "ftp_configured": bool(data.get("ftp_configured")),
    }


@router.get("/api/toolpackage/packages")
async def list_packages(request: Request):
    user = await _user(request)
    q = request.query_params
    data = _body(_call(
        toolpackage().ListPackages,
        toolpackage_pb2.Json(payload=json.dumps({
            "filename": q.get("filename", ""),
            "page": int(q.get("page") or 1),
            "page_size": int(q.get("page_size") or 10),
        }, ensure_ascii=False)),
        user,
    ))
    return _catalog(data, q.get("filename", ""))


@router.post("/api/toolpackage/upload-tickets")
async def upload_ticket(request: Request):
    user = await _user(request)
    body = await request.json()
    return _body(_call(toolpackage().PrepareUpload, toolpackage_pb2.Json(payload=json.dumps(body, ensure_ascii=False)), user))


@router.get("/api/toolpackage/upload-tickets/{guid}")
async def upload_status(guid: str, request: Request):
    user = await _user(request)
    return _body(_call(toolpackage().UploadStatus, toolpackage_pb2.Json(payload=json.dumps({"guid": guid})), user))


@router.post("/api/toolpackage/download-tickets")
async def download_ticket(request: Request):
    user = await _user(request)
    body = await request.json()
    return _body(_call(toolpackage().PrepareDownload, toolpackage_pb2.Json(payload=json.dumps(body, ensure_ascii=False)), user))


@router.patch("/api/toolpackage/packages/{doc_id}")
async def update_package(doc_id: str, request: Request):
    user = await _user(request)
    body = await request.json()
    payload = {"id": doc_id, "purpose_prompt": body.get("purpose_prompt") or ""}
    if "aliases" in body:
        payload["aliases"] = body.get("aliases")
    return _body(_call(toolpackage().UpdatePackage, toolpackage_pb2.Json(payload=json.dumps(payload, ensure_ascii=False)), user))


@router.post("/api/toolpackage/packages/{doc_id}/delete")
async def delete_package(doc_id: str, request: Request):
    user = await _user(request)
    return _body(_call(toolpackage().DeletePackage, common_pb2.IdRequest(id=doc_id), user))
