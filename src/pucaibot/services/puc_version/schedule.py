"""author:AI_orion 版本服务自己按北京时间触发全量扫描，结果写入数据库。"""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timedelta, timezone

from pucaibot.common.errors import AppError
from pucaibot.common.rpc import setup_logging

_CHINA = timezone(timedelta(hours=8))
HOURS = (8, 12, 16)


def next_run(now: datetime) -> datetime:
    local = now.astimezone(_CHINA)
    for hour in HOURS:
        slot = local.replace(hour=hour, minute=0, second=0, microsecond=0)
        if slot > local:
            return slot
    tomorrow = local + timedelta(days=1)
    return tomorrow.replace(hour=HOURS[0], minute=0, second=0, microsecond=0)


def run_once() -> None:
    setup_logging()
    log = logging.getLogger("pucaibot.puc_version")
    try:
        from pucaibot.services.puc_version.servicer import begin_full_scan

        started = begin_full_scan("")
    except AppError as exc:
        log.info("scheduled scan skipped: %s", exc.message)
        return
    except Exception:
        log.exception("scheduled scan failed")
        return
    log.info("scheduled scan started id=%s total=%s", started.get("scan_id"), started.get("total"))


def _sleep_until(slot: datetime) -> None:
    while True:
        remaining = (slot - datetime.now(timezone.utc)).total_seconds()
        if remaining <= 0:
            return
        time.sleep(min(remaining, 30))


def _loop() -> None:
    while True:
        _sleep_until(next_run(datetime.now(timezone.utc)))
        run_once()


def start() -> None:
    threading.Thread(target=_loop, name="puc-version-schedule", daemon=True).start()
