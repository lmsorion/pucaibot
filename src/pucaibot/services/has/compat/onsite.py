"""author:AI_orion 现网页面的镜像列表。下载和上传只申请票据，文件字节走 frs。"""
from __future__ import annotations

import asyncio
import time

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse

from pucaibot.common.rpc import dumps
from pucaibot.pb.common.v1 import common_pb2
from pucaibot.pb.onsite.v1 import onsite_pb2
from pucaibot.services.has.clients import _body, _call, _user, onsite

router = APIRouter()


@router.get("/api/onsite/images")
async def legacy_images(request: Request):
    # author:AI_orion 页面仍走旧地址，列表由 onsite-server 一次返回
    user = await _user(request)
    data = _body(_call(onsite().ListImages, onsite_pb2.Json(payload=dumps(dict(request.query_params))), user))
    if "images" not in data:
        data["images"] = data.get("items") or []
        data["total_files"] = data.get("total_files", data.get("total") or 0)
    return JSONResponse(data, headers={"Cache-Control": "no-store"})


@router.get("/api/onsite/images/filenames")
async def legacy_image_names(request: Request):
    user = await _user(request)
    return _body(_call(onsite().ListFilenames, onsite_pb2.Json(payload=dumps(dict(request.query_params))), user))


@router.post("/api/onsite/images/download-tickets")
async def legacy_download_ticket(request: Request):
    user = await _user(request)
    body = await request.json()
    return _body(_call(onsite().PrepareImageDownload, onsite_pb2.Json(payload=dumps(body)), user))


@router.post("/api/onsite/images/upload-tickets")
async def legacy_upload_ticket(request: Request):
    user = await _user(request)
    body = await request.json()
    return _body(_call(onsite().PrepareImageUpload, onsite_pb2.Json(payload=dumps(body)), user))


@router.get("/api/onsite/images/upload-tickets/{guid}")
async def legacy_upload_status(guid: str, request: Request):
    user = await _user(request)
    return _body(_call(onsite().ImageUploadStatus, onsite_pb2.Json(payload=dumps({"guid": guid})), user))


@router.post("/api/onsite/images/export-tickets")
async def legacy_export_ticket(request: Request):
    user = await _user(request)
    body = await request.json()
    body.update(dict(request.query_params))
    return _body(_call(onsite().PrepareExport, onsite_pb2.Json(payload=dumps(body)), user))


@router.post("/api/onsite/images/pack-jobs")
async def legacy_pack_start(request: Request):
    user = await _user(request)
    body = await request.json()
    return _body(_call(onsite().StartPack, onsite_pb2.Json(payload=dumps(body)), user))


@router.get("/api/onsite/images/pack-jobs/{job_id}")
async def legacy_pack_status(job_id: str, request: Request):
    user = await _user(request)
    return _body(_call(onsite().GetPack, common_pb2.IdRequest(id=job_id), user))


@router.get("/api/onsite/images/pack-jobs/{job_id}/{filename}")
async def legacy_pack_file(job_id: str, filename: str, request: Request):
    # author:AI_orion 点击后立刻挂上这条下载，等打包完成再跳到 frs，进度才是真正写盘
    del filename
    user = await _user(request)
    deadline = time.monotonic() + 3600
    while time.monotonic() < deadline:
        info = _body(_call(onsite().GetPack, common_pb2.IdRequest(id=job_id), user))
        status = str(info.get("status") or "")
        if status == "error":
            raise HTTPException(500, detail=info.get("error") or info.get("message") or "打包失败")
        file_id = str(info.get("file_id") or "")
        guid = str(info.get("guid") or "")
        if status == "done" and file_id and guid:
            return RedirectResponse(f"/frs/files/{file_id}/{guid}", status_code=307)
        await asyncio.sleep(0.4)
    raise HTTPException(504, detail="打包超时")


@router.patch("/api/onsite/images")
async def legacy_patch_image(request: Request):
    # author:AI_orion 修改说明。原先没有这条路由，保存拿到的是 Method Not Allowed
    user = await _user(request)
    name = (request.query_params.get("name") or "").strip()
    if not name:
        raise HTTPException(400, detail="缺少 name")
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(400, detail="说明格式不对")
    return _body(_call(onsite().UpdateImage, onsite_pb2.Json(payload=dumps({"name": name, "note": body})), user))


@router.delete("/api/onsite/images")
async def legacy_delete_image(request: Request):
    # author:AI_orion 单条删除。原先没有这条路由，页面拿到的是 Not Found
    user = await _user(request)
    name = (request.query_params.get("name") or "").strip()
    if not name:
        raise HTTPException(400, detail="缺少 name")
    return _body(_call(onsite().DeleteImage, onsite_pb2.NameRequest(name=name), user))


@router.post("/api/onsite/images/delete-batch")
async def legacy_delete_images(request: Request):
    user = await _user(request)
    body = await request.json()
    return _body(_call(onsite().DeleteImages, onsite_pb2.Json(payload=dumps(body)), user))


@router.post("/api/onsite/images")
async def legacy_add_image(request: Request):
    user = await _user(request)
    body = await request.json()
    data = _body(_call(onsite().PrepareImageUpload, onsite_pb2.Json(payload=dumps(body)), user))
    return {"ok": True, "guid": data.get("guid"), "filename": data.get("filename")}
