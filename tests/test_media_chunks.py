import json

from pucaibot.common.parse_hold import list_media, put_media
from pucaibot.services.llm_gateway.chat import post_chat
from pucaibot.services.llm_gateway.settings import LlmSettings
from pucaibot.services.rag import orchestrator
from pucaibot.services.rag.media import attach_media
from pucaibot.services.rag.preprocess import split_chunks


def test_attach_media_adds_table_and_figure(monkeypatch):
    items = [
        {"kind": "table", "text": "列甲 列乙", "image": b"table-jpeg"},
        {"kind": "figure", "text": "图1", "image": b"figure-jpeg"},
    ]
    monkeypatch.setattr("pucaibot.common.parse_hold.list_media", lambda task_id: items)
    monkeypatch.setattr("pucaibot.services.rag.media._describe", lambda blob: "视觉说明：" + blob.decode("utf-8"))
    chunks = attach_media("task1", split_chunks("正文", "用途", "a.pdf"), "a.pdf")
    assert chunks[-2]["section"] == "表格"
    assert "视觉说明：table-jpeg" in chunks[-2]["text"]
    assert "列甲 列乙" in chunks[-2]["text"]
    assert chunks[-2]["image"] == b"table-jpeg"
    assert chunks[-1]["section"] == "插图"
    assert chunks[-1]["ordinal"] == chunks[-2]["ordinal"] + 1


def test_black_figure_with_no_content_is_dropped(monkeypatch):
    monkeypatch.setattr(
        "pucaibot.common.parse_hold.list_media",
        lambda task_id: [{"kind": "figure", "text": "", "image": b"black", "page_no": 8}],
    )
    monkeypatch.setattr(
        "pucaibot.services.rag.media._describe",
        lambda blob: "这张图整体为纯黑色。看不到任何可辨识的对象、文字、表格、箭头或标注。图中没有可见内容。",
    )
    chunks = attach_media("task1", split_chunks("正文说明这一页的条款。", "", "a.pdf"), "a.pdf")
    assert len(chunks) == 1
    assert "纯黑" not in chunks[0]["text"]
    assert "image" not in chunks[0]


def test_black_inline_figure_is_left_out_of_the_paragraph(monkeypatch):
    monkeypatch.setattr(
        "pucaibot.common.parse_hold.list_media",
        lambda task_id: [{"kind": "figure", "text": "图 1", "image": b"black", "page_no": 1}],
    )
    monkeypatch.setattr(
        "pucaibot.services.rag.media._describe",
        lambda blob: "整个画面是纯黑色，没有表格、对象、箭头、标注或文字。因此无法描述图中的任何元素。",
    )
    chunks = attach_media("task1", split_chunks("条款如下。\n\n[[KBIMG:1|图 1]]", "", "a.pdf"), "a.pdf")
    assert len(chunks) == 1
    assert "条款如下" in chunks[0]["text"]
    assert "【插图】" not in chunks[0]["text"]
    assert "image" not in chunks[0]


def test_figures_stay_inside_the_same_paragraph(monkeypatch):
    monkeypatch.setattr(
        "pucaibot.common.parse_hold.list_media",
        lambda task_id: [
            {"kind": "figure", "text": "Fcr sap 配置：", "image": b"sap", "page_no": 1},
            {"kind": "figure", "text": "短信路由配置：", "image": b"route", "page_no": 2},
        ],
    )
    monkeypatch.setattr("pucaibot.services.rag.media._describe", lambda blob: "界面" + blob.decode("utf-8"))
    source = "\n\n".join([
        "1）终端把人脸消息传给前置网关。",
        "2）后置收到短信后转给图库。",
        "Fcr sap 配置：\n[[KBIMG:1|Fcr sap 配置：]]",
        "短信路由配置：\n[[KBIMG:2|短信路由配置：]]",
    ])
    chunks = attach_media("task1", split_chunks(source, "", "a.docx"), "a.docx")
    assert len(chunks) == 1
    text = chunks[0]["text"]
    assert text.index("1）") < text.index("Fcr sap") < text.index("[[FIG:0]]")
    assert text.index("[[FIG:0]]") < text.index("短信路由配置：") < text.index("[[FIG:1]]")
    assert chunks[0]["images"] == [b"sap", b"route"]


def test_image_stays_with_its_paragraph(monkeypatch):
    monkeypatch.setattr(
        "pucaibot.common.parse_hold.list_media",
        lambda task_id: [{"kind": "figure", "text": "图 1 订阅", "image": b"jpeg", "page_no": 3}],
    )
    monkeypatch.setattr("pucaibot.services.rag.media._describe", lambda blob: "订阅时序图")
    chunks = attach_media(
        "task1",
        split_chunks("前文说明订阅接口。\n\n[[KBIMG:3|图 1 订阅]]\n\n后文是通知流程。", "", "a.docx"),
        "a.docx",
    )
    assert len(chunks) == 1
    text = chunks[0]["text"]
    assert text.index("前文") < text.index("订阅时序图") < text.index("后文")
    assert chunks[0]["image"] == b"jpeg"


