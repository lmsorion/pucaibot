"""author:AI_orion /api/v1 建议。"""
from __future__ import annotations

from fastapi import APIRouter, Request

from pucaibot.common.rpc import dumps
from pucaibot.pb.common.v1 import common_pb2
from pucaibot.pb.suggestion.v1 import suggestion_pb2
from pucaibot.services.has.clients import _body, _call, _user, suggestions

router = APIRouter()


@router.get("/api/v1/suggestions")
async def list_suggestions(request: Request):
    user = await _user(request)
    return _body(_call(suggestions().List, common_pb2.Empty(), user))


@router.post("/api/v1/suggestions")
async def create_suggestion(request: Request):
    user = await _user(request)
    return _body(_call(suggestions().Create, suggestion_pb2.Json(payload=(await request.body()).decode()), user))


@router.patch("/api/v1/suggestions/{suggestion_id}")
async def patch_suggestion(suggestion_id: str, request: Request):
    user = await _user(request)
    body = await request.json()
    body["id"] = suggestion_id
    return _body(_call(suggestions().Update, suggestion_pb2.Json(payload=dumps(body)), user))


@router.delete("/api/v1/suggestions/{suggestion_id}")
async def delete_suggestion(suggestion_id: str, request: Request):
    user = await _user(request)
    return _body(_call(suggestions().Delete, common_pb2.IdRequest(id=suggestion_id), user))
