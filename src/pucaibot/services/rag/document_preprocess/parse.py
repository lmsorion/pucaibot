from __future__ import annotations

import io
import zipfile
from html.parser import HTMLParser

from pucaibot.common.errors import invalid

DOC_EXTS = {".doc", ".docx", ".md", ".markdown", ".html", ".htm", ".pdf", ".zip"}


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        if data.strip():
            self.parts.append(data.strip())


def ext_of(filename: str) -> str:
    lower = filename.lower()
    if lower.endswith(".tar.gz"):
        return ".tar.gz"
    dot = lower.rfind(".")
    return lower[dot:] if dot >= 0 else ""


def parse_bytes(filename: str, blob: bytes, progress_key: str = "") -> str:
    # author:AI_orion 集群里解析在 deepdoc。没配地址时沿用本进程解析，供单测使用
    import os

    if os.environ.get("PUCAIBOT_DEEPDOC_ADDR", "").strip():
        return _remote(filename, blob, progress_key)
    return parse_local(filename, blob)


def parse_local(filename: str, blob: bytes) -> str:
    ext = ext_of(filename)
    if ext == ".zip":
        return _zip_html(blob)
    if ext == ".docx":
        return _docx(blob)
    if ext in {".md", ".markdown", ".html", ".htm", ".txt"}:
        return blob.decode("utf-8", errors="replace")
    if ext == ".pdf":
        return _pdf(blob)
    if ext == ".doc":
        if blob[:2] == b"PK":
            return _docx(blob)
        from pucaibot.services.deepdoc.doc_text import extract_doc_text

        try:
            return extract_doc_text(blob)
        except ValueError as exc:
            raise invalid(str(exc)) from exc
    raise invalid("不支持的文件类型")


def _pdf(blob: bytes) -> str:
    # author:AI_orion 只抽文字层。二进制直接当文本会把整份 PDF 塞进一次入库
    try:
        import fitz
    except ImportError as exc:
        raise invalid("缺少 PDF 解析组件") from exc
    try:
        doc = fitz.open(stream=blob, filetype="pdf")
    except Exception as exc:
        raise invalid("PDF 无法解析") from exc
    parts: list[str] = []
    try:
        for page in doc:
            parts.append(page.get_text("text") or "")
    finally:
        doc.close()
    text = "\n".join(parts).strip()
    if not text:
        return "（PDF 未抽出文字，请先 OCR）"
    return text


def _docx(blob: bytes) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(blob)) as zf:
            xml = zf.read("word/document.xml").decode("utf-8", errors="replace")
    except Exception as exc:
        raise invalid("docx 无法解析") from exc
    parser = _Text()
    parser.feed(xml)
    return "\n".join(parser.parts)


def _remote(filename: str, blob: bytes, progress_key: str = "") -> str:
    import grpc

    from pucaibot.common.errors import unavailable
    from pucaibot.common.rpc import channel, log_rpc_error, split_status
    from pucaibot.pb.deepdoc.v1 import deepdoc_pb2, deepdoc_pb2_grpc
    from pucaibot.services.deepdoc.limits import MAX_MESSAGE, PARSE_TIMEOUT_SECONDS

    if len(blob) > MAX_MESSAGE:
        raise invalid("文件超过解析服务单次大小限制")
    try:
        metadata = ()
        if progress_key:
            from pucaibot.common.parse_progress import safe_key

            if safe_key(progress_key):
                metadata = (("x-progress-key", safe_key(progress_key)),)
        reply = deepdoc_pb2_grpc.DeepdocStub(channel("deepdoc", MAX_MESSAGE)).Parse(
            deepdoc_pb2.ParseRequest(filename=filename, content=blob),
            timeout=PARSE_TIMEOUT_SECONDS,
            metadata=metadata,
        )
    except grpc.RpcError as exc:
        log_rpc_error(exc, service="deepdoc", method="Parse")
        name, message = split_status(exc.details() or "")
        if name == "invalid_argument":
            raise invalid(message) from exc
        raise unavailable(message or "文档解析服务不可用") from exc
    return reply.text or ""


def _zip_html(blob: bytes) -> str:
    try:
        zf = zipfile.ZipFile(io.BytesIO(blob))
    except zipfile.BadZipFile as exc:
        raise invalid("不是有效的 zip") from exc
    names = [n for n in zf.namelist() if not n.endswith("/")]
    if len(names) > 400:
        raise invalid("HTML 包文件数超过 400")
    htmls = [n for n in names if n.lower().endswith((".html", ".htm"))]
    if len(htmls) != 1:
        raise invalid(f"HTML 包必须只有一个 html，当前 {htmls}")
    if any(".." in n for n in names):
        raise invalid("HTML 包路径含 ..")
    return zf.read(htmls[0]).decode("utf-8", errors="replace")
