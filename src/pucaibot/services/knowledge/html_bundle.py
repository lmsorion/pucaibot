"""author:AI_orion 校验单 HTML 资源 ZIP，返回正文及相对资源，不写盘、不访问网络。"""
from __future__ import annotations

import io
import posixpath
import re
import stat
import zipfile
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import PurePosixPath
from urllib.parse import unquote, urlsplit

from pucaibot.common.errors import invalid

_MAX_FILES = 400
_MAX_UNCOMPRESSED = 80 * 1024 * 1024
_MAX_MEMBER = 30 * 1024 * 1024
_HTML_EXTS = {".html", ".htm"}
_ASSET_EXTS = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg", ".ico",
    ".js", ".sh", ".bash", ".py", ".ps1", ".bat", ".cmd", ".css",
    ".woff", ".woff2", ".ttf", ".otf", ".eot", ".map", ".json",
    ".txt", ".md", ".xml", ".yaml", ".yml", ".toml", ".ini",
    ".cfg", ".conf", ".properties", ".csv", ".sql", ".log",
}
_JUNK_DIRS = {"__macosx"}
_JUNK_FILES = {".ds_store", "thumbs.db", "desktop.ini"}
_CSS_URL = re.compile(r"url\(\s*(['\"]?)([^'\")]+)\1\s*\)", re.IGNORECASE)
_CSS_IMPORT = re.compile(r"@import\s+(['\"])(.*?)\1", re.IGNORECASE)
_CHARSET = re.compile(rb"charset\s*=\s*[\"']?([a-zA-Z0-9_-]+)", re.IGNORECASE)
_STRUCTURE = "HTML 资源 ZIP 须有且仅有一个 .html/.htm，并包含其引用的图片、脚本等相对资源"


@dataclass(frozen=True)
class HtmlBundle:
    html_name: str
    html_bytes: bytes
    assets: dict[str, bytes]
    directory: str = ""


def _member_name(info: zipfile.ZipInfo) -> str:
    # author:AI_orion 兼容旧 Windows 压缩工具未标 UTF-8 的中文文件名。
    name = info.filename
    if not info.flag_bits & 0x800:
        try:
            raw = name.encode("cp437")
        except UnicodeEncodeError:
            pass
        else:
            for encoding in ("utf-8", "gbk"):
                try:
                    name = raw.decode(encoding)
                    break
                except UnicodeDecodeError:
                    pass
    return name.replace("\\", "/")


def _safe_name(name: str) -> str | None:
    if name.startswith("/") or re.match(r"^[A-Za-z]:", name):
        raise invalid(f"ZIP 内不允许绝对路径：{name}")
    if any(ord(ch) < 32 for ch in name):
        raise invalid("ZIP 文件名含无效控制字符")
    parts = [part for part in name.split("/") if part and part != "."]
    if ".." in parts:
        raise invalid(f"ZIP 内不允许 .. 路径：{name}")
    if not parts:
        return None
    if any(part.casefold() in _JUNK_DIRS or part.startswith("._") for part in parts):
        return None
    if parts[-1].casefold() in _JUNK_FILES:
        return None
    return "/".join(parts)


def _read_members(data: bytes) -> dict[str, bytes]:
    if not data:
        raise invalid("ZIP 文件为空")
    out: dict[str, bytes] = {}
    seen: set[str] = set()
    total = 0
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            infos = archive.infolist()
            if sum(not info.is_dir() for info in infos) > _MAX_FILES:
                raise invalid(f"ZIP 内文件超过 {_MAX_FILES} 个")
            for info in infos:
                name = _safe_name(_member_name(info))
                mode = stat.S_IFMT(info.external_attr >> 16)
                if mode not in (0, stat.S_IFREG, stat.S_IFDIR):
                    raise invalid(f"ZIP 内不允许符号链接或特殊文件：{info.filename}")
                if info.is_dir():
                    continue
                if not 0 <= info.file_size <= _MAX_MEMBER:
                    raise invalid(f"ZIP 内单个文件超过 30MiB：{info.filename}")
                total += info.file_size
                if total > _MAX_UNCOMPRESSED:
                    raise invalid("ZIP 解压后超过 80MiB")
                if name is None:
                    continue
                # author:AI_orion 拒绝规范化后重复项，也避免离线解压时发生大小写覆盖。
                key = name.casefold()
                if key in seen:
                    raise invalid(f"ZIP 内存在重复路径：{name}")
                seen.add(key)
                if info.flag_bits & 1:
                    raise invalid("不支持加密 ZIP")
                blob = archive.read(info)
                if len(blob) != info.file_size:
                    raise invalid(f"ZIP 文件大小不一致：{name}")
                out[name] = blob
    except (zipfile.BadZipFile, zipfile.LargeZipFile, EOFError, OSError, ValueError) as exc:
        raise invalid("不是有效的 ZIP 压缩包，或 ZIP 文件已损坏") from exc
    except (NotImplementedError, RuntimeError) as exc:
        raise invalid("ZIP 压缩或加密方式不受支持") from exc
    if not out:
        raise invalid(f"{_STRUCTURE}。当前 ZIP 没有可用文件")
    return out


