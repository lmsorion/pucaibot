"""author:AI_orion 服务内解析入口：按后缀调用解析器，返回纯文本。"""
from __future__ import annotations

import io
import logging
import re
import threading
import zipfile

_log = logging.getLogger("deepdoc")
_TAG = re.compile(r"@@[0-9-]+\t[-0-9.\t]+##")
_PDF_LOCK = threading.Lock()
_PDF = None
_PAGE_LIMIT = 100000


def parse(filename: str, blob: bytes) -> str:
    from pucaibot.common.parse_progress import notify

    notify("打开文档", 0, 0)
    ext = _ext(filename)
    if ext == ".pdf":
        text = _pdf(blob)
    elif ext == ".docx":
        text = _docx(blob)
    elif ext in {".xls", ".xlsx", ".csv"}:
        text = _excel(blob)
    elif ext in {".ppt", ".pptx"}:
        text = _ppt(blob)
    elif ext == ".epub":
        text = _epub(filename, blob)
    elif ext in {".html", ".htm"}:
        text = _html(blob)
    elif ext in {".md", ".markdown"}:
        text = _markdown(blob)
    elif ext == ".json":
        text = _json(blob)
    elif ext == ".txt":
        text = _txt(blob)
    elif ext == ".zip":
        text = _zip_html(blob)
    elif ext == ".doc":
        text = _doc(blob)
    else:
        raise ValueError("不支持的文件类型")
    text = _TAG.sub("", text or "").strip()
    if not text:
        raise ValueError("未能从文档中提取到可用文本")
    return text


def table_lines(tables) -> list[str]:
    lines: list[str] = []
    for item in tables or []:
        rows = item[1] if isinstance(item, tuple) and len(item) > 1 else item
        if isinstance(rows, list):
            for row in rows:
                if isinstance(row, list):
                    cell = " ".join(str(one).strip() for one in row if str(one).strip())
                    if cell:
                        lines.append(cell)
                elif str(row).strip():
                    lines.append(str(row).strip())
        elif str(rows or "").strip():
            lines.append(str(rows).strip())
    return lines


def _ext(filename: str) -> str:
    lower = (filename or "").lower()
    if lower.endswith(".tar.gz"):
        return ".tar.gz"
    dot = lower.rfind(".")
    return lower[dot:] if dot >= 0 else ""


def _join(value) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, tuple):
        return "\n".join(_join(part) for part in value if part not in (None, ""))
    if isinstance(value, list):
        return "\n".join(_join(part) for part in value if part not in (None, ""))
    return str(value)


def _pdf(blob: bytes) -> str:
    # author:AI_orion 一页解析完就把文字和图片写入缓存并丢掉位图，继续时跳过已完成的页
    import gc

    from pucaibot.common.parse_cache import get_page, put_page
    from pucaibot.common.parse_progress import current_key, notify
    from pucaibot.services.deepdoc.pdf_pages import assemble, single_page_blobs

    try:
        pages = single_page_blobs(blob)
    except Exception:
        _log.exception("split pdf pages failed")
        pages = [blob]
    key = current_key()
    total = len(pages)
    notify("打开文档", 0, total)

    def load_page(index: int, count: int):
        if not key:
            return None
        saved = get_page(key, index)
        if saved is not None:
            notify("识别文字", index + 1, count)
        return saved

    def save_page(index: int, text: str, image: bytes | None) -> None:
        if key:
            put_page(key, index, text, image)

    def parse_one(page_blob: bytes, number: int, count: int):
        notify("识别文字", number, count)
        text, image, media = _parse_one_page(page_blob)
        text = _mark_page_media(text, media, (number - 1) * 100)
        if key and media:
            from pucaibot.common.parse_hold import put_media

            put_media(key, number - 1, media)
        return text, image

    text = assemble(pages, load_page, save_page, parse_one)
    gc.collect()
    return text


