"""author:AI_orion 读取 Markdown 及 ZIP 图片资源，原始上传字节独立保留。"""
from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO
from pathlib import PurePosixPath
import re
import stat
import unicodedata
from zipfile import BadZipFile, ZipFile

from pucaibot.common.errors import invalid, too_large
from pucaibot.services.knowledge.html_bundle import _member_name

MAX_UPLOAD = 30 * 1024 * 1024
MAX_MARKDOWN = 2 * 1024 * 1024
_MAX_ASSETS = 64 * 1024 * 1024
_MAX_IMAGE = 20 * 1024 * 1024
_MAX_MEMBERS = 500
_MARKDOWN_EXTENSIONS = {".md", ".markdown"}
_IMAGE_TYPES = {
    ".apng": "image/apng", ".avif": "image/avif", ".bmp": "image/bmp", ".gif": "image/gif",
    ".ico": "image/x-icon", ".jpeg": "image/jpeg", ".jpg": "image/jpeg", ".png": "image/png",
    ".svg": "image/svg+xml", ".webp": "image/webp",
}
_INVALID_PATH = re.compile(r'[\x00-\x1f\x7f<>:"|?*]')


@dataclass(frozen=True)
class DesignBundle:
    markdown: str
    assets: dict[str, tuple[str, bytes]]
    base_path: str = ""


@dataclass(frozen=True)
class DesignBundleItem:
    filename: str
    original: bytes
    bundle: DesignBundle


def filename_for_upload(value: str) -> str:
    name = value.replace("\\", "/").rsplit("/", 1)[-1].strip()
    if not name or len(name) > 255 or _INVALID_PATH.search(name):
        raise invalid("文件名无效")
    if PurePosixPath(name).suffix.lower() not in _MARKDOWN_EXTENSIONS | {".zip"}:
        raise invalid("请选择 Markdown 文件或包含 Markdown 和图片的 ZIP")
    return name


def _markdown(content: bytes) -> str:
    if len(content) > MAX_MARKDOWN:
        raise too_large("Markdown 正文不能超过 2 MiB")
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            text = content.decode(encoding)
        except UnicodeDecodeError:
            continue
        if text.strip() and "\0" not in text:
            return text
        break
    raise invalid("Markdown 为空或编码无效，请使用 UTF-8")


def _path(raw: str) -> str:
    parts = raw.rstrip("/").split("/")
    parts = [part for part in parts if part != "."]
    path = "/".join(parts)
    if not path or any(part in {"", ".."} for part in parts) or _INVALID_PATH.search(path):
        raise invalid("ZIP 中含有无效路径")
    if len(path.encode("utf-8")) > 1024:
        raise invalid("ZIP 中文件路径过长")
    return path


def _unpack(content: bytes) -> DesignBundle:
    with ZipFile(BytesIO(content)) as archive:
        members = archive.infolist()
        if len(members) > _MAX_MEMBERS:
            raise too_large(f"ZIP 条目不能超过 {_MAX_MEMBERS} 个")
        seen = set()
        markdown_entries = []
        images = []
        image_bytes = 0
        for entry in members:
            path = _path(_member_name(entry))
            mode = stat.S_IFMT(entry.external_attr >> 16)
            if mode not in {0, stat.S_IFREG, stat.S_IFDIR} or entry.flag_bits & 1:
                raise invalid("ZIP 中含有链接、特殊文件或加密文件")
            parts = PurePosixPath(path).parts
            if entry.is_dir() or "__MACOSX" in parts or parts[-1].startswith("._") or parts[-1] in {".DS_Store", "Thumbs.db", "desktop.ini"}:
                continue
            key = unicodedata.normalize("NFKC", path).casefold()
            if key in seen:
                raise invalid("ZIP 中含重复文件路径")
            seen.add(key)
            extension = PurePosixPath(path).suffix.lower()
            if extension in _MARKDOWN_EXTENSIONS:
                if entry.file_size > MAX_MARKDOWN:
                    raise too_large("Markdown 正文不能超过 2 MiB")
                markdown_entries.append((path, entry))
                continue
            if extension not in _IMAGE_TYPES:
                raise invalid(f"ZIP 中含有不支持的文件类型：{path}")
            image_bytes += entry.file_size
            if entry.file_size > _MAX_IMAGE or image_bytes > _MAX_ASSETS:
                raise too_large("图片单个不能超过 20 MiB，合计不能超过 64 MiB")
            images.append((path, extension, entry))
        if not markdown_entries:
            raise invalid("ZIP 中须包含至少一份 Markdown 文件")
        assets = {name: (_IMAGE_TYPES[extension], archive.read(info)) for name, extension, info in images}
        return [DesignBundleItem(path.rsplit("/", 1)[-1], archive.read(entry),
                                 DesignBundle(_markdown(archive.read(entry)), assets,
                                              path.rpartition("/")[0]))
                for path, entry in markdown_entries]


def prepare_uploads(filename: str, content: bytes) -> list[DesignBundleItem]:
    if not content:
        raise invalid("请选择非空文件")
    if len(content) > MAX_UPLOAD:
        raise too_large("上传文件不能超过 30 MiB")
    if PurePosixPath(filename).suffix.lower() != ".zip":
        return [DesignBundleItem(filename, content, DesignBundle(_markdown(content), {}))]
    try:
        return _unpack(content)
    except (BadZipFile, EOFError, OSError, RuntimeError, NotImplementedError, ValueError) as exc:
        raise invalid("ZIP 损坏或压缩方式不受支持") from exc


def prepare_upload(filename: str, content: bytes) -> DesignBundle:
    items = prepare_uploads(filename, content)
    if len(items) != 1:
        raise invalid("ZIP 中包含多个 Markdown，请使用批量上传")
    return items[0].bundle
