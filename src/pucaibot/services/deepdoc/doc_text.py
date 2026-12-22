"""author:AI_orion 从 Word 97 .doc 的 WordDocument 流抽出正文，不把 OLE 二进制当文本。"""
from __future__ import annotations

import struct

_OLE = bytes.fromhex("d0cf11e0a1b11ae1")
_END = 0xFFFFFFFE


def extract_doc_text(blob: bytes) -> str:
    if not blob.startswith(_OLE):
        raise ValueError(".doc 不是有效的 Word 97 文件")
    try:
        stream = _word_stream(blob)
    except Exception as exc:
        raise ValueError(".doc 未能抽出正文") from exc
    text = _readable(stream)
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    letters = sum(1 for ch in text if ch.isascii() and ch.isalpha())
    if cjk + letters < 20:
        raise ValueError(".doc 未能抽出正文")
    return text


def _readable(stream: bytes) -> str:
    # author:AI_orion 正文在流里是 UTF-16LE，两边对齐都试，取汉字更多的一侧
    best = ""
    best_score = -1
    for align in (0, 1):
        raw = stream[align:].decode("utf-16le", errors="ignore")
        parts: list[str] = []
        buf: list[str] = []
        for ch in raw:
            if _keep(ch):
                buf.append(ch)
                continue
            if len(buf) >= 8:
                piece = "".join(buf).strip()
                if piece:
                    parts.append(piece)
            buf = []
        if len(buf) >= 8:
            piece = "".join(buf).strip()
            if piece:
                parts.append(piece)
        text = "\n".join(parts)
        score = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
        if score > best_score or (score == best_score and len(text) > len(best)):
            best = text
            best_score = score
    return best.strip()


def _keep(ch: str) -> bool:
    if ch in "\n\r\t ":
        return True
    code = ord(ch)
    if 0x21 <= code <= 0x7E:
        return True
    if 0x4E00 <= code <= 0x9FFF:
        return True
    if 0x3000 <= code <= 0x303F or 0xFF00 <= code <= 0xFFEF:
        return True
    return False


def _word_stream(blob: bytes) -> bytes:
    if len(blob) < 512:
        raise ValueError("short")
    sector_size = 1 << struct.unpack_from("<H", blob, 0x1E)[0]
    mini_size = 1 << struct.unpack_from("<H", blob, 0x20)[0]
    cutoff = struct.unpack_from("<I", blob, 0x38)[0]
    fat = _fat(blob, sector_size)
    directory = _chain(blob, sector_size, fat, struct.unpack_from("<I", blob, 0x30)[0])
    entries = _entries(directory)
    word = next((item for item in entries if item[0] == "WordDocument"), None)
    root = next((item for item in entries if item[1] == 5), None)
    if word is None:
        raise ValueError("no WordDocument")
    _name, _kind, start, size = word
    if size <= 0:
        raise ValueError("empty")
    if cutoff and size < cutoff:
        if root is None:
            raise ValueError("no root")
        return _mini_stream(blob, sector_size, mini_size, fat, root, start, size)
    data = _chain(blob, sector_size, fat, start)
    return data[:size]


def _fat(blob: bytes, sector_size: int) -> list[int]:
    sectors: list[int] = []
    for index in range(109):
        value = struct.unpack_from("<I", blob, 0x4C + index * 4)[0]
        if value >= 0xFFFFFFFA:
            break
        sectors.append(value)
    difat = struct.unpack_from("<I", blob, 0x44)[0]
    count = struct.unpack_from("<I", blob, 0x48)[0]
    seen = set()
    while count > 0 and difat < 0xFFFFFFFA and difat not in seen:
        seen.add(difat)
        block = _sector(blob, sector_size, difat)
        entries = sector_size // 4
        for index in range(entries - 1):
            value = struct.unpack_from("<I", block, index * 4)[0]
            if value < 0xFFFFFFFA:
                sectors.append(value)
        difat = struct.unpack_from("<I", block, (entries - 1) * 4)[0]
        count -= 1
    fat: list[int] = []
    for sector in sectors:
        block = _sector(blob, sector_size, sector)
        for index in range(0, len(block), 4):
            fat.append(struct.unpack_from("<I", block, index)[0])
    return fat


def _entries(directory: bytes) -> list[tuple[str, int, int, int]]:
    found = []
    for offset in range(0, len(directory), 128):
        entry = directory[offset : offset + 128]
        if len(entry) < 128:
            break
        name_len = struct.unpack_from("<H", entry, 0x40)[0]
        if name_len < 2 or name_len > 64:
            continue
        name = entry[: name_len - 2].decode("utf-16le", errors="ignore")
        kind = entry[0x42]
        start = struct.unpack_from("<I", entry, 0x74)[0]
        size = struct.unpack_from("<I", entry, 0x78)[0]
        found.append((name, kind, start, size))
    return found


def _mini_stream(blob: bytes, sector_size: int, mini_size: int, fat: list[int], root: tuple, start: int, size: int) -> bytes:
    _name, _kind, root_start, root_size = root
    container = _chain(blob, sector_size, fat, root_start)[:root_size]
    mini_fat = _u32s(_chain(blob, sector_size, fat, struct.unpack_from("<I", blob, 0x3C)[0]))
    parts = []
    seen = set()
    sector = start
    while sector < 0xFFFFFFFA and sector not in seen and sum(len(part) for part in parts) < size:
        seen.add(sector)
        offset = sector * mini_size
        parts.append(container[offset : offset + mini_size])
        sector = mini_fat[sector] if sector < len(mini_fat) else _END
    return b"".join(parts)[:size]


def _chain(blob: bytes, sector_size: int, fat: list[int], start: int) -> bytes:
    parts = []
    seen = set()
    sector = start
    while sector < 0xFFFFFFFA and sector not in seen:
        seen.add(sector)
        parts.append(_sector(blob, sector_size, sector))
        sector = fat[sector] if sector < len(fat) else _END
        if len(seen) > 100000:
            break
    return b"".join(parts)


def _sector(blob: bytes, sector_size: int, sector: int) -> bytes:
    offset = (sector + 1) * sector_size
    return blob[offset : offset + sector_size]


def _u32s(block: bytes) -> list[int]:
    return [struct.unpack_from("<I", block, index)[0] for index in range(0, len(block) - 3, 4)]