def _parse_one_page(blob: bytes) -> tuple[str, bytes | None, list[dict]]:
    global _PDF
    import gc

    with _PDF_LOCK:
        if _PDF is None:
            from pucaibot.services.deepdoc.parser.pdf_parser import RAGFlowPdfParser

            _PDF = RAGFlowPdfParser()
        try:
            # author:AI_orion 表格和插图从正文里拆出来，各自带裁图
            sections, packed = _PDF(blob, need_image=True, return_html=False, separate_tables_figures=True)
        except Exception as exc:
            _log.exception("pdf parse failed")
            raise ValueError("PDF 无法解析") from exc
        image = _page_jpeg(getattr(_PDF, "page_images", None))
        tables, figures = _split_media(packed)
        media = _media_items("table", tables) + _media_items("figure", figures)
        # author:AI_orion 版面没把图标成 figure 时，仍按图题把图裁下来保存
        if not any(item.get("kind") == "figure" for item in media):
            try:
                media.extend(_caption_figures(_PDF))
            except Exception:
                _log.exception("caption crop failed")
        _PDF.page_images = []
        _PDF.boxes = []
        _PDF.page_layout = []
        _PDF.pdf = None
    gc.collect()
    parts = [_TAG.sub("", sections if isinstance(sections, str) else "")]
    text = "\n\n".join(part.strip() for part in parts if part and part.strip())
    return text, image, media


def _split_media(packed):
    if isinstance(packed, tuple) and len(packed) == 2 and isinstance(packed[0], list) and isinstance(packed[1], list):
        return packed
    if isinstance(packed, list):
        return packed, []
    return [], []


def _media_items(kind: str, pairs: list) -> list[dict]:
    found = []
    for pair in pairs or []:
        image = pair[0] if isinstance(pair, tuple) and pair else None
        payload = pair[1] if isinstance(pair, tuple) and len(pair) > 1 else pair
        blob = _jpeg(image)
        if not blob:
            continue
        text = "\n".join(table_lines([payload])).strip() if kind == "table" else _caption(payload)
        found.append({"kind": kind, "text": text[:8000], "image": blob})
    return found


_CAPTION = re.compile(r"^\s*图\s*[0-9]{1,3}\b")


def _coord(value) -> float:
    # author:AI_orion 坐标有时是数组，不能用真值判断，否则整份 PDF 会在图题裁图时失败
    if value is None:
        return 0.0
    try:
        if hasattr(value, "reshape"):
            flat = value.reshape(-1)
            value = flat[0] if len(flat) else 0
        elif isinstance(value, (list, tuple)):
            value = value[0] if value else 0
        number = float(value)
    except (TypeError, ValueError, IndexError):
        return 0.0
    if number != number:
        return 0.0
    return number


def _caption_figures(parser) -> list[dict]:
    # author:AI_orion 图题在图下方。裁图题和上一段正文之间的区域，交给后面的视觉模型写说明
    images = getattr(parser, "page_images", None)
    if not isinstance(images, (list, tuple)) or not images:
        return []
    zoom = _coord(getattr(parser, "zoomin", 3)) or 3.0
    cum = getattr(parser, "page_cum_height", None)
    if not isinstance(cum, (list, tuple)):
        cum = []
    found = []
    pages: dict[int, list[dict]] = {}
    boxes = getattr(parser, "boxes", None)
    if not isinstance(boxes, (list, tuple)):
        boxes = []
    for box in boxes:
        page = int(_coord(box.get("page_number"))) - 1
        if page < 0:
            page = 0
        pages.setdefault(page, []).append(box)
    for page, page_boxes in pages.items():
        if page >= len(images):
            continue
        base = _coord(cum[page]) if page < len(cum) else 0.0
        ordered = sorted(page_boxes, key=lambda item: _coord(item.get("top")))
        image = images[page]
        width = image.size[0] / zoom
        for index, box in enumerate(ordered):
            raw = box.get("text")
            title = ("" if raw is None else str(raw)).strip().split("\n", 1)[0]
            if not _CAPTION.match(title):
                continue
            top = _coord(box.get("top")) - base
            above = [_coord(item.get("bottom")) - base for item in ordered[:index]]
            start = max([value for value in above if value < top - 8] or [0])
            if top - start < 40:
                continue
            crop = _crop_region(image, 0, start, width, top, zoom)
            blob = _jpeg(crop)
            if not blob:
                continue
            found.append({"kind": "figure", "text": title[:800], "image": blob})
    return found


