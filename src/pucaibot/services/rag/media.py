"""author:AI_orion 图留在所在段落里，并用视觉模型给裁图写说明。"""
from __future__ import annotations

import base64
import logging
import re

_log = logging.getLogger("pucaibot.rag")
_FIG = re.compile(r"图\s*([0-9]{1,3})")
_MARKER = re.compile(r"\[\[KB(IMG|TABLE):(\d+)(?:\|([^\]]*))?\]\]")
_EMPTY_PICTURE = re.compile(r"纯黑|没有可见内容|看不到任何|没有可辨识|无法识别任何|无可见内容")
_PROMPT = (
    "用中文说明这张图。"
    "如果是表格，按阅读顺序写出表头和各行内容。"
    "如果是插图，说明图中的对象、箭头和标注。"
    "只写图里看得到的内容，不要编造。"
)


def attach_media(task_id: str, chunks: list[dict], filename: str) -> list[dict]:
    # author:AI_orion 视觉模型失败时仍保留图里的文字和裁图，不让整次入库失败
    task_id = (task_id or "").strip()
    if not task_id:
        return chunks
    try:
        from pucaibot.common.parse_hold import list_media

        items = list_media(task_id)
    except Exception:
        _log.exception("list media failed task=%s", task_id)
        return chunks
    by_no = {}
    for index, item in enumerate(items):
        by_no[int(item.get("page_no") if item.get("page_no") is not None else index)] = item
    used: set[int] = set()
    placed: list[dict] = []
    for chunk in chunks:
        placed.extend(_place_chunk(chunk, by_no, used, filename))
    for index, item in enumerate(items):
        number = int(item.get("page_no") if item.get("page_no") is not None else index)
        if number in used:
            continue
        block = _media_chunk(item, "", "", filename)
        if block:
            placed.append(block)
    for ordinal, chunk in enumerate(placed):
        chunk["ordinal"] = ordinal
    _bind_figure_links(placed)
    return placed


def _place_chunk(chunk: dict, by_no: dict, used: set[int], filename: str) -> list[dict]:
    # author:AI_orion 一段里的字和图留在同一块，按原文顺序排，不再把图单独拆出去
    text = str(chunk.get("text") or "")
    matches = list(_MARKER.finditer(text))
    if not matches:
        return [chunk]
    pieces: list[str] = []
    images: list[bytes] = []
    pos = 0
    for match in matches:
        pieces.append(text[pos:match.start()])
        number = int(match.group(2))
        item = by_no.get(number)
        if item is not None and number not in used:
            used.add(number)
            blob = item.get("image") or b""
            if isinstance(blob, str):
                blob = blob.encode("utf-8")
            block = _inline_figure(item, match.group(3) or "", len(images))
            if block:
                pieces.append(block)
                images.append(bytes(blob))
        else:
            # author:AI_orion 对不上的标记留在原文里，不能把协议表从正文删掉
            pieces.append(match.group(0))
        pos = match.end()
    pieces.append(text[pos:])
    body = re.sub(r"\n{3,}", "\n\n", "".join(pieces)).strip()
    if not body:
        return []
    out = _text_chunk(chunk, body, filename)
    if images:
        out["images"] = images
        out["image"] = images[0]
    return [out]


def _inline_figure(item: dict, caption: str, slot: int) -> str:
    # author:AI_orion 图留在标题下面，说明写在图前面，入库时再换成图片地址
    blob = item.get("image") or b""
    note = _describe(blob if isinstance(blob, (bytes, bytearray)) else b"")
    if item.get("kind") != "table" and _picture_has_no_content(note):
        return ""
    kind = "表格" if item.get("kind") == "table" else "插图"
    stored = str(item.get("text") or "").strip()
    cap = (caption or stored).strip()
    lines = [f"【{kind}】"]
    if note:
        lines.append(note)
    if cap and cap not in note:
        lines.append("图注：" + cap)
    lines.append(f"[[FIG:{slot}]]")
    return "\n" + "\n".join(lines) + "\n"


