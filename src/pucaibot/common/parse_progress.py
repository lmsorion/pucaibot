"""author:AI_orion 解析进度写在独立票据里，页面轮询时再合并，不挡住解析本身。"""
from __future__ import annotations

import contextvars
import re
import time

from pucaibot.common.tickets import get, put

_KEY = contextvars.ContextVar("parse_progress_key", default="")
_SAFE = re.compile(r"^[A-Za-z0-9_-]{8,80}$")
_TTL = 7200


def safe_key(key: str) -> str:
    text = str(key or "").strip()
    return text if _SAFE.match(text) else ""


def live_key(key: str) -> str:
    return "kb-parse-live:" + safe_key(key)


def current_key() -> str:
    return _KEY.get() or ""


def bind(key: str):
    return _KEY.set(safe_key(key))


def reset(token) -> None:
    _KEY.reset(token)


def notify(phase: str, page: int = 0, pages: int = 0) -> None:
    key = _KEY.get()
    if not key:
        return
    try:
        _write(key, str(phase or "").strip() or "正在解析", int(page or 0), int(pages or 0))
    except Exception:
        return


def read(key: str) -> dict:
    name = live_key(key)
    if name == "kb-parse-live:":
        return {}
    row = get(name)
    return row if isinstance(row, dict) else {}


def _write(key: str, phase: str, page: int, pages: int) -> None:
    name = live_key(key)
    row = get(name) or {}
    if not isinstance(row, dict):
        row = {}
    previous = int(row.get("page") or 0)
    previous_pages = int(row.get("pages") or 0)
    # author:AI_orion 逐页解析时内层只会看到 1/1，不能把整本的页码盖掉
    if previous_pages > 1 and 0 < pages < previous_pages:
        pages = previous_pages
        if previous > 0:
            page = previous
    if phase == str(row.get("phase") or "") and page > 0 and page < previous:
        return
    now = int(time.time())
    if not row.get("started_at"):
        row["started_at"] = now
    row["phase"] = phase
    row["page"] = page if page > 0 else previous
    row["pages"] = pages if pages > 0 else previous_pages
    row["updated_at"] = now
    put(name, row, _TTL)
