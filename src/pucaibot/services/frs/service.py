"""author:AI_orion 准备下载、接收上传、把生成文件落到临时目录。"""
from __future__ import annotations

import threading
import time
import uuid
from pathlib import Path

from pucaibot.common.errors import invalid, missing
from pucaibot.common.tickets import delete, get, put, touch
from pucaibot.services.frs import ftp

_TTL = 1800
_MAX = 8 * 1024 ** 3
_SWEEP: threading.Thread | None = None


def down_key(file_id: str) -> str:
    return "frs:down:" + file_id


def up_key(guid: str) -> str:
    return "frs:up:" + guid


def _ticket(user_id: str, guid: str, filename: str, path: Path) -> dict:
    file_id = uuid.uuid4().hex
    payload = {
        "user_id": user_id,
        "guid": guid,
        "filename": filename,
        "path": str(path),
        "file_id": file_id,
    }
    put(down_key(file_id), payload, _TTL)
    return {"file_id": file_id, "filename": filename, "guid": guid}


def prepare_download(user_id: str, guid: str, ftp_key: str, filename: str) -> dict:
    if not user_id or not guid or not ftp_key or not filename:
        raise invalid("下载参数不完整")
    dest = ftp.temp_dir() / (uuid.uuid4().hex + ".bin")
    try:
        ftp.pull_to(ftp_key, dest)
    except Exception:
        dest.unlink(missing_ok=True)
        raise
    if dest.stat().st_size > _MAX:
        dest.unlink(missing_ok=True)
        raise invalid("文件过大")
    return _ticket(user_id, guid, filename, dest)


def stage(user_id: str, guid: str, filename: str, ftp_key: str, chunks) -> dict:
    if not user_id or not guid or not filename or not ftp_key:
        raise invalid("生成文件参数不完整")
    dest = ftp.temp_dir() / (uuid.uuid4().hex + ".bin")
    size = 0
    try:
        with dest.open("wb") as handle:
            for blob in chunks:
                if not blob:
                    continue
                size += len(blob)
                if size > _MAX:
                    raise invalid("文件过大")
                handle.write(blob)
        ftp.store_path(ftp_key, dest)
    except Exception:
        dest.unlink(missing_ok=True)
        raise
    return _ticket(user_id, guid, filename, dest)


def allow_upload(guid: str) -> None:
    row = get(up_key(guid))
    if not row or row.get("status") != "pending":
        raise missing("上传申请不存在或已过期")


def attach_upload(guid: str, user_id: str, path: Path, size: int, offset: int = 0) -> dict:
    key = up_key(guid)
    row = get(key)
    if not row or row.get("user_id") != user_id:
        raise missing("上传申请不存在或已过期")
    if row.get("status") not in {"pending", "stored"}:
        raise invalid("这次上传不能继续")
    if offset and int(row.get("size") or 0) != offset:
        raise invalid("续传位置和已接收的长度不一致")
    row["upload_path"] = str(path)
    row["size"] = size
    put(key, row, _TTL)
    return row


def save_upload(guid: str, user_id: str, chunks, offset: int = 0) -> dict:
    key = up_key(guid)
    row = get(key)
    if not row or row.get("user_id") != user_id:
        raise missing("上传申请不存在或已过期")
    if row.get("status") not in {"pending", "stored"}:
        raise invalid("这次上传不能继续")
    dest = Path(str(row.get("upload_path") or "")) if offset else ftp.temp_dir() / (guid + ".part")
    if offset:
        if not dest.is_file() or dest.stat().st_size != offset:
            raise invalid("续传位置和已接收的长度不一致")
        mode = "ab"
    else:
        mode = "wb"
    size = offset
    with dest.open(mode) as handle:
        for blob in chunks:
            if not blob:
                continue
            size += len(blob)
            if size > _MAX:
                dest.unlink(missing_ok=True)
                raise invalid("文件过大")
            handle.write(blob)
    row["upload_path"] = str(dest)
    row["size"] = size
    put(key, row, _TTL)
    return row


def finish_upload(guid: str) -> dict:
    key = up_key(guid)
    row = get(key)
    if not row:
        raise missing("上传申请不存在或已过期")
    src = Path(str(row.get("upload_path") or ""))
    if not src.is_file():
        raise invalid("还没有收到文件")
    ftp.store_path(str(row["ftp_key"]), src)
    src.unlink(missing_ok=True)
    row["status"] = "stored"
    row.pop("upload_path", None)
    put(key, row, _TTL)
    return row


def mark_upload(guid: str, status: str, message: str = "") -> None:
    key = up_key(guid)
    row = get(key)
    if row is None:
        return
    row["status"] = status
    if message:
        row["message"] = message
    put(key, row, _TTL)


def download_of(file_id: str, user_id: str, guid: str) -> tuple[Path, str]:
    row = get(down_key(file_id))
    if not row or row.get("user_id") != user_id or row.get("guid") != guid:
        raise missing("临时文件不存在或已过期")
    path = Path(str(row.get("path") or ""))
    if not path.is_file():
        delete(down_key(file_id))
        raise missing("临时文件不存在或已过期")
    return path, str(row.get("filename") or "download.bin")


def upload_of(guid: str) -> dict | None:
    return get(up_key(guid))


def sweep_once() -> None:
    # author:AI_orion 临时文件超过 30 分钟就删，避免 redis 键先过期、磁盘文件还在
    cutoff = time.time() - _TTL
    root = ftp.temp_dir()
    for path in root.glob("*"):
        try:
            if path.is_file() and path.stat().st_mtime < cutoff:
                path.unlink(missing_ok=True)
        except OSError:
            continue


def start_sweeper() -> None:
    global _SWEEP
    if _SWEEP is not None:
        return

    def loop() -> None:
        while True:
            time.sleep(60)
            sweep_once()

    _SWEEP = threading.Thread(target=loop, name="frs-sweep", daemon=True)
    _SWEEP.start()
