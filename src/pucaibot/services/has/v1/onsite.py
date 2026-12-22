"""author:AI_orion /api/v1 外场镜像列表。上传只申请票据，文件直接交给 frs。"""
from __future__ import annotations

from fastapi import APIRouter, Request

from pucaibot.common.rpc import dumps
from pucaibot.pb.onsite.v1 import onsite_pb2
from pucaibot.services.has.clients import _body, _call, _user, onsite

router = APIRouter()


@router.get("/api/v1/onsite/images")
async def list_images(request: Request):
    user = await _user(request)
    return _body(_call(onsite().ListImages, onsite_pb2.Json(payload=dumps(dict(request.query_params))), user))


@router.post("/api/v1/onsite/images")
async def create_image(request: Request):
    user = await _user(request)
    body = await request.json()
    return _body(_call(onsite().PrepareImageUpload, onsite_pb2.Json(payload=dumps(body)), user))