def _crop_region(image, left, top, right, bottom, zoom):
    box = (
        max(0, int(left * zoom)),
        max(0, int(top * zoom)),
        min(image.size[0], int(right * zoom)),
        min(image.size[1], int(bottom * zoom)),
    )
    if box[2] - box[0] < 32 or box[3] - box[1] < 32:
        return None
    return image.crop(box)


def _caption(payload) -> str:
    if isinstance(payload, list):
        return "\n".join(str(item).strip() for item in payload if str(item).strip())
    return str(payload or "").strip()


def _jpeg(image) -> bytes | None:
    import io

    from pucaibot.services.deepdoc.figure_crop import is_solid_black

    if image is None or not hasattr(image, "save"):
        return None
    # author:AI_orion 纯黑裁图是坐标越界填出来的，不写入插图
    if is_solid_black(image):
        return None
    buf = io.BytesIO()
    image.convert("RGB").save(buf, format="JPEG", quality=70)
    data = buf.getvalue()
    return data or None


def _page_jpeg(images) -> bytes | None:
    import io

    if not images:
        return None
    image = images[0]
    if image is None or not hasattr(image, "save"):
        return None
    buf = io.BytesIO()
    image.convert("RGB").save(buf, format="JPEG", quality=60)
    data = buf.getvalue()
    return data or None