def test_caption_crops_the_region_above_the_title():
    from PIL import Image

    from pucaibot.services.deepdoc.api import _caption_figures

    class Parser:
        zoomin = 1
        page_cum_height = [0, 400]
        page_images = [Image.new("RGB", (120, 400), (255, 255, 255))]
        boxes = [
            {"text": "连接关系见图1。", "page_number": 1, "top": 10, "bottom": 40, "x0": 0, "x1": 100},
            {"text": "图 1 系统连接关系", "page_number": 1, "top": 280, "bottom": 310, "x0": 0, "x1": 100},
        ]

    found = _caption_figures(Parser())
    assert len(found) == 1
    assert found[0]["kind"] == "figure"
    assert found[0]["text"].startswith("图 1")
    assert found[0]["image"][:2] == b"\xff\xd8"


def test_figure_reference_is_bound_to_image_chunk(monkeypatch):
    monkeypatch.setattr(
        "pucaibot.common.parse_hold.list_media",
        lambda task_id: [{"kind": "figure", "text": "图1 系统连接关系", "image": b"jpeg"}],
    )
    monkeypatch.setattr("pucaibot.services.rag.media._describe", lambda blob: "架构图")
    chunks = attach_media("task1", split_chunks("连接关系见图1。", "", "a.pdf"), "a.pdf")
    body = chunks[0]
    figure = chunks[-1]
    assert figure["section"] == "插图"
    assert figure["label"] == "1"
    assert body["figure_labels"] == ["1"]


def test_attach_keeps_ocr_when_vision_fails(monkeypatch):
    monkeypatch.setattr(
        "pucaibot.common.parse_hold.list_media",
        lambda task_id: [{"kind": "figure", "text": "图中文字", "image": b"jpeg"}],
    )

    def boom(_blob):
        raise RuntimeError("vision down")

    monkeypatch.setattr("pucaibot.services.rag.media._complete", boom)
    chunks = attach_media("task1", split_chunks("正文", "", "a.pdf"), "a.pdf")
    assert chunks[-1]["section"] == "插图"
    assert "图中文字" in chunks[-1]["text"]
    assert chunks[-1]["image"] == b"jpeg"


def test_handle_strips_image_bytes_before_index(monkeypatch):
    written = {}

    def fake_index(payload):
        written["chunks"] = payload["chunks"]
        return {"count": len(payload["chunks"])}

    monkeypatch.setattr(
        "pucaibot.common.parse_hold.list_media",
        lambda task_id: [{"kind": "table", "text": "单元格", "image": b"jpeg"}],
    )
    monkeypatch.setattr("pucaibot.services.rag.media._describe", lambda blob: "这是一张表")
    monkeypatch.setattr(orchestrator, "_save_chunks", lambda doc_id, chunks: written.update(saved=len(chunks)))
    monkeypatch.setattr(orchestrator, "_load", lambda body: (b"body", "a.pdf"))
    monkeypatch.setattr("pucaibot.services.rag.servicer.index", fake_index)
    monkeypatch.setattr(orchestrator.meta, "succeed", lambda doc_id, ids: None)
    monkeypatch.setattr(orchestrator, "emit", lambda event: None)
    orchestrator.handle({
        "doc_id": "abcd1234abcd1234abcd1234abcd1234",
        "filename": "a.pdf",
        "purpose": "用途",
        "text": "正文",
        "task_id": "task1",
    })
    assert written["saved"] == len(written["chunks"])
    assert all("image" not in chunk for chunk in written["chunks"])
    assert written["chunks"][-1]["section"] == "表格"
    assert "这是一张表" in written["chunks"][-1]["text"]


def test_image_path_keeps_doc_folder():
    from pucaibot.services.knowledge.live import _public_image_path, _search_kind

    assert _search_kind("all") == ""
    assert _search_kind("docs") == "document"
    assert _public_image_path("knowledge/doc-a", "media/0003.jpg") == "knowledge/doc-a/media/0003.jpg"
    assert _public_image_path("", "knowledge/doc-a/media/old.png") == "knowledge/doc-a/media/old.png"


