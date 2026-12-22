"""author:AI_orion 索引记录：处理状态和 chunk 与文档的对应。不复制标签和审核。"""
from __future__ import annotations

from pucaibot.common.errors import invalid
from pucaibot.common.tickets import delete, get, put

_TTL = 7 * 24 * 3600


def _key(doc_id: str) -> str:
    return "rag:index:" + str(doc_id or "").strip()


def open_index(payload: dict) -> dict:
    doc_id = str(payload.get("doc_id") or "").strip()
    if not doc_id:
        raise invalid("缺少文档编号")
    row = {
        "doc_id": doc_id,
        "filename": str(payload.get("filename") or ""),
        "purpose": str(payload.get("purpose") or ""),
        "status": "processing",
        "chunk_ids": [],
        "error": "",
    }
    put(_key(doc_id), row, _TTL)
    return {"ok": True, "doc_id": doc_id, "status": "processing"}


def succeed(doc_id: str, chunk_ids: list[str]) -> None:
    current = get(_key(doc_id)) or {"doc_id": doc_id}
    current["status"] = "success"
    current["chunk_ids"] = list(chunk_ids)
    current["error"] = ""
    put(_key(doc_id), current, _TTL)


def fail(payload: dict) -> dict:
    doc_id = str(payload.get("doc_id") or "").strip()
    if not doc_id:
        raise invalid("缺少文档编号")
    current = get(_key(doc_id)) or {"doc_id": doc_id, "chunk_ids": []}
    current["status"] = "failed"
    current["error"] = str(payload.get("message") or "")[:300]
    put(_key(doc_id), current, _TTL)
    return {"ok": True, "doc_id": doc_id, "status": "failed"}


def drop(doc_id: str) -> None:
    key = str(doc_id or "").strip()
    if key:
        delete(_key(key))


def chunk_ids(doc_id: str) -> list[str]:
    row = get(_key(doc_id)) or {}
    raw = row.get("chunk_ids") or []
    return [str(item) for item in raw] if isinstance(raw, list) else []
