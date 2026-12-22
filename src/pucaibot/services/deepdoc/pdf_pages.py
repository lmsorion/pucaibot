"""author:AI_orion 按页拆开解析，已有结果直接取回，避免整本页面图同时留在内存。"""
from __future__ import annotations

import io


def single_page_blobs(blob: bytes) -> list[bytes]:
    from pypdf import PdfReader, PdfWriter

    reader = PdfReader(io.BytesIO(blob))
    count = len(reader.pages)
    if count <= 1:
        return [blob]
    pages: list[bytes] = []
    for page in reader.pages:
        writer = PdfWriter()
        writer.add_page(page)
        buf = io.BytesIO()
        writer.write(buf)
        pages.append(buf.getvalue())
    return pages or [blob]


def assemble(page_blobs: list[bytes], load_page, save_page, parse_one) -> str:
    parts: list[str] = []
    total = len(page_blobs)
    for index, blob in enumerate(page_blobs):
        saved = load_page(index, total)
        if isinstance(saved, dict):
            parts.append(str(saved.get("text") or ""))
            continue
        text, image = parse_one(blob, index + 1, total)
        save_page(index, text or "", image)
        parts.append(text or "")
    return "\n\n".join(part.strip() for part in parts if part and part.strip())