def test_docx_heading_starts_its_own_section():
    import io

    from docx import Document

    from pucaibot.services.deepdoc.api import _docx_parts
    from pucaibot.services.rag.document_preprocess.chunker import split

    doc = Document()
    doc.add_paragraph("前文说明")
    doc.add_heading("基于 ims 网关和 ims 系统的消息传输", level=3)
    doc.add_paragraph("1）终端采集")
    doc.add_paragraph("短信路由配置：")
    doc.add_heading("Imsgw", level=2)
    doc.add_paragraph("网关单独一节")
    raw = io.BytesIO()
    doc.save(raw)
    text, _media = _docx_parts(raw.getvalue())
    assert "[[KBH:3|" in text
    assert "[[KBH:2|" in text
    parts = split(text)
    section = next(part for part in parts if "短信路由配置" in part)
    assert "基于 ims 网关和 ims 系统的消息传输" in section
    assert "1）终端采集" in section
    assert "前文说明" not in section
    assert "网关单独一节" not in section


def test_protocol_table_stays_in_the_heading_without_media_lookup():
    import io

    from docx import Document

    from pucaibot.services.deepdoc.api import _docx_parts

    doc = Document()
    doc.add_heading("4 协议对接", level=1)
    doc.add_heading("4.1 注册消息", level=2)
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "URI"
    table.cell(0, 1).text = "/VIID/System/Register"
    table.cell(1, 0).text = "DeviceID"
    table.cell(1, 1).text = "123"
    doc.add_heading("4.2 心跳", level=2)
    raw = io.BytesIO()
    doc.save(raw)
    text, media = _docx_parts(raw.getvalue())
    assert not any(item.get("kind") == "table" for item in media)
    chunks = attach_media("", split_chunks(text, "用途", "协议.docx"), "协议.docx")
    section = next(chunk for chunk in chunks if "4.1" in chunk["text"] and "注册消息" in chunk["text"])
    assert "Register" in section["text"]
    assert "DeviceID" in section["text"]
    assert "心跳" not in section["text"]
    assert "[[KBTABLE:" not in section["text"]


def test_unmatched_table_marker_stays_in_the_chunk(monkeypatch):
    monkeypatch.setattr("pucaibot.common.parse_hold.list_media", lambda task_id: [])
    chunks = attach_media(
        "task1",
        split_chunks("4.1 注册消息\n\n[[KBTABLE:19]]\n\nURI | /VIID/System/Register", "", "a.docx"),
        "a.docx",
    )
    text = chunks[0]["text"]
    assert "Register" in text
    assert "[[KBTABLE:19]]" in text


def test_docx_table_and_picture_are_separate():
    import io

    from docx import Document
    from PIL import Image

    from pucaibot.services.deepdoc.api import _docx_parts

    picture = io.BytesIO()
    Image.new("RGB", (48, 48), (110, 120, 130)).save(picture, format="PNG")
    picture.seek(0)
    doc = Document()
    doc.add_paragraph("订阅接口说明")
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "字段"
    table.cell(0, 1).text = "类型"
    table.cell(1, 0).text = "SubscribeID"
    table.cell(1, 1).text = "string"
    doc.add_picture(picture)
    raw = io.BytesIO()
    doc.save(raw)
    text, media = _docx_parts(raw.getvalue())
    assert "订阅接口说明" in text
    assert "SubscribeID" in text
    assert text.index("订阅接口说明") < text.index("SubscribeID") < text.index("[[KBIMG:")
    figures = [item for item in media if item["kind"] == "figure"]
    assert figures and figures[0]["image"][:2] == b"\xff\xd8"


def test_media_hold_roundtrip():
    put_media("mediahold1", 2, [
        {"kind": "table", "text": "表头", "image": b"jpeg-a"},
        {"kind": "figure", "text": "图注", "image": b"jpeg-b"},
    ])
    found = list_media("mediahold1")
    assert [(item["kind"], item["text"], item["image"]) for item in found] == [
        ("table", "表头", b"jpeg-a"),
        ("figure", "图注", b"jpeg-b"),
    ]


def test_post_chat_sends_image_url(monkeypatch):
    captured = {}

    class _Resp:
        def read(self):
            return '{"choices":[{"message":{"content":"seen"}}]}'.encode("utf-8")

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def fake_urlopen(request, timeout=0):
        captured["body"] = json.loads(request.data.decode("utf-8"))
        return _Resp()

    monkeypatch.setattr("pucaibot.services.llm_gateway.chat.urllib.request.urlopen", fake_urlopen)
    text = post_chat(
        LlmSettings("http://llm.example/v1", "k", "qwen-plus", "", 5, None, vision_model="qwen-vl-plus"),
        "qwen-vl-plus",
        [{"role": "user", "text": "说明这张图", "image_b64": "abc"}],
    )
    content = captured["body"]["messages"][0]["content"]
    assert text == "seen"
    assert content[0]["type"] == "text"
    assert content[1]["image_url"]["url"] == "data:image/jpeg;base64,abc"
    settings = LlmSettings("http://llm.example/v1", "k", "qwen-plus", "", 5, None)
    assert settings.model_for("knowledge.vision") == "qwen-plus"
    assert LlmSettings("http://llm.example/v1", "k", "qwen-plus", "", 5, None, "qwen-vl-plus").model_for("knowledge.vision") == "qwen-vl-plus"


