"""author:AI_orion 文档预处理：抽纯文本、头尾采样、按标题切块。不写业务文档，不写向量。"""
from __future__ import annotations

import base64

from pucaibot.common.errors import invalid
from pucaibot.common.tickets import get
from pucaibot.services.knowledge.purpose import sample_text
from pucaibot.services.rag.document_preprocess.parse import _Text, ext_of, parse_bytes

_CHUNK = 1800


def plain(filename: str, blob: bytes, progress_key: str = "") -> str:
    text = parse_bytes(filename, blob, progress_key)
    ext = ext_of(filename)
    if ext in {".html", ".htm", ".zip"} or text.lstrip().startswith("<"):
        parser = _Text()
        parser.feed(text)
        text = "\n".join(parser.parts)
    text = text.strip()
    if not text or "PDF 未抽出文字" in text:
        raise invalid("未能从文档中提取到可用文本")
    return text


def split_chunks(text: str, purpose: str, filename: str) -> list[dict]:
    # author:AI_orion 用途单独成第 0 块。正文有标题时按标题成块，没有标题时短段再拼
    pieces = _pieces(text or "")
    if not pieces:
        raise invalid("未能从文档中提取到可用文本")
    chunks: list[dict] = []
    label = (purpose or "").strip()
    if label:
        chunks.append({
            "ordinal": 0,
            "section": "文档用途",
            "text": f"文档用途提示词：{label}",
            "filename": filename,
            "kind": "document",
        })
    ordinal = 1
    for piece in pieces:
        chunks.append({
            "ordinal": ordinal,
            "section": "",
            "text": piece,
            "filename": filename,
            "kind": "document",
        })
        ordinal += 1
    return chunks


def _pieces(text: str) -> list[str]:
    from pucaibot.services.rag.document_preprocess.chunker import split

    return split(text, _CHUNK)


def sample_request(body: dict) -> dict:
    # author:AI_orion 只要头尾摘录。不建索引，也不把结果写回业务文档
    doc_id = str(body.get("doc_id") or "").strip()
    if doc_id:
        from pucaibot.services.knowledge import live

        data, filename, kind = live.source_file(doc_id)
        if kind == "tool_package":
            raise invalid("工具包请手写用途")
    else:
        task_id = str(body.get("task_id") or "").strip()
        if task_id:
            from pucaibot.common.parse_hold import get_source

            loaded = get_source(task_id)
            if not loaded:
                raise invalid("没有待预览的文件")
            filename, data = loaded
            filename = str(body.get("filename") or filename or "")
        else:
            session_id = str(body.get("session_id") or "").strip()
            row = get("agent:file:" + session_id) if session_id else None
            if not row or not row.get("b64"):
                raise invalid("没有待预览的文件")
            try:
                data = base64.b64decode(str(row.get("b64") or ""), validate=False)
            except Exception as exc:
                raise invalid("没有待预览的文件") from exc
            filename = str(body.get("filename") or row.get("filename") or "")
    source = plain(filename, data, str(body.get("task_id") or ""))
    sample, truncated, source_chars, used_chars = sample_text(source)
    return {
        "sample": sample,
        "truncated": truncated,
        "source_chars": source_chars,
        "used_chars": used_chars,
        "filename": filename,
        "text": source,
    }
