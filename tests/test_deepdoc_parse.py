from pucaibot.services.deepdoc.api import table_lines
from pucaibot.services.deepdoc.engine import parse_document
from pucaibot.services.rag.document_preprocess.parse import parse_bytes


def test_parse_bytes_calls_deepdoc_when_addr_is_set(monkeypatch):
    monkeypatch.setenv("PUCAIBOT_DEEPDOC_ADDR", "deepdoc:50051")
    monkeypatch.setattr(
        "pucaibot.services.rag.document_preprocess.parse._remote",
        lambda filename, blob, progress_key="": "扫描正文",
    )
    assert parse_bytes("spec.pdf", b"%PDF-1.4") == "扫描正文"


def test_parse_document_reads_markdown_without_models():
    text = parse_document("note.md", "第一段。\n\n第二段。".encode("utf-8"))
    assert "第一段" in text
    assert "第二段" in text


def test_legacy_doc_keeps_the_word_text_and_drops_the_binary():
    from pucaibot.services.deepdoc.api import parse

    sentence = "公安部视图库对接标准用于说明接口注册和查询。"
    blob = _ole_with_word(b"\x00" * 80 + sentence.encode("utf-16le") + b"\xff" * 40)
    text = parse("标准.doc", blob + b"Word.Document.8" + b"\x20" * 2000)
    assert sentence in text
    assert "Word.Document" not in text
    assert len(text) < 200


def _ole_with_word(payload: bytes) -> bytes:
    import struct

    sector = 512
    fat = struct.pack("<III", 0xFFFFFFFD, 0xFFFFFFFE, 0xFFFFFFFE) + b"\xff" * (sector - 12)
    directory = _dir_entry("Root Entry", 5, 0xFFFFFFFE, 0) + _dir_entry("WordDocument", 2, 2, len(payload))
    directory = directory.ljust(sector, b"\x00")
    data = payload.ljust(sector, b"\x00")
    header = bytearray(sector)
    header[0:8] = bytes.fromhex("d0cf11e0a1b11ae1")
    struct.pack_into("<H", header, 0x1A, 3)
    struct.pack_into("<H", header, 0x1C, 0xFFFE)
    struct.pack_into("<H", header, 0x1E, 9)
    struct.pack_into("<H", header, 0x20, 6)
    struct.pack_into("<I", header, 0x2C, 1)
    struct.pack_into("<I", header, 0x30, 1)
    struct.pack_into("<I", header, 0x38, 0)
    struct.pack_into("<I", header, 0x3C, 0xFFFFFFFE)
    struct.pack_into("<I", header, 0x44, 0xFFFFFFFE)
    struct.pack_into("<I", header, 0x4C, 0)
    return bytes(header) + fat + directory + data


def _dir_entry(name: str, kind: int, start: int, size: int) -> bytes:
    import struct

    raw = name.encode("utf-16le")
    entry = bytearray(128)
    entry[: len(raw)] = raw
    struct.pack_into("<H", entry, 0x40, len(raw) + 2)
    entry[0x42] = kind
    struct.pack_into("<I", entry, 0x74, start)
    struct.pack_into("<I", entry, 0x78, size)
    return bytes(entry)


def test_table_lines_keep_cells():
    lines = table_lines([(None, ["名称 数量", ["网关", "3"]])])
    assert lines[0] == "名称 数量"
    assert lines[1] == "网关 3"
