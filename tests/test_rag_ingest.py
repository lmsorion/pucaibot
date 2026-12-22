from pucaibot.common.errors import AppError, invalid
from pucaibot.services.rag.document_preprocess.parse import parse_bytes
from pucaibot.services.rag import orchestrator, servicer
from pucaibot.services.rag.preprocess import sample_request, split_chunks


def test_markup_stays_on_tag_boundaries():
    from pucaibot.services.rag.document_preprocess.chunker import split

    piece = '<element name="SubscribeID" type="string"/>'
    text = ";".join([piece] * 80)
    parts = split(text)
    assert len(parts) > 1
    assert all(part.count("<") == part.count(">") for part in parts)
    assert sum(part.count("SubscribeID") for part in parts) == 80


def test_search_reads_live_chunks(monkeypatch):
    monkeypatch.setattr("pucaibot.services.knowledge.live.available", lambda: True)
    monkeypatch.setattr(
        "pucaibot.services.knowledge.live.search_chunks",
        lambda query, top_k, kind: {
            "query": query,
            "kind": kind or "all",
            "count": 1,
            "items": [{"text": "SubscribeID", "image_path": "knowledge/a/media/0001.jpg"}],
            "docs": [{"doc_id": "abcd", "filename": "a.docx", "download_url": "/api/knowledge/docs/abcd/download"}],
        },
    )
    found = servicer.search({"collection": "pucaibot_chunks", "query": "SubscribeID", "kind": "all"})
    assert found["count"] == 1
    assert found["items"][0]["image_path"].endswith("0001.jpg")
    assert found["docs"][0]["download_url"].endswith("/download")


def test_split_puts_purpose_first_and_limits_body():
    chunks = split_chunks("甲" * 2000, "接口说明", "manual.md")
    assert chunks[0]["ordinal"] == 0
    assert chunks[0]["section"] == "文档用途"
    assert "接口说明" in chunks[0]["text"]
    assert all(len(chunk["text"]) <= 1800 for chunk in chunks[1:])
    assert len(chunks) >= 2


def test_protocol_table_stays_under_its_heading():
    from pucaibot.services.rag.document_preprocess.chunker import split

    table = "\n".join([
        "URI | /VIID/System/Register",
        "功能 | 向视图库发送注册",
        "<element name=\"DeviceID\" type=\"DeviceIDType\">",
    ])
    text = "\n\n".join([
        "[[KBH:1|4 协议对接]]",
        "[[KBH:2|4.1 注册消息]]",
        table,
        "[[KBH:2|4.2 心跳]]",
        "URI | /VIID/System/Keepalive",
    ])
    parts = split(text)
    register = next(part for part in parts if "Register" in part)
    assert register.startswith("4.1 注册消息")
    assert "DeviceID" in register
    assert "心跳" not in register
    assert "协议对接" not in register


def test_heading_starts_a_section_and_keeps_its_pictures():
    from pucaibot.services.rag.document_preprocess.chunker import split

    text = "\n\n".join([
        "前面的说明。",
        "[[KBH:3|3.1.1 基于 ims 网关和 ims 系统的消息传输]]",
        "1）终端把人脸消息传给前置网关。",
        "2）后置收到短信后转给图库。",
        "Fcr sap 配置：",
        "[[KBIMG:6|Fcr sap 配置：]]",
        "短信路由配置：",
        "[[KBIMG:7|短信路由配置：]]",
        "[[KBH:2|Imsgw]]",
        "网关配置说明。",
    ])
    parts = split(text)
    assert parts[0] == "前面的说明。"
    assert parts[1].startswith("3.1.1")
    assert "1）" in parts[1] and "短信路由配置" in parts[1] and "[[KBIMG:7" in parts[1]
    assert "Imsgw" not in parts[1]
    assert parts[2].startswith("Imsgw") and "网关配置说明" in parts[2]
    assert "[[KBH:" not in "".join(parts)


def test_split_packs_short_paragraphs_and_breaks_long_ones_on_sentences():
    short = "第一段只有二十个字左右。\n\n第二段也同样很短。"
    packed = split_chunks(short, "", "a.md")
    assert len(packed) == 1
    assert "第一段" in packed[0]["text"] and "第二段" in packed[0]["text"]
    sentence = "网关需开启 GPS 定时上报，并配置上报间隔为三十秒。" * 50
    chunks = split_chunks(sentence + sentence, "用途", "a.md")
    body = chunks[1:]
    assert all(len(item["text"]) <= 1800 for item in body)
    assert len(body) >= 2
    for item in body[:-1]:
        assert item["text"].rstrip().endswith("。")


def test_sample_request_reads_session_file():
    import base64

    from pucaibot.common import tickets

    encoded = base64.b64encode("正文".encode("utf-8")).decode("ascii")
    tickets.put("agent:file:sess1", {"filename": "note.md", "b64": encoded}, 60)
    out = sample_request({"session_id": "sess1", "filename": "note.md"})
    assert out["sample"] == "正文"
    assert out["truncated"] is False
    assert tickets.get("agent:file:sess1")["filename"] == "note.md"


