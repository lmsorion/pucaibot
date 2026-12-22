"""author:AI_orion /api/v1 个人笔记和机器人笔记。"""
from __future__ import annotations

from fastapi import APIRouter, Request

from pucaibot.common.rpc import dumps
from pucaibot.pb.common.v1 import common_pb2
from pucaibot.pb.note.v1 import note_pb2
from pucaibot.services.has.clients import _body, _call, _user, notes

router = APIRouter(prefix="/api/v1/notes")


@router.get("/personal")
async def list_personal(request: Request):
    user = await _user(request)
    return _body(_call(notes().ListPersonal, note_pb2.Json(payload=dumps(dict(request.query_params))), user))


@router.post("/personal")
async def create_personal(request: Request):
    user = await _user(request)
    return _body(_call(notes().CreatePersonal, note_pb2.Json(payload=(await request.body()).decode()), user))


@router.get("/bot")
async def list_bot(request: Request):
    user = await _user(request)
    return _body(_call(notes().ListBot, common_pb2.Empty(), user))


@router.post("/bot/{note_id}:merge")
async def merge_bot(note_id: str, request: Request):
    user = await _user(request)
    body = await request.json()
    body["bot_note_id"] = note_id
    return _body(_call(notes().MergeBot, note_pb2.Json(payload=dumps(body)), user))
