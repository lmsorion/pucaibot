"""author:AI_orion 为存放在临时目录的导出包提供任务进度和按账号下载。"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import logging
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from threading import Lock
from time import monotonic
from uuid import uuid4

from fastapi import HTTPException

from pucaibot.common.errors import AppError

_LOG = logging.getLogger(__name__)
_TTL = 15 * 60
_INVALID_FILENAME = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]')
_WINDOWS_DEVICE = re.compile(r"(?:CON|PRN|AUX|NUL|COM[0-9¹²³]|LPT[0-9¹²³])(?:\.|$)", re.I)


def safe_archive_component(value: str, max_bytes: int, fallback: str) -> str:
    name = _INVALID_FILENAME.sub("_", value).strip().rstrip(". ")
    name = name.encode("utf-8")[:max_bytes].decode("utf-8", errors="ignore").rstrip(". ") or fallback
    return "_" + name if _WINDOWS_DEVICE.match(name) else name


@dataclass
class _Job:
    id: str
    owner: str
    directory: TemporaryDirectory | None = None
    state: str = "queued"
    done: int = 0
    total: int = 0
    message: str = "正在准备导出…"
    filename: str = ""
    expires_at: float = float("inf")

    def public(self) -> dict:
        return {key: getattr(self, key) for key in ("id", "state", "done", "total", "message", "filename")}


class ArchiveJobs:
    def __init__(self, write_archive, name: str) -> None:
        self._write_archive = write_archive
        self._name = name
        self._workers = ThreadPoolExecutor(max_workers=2, thread_name_prefix=name)
        self._lock = Lock()
        self._jobs: dict[str, _Job] = {}

    def _prune_locked(self) -> None:
        now = monotonic()
        for job in list(self._jobs.values()):
            if job.expires_at <= now:
                del self._jobs[job.id]
                if job.directory is not None:
                    job.directory.cleanup()

    def prune(self) -> None:
        with self._lock:
            self._prune_locked()

    def _run(self, job: _Job, selection: tuple) -> None:
        def progress(done: int, total: int, message: str) -> None:
            with self._lock:
                job.done, job.total, job.message = done, total, message

        with self._lock:
            job.state = "packing"
            job.message = "正在读取文件…"
        directory = None
        filename = ""
        state, message = "error", "导出失败，请稍后重试"
        try:
            directory = TemporaryDirectory(prefix=self._name + "-")
            filename = self._write_archive(Path(directory.name) / "archive.zip", *selection, job.id, progress)
            state, message = "ready", "打包完成"
        except HTTPException as exc:
            message = str(exc.detail)
        except AppError as exc:
            message = exc.message
        except Exception:
            _LOG.exception("archive job failed name=%s id=%s", self._name, job.id)
        finally:
            if state != "ready" and directory is not None:
                directory.cleanup()
            with self._lock:
                job.state, job.message = state, message
                job.expires_at = monotonic() + _TTL
                if state == "ready":
                    job.directory = directory
                    job.filename = filename
                    job.done = job.total

    def start(self, owner: str, *selection) -> dict:
        with self._lock:
            self._prune_locked()
            active = [job for job in self._jobs.values() if job.state in {"queued", "packing"}]
            if len(self._jobs) >= 24 or len(active) >= 6 or sum(job.owner == owner for job in active) >= 2:
                raise HTTPException(429, "导出任务较多，请稍后重试")
            job = _Job(uuid4().hex, owner)
            self._workers.submit(self._run, job, selection)
            self._jobs[job.id] = job
            return job.public()

    def _owned_locked(self, job_id: str, owner: str) -> _Job:
        self._prune_locked()
        job = self._jobs.get(job_id)
        if job is None or job.owner != owner:
            raise HTTPException(404, "导出任务不存在或已过期")
        return job

    def status(self, job_id: str, owner: str) -> dict:
        with self._lock:
            return self._owned_locked(job_id, owner).public()

    def file_path(self, job_id: str, owner: str) -> tuple[Path, str]:
        with self._lock:
            job = self._owned_locked(job_id, owner)
            if job.directory is None:
                raise HTTPException(409, "导出包尚未生成")
            job.expires_at = monotonic() + _TTL
            return Path(job.directory.name) / "archive.zip", job.filename
