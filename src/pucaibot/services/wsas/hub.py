from __future__ import annotations

import asyncio
import json
import uuid

from pucaibot.common.errors import invalid

CLOSE = {"expired": 4401, "logout": 4401, "replaced": 4409, "link_timeout": 4000}


class Hub:
    def __init__(self) -> None:
        self.conns: dict[str, dict] = {}
        self.by_user: dict[str, set[str]] = {}

    def add(self, conn_id: str, user_id: str, socket) -> None:
        # author:AI_orion 同一用户可以同时开巡检页和上传页，推送要送到每一条连接
        self.conns[conn_id] = {"user_id": user_id, "socket": socket}
        self.by_user.setdefault(user_id, set()).add(conn_id)

    def drop(self, conn_id: str) -> None:
        row = self.conns.pop(conn_id, None)
        if not row:
            return
        ids = self.by_user.get(row["user_id"])
        if not ids:
            return
        ids.discard(conn_id)
        if not ids:
            self.by_user.pop(row["user_id"], None)

    async def send(self, user_id: str, frame: dict) -> bool:
        ok = False
        for conn_id in list(self.by_user.get(user_id) or ()):
            row = self.conns.get(conn_id)
            if not row:
                continue
            try:
                await row["socket"].send_json(frame)
                ok = True
            except Exception:
                self.drop(conn_id)
        return ok

    async def close(self, conn_id: str, reason: str) -> None:
        row = self.conns.get(conn_id)
        if not row:
            return
        await row["socket"].send_json({"type": "session.closed", "reason": reason})
        await row["socket"].close(code=CLOSE.get(reason, 4000))
        self.drop(conn_id)


HUB = Hub()
LOOP: asyncio.AbstractEventLoop | None = None


def publish(user_id: str, event_type: str, payload_json: str) -> None:
    try:
        payload = json.loads(payload_json or "{}")
    except json.JSONDecodeError as exc:
        raise invalid("payload 不是 JSON") from exc
    frame = {"type": event_type, "user_id": user_id, "payload": payload}
    if LOOP is None:
        return
    asyncio.run_coroutine_threadsafe(HUB.send(user_id, frame), LOOP)


def disconnect(conn_id: str, reason: str) -> None:
    if LOOP is None:
        return
    asyncio.run_coroutine_threadsafe(HUB.close(conn_id, reason), LOOP)


def new_conn_id() -> str:
    return uuid.uuid4().hex
