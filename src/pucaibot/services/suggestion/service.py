from __future__ import annotations

from datetime import datetime, timezone

from pucaibot.common.dc import exec_op
from pucaibot.common.errors import forbidden, invalid, missing
from pucaibot.services.authorization import catalog


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _flags(user: dict, row: dict, *, can_manage: bool) -> dict:
    done = row["status"] == "done"
    return {
        "can_edit": (can_manage or user.get("id") == row["user_id"]) and not done,
        "can_set_status": can_manage,
        "can_delete": can_manage,
    }


def _view(user: dict, row: dict, *, can_manage: bool) -> dict:
    return {
        "id": row["id"],
        "content": row["content"],
        "status": row["status"],
        "author": {"id": row["user_id"], "username": row["username"], "display_name": row["display_name"]},
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        **_flags(user, row, can_manage=can_manage),
    }


def list_all(user: dict) -> dict:
    found = exec_op("suggestion.list", {}) or {"items": [], "total": 0}
    can_manage = catalog.SUGGESTIONS_MANAGE in catalog.display_permissions(user)
    return {"items": [_view(user, row, can_manage=can_manage) for row in found["items"]], "total": found["total"]}


def create(user: dict, content: str) -> dict:
    content = content.strip()
    if not content or len(content) > 4000:
        raise invalid("正文需要 1 到 4000 字")
    row = exec_op(
        "suggestion.insert",
        {
            "user_id": user["id"],
            "username": user["username"],
            "display_name": user.get("display_name") or user["username"],
            "content": content,
            "status": "pending",
            "created_at": _now(),
            "updated_at": _now(),
        },
    )
    can_manage = catalog.SUGGESTIONS_MANAGE in catalog.display_permissions(user)
    return {"item": _view(user, row, can_manage=can_manage)}


def update(user: dict, suggestion_id: str, content, status) -> dict:
    row = exec_op("suggestion.get", {"id": suggestion_id})
    if not row:
        raise missing("建议不存在")
    fields = {"updated_at": _now()}
    can_manage = (catalog.has_permission(user, catalog.SUGGESTIONS_MANAGE)
                  if status is not None or user.get("id") != row["user_id"]
                  else catalog.SUGGESTIONS_MANAGE in catalog.display_permissions(user))
    flags = _flags(user, row, can_manage=can_manage)
    if content is not None:
        if not flags["can_edit"]:
            raise forbidden("不能修改正文")
        text = str(content).strip()
        if not text or len(text) > 4000:
            raise invalid("正文需要 1 到 4000 字")
        fields["content"] = text
    if status is not None:
        if not flags["can_set_status"]:
            raise forbidden("没有修改建议状态的权限")
        if status not in ("pending", "done"):
            raise invalid("状态只能是 pending 或 done")
        fields["status"] = status
    if len(fields) == 1:
        raise invalid("至少修改正文或状态")
    row = exec_op("suggestion.update", {"id": suggestion_id, "fields": fields})
    return {"item": _view(user, row, can_manage=can_manage)}


def delete(user: dict, suggestion_id: str) -> dict:
    catalog.require_permission(user, catalog.SUGGESTIONS_MANAGE)
    exec_op("suggestion.delete", {"id": suggestion_id})
    return {"ok": True, "id": int(suggestion_id)}