def _docx(blob: bytes) -> str:
    # author:AI_orion 按正文顺序抽出段落、整表和插图。表格、插图另存，不挤进正文里被截断
    try:
        text, media = _docx_parts(blob)
    except Exception as exc:
        _log.exception("docx parse failed")
        raise ValueError("docx 无法解析") from exc
    if media:
        from pucaibot.common.parse_progress import current_key

        key = current_key()
        if key:
            from pucaibot.common.parse_hold import put_media

            for index in range(0, len(media), 100):
                put_media(key, index // 100, media[index:index + 100])
    return text


_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_HEADING_NAME = re.compile(r"(?:Heading|标题)\s*(\d+)", re.IGNORECASE)


def _heading_marker(level: int, title: str) -> str:
    # author:AI_orion 标题记号只给切块用，入库前会还原成标题文字
    safe = title.replace("]", "）").replace("|", "/").replace("\n", " ").strip()
    return f"[[KBH:{level}|{safe}]]"


def _xml_int(node, default: int = 0) -> int:
    if node is None:
        return default
    raw = node.get(_W + "val")
    if raw is None or not str(raw).isdigit():
        return default
    return int(raw)


def _numbering_defs(doc) -> dict:
    # author:AI_orion 标题编号定义在 numbering.xml，按 numId 取出每一级的格式
    try:
        numbering = doc.part.numbering_part._element
    except Exception:
        return {}
    abstracts: dict[int, dict] = {}
    for abstract in numbering.findall(_W + "abstractNum"):
        aid = _xml_int(abstract, -1)
        if aid < 0:
            raw = abstract.get(_W + "abstractNumId")
            aid = int(raw) if raw and str(raw).isdigit() else -1
        levels = {}
        for lvl in abstract.findall(_W + "lvl"):
            ilvl_raw = lvl.get(_W + "ilvl")
            if ilvl_raw is None or not str(ilvl_raw).isdigit():
                continue
            ilvl = int(ilvl_raw)
            levels[ilvl] = {
                "start": _xml_int(lvl.find(_W + "start"), 1),
                "fmt": (lvl.find(_W + "numFmt").get(_W + "val") if lvl.find(_W + "numFmt") is not None else "decimal"),
                "text": (lvl.find(_W + "lvlText").get(_W + "val") if lvl.find(_W + "lvlText") is not None else ""),
            }
        if aid >= 0:
            abstracts[aid] = levels
    found: dict[int, dict] = {}
    for num in numbering.findall(_W + "num"):
        nid_raw = num.get(_W + "numId")
        if nid_raw is None or not str(nid_raw).isdigit():
            continue
        abs_el = num.find(_W + "abstractNumId")
        aid = _xml_int(abs_el, -1)
        levels = {key: dict(value) for key, value in abstracts.get(aid, {}).items()}
        for override in num.findall(_W + "lvlOverride"):
            ilvl_raw = override.get(_W + "ilvl")
            if ilvl_raw is None or not str(ilvl_raw).isdigit():
                continue
            ilvl = int(ilvl_raw)
            info = levels.setdefault(ilvl, {"start": 1, "fmt": "decimal", "text": ""})
            start = override.find(_W + "startOverride")
            if start is not None:
                info["start"] = _xml_int(start, info["start"])
        found[int(nid_raw)] = levels
    return found


def _numpr(ppr):
    if ppr is None:
        return None
    return ppr.find(_W + "numPr")


def _style_numpr(paragraph):
    style = getattr(paragraph, "style", None)
    seen: set[int] = set()
    while style is not None and id(style) not in seen:
        seen.add(id(style))
        element = getattr(style, "element", None)
        if element is not None:
            found = _numpr(element.find(_W + "pPr"))
            if found is not None:
                return found
        style = getattr(style, "base_style", None)
    return None


def _tick_number(num_pr, defs: dict, counters: dict) -> str:
    # author:AI_orion 按这一级的格式生成编号，并让更深的级别重新从 1 计
    if num_pr is None:
        return ""
    num_id = _xml_int(num_pr.find(_W + "numId"), 0)
    if num_id == 0 or num_id not in defs:
        return ""
    ilvl = _xml_int(num_pr.find(_W + "ilvl"), 0)
    levels = defs[num_id]
    info = levels.get(ilvl) or {"start": 1, "fmt": "decimal", "text": ""}
    if info.get("fmt") in {"bullet", "none"} or not info.get("text"):
        return ""
    state = counters.setdefault(num_id, {})
    state[ilvl] = state.get(ilvl, int(info.get("start") or 1) - 1) + 1
    for deeper in [key for key in state if key > ilvl]:
        del state[deeper]
    label = str(info.get("text") or "")
    for index in range(ilvl + 1):
        parent = levels.get(index) or {"start": 1, "fmt": "decimal"}
        if parent.get("fmt") in {"bullet", "none"}:
            return ""
        value = state.get(index, int(parent.get("start") or 1))
        label = label.replace(f"%{index + 1}", str(value))
    if "%" in label:
        return ""
    return label.strip()


def _number_prefix(paragraph, defs: dict, counters: dict) -> str:
    direct = _numpr(getattr(paragraph._p, "pPr", None))
    style_pr = _style_numpr(paragraph)
    # author:AI_orion 段落把编号关掉时，字上不再加号码，但标题仍占住这一级，后面的 3.1.1 才对得上
    if direct is not None and _xml_int(direct.find(_W + "numId"), 0) == 0:
        if _heading_level(paragraph):
            _tick_number(style_pr, defs, counters)
        return ""
    return _tick_number(direct if direct is not None else style_pr, defs, counters)


def _heading_level(paragraph) -> int | None:
    # author:AI_orion Word 的 Heading / 标题样式，以及大纲级别，都是标题
    names: list[str] = []
    outline = None
    style = getattr(paragraph, "style", None)
    seen: set[int] = set()
    while style is not None and id(style) not in seen:
        seen.add(id(style))
        name = str(getattr(style, "name", "") or "").strip()
        if name:
            names.append(name)
        element = getattr(style, "element", None)
        if outline is None and element is not None:
            ppr = element.find(_W + "pPr")
            if ppr is not None:
                outline = _xml_int(ppr.find(_W + "outlineLvl"), -1)
                if outline < 0:
                    outline = None
        style = getattr(style, "base_style", None)
    for name in names:
        match = _HEADING_NAME.search(name)
        if match:
            return int(match.group(1))
    ppr = getattr(paragraph._p, "pPr", None)
    if ppr is not None:
        direct = _xml_int(ppr.find(_W + "outlineLvl"), -1)
        if 0 <= direct <= 8:
            return direct + 1
    if outline is not None and 0 <= outline <= 8:
        return outline + 1
    return None


def _docx_parts(blob: bytes) -> tuple[str, list[dict]]:
    from io import BytesIO

    from docx import Document
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    doc = Document(BytesIO(blob))
    parts: list[str] = []
    media: list[dict] = []
    seen_images: set[bytes] = set()
    numbering = _numbering_defs(doc)
    counters: dict = {}
    for child in doc.element.body:
        tag = child.tag.split("}")[-1]
        if tag == "p":
            para = Paragraph(child, doc)
            text = (para.text or "").strip()
            boxes = [item.strip() for item in _text_boxes(child) if str(item).strip()]
            caption = text or (boxes[0] if boxes else "")
            marks = []
            for raw in _image_blobs(doc, child):
                # author:AI_orion 图片留在它所在的段落位置，不集中到文末
                mark = _place_image(media, seen_images, raw, caption)
                if mark:
                    marks.append(mark)
            level = _heading_level(para)
            prefix = _number_prefix(para, numbering, counters)
            # author:AI_orion 段落里的字和图是同一段，不用空行拆成两块
            if level and text:
                title = text if not prefix or text.startswith(prefix) else f"{prefix} {text}"
                parts.append(_heading_marker(level, title))
                if marks:
                    parts.append("\n".join(marks))
            elif text and marks:
                parts.append(text + "\n" + "\n".join(marks))
            elif text:
                parts.append(text)
            elif marks:
                lead = boxes[0] if boxes else ""
                parts.append((lead + "\n" + "\n".join(marks)).strip() if lead else "\n".join(marks))
                boxes = boxes[1:]
            parts.extend(boxes)
        elif tag == "tbl":
            table = Table(child, doc)
            rows: list[str] = []
            pending: list[tuple[bytes, str]] = []
            for row in table.rows:
                cells: list[str] = []
                seen_cells: set[str] = set()
                for cell in row.cells:
                    cell_text = (cell.text or "").strip()
                    if cell_text and cell_text not in seen_cells:
                        cells.append(cell_text)
                        seen_cells.add(cell_text)
                    for raw in _image_blobs(doc, cell._element):
                        pending.append((raw, cell_text))
                if cells:
                    rows.append(" | ".join(cells))
            if rows:
                # author:AI_orion 协议表的字段和示例留在标题下面，切块和写向量都用这段正文
                parts.append("\n".join(rows))
            for raw, cell_text in pending:
                mark = _place_image(media, seen_images, raw, cell_text)
                if mark:
                    parts.append(mark)
    text = "\n\n".join(part for part in parts if part).strip()
    if not text and media:
        text = "文档包含表格和插图"
    return text, media


def _text_boxes(element) -> list[str]:
    # author:AI_orion 文本框里的协议说明不在段落文本里，要单独收出来
    texts = []
    try:
        boxes = element.findall(".//{http://schemas.openxmlformats.org/wordprocessingml/2006/main}txbxContent")
    except AttributeError:
        return texts
    for box in boxes:
        lines = []
        for node in box.iter("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}t"):
            if node.text and node.text.strip():
                lines.append(node.text.strip())
        if lines:
            texts.append("\n".join(lines))
    return texts


def _image_blobs(doc, element) -> list[bytes]:
    rid_attr = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}embed"
    found: list[bytes] = []
    seen: set[str] = set()
    try:
        nodes = element.iter()
    except AttributeError:
        return found
    for node in nodes:
        if not str(getattr(node, "tag", "")).endswith("}blip"):
            continue
        rid = node.get(rid_attr)
        if not rid or rid in seen:
            continue
        seen.add(rid)
        try:
            part = doc.part.related_parts[rid]
        except Exception:
            continue
        blob = getattr(part, "blob", None)
        if blob:
            found.append(blob)
    return found


