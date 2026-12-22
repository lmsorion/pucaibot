"""把勾选的现网镜像打成 zip，进度留在本进程，文件落在临时目录。"""
from __future__ import annotations

import shutil
import tempfile
import threading
import time
import uuid
import zipfile
from pathlib import Path

from pucaibot.common.errors import invalid, missing

_CHUNK = 30
_MAX = 300
_LOCK = threading.Lock()
_JOBS: dict[str, dict] = {}


def _clean(names) -> list[str]:
    rows = names if isinstance(names, list) else []
    out: list[str] = []
    seen: set[str] = set()
    for raw in rows:
        text = str(raw or "").replace("\\", "/").split("/")[-1].strip()
        if not text or text in {".", ".."} or ".." in text:
            continue
        key = text.lower()
        if key in seen or key.endswith(".note.json"):
            continue
        seen.add(key)
        out.append(text)
    if not out:
        raise invalid("请勾选要打包的镜像")
    if len(out) > _MAX:
        raise invalid(f"一次最多打包 {_MAX} 个镜像")
    return out


def _unique(name: str, used: set[str]) -> str:
    candidate = name
    stem = Path(name).stem
    suffix = Path(name).suffix
    n = 2
    while candidate.lower() in used:
        candidate = f"{stem}_{n}{suffix}"
        n += 1
    used.add(candidate.lower())
    return candidate


def build_zip(names: list[str], fetch, dest_dir: Path, on_progress=None) -> tuple[Path, str]:
    # author:AI_orion 超过 30 个先按包切开，再套成一个 zip，和旧站点一样
    cleaned = list(names)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    chunks = [cleaned[i : i + _CHUNK] for i in range(0, len(cleaned), _CHUNK)]
    total = len(cleaned)

    def tick(done: int, message: str) -> None:
        if on_progress:
            on_progress(done, total, message)

    def one(chunk: list[str], zip_name: str, done_at: int) -> tuple[Path, str, int]:
        used: set[str] = set()
        dest = dest_dir / zip_name
        done = done_at
        with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_STORED, allowZip64=True) as archive:
            for name in chunk:
                tick(done, f"正在拉取 {done + 1}/{total} · {name}")
                blob = dest_dir / f".part-{uuid.uuid4().hex}"
                stored = fetch(name, blob)
                archive.write(blob, arcname=_unique(stored or name, used))
                blob.unlink(missing_ok=True)
                done += 1
                tick(done, f"已拉取 {done}/{total}")
        return dest, zip_name, done

    tick(0, "开始拉取镜像")
    if len(chunks) == 1:
        path, filename, _done = one(chunks[0], f"onsite-images-{stamp}.zip", 0)
        tick(total, "打包完成，文件名 " + filename)
        return path, filename
    inners: list[tuple[Path, str]] = []
    done = 0
    try:
        count = len(chunks)
        for index, chunk in enumerate(chunks, 1):
            inner_name = f"onsite-images-{stamp}-{index:02d}-of-{count:02d}.zip"
            path, stored, done = one(chunk, inner_name, done)
            inners.append((path, stored))
        tick(total, "正在合并压缩包")
        outer = dest_dir / f"onsite-images-{stamp}.zip"
        with zipfile.ZipFile(outer, "w", compression=zipfile.ZIP_STORED, allowZip64=True) as archive:
            for path, member in inners:
                archive.write(path, arcname=member)
        return outer, outer.name
    finally:
        for path, _member in inners:
            path.unlink(missing_ok=True)


def _snap(job: dict) -> dict:
    total = int(job.get("total") or 0)
    done = int(job.get("done") or 0)
    status = str(job.get("status") or "")
    if status == "done":
        pct = 100
    elif status == "error" or total <= 0:
        pct = 0
    else:
        pct = 99 if done >= total else min(99, int(done * 100 / total))
    return {
        "ok": True,
        "job_id": job.get("job_id") or "",
        "status": status,
        "done": done,
        "total": total,
        "pct": pct,
        "message": job.get("message") or "",
        "filename": job.get("filename") or "",
        "error": job.get("error") or "",
        "size_bytes": int(job.get("size_bytes") or 0),
        "file_id": job.get("file_id") or "",
        "guid": job.get("guid") or "",
    }


def _update(job_id: str, **fields) -> None:
    with _LOCK:
        job = _JOBS.get(job_id)
        if job is None:
            return
        job.update(fields)


def _fetch(name: str, dest: Path) -> str:
    # author:AI_orion 打包用的源文件由 frs 从 FTP 拉到本地，onsite 不再自己连 FTP
    from pucaibot.services.frs import client as frs
    from pucaibot.services.onsite.files import image_ftp_key

    frs.pull_to(image_ftp_key(name), dest)
    return name


def start(names, user_id: str = "", guid: str = "") -> dict:
    cleaned = _clean(names)
    job_id = uuid.uuid4().hex
    job = {
        "job_id": job_id,
        "status": "queued",
        "done": 0,
        "total": len(cleaned),
        "message": "开始拉取镜像",
        "filename": "",
        "path": "",
        "error": "",
        "size_bytes": 0,
        "file_id": "",
        "guid": guid,
        "user_id": user_id,
    }
    with _LOCK:
        _JOBS[job_id] = job

    def run() -> None:
        from pucaibot.services.onsite.files import stage_generated

        root = Path(tempfile.mkdtemp(prefix="pucaibot-pack-"))
        _update(job_id, status="running")

        def on_progress(done: int, _total: int, message: str) -> None:
            _update(job_id, done=done, message=message)

        try:
            path, filename = build_zip(cleaned, _fetch, root, on_progress)
            ticket = stage_generated({"id": user_id}, guid or job_id, filename, path)
            _update(
                job_id,
                status="done",
                done=len(cleaned),
                path="",
                filename=filename,
                size_bytes=path.stat().st_size,
                message="打包完成，文件名 " + filename,
                file_id=ticket["file_id"],
                guid=ticket["guid"],
            )
        except Exception as exc:
            text = str(exc) or exc.__class__.__name__
            _update(job_id, status="error", error=text, message=text)
        finally:
            shutil.rmtree(root, ignore_errors=True)

    threading.Thread(target=run, name="onsite-pack-" + job_id[:8], daemon=True).start()
    return _snap(job)


def get(job_id: str) -> dict:
    with _LOCK:
        job = _JOBS.get(str(job_id or "").strip())
        if job is None:
            raise missing("打包任务不存在或已过期")
        return _snap(job)


def file_of(job_id: str) -> tuple[Path, str]:
    with _LOCK:
        job = _JOBS.get(str(job_id or "").strip())
        if job is None:
            raise missing("打包任务不存在或已过期")
        if job.get("status") != "done":
            raise invalid("打包尚未完成")
        path = Path(str(job.get("path") or ""))
        filename = str(job.get("filename") or "onsite-images.zip")
    if not path.is_file():
        raise missing("打包文件已过期")
    return path, filename