def test_docx_ingest_parses_the_file_before_vectors(monkeypatch):
    written = {}

    def fake_index(payload):
        written["chunks"] = payload["chunks"]
        return {"count": len(payload["chunks"])}

    monkeypatch.setattr(orchestrator, "_save_chunks", lambda doc_id, chunks: None)
    monkeypatch.setattr(orchestrator, "_load", lambda body: (b"PK", "协议.docx"))
    monkeypatch.setattr(
        orchestrator,
        "plain",
        lambda filename, data, key: "[[KBH:2|4.1 注册消息]]\n\nURI | /VIID/System/Register\nDeviceID | 123",
    )
    monkeypatch.setattr("pucaibot.common.parse_hold.list_media", lambda task_id: [])
    monkeypatch.setattr("pucaibot.services.rag.servicer.index", fake_index)
    monkeypatch.setattr(orchestrator.meta, "succeed", lambda doc_id, ids: None)
    monkeypatch.setattr(orchestrator, "emit", lambda event: None)
    orchestrator.handle({
        "doc_id": "abcd1234abcd1234abcd1234abcd1234",
        "filename": "协议.docx",
        "purpose": "接口说明",
        "text": "[[KBH:2|4.1 注册消息]]\n\n[[KBTABLE:19]]",
        "task_id": "task1",
        "guid": "g1",
        "user_id": "u1",
    })
    body = "\n".join(chunk["text"] for chunk in written["chunks"])
    assert "Register" in body
    assert "DeviceID" in body
    assert "[[KBTABLE:" not in body


def test_handle_writes_vectors_and_emits_success(monkeypatch):
    written = {}
    results = []

    def fake_index(payload):
        written["payload"] = payload
        return {"count": len(payload["chunks"])}

    saved = {}
    monkeypatch.setattr(orchestrator, "_save_chunks", lambda doc_id, chunks: saved.update(doc_id=doc_id, n=len(chunks)))
    monkeypatch.setattr(orchestrator, "_load", lambda body: (("正文" + ("甲" * 2000)).encode("utf-8"), "a.md"))
    monkeypatch.setattr("pucaibot.services.rag.servicer.index", fake_index)
    monkeypatch.setattr(orchestrator.meta, "succeed", lambda doc_id, ids: written.update(ids=ids))
    monkeypatch.setattr(orchestrator, "emit", results.append)
    orchestrator.handle({
        "doc_id": "abcd1234abcd1234abcd1234abcd1234",
        "filename": "a.md",
        "purpose": "接口说明",
        "guid": "g1",
        "user_id": "u1",
    })
    assert written["payload"]["chunks"][0]["section"] == "文档用途"
    assert written["ids"][0].endswith(":0")
    assert results[0]["ok"] is True
    assert results[0]["guid"] == "g1"
    assert results[0]["chunk_count"] == len(written["payload"]["chunks"])
    assert saved["doc_id"] == "abcd1234abcd1234abcd1234abcd1234"
    assert saved["n"] == results[0]["chunk_count"]


def test_pdf_is_not_treated_as_raw_text():
    blob = b"%PDF-1.4\n" + b"ABCDEFGH" * 4000
    try:
        text = parse_bytes("spec.pdf", blob)
    except AppError as exc:
        assert "PDF" in exc.message
        return
    assert len(text) < len(blob) // 2


def test_index_splits_when_vectors_exceed_one_message(monkeypatch):
    calls = []

    class _Stub:
        def DeleteVectors(self, request):
            calls.append(("delete", request.doc_id, request.collection))

        def ReplaceVectors(self, request):
            calls.append(("put", request.doc_id, len(request.items)))

            class _Count:
                count = len(request.items)

            return _Count()

    monkeypatch.setattr(servicer, "_dc", lambda: _Stub())
    monkeypatch.setattr(servicer, "_batches", lambda items, limit=20: _tiny(items))
    chunks = [{"ordinal": i, "text": "甲" * 30, "filename": "a.pdf", "section": ""} for i in range(4)]
    out = servicer.index({
        "doc_id": "abcd1234abcd1234abcd1234abcd1234",
        "filename": "a.pdf",
        "kind": "document",
        "chunks": chunks,
    })
    assert out["count"] == 4
    assert calls[0][0] == "delete"
    assert calls[0][1] == "abcd1234abcd1234abcd1234abcd1234"
    assert [item[0] for item in calls[1:]] == ["put", "put"]
    assert all(item[1] == "" for item in calls[1:])


def _tiny(items):
    yield items[:2]
    yield items[2:]


def test_handle_failure_drops_vectors_and_emits(monkeypatch):
    seen = {}
    results = []

    def boom(_body):
        raise invalid("未能从文档中提取到可用文本")

    monkeypatch.setattr(orchestrator, "_clear_chunks", lambda doc_id: seen.update(cleared=doc_id))
    monkeypatch.setattr(orchestrator, "_load", boom)
    monkeypatch.setattr(orchestrator, "_drop_vectors", lambda doc_id: seen.update(doc_id=doc_id))
    monkeypatch.setattr(orchestrator.meta, "fail", lambda payload: seen.update(meta=payload))
    monkeypatch.setattr(orchestrator, "emit", results.append)
    orchestrator.handle({"doc_id": "abcd1234abcd1234abcd1234abcd1234", "filename": "a.md", "guid": "g1", "user_id": "u1"})
    assert seen["doc_id"] == "abcd1234abcd1234abcd1234abcd1234"
    assert seen["cleared"] == seen["doc_id"]
    assert results[0]["ok"] is False
    assert "提取" in results[0]["message"]
