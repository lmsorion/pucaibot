"""author:AI_orion 扫描线程随进程结束。重启或超时后把残留的 running 收成失败，页面才能离开转圈。"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from pucaibot.common.rpc import setup_logging
from pucaibot.services.puc_version import repo

RESTART_MESSAGE = "服务重启，请重新刷新"
TIMEOUT_MESSAGE = "扫描超时，请重新刷新"
# author:AI_orion 单台 SSH 最多约一分钟，两小时足够扫完清单；更久说明线程已经不在了
STALE_AFTER = timedelta(hours=2)


def sweep() -> int:
    setup_logging()
    log = logging.getLogger("pucaibot.puc_version")
    try:
        count = repo.fail_running(RESTART_MESSAGE)
    except Exception:
        log.exception("running scan sweep failed")
        return 0
    if count:
        log.info("closed %s running scan(s) after restart", count)
    return count


def _started(value: str) -> datetime | None:
    text = str(value or "").strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def release_stale(scan: dict | None, now: datetime | None = None) -> dict | None:
    # author:AI_orion 进程还在、但这次刷新已经超过时限时，读状态和再次刷新都先收口
    if not scan or scan.get("status") != "running" or not scan.get("id"):
        return scan
    started = _started(str(scan.get("started_at") or ""))
    if started is None:
        return scan
    moment = now or datetime.now(timezone.utc)
    if moment.astimezone(timezone.utc) - started < STALE_AFTER:
        return scan
    updated = repo.update_scan(
        str(scan["id"]),
        {
            "status": "failed",
            "finished_at": moment.astimezone(timezone.utc).isoformat(),
            "message": TIMEOUT_MESSAGE,
        },
    )
    return updated or {**scan, "status": "failed", "message": TIMEOUT_MESSAGE}
