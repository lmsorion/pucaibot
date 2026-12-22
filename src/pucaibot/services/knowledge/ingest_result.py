"""author:AI_orion 消费 rag.ingest.result，只改列表状态和上传票据，不重新入库。"""
from __future__ import annotations

import logging

from pucaibot.common import mq

_log = logging.getLogger("pucaibot.knowledge")
RESULT = "rag.ingest.result"


def apply(body: dict) -> None:
    if not isinstance(body, dict):
        return
    doc_id = str(body.get("doc_id") or "")
    ok = bool(body.get("ok"))
    message = str(body.get("message") or "")[:300]
    try:
        count = int(body.get("chunk_count") or 0)
    except (TypeError, ValueError):
        count = 0
    status = "ready" if ok else "failed"
    if doc_id:
        try:
            from pucaibot.services.knowledge import live

            if live.available():
                live.finish_ingest(doc_id, status, "" if ok else message, count)
        except Exception:
            _log.exception("finish ingest failed doc=%s", doc_id)
    guid = str(body.get("guid") or "")
    if guid:
        from pucaibot.services.knowledge import uploads

        uploads.finish_ticket(guid, ok, message, count, doc_id)


def start() -> None:
    mq.consume(RESULT, apply)
