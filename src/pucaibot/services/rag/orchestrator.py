"""author:AI_orion 编排切块：队列 rag.preprocess，写向量，再用 rag.ingest.result 通知逻辑层。"""
from __future__ import annotations

import logging

from pucaibot.common import mq
from pucaibot.common.errors import AppError, invalid
from pucaibot.services.rag import meta
from pucaibot.services.rag.preprocess import plain, split_chunks

_log = logging.getLogger("pucaibot.rag")
PREPROCESS = "rag.preprocess"
RESULT = "rag.ingest.result"
_RETRYABLE = {"unavailable", "bad_gateway"}


def dispatch(payload: dict) -> dict:
    action = str(payload.get("action") or "")
    if action == "open":
        return meta.open_index(payload)
    if action == "start":
        return start(payload)
    if action == "fail":
        return meta.fail(payload)
    raise invalid("未知的索引动作")


def start(payload: dict) -> dict:
    body = {
        "doc_id": str(payload.get("doc_id") or "").strip(),
        "filename": str(payload.get("filename") or ""),
        "purpose": str(payload.get("purpose") or ""),
        "guid": str(payload.get("guid") or ""),
        "user_id": str(payload.get("user_id") or ""),
        "attempts": int(payload.get("attempts") or 0),
        "text": str(payload.get("text") or ""),
        "task_id": str(payload.get("task_id") or ""),
    }
    if not body["doc_id"]:
        raise invalid("缺少文档编号")
    if mq.enabled():
        mq.publish(PREPROCESS, body)
        return {"ok": True, "queued": True, "doc_id": body["doc_id"]}
    handle(body)
    return {"ok": True, "queued": False, "doc_id": body["doc_id"]}


def handle(body: dict) -> None:
    # author:AI_orion 重试只重做解析和写向量，不重新插入业务文档
    doc_id = str(body.get("doc_id") or "")
    filename = str(body.get("filename") or "")
    try:
        data, filename = _load(body)
        progress = str(body.get("task_id") or "") or str(body.get("guid") or "")
        text = _source_text(filename, data, str(body.get("text") or ""), progress)
        chunks = split_chunks(text, str(body.get("purpose") or ""), filename)
        from pucaibot.services.rag.media import attach_media

        chunks = attach_media(str(body.get("task_id") or ""), chunks, filename)
        _save_chunks(doc_id, chunks)
        for chunk in chunks:
            path = str(chunk.pop("image_path", "") or "")
            chunk.pop("image", None)
            if path:
                chunk["image_key"] = path
        _index(doc_id, filename, chunks)
        meta.succeed(doc_id, [f"{doc_id}:{chunk['ordinal']}" for chunk in chunks])
        emit({
            "doc_id": doc_id,
            "ok": True,
            "chunk_count": len(chunks),
            "guid": body.get("guid") or "",
            "user_id": body.get("user_id") or "",
            "message": "",
        })
    except AppError as exc:
        attempts = int(body.get("attempts") or 0)
        if exc.name in _RETRYABLE and mq.enabled() and attempts < 2:
            again = dict(body)
            again["attempts"] = attempts + 1
            mq.publish(PREPROCESS, again)
            return
        _fail(body, filename, exc.message)
    except Exception as exc:
        _log.exception("preprocess failed doc=%s", doc_id)
        _fail(body, filename, str(exc)[:300])


def emit(body: dict) -> None:
    if mq.enabled():
        mq.publish(RESULT, body)
        return
    from pucaibot.services.knowledge.ingest_result import apply

    apply(body)


def start_consumer() -> None:
    mq.consume(PREPROCESS, handle)


def _office(filename: str) -> bool:
    lower = (filename or "").lower()
    return lower.endswith(".docx") or lower.endswith(".doc")


def _source_text(filename: str, data: bytes, cached: str, progress_key: str) -> str:
    # author:AI_orion Word 在入库时按文件解析，协议表留在标题下再切块写向量
    if _office(filename) or not (cached or "").strip():
        return plain(filename, data, progress_key)
    return str(cached).strip()


def _load(body: dict) -> tuple[bytes, str]:
    from pucaibot.services.knowledge import live

    data, filename = live.download_bytes(str(body.get("doc_id") or ""))
    return data, filename or str(body.get("filename") or "")


def _fail(body: dict, filename: str, message: str) -> None:
    doc_id = str(body.get("doc_id") or "")
    _clear_chunks(doc_id)
    _drop_vectors(doc_id)
    meta.fail({"doc_id": doc_id, "message": message})
    emit({
        "doc_id": doc_id,
        "ok": False,
        "chunk_count": 0,
        "guid": body.get("guid") or "",
        "user_id": body.get("user_id") or "",
        "message": str(message or "切块失败")[:300],
    })


def _save_chunks(doc_id: str, chunks: list[dict]) -> None:
    from pucaibot.services.knowledge.live import replace_chunks

    replace_chunks(doc_id, chunks, preserve_saved_images=False)


def _index(doc_id: str, filename: str, chunks: list[dict]) -> None:
    from pucaibot.services.knowledge import live

    if live.available():
        try:
            count = live.index_current_chunks(doc_id, filename)
        except Exception as exc:
            _log.warning("Document vector indexing unavailable doc=%s (%s)", doc_id, type(exc).__name__)
        else:
            _log.info("Document vectors indexed doc=%s count=%d", doc_id, count)
        return
    from pucaibot.common.errors import bad_gateway
    from pucaibot.services.rag.servicer import index

    written = index({
        "collection": "pucaibot_chunks", "doc_id": doc_id, "filename": filename,
        "kind": "document", "chunks": chunks,
    })
    if int(written.get("count") or 0) != len(chunks):
        raise bad_gateway("向量条数不一致")


def _clear_chunks(doc_id: str) -> None:
    try:
        from pucaibot.services.knowledge.live import delete_chunks

        delete_chunks(doc_id)
    except Exception:
        _log.exception("clear chunks failed doc=%s", doc_id)


def _drop_vectors(doc_id: str) -> None:
    if not doc_id:
        return
    try:
        from pucaibot.services.rag.servicer import drop_vectors

        drop_vectors(doc_id)
    except Exception:
        _log.exception("drop vectors failed doc=%s", doc_id)
