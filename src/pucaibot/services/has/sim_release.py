"""退出登录时关掉该用户仍在运行的模拟工具。"""
from __future__ import annotations

from pucaibot.pb.common.v1 import common_pb2


def _owner_id(row: dict) -> str:
    owner = row.get("owner") if isinstance(row.get("owner"), dict) else {}
    return str(owner.get("user_id") or row.get("owner_id") or "")


def release_user_sessions(user: dict) -> None:
    # author:AI_orion 只停本人的 running/starting，管理员退出不带走别人的工具
    user_id = str((user or {}).get("id") or "")
    if not user_id:
        return
    from pucaibot.services.has import clients

    try:
        listed = clients._body(clients._call(clients.sims().ListSessions, common_pb2.Empty(), user))
    except Exception:
        return
    for row in listed.get("items") or []:
        if _owner_id(row) != user_id:
            continue
        if row.get("status") not in ("running", "starting"):
            continue
        session_id = str(row.get("id") or "")
        if not session_id:
            continue
        try:
            clients._call(clients.sims().StopSession, common_pb2.IdRequest(id=session_id), user)
        except Exception:
            continue