def _text_chunk(chunk: dict, text: str, filename: str) -> dict:
    return {
        "ordinal": int(chunk.get("ordinal") or 0),
        "section": chunk.get("section") or "",
        "text": text,
        "filename": filename or chunk.get("filename") or "",
        "kind": chunk.get("kind") or "document",
    }


def _media_chunk(item: dict, caption: str, context: str, filename: str, lead: str = "") -> dict | None:
    blob = item.get("image") or b""
    note = _describe(blob)
    if item.get("kind") != "table" and _picture_has_no_content(note):
        return None
    kind = "表格" if item.get("kind") == "table" else "插图"
    stored = str(item.get("text") or "").strip()
    cap = (caption or stored).strip()
    title = re.sub(r"\s+", " ", (lead or "").strip())
    parts = []
    if title:
        parts.append(title)
    parts.append(f"【{kind}】")
    if note:
        parts.append(note)
    if cap and cap not in note and cap != title:
        parts.append("图注：" + cap)
    ctx = (context or "").strip()
    if title and ctx:
        ctx = ctx.replace(title, "").strip()
    if ctx and ctx not in cap and ctx != title:
        parts.append("邻近说明：" + ctx)
    text = "\n".join(parts).strip()
    if not text:
        return None
    label = _figure_no(cap) or _figure_no(note)
    return {
        "ordinal": 0,
        "section": kind,
        "text": text,
        "filename": filename,
        "kind": "document",
        "image": blob,
        "label": label if kind == "插图" else "",
    }


def _figure_no(text: str) -> str:
    found = _FIG.search(text or "")
    return found.group(1) if found else ""


def _bind_figure_links(chunks: list[dict]) -> None:
    # author:AI_orion 正文里的“见图1”记上对应插图编号，入库后再写成图片地址
    figures = [item for item in chunks if item.get("section") == "插图" and item.get("image")]
    if not figures:
        return
    by_label = {}
    unlabeled = []
    for item in figures:
        label = str(item.get("label") or "")
        if label and label not in by_label:
            by_label[label] = item
        elif not label:
            unlabeled.append(item)
    pending = []
    seen_pending = set()
    for item in chunks:
        if item.get("section") in {"插图", "表格"}:
            continue
        nums = []
        for num in _FIG.findall(str(item.get("text") or "")):
            if num not in nums:
                nums.append(num)
        linked = []
        for num in nums:
            fig = by_label.get(num)
            if fig is None:
                if num not in seen_pending:
                    seen_pending.add(num)
                    pending.append((num, item))
                continue
            linked.append(num)
        if linked:
            item["figure_labels"] = linked
    for (num, item), fig in zip(pending, unlabeled):
        if num in by_label:
            continue
        fig["label"] = num
        by_label[num] = fig
        labels = item.setdefault("figure_labels", [])
        if num not in labels:
            labels.append(num)


def _picture_has_no_content(note: str) -> bool:
    # author:AI_orion 视觉模型已经说明整图是纯黑、没有可辨内容时，这块插图不入库
    return bool(_EMPTY_PICTURE.search(note or ""))


def _describe(blob: bytes) -> str:
    if not blob:
        return ""
    try:
        return _complete(blob)
    except Exception:
        _log.exception("vision describe failed")
        return ""


def _complete(blob: bytes) -> str:
    from pucaibot.common.rpc import channel, dumps
    from pucaibot.pb.llm.v1 import llm_pb2, llm_pb2_grpc

    stub = llm_pb2_grpc.LlmStub(channel("llm-gateway"))
    parts: list[str] = []
    for event in stub.Complete(llm_pb2.Json(payload=dumps({
        "task": "knowledge.vision",
        "stream": False,
        "messages": [{
            "role": "user",
            "text": _PROMPT,
            "image_b64": base64.b64encode(blob).decode("ascii"),
        }],
    }))):
        if event.kind == "delta" and event.text:
            parts.append(event.text)
    return "".join(parts).strip()
