"""author:AI_orion 生成离线手册包并跟踪打包进度。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import PurePosixPath
from time import monotonic
import unicodedata
from zipfile import ZIP_DEFLATED, ZipFile

from fastapi import HTTPException

from pucaibot.common.archive_jobs import ArchiveJobs, safe_archive_component
from pucaibot.services.knowledge.html_bundle import load_html_bundle_zip
from pucaibot.services.manuals import repo
from pucaibot.services.manuals.export_index import render_index

_MAX_MANUALS = 100
_MAX_BYTES = 120 * 1024 * 1024
_BUILD_TIMEOUT = 5 * 60
_READ_TIMEOUT = 90
_CHINA_TIME = timezone(timedelta(hours=8))


def selection(body: object) -> tuple[list[str], str]:
    if not isinstance(body, dict):
        raise HTTPException(400, "导出参数无效")
    ids, version = body.get("ids", []), body.get("version", "")
    if not isinstance(ids, list) or not isinstance(version, str) or len(version) > 200:
        raise HTTPException(400, "导出参数无效")
    if any(not isinstance(item, str) or not item or len(item) > 200 for item in ids):
        raise HTTPException(400, "导出参数无效")
    ids = list(dict.fromkeys(ids))
    if len(ids) > _MAX_MANUALS or (not ids and not version):
        raise HTTPException(400, "每次可导出 1 至 100 份手册")
    return ids, version


def _unique_document_path(filename: str, manual_id: str, used: set[str]) -> str:
    original = PurePosixPath(filename)
    extension = original.suffix
    stem = safe_archive_component(original.stem, 160, "配置手册")
    component = stem + extension
    key = unicodedata.normalize("NFKC", component).casefold()
    suffix = f"-{manual_id}"
    counter = 1
    while key in used:
        component = stem + suffix + extension
        key = unicodedata.normalize("NFKC", component).casefold()
        counter += 1
        suffix = f"-{manual_id}-{counter}"
    used.add(key)
    return "手册/" + component


def write_archive(output, ids: list[str], version: str, export_id: str, progress=None) -> str:
    manuals = repo.list_manuals(version_id=version) if version else [repo.get_manual(item) for item in ids]
    if not manuals or len(manuals) > _MAX_MANUALS:
        raise HTTPException(400, "每次可导出 1 至 100 份手册")
    scope = next(
        (entry["name"] for manual in manuals for entry in manual["versions"] if entry["id"] == version),
        "已选手册",
    )
    timestamp = datetime.now(_CHINA_TIME).strftime("%Y%m%d-%H%M%S")
    archive_name = f"配置手册-{safe_archive_component(scope, 100, '配置手册')}-{timestamp}-{export_id}.zip"
    deadline = monotonic() + _BUILD_TIMEOUT
    links = []
    used = set()
    total_bytes = 0
    with ZipFile(output, "w", ZIP_DEFLATED, compresslevel=1) as archive:
        for done, manual in enumerate(manuals):
            if progress:
                progress(done, len(manuals), f"正在打包 {manual['title']}")
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise HTTPException(504, "打包超时，请减少手册数量后重试")
            filename, content_type, original = repo.get_original(manual["id"], timeout=min(remaining, _READ_TIMEOUT))
            document = _unique_document_path(filename, manual["id"], used)
            if content_type == "application/zip":
                bundle = load_html_bundle_zip(original)
                folder = document.removesuffix(PurePosixPath(filename).suffix) + "-" + manual["id"]
                if bundle.directory:
                    folder += "/" + bundle.directory
                document = folder + "/" + bundle.html_name
                files = [(document, bundle.html_bytes), *((folder + "/" + path, data) for path, data in bundle.assets.items())]
            else:
                files = [(document, original)]
            for path, data in files:
                total_bytes += len(data)
                if total_bytes > _MAX_BYTES:
                    raise HTTPException(413, "导出资源超过 120 MiB")
                archive.writestr(path, data)
            links.append((manual["title"], document))
        archive.writestr("index.html", render_index(scope, links))
    return archive_name


_jobs = ArchiveJobs(write_archive, "manual-export")
start = _jobs.start
status = _jobs.status
file_path = _jobs.file_path
prune = _jobs.prune
