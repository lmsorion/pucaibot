"""author:AI_orion 按所选方案或主分支打包原始 Markdown 和图片压缩包。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path, PurePosixPath
from tempfile import NamedTemporaryFile
from time import monotonic
import unicodedata
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

from pucaibot.common.archive_jobs import ArchiveJobs, safe_archive_component
from pucaibot.common.errors import invalid, too_large
from pucaibot.services.designs import repo

_MAX_FILES = 100
_MAX_BYTES = 256 * 1024 * 1024
_CHINA_TIME = timezone(timedelta(hours=8))


def selection(body: object) -> tuple[list[str], str]:
    if not isinstance(body, dict):
        raise invalid("导出参数无效")
    ids = body.get("ids", [])
    branch = body.get("branch_id", "")
    if not isinstance(branch, str) or len(branch) > 100 or not isinstance(ids, list) or len(ids) > _MAX_FILES:
        raise invalid("每次可导出 1 至 100 份方案")
    if any(not isinstance(item, str) or not item.strip() or len(item) > 100 for item in ids):
        raise invalid("方案编号无效")
    if bool(ids) == bool(branch):
        raise invalid("请选择一个主分支或勾选要导出的方案")
    return list(dict.fromkeys(ids)), branch


def _entry_name(filename: str, used: set[str]) -> str:
    path = PurePosixPath(filename)
    extension = safe_archive_component(path.suffix, 64, "")
    stem = safe_archive_component(path.stem, 160, "方案")
    candidate = stem + extension
    number = 2
    while unicodedata.normalize("NFKC", candidate).casefold() in used:
        candidate = f"{stem}-{number}{extension}"
        number += 1
    used.add(unicodedata.normalize("NFKC", candidate).casefold())
    return candidate


def _write_file(archive: ZipFile, entry: str, data: bytes) -> None:
    compression = ZIP_STORED if entry.lower().endswith(".zip") else ZIP_DEFLATED
    archive.writestr(entry, data, compress_type=compression)


def _write_document(archive: ZipFile, entry: str, original: bytes, attachments, read_attachment, prefix="") -> None:
    _write_file(archive, prefix + entry, original)
    used = set()
    for item in attachments:
        name = _entry_name(item["filename"], used)
        _write_file(archive, prefix + "附录与资源/" + name, read_attachment(item["id"]))


def download_design(design_id: str) -> tuple[str, bytes | Path]:
    output = None
    try:
        with repo.get_download_bundle(design_id) as (filename, original, attachments, read_attachment):
            if not attachments:
                return filename, original
            entry = _entry_name(filename, set())
            stem = safe_archive_component(PurePosixPath(filename).stem, 160, "方案")
            with NamedTemporaryFile(prefix="design-download-", suffix=".zip", delete=False) as handle:
                output = Path(handle.name)
                with ZipFile(handle, "w", ZIP_DEFLATED, compresslevel=1) as archive:
                    _write_document(archive, entry, original, attachments, read_attachment)
    except BaseException:
        if output is not None:
            output.unlink(missing_ok=True)
        raise
    return f"{stem}-含附录.zip", output


def write_archive(output, ids: list[str], branch: str, export_id: str, progress) -> str:
    deadline = monotonic() + 5 * 60
    with repo.export_documents(ids, branch, _MAX_FILES, include_attachments=True) as (
        documents, read_original, read_attachment,
    ):
        if not 1 <= len(documents) <= _MAX_FILES:
            raise invalid("每次可导出 1 至 100 份方案")
        total = sum(item["size"] + sum(file["size"] for file in item["attachments"]) for item in documents)
        if total > _MAX_BYTES:
            raise too_large("导出文件合计不能超过 256 MiB")
        scope = (documents[0]["branch_name"] or "未分类") if branch else "已选方案"
        with ZipFile(output, "w", ZIP_DEFLATED, compresslevel=1) as archive:
            used = set()
            for done, document in enumerate(documents):
                if monotonic() >= deadline:
                    raise invalid("打包超时，请减少方案数量后重试")
                progress(done, len(documents), f"正在打包 {document['title']}")
                entry = _entry_name(document["filename"], used)
                design_id = document["id"]
                attachments = document["attachments"]
                prefix = f"含附录方案/{entry}/" if attachments else ""
                _write_document(archive, entry, read_original(design_id), attachments,
                                lambda attachment_id: read_attachment(design_id, attachment_id), prefix)
    stamp = datetime.now(_CHINA_TIME).strftime("%Y%m%d-%H%M%S")
    return f"方案设计-{safe_archive_component(scope, 90, '方案')}-{stamp}-{export_id}.zip"


jobs = ArchiveJobs(write_archive, "design-export")
