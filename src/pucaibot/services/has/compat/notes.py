"""author:AI_orion 现网页面的个人笔记和机器人笔记。"""
from __future__ import annotations

from fastapi import APIRouter, Request

from pucaibot.common.rpc import dumps
from pucaibot.pb.common.v1 import common_pb2
from pucaibot.pb.note.v1 import note_pb2
from pucaibot.services.has.clients import _body, _call, _user, notes
from pucaibot.services.has.v1.notes import create_personal, list_bot, list_personal, merge_bot

router = APIRouter()


@router.get("/api/notes/personal")
async def legacy_personal(request: Request):
    user = await _user(request)
    data = await list_personal(request)
    items = []
    for item in data.get("items") or []:
        items.append({
            **item,
            "can_edit": True,
            "can_delete": True,
            "owner_username": item.get("owner_username") or user.get("username"),
            "owner_display_name": item.get("owner_display_name") or user.get("display_name"),
        })
    return {"ok": True, "items": items, "count": len(items)}


@router.post("/api/notes/personal")
async def legacy_add_personal(request: Request):
    data = await create_personal(request)
    return {"ok": True, "item": data.get("item") or data}


@router.get("/api/notes/bot")
async def legacy_bots(request: Request):
    data = await list_bot(request)
    return {"ok": True, "items": data.get("items") or [], "count": data.get("total") or len(data.get("items") or [])}


@router.get("/api/notes/bot/{note_id}")
async def legacy_bot(note_id: str, request: Request):
    user = await _user(request)
    return _body(_call(notes().GetBot, common_pb2.IdRequest(id=note_id), user))


@router.post("/api/notes/bot")
async def legacy_add_bot(request: Request):
    user = await _user(request)
    return _body(_call(notes().CreateBot, note_pb2.Json(payload=(await request.body()).decode()), user))


@router.patch("/api/notes/bot/{note_id}")
async def legacy_patch_bot(note_id: str, request: Request):
    user = await _user(request)
    body = await request.json()
    body["id"] = note_id
    return _body(_call(notes().UpdateBot, note_pb2.Json(payload=dumps(body)), user))


@router.post("/api/notes/bot/{note_id}/merge")
async def legacy_merge(note_id: str, request: Request):
    return await merge_bot(note_id, request)