def _decode(data: bytes) -> str:
    match = _CHARSET.search(data[:2048])
    encodings = ["utf-8-sig"]
    if match:
        encodings.append(match.group(1).decode("ascii"))
    encodings.append("gb18030")
    for encoding in encodings:
        try:
            return data.decode(encoding)
        except (LookupError, UnicodeDecodeError):
            pass
    return data.decode("utf-8", errors="replace")


class _Refs(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.refs: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "base":
            return
        for key, value in attrs:
            if not value:
                continue
            if key in {"src", "poster", "href", "xlink:href"}:
                self.refs.append(value)
            elif key == "srcset" and "data:" not in value.lower():
                self.refs.extend(part.strip().split()[0] for part in value.split(",") if part.strip())


def _local_ref(raw: str, parent: str = "") -> str | None:
    value = raw.strip()
    if not value or value.startswith("#"):
        return None
    if re.match(r"^[A-Za-z]:[/\\]", value):
        raise invalid(f"HTML 引用了本机绝对路径：{raw}")
    try:
        split = urlsplit(value)
    except ValueError as exc:
        raise invalid(f"HTML 资源地址无效：{raw}") from exc
    if split.scheme or split.netloc:
        return None
    path = unquote(split.path).replace("\\", "/")
    if not path:
        return None
    if path.startswith("/") or any(ord(ch) < 32 for ch in path):
        raise invalid(f"HTML 引用了无效绝对路径：{raw}")
    rel = posixpath.normpath(posixpath.join(parent, path))
    if rel == ".." or rel.startswith("../"):
        raise invalid(f"HTML 引用了越界路径：{raw}")
    return rel


def _validate_refs(html_name: str, html_bytes: bytes, assets: dict[str, bytes]) -> None:
    text = _decode(html_bytes)
    parser = _Refs()
    parser.feed(text)
    required = [(raw, "") for raw in parser.refs]
    required.extend((match.group(2), "") for match in _CSS_URL.finditer(text))
    required.extend((match.group(2), "") for match in _CSS_IMPORT.finditer(text))
    for name, blob in assets.items():
        if PurePosixPath(name).suffix.lower() == ".css":
            css = _decode(blob)
            parent = posixpath.dirname(name)
            required.extend((match.group(2), parent) for match in _CSS_URL.finditer(css))
            required.extend((match.group(2), parent) for match in _CSS_IMPORT.finditer(css))
    missing: set[str] = set()
    for raw, parent in required:
        rel = _local_ref(raw, parent)
        if rel and rel != html_name and rel not in assets:
            missing.add(rel)
    if missing:
        raise invalid("HTML 引用的相对资源不在 ZIP 中：" + "、".join(sorted(missing)[:12]))


def load_html_bundle_zip(data: bytes) -> HtmlBundle:
    # author:AI_orion 只返回 HTML 同目录内的资源，自动剥去外层文件夹并保留相对层级。
    members = _read_members(data)
    htmls = [name for name in members if PurePosixPath(name).suffix.lower() in _HTML_EXTS]
    if len(htmls) != 1:
        reason = "没有 HTML 文件" if not htmls else "有多个 HTML：" + "、".join(htmls[:8])
        raise invalid(f"{_STRUCTURE}。当前 ZIP {reason}")
    html_path = htmls[0]
    html_name = PurePosixPath(html_path).name
    directory = posixpath.dirname(html_path)
    prefix = directory + "/" if directory else ""
    assets: dict[str, bytes] = {}
    for name, blob in members.items():
        if name == html_path:
            continue
        if prefix and not name.startswith(prefix):
            raise invalid(f"资源必须与 HTML 在同一目录下：{name}")
        rel = name[len(prefix):]
        if PurePosixPath(rel).suffix.lower() not in _ASSET_EXTS:
            raise invalid(f"ZIP 含不支持的资源类型：{name}")
        assets[rel] = blob
    _validate_refs(html_name, members[html_path], assets)
    return HtmlBundle(html_name=html_name, html_bytes=members[html_path], assets=assets, directory=directory)