def test_search_prefers_relevance_and_keeps_image_metadata():
    from pucaibot.services.knowledge.live import _fuse_hits, _parse_vector_hits, _vector_settings

    lexical = [
        {
            "doc_id": "doc-a",
            "ordinal": 0,
            "text": "文档用途：接口说明",
            "image_path": "",
            "filename": "海康手册.html",
            "rank": 2,
        },
        {
            "doc_id": "doc-a",
            "ordinal": 1,
            "text": "平台接口很多",
            "image_path": "",
            "filename": "海康手册.html",
            "rank": 10,
        },
        {
            "doc_id": "doc-a",
            "ordinal": 9,
            "text": "海康OpenAPI 订阅接口 界面",
            "image_path": "knowledge/doc-a/media/1.png",
            "filename": "海康手册.html",
            "rank": 7,
        },
    ]
    picked = _fuse_hits([], lexical, 3)
    assert picked[0]["ordinal"] == 1
    assert picked[1]["image_path"].endswith("1.png")
    assert _vector_settings({"knowledge": {"milvus": {"uri": "http://127.0.0.1:19530", "token": "x"}}}) is None
    assert _vector_settings({
        "knowledge": {
            "milvus": {"uri": "https://example.cloud.zilliz.com", "token": "secret", "collection": "aibot_chunks"},
            "embedding_endpoint": "https://embed.example/v1",
            "embedding_api_key": "k",
        }
    })["collection"] == "aibot_chunks"
    hits = _parse_vector_hits({
        "code": 0,
        "data": [[{
            "distance": 0.2,
            "entity": {
                "doc_id": "doc-a",
                "filename": "手册.html",
                "ordinal": 4,
                "section": "图片",
                "text": "订阅接口界面",
                "image_path": "knowledge/doc-a/media/shot.png",
            },
        }]],
    })
    assert hits[0]["image_path"].endswith("shot.png")
    assert any(hit["source"] == "vector" for hit in _fuse_hits(hits, lexical, 4))


def test_caption_crop_accepts_array_coordinates():
    from PIL import Image

    from pucaibot.services.deepdoc.api import _caption_figures, _coord

    class ArrayCoord:
        def __bool__(self):
            raise ValueError("The truth value of an array with more than one element is ambiguous. Use a.any() or a.all()")

        def __float__(self):
            return 280.0

    assert _coord(ArrayCoord()) == 280.0

    class Parser:
        zoomin = 1
        page_cum_height = [0]
        page_images = [Image.new("RGB", (120, 400), (255, 255, 255))]
        boxes = [
            {"text": "上文", "page_number": 1, "top": 10, "bottom": 40},
            {"text": "图 1 架构", "page_number": 1, "top": ArrayCoord(), "bottom": 310},
        ]

    found = _caption_figures(Parser())
    assert len(found) == 1
    assert found[0]["text"].startswith("图 1")


def test_empty_figure_slot_does_not_shift_the_next_picture():
    from pucaibot.services.knowledge.live import _chunk_blobs, _fill_figure_tokens

    blobs = _chunk_blobs({"images": [b"sap", b"", b"route"]})
    assert blobs == [b"sap", b"", b"route"]
    text = _fill_figure_tokens(
        "Fcr sap 配置：\n[[FIG:0]]\n短信路由配置：\n[[FIG:1]]\n后文\n[[FIG:2]]",
        blobs,
        lambda index, _blob: {0: "/sap.jpg", 2: "/route.jpg"}.get(index, ""),
    )
    assert "[[FIG:" not in text
    assert text.index("/sap.jpg") < text.index("短信路由配置：") < text.index("/route.jpg")


def test_second_ingest_keeps_saved_figures():
    from pucaibot.services.knowledge.live import _merge_saved_images

    fresh = [("doc", 0, "文档用途", "用途", None), ("doc", 1, "", "正文", None)]
    saved = [{"ordinal": 9, "section": "插图", "text": "【插图】\n界面说明", "image_path": "knowledge/doc/media/0009.jpg"}]
    merged = _merge_saved_images(fresh, saved)
    assert merged[-1][1] == 9
    assert merged[-1][4].endswith("0009.jpg")
    assert "界面说明" in merged[-1][3]
    again = _merge_saved_images([("doc", 4, "插图", "新图", "knowledge/doc/media/0004.jpg")], saved)
    assert len(again) == 1