def _marker(kind: str, index: int, caption: str = "") -> str:
    # author:AI_orion 位置记号和入库时的媒体序号一致，切块时再换回图片块
    tag = "TABLE" if kind == "table" else "IMG"
    cap = (caption or "").replace("]", "）").replace("|", "/").replace("\n", " ").strip()[:200]
    if cap:
        return f"[[KB{tag}:{index}|{cap}]]"
    return f"[[KB{tag}:{index}]]"


def _place_image(media: list[dict], seen: set[bytes], blob: bytes, caption: str) -> str:
    if blob in seen:
        return ""
    jpeg = _as_jpeg(blob)
    if not jpeg:
        return ""
    seen.add(blob)
    index = len(media)
    media.append({"kind": "figure", "text": (caption or "")[:800], "image": jpeg})
    return _marker("figure", index, caption)


def _mark_page_media(text: str, media: list, base: int) -> str:
    # author:AI_orion 一页里的图跟在本页图题后面，不再整本堆到最后
    if not media:
        return text or ""
    lines = (text or "").split("\n")
    inserts: list[tuple[int, str]] = []
    for offset, item in enumerate(media):
        token = _marker(str(item.get("kind") or "figure"), base + offset, str(item.get("text") or ""))
        caption = str(item.get("text") or "").strip().split("\n", 1)[0].strip()
        at = -1
        if len(caption) >= 2:
            needle = caption[:40]
            for i, line in enumerate(lines):
                if needle in line:
                    at = i
                    break
        inserts.append((at, token))
    for at, token in sorted(inserts, key=lambda item: item[0], reverse=True):
        if at < 0:
            lines.append("")
            lines.append(token)
        else:
            lines.insert(at + 1, token)
    return "\n".join(lines).strip()


