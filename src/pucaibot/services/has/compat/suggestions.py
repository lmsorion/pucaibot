"""author:AI_orion 现网页面的建议列表。"""
from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from pucaibot.services.has.v1.suggestions import (
    create_suggestion,
    delete_suggestion,
    list_suggestions,
    patch_suggestion,
)

router = APIRouter()


def _suggestion_items(data: dict) -> dict:
    if data.get("ok"):
        return data
    items = []
    for item in data.get("items") or []:
        author = item.get("author") or {}
        items.append({**item, "username": author.get("username", ""), "display_name": author.get("display_name") or author.get("username", "")})
    return {"ok": True, "items": items, "count": len(items)}


@router.get("/api/suggestions")
async def legacy_suggestions_list(request: Request):
    # author:AI_orion 旧地址只转发到 suggestion-server
    data = await list_suggestions(request)
    return JSONResponse(_suggestion_items(data), headers={"Cache-Control": "no-store"})


@router.post("/api/suggestions")
async def legacy_add_suggestion(request: Request):
    data = await create_suggestion(request)
    if data.get("ok"):
        return data
    item = data.get("item") or {}
    author = item.get("author") or {}
    item = {**item, "username": author.get("username", ""), "display_name": author.get("display_name", "")}
    return {"ok": True, "item": item}


@router.patch("/api/suggestions/{suggestion_id}")
@router.put("/api/suggestions/{suggestion_id}")
async def legacy_patch_suggestion(suggestion_id: str, request: Request):
    data = await patch_suggestion(suggestion_id, request)
    if data.get("ok"):
        return data
    return {"ok": True, "item": data.get("item") or data}


@router.delete("/api/suggestions/{suggestion_id}")
async def legacy_del_suggestion(suggestion_id: str, request: Request):
    data = await delete_suggestion(suggestion_id, request)
    if data.get("ok"):
        return data
    return {"ok": True, "id": suggestion_id}
