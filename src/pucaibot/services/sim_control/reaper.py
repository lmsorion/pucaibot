"""模拟会话超过空闲时间没有心跳就停掉进程。"""
from __future__ import annotations

import time

IDLE_SECONDS = 600


def classify(rows: list[dict], now: float, idle_seconds: int = IDLE_SECONDS) -> tuple[list[str], list[str]]:
    # author:AI_orion 没有心跳时间的先记下当前时间，避免上线瞬间把正在用的工具关掉
    stop: list[str] = []
    stamp: list[str] = []
    for row in rows:
        if row.get("status") not in ("running", "starting"):
            continue
        session_id = str(row.get("id") or "")
        if not session_id:
            continue
        try:
            beat = float(row.get("heartbeat_at") or 0)
        except (TypeError, ValueError):
            beat = 0
        if beat <= 0:
            stamp.append(session_id)
        elif now - beat >= idle_seconds:
            stop.append(session_id)
    return stop, stamp


def reap_once() -> list[str]:
    from pucaibot.common.dc import exec_op
    from pucaibot.services.sim_control.servicer import stop_session

    found = exec_op("sim.sessions.list", {"status": "running"}) or {"items": []}
    starting = exec_op("sim.sessions.list", {"status": "starting"}) or {"items": []}
    rows = list(found.get("items") or []) + list(starting.get("items") or [])
    stop, stamp = classify(rows, time.time())
    now = int(time.time())
    for session_id in stamp:
        try:
            exec_op("sim.sessions.update", {"id": session_id, "fields": {"heartbeat_at": now}})
        except Exception:
            continue
    closed: list[str] = []
    for session_id in stop:
        try:
            stop_session(session_id)
            closed.append(session_id)
        except Exception:
            continue
    return closed


def loop() -> None:
    import time as _time

    while True:
        _time.sleep(15)
        try:
            reap_once()
        except Exception:
            continue