def _as_jpeg(blob: bytes) -> bytes | None:
    import io

    from PIL import Image

    try:
        image = Image.open(io.BytesIO(blob))
        image.load()
    except Exception:
        return None
    if max(image.size) < 32:
        return None
    from pucaibot.services.deepdoc.figure_crop import is_solid_black

    if is_solid_black(image):
        return None
    buf = io.BytesIO()
    image.convert("RGB").save(buf, format="JPEG", quality=70)
    data = buf.getvalue()
    return data or None


def _excel(blob: bytes) -> str:
    from pucaibot.services.deepdoc.parser.excel_parser import RAGFlowExcelParser

    return _join(RAGFlowExcelParser()(blob))


def _ppt(blob: bytes) -> str:
    from pucaibot.services.deepdoc.parser.ppt_parser import RAGFlowPptParser

    return _join(RAGFlowPptParser()(blob, 0, _PAGE_LIMIT))


def _epub(filename: str, blob: bytes) -> str:
    from pucaibot.services.deepdoc.parser.epub_parser import RAGFlowEpubParser

    return _join(RAGFlowEpubParser()(filename, blob))


def _html(blob: bytes) -> str:
    from pucaibot.services.deepdoc.parser.html_parser import RAGFlowHtmlParser

    return _join(RAGFlowHtmlParser()(None, blob))


def _markdown(blob: bytes) -> str:
    from pucaibot.services.deepdoc.runtime import decode_text

    text, _ = decode_text(blob, "markdown")
    try:
        from pucaibot.services.deepdoc.parser.markdown_parser import RAGFlowMarkdownParser
    except ImportError:
        return text
    remainder, tables = RAGFlowMarkdownParser().extract_tables_and_remainder(text)
    return _join([remainder, tables])


def _json(blob: bytes) -> str:
    from pucaibot.services.deepdoc.parser.json_parser import RAGFlowJsonParser

    return _join(RAGFlowJsonParser()(blob))


def _txt(blob: bytes) -> str:
    from pucaibot.services.deepdoc.parser.txt_parser import RAGFlowTxtParser

    return _join(RAGFlowTxtParser()(None, blob))


def _doc(blob: bytes) -> str:
    # author:AI_orion .doc 是 OLE 二进制。按 UTF-8 硬解会把整份文件当成正文
    if blob[:2] == b"PK":
        return _docx(blob)
    from pucaibot.services.deepdoc.doc_text import extract_doc_text

    return extract_doc_text(blob)


def _zip_html(blob: bytes) -> str:
    try:
        zf = zipfile.ZipFile(io.BytesIO(blob))
    except zipfile.BadZipFile as exc:
        raise ValueError("不是有效的 zip") from exc
    names = [name for name in zf.namelist() if not name.endswith("/")]
    if len(names) > 400:
        raise ValueError("HTML 包文件数超过 400")
    htmls = [name for name in names if name.lower().endswith((".html", ".htm"))]
    if len(htmls) != 1:
        raise ValueError(f"HTML 包必须只有一个 html，当前 {htmls}")
    if any(".." in name for name in names):
        raise ValueError("HTML 包路径含 ..")
    return _html(zf.read(htmls[0]))
