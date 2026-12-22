"""author:AI_orion 文件字节只从这里进出 FTP。没有现网配置时落到本机对象目录，供单进程测试。"""
from __future__ import annotations

import io
import os
import shutil
from ftplib import FTP, error_perm
from pathlib import Path

from pucaibot.common.errors import missing, unavailable


def _root() -> Path:
    base = os.environ.get("FRS_TEMP_DIR") or os.path.join(
        os.environ.get("TEMP") or os.environ.get("TMP") or "/tmp", "pucaibot-frs"
    )
    path = Path(base)
    path.mkdir(parents=True, exist_ok=True)
    return path


def temp_dir() -> Path:
    path = _root() / "tmp"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _object(key: str) -> Path:
    parts = [part for part in str(key or "").replace("\\", "/").split("/") if part and part not in {".", ".."}]
    if not parts:
        raise missing("文件路径无效")
    path = _root() / "objects"
    for part in parts:
        path = path / part
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _live():
    from pucaibot.services.onsite import live

    if not live.available():
        return None
    return live.load_settings()


def _connect(settings, pasv: bool) -> FTP:
    ftp = FTP()
    ftp.connect(settings.ftp_host, settings.ftp_port, timeout=60)
    ftp.login(settings.ftp_user, settings.ftp_password)
    ftp.encoding = "utf-8"
    try:
        ftp.sendcmd("OPTS UTF8 ON")
    except Exception:
        pass
    ftp.set_pasv(pasv)
    return ftp


def _ensure_dirs(ftp: FTP, remote: str) -> None:
    folder = remote.rsplit("/", 1)[0]
    built = ""
    for part in [item for item in folder.split("/") if item]:
        built += "/" + part
        try:
            ftp.mkd(built)
        except error_perm:
            pass


def pull_to(key: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    settings = _live()
    if settings is None:
        src = _object(key)
        if not src.is_file():
            raise missing("文件不存在")
        shutil.copyfile(src, dest)
        return
    remote = "/" + key.strip("/")
    last: Exception | None = None
    for pasv in (settings.ftp_passive, not settings.ftp_passive):
        ftp = None
        try:
            ftp = _connect(settings, pasv)
            with dest.open("wb") as handle:
                ftp.retrbinary("RETR " + remote, handle.write, blocksize=1024 * 1024)
            return
        except Exception as exc:
            last = exc
            dest.unlink(missing_ok=True)
        finally:
            if ftp is not None:
                try:
                    ftp.close()
                except Exception:
                    pass
    raise missing("文件读取失败") from last


def _place(ftp: FTP, remote: str, write) -> None:
    # author:AI_orion 先写到 .uploading，删掉旧文件再改名。直接 STOR 盖不住已有镜像
    tmp = remote + ".uploading"
    try:
        write(tmp)
        try:
            ftp.delete(remote)
        except error_perm:
            pass
        ftp.rename(tmp, remote)
    except Exception:
        try:
            ftp.delete(tmp)
        except Exception:
            pass
        raise


def store_path(key: str, src: Path) -> None:
    settings = _live()
    if settings is None:
        shutil.copyfile(src, _object(key))
        return
    remote = "/" + key.strip("/")
    last: Exception | None = None
    for pasv in (settings.ftp_passive, not settings.ftp_passive):
        ftp = None
        try:
            ftp = _connect(settings, pasv)
            _ensure_dirs(ftp, remote)

            def write(tmp: str, _src: Path = src, _ftp: FTP = ftp) -> None:
                with _src.open("rb") as handle:
                    _ftp.storbinary("STOR " + tmp, handle, blocksize=1024 * 1024)

            _place(ftp, remote, write)
            return
        except Exception as exc:
            last = exc
        finally:
            if ftp is not None:
                try:
                    ftp.close()
                except Exception:
                    pass
    raise unavailable("文件写入失败") from last


def store_bytes(key: str, blob: bytes) -> None:
    settings = _live()
    if settings is None:
        _object(key).write_bytes(blob)
        return
    remote = "/" + key.strip("/")
    last: Exception | None = None
    for pasv in (settings.ftp_passive, not settings.ftp_passive):
        ftp = None
        try:
            ftp = _connect(settings, pasv)
            _ensure_dirs(ftp, remote)

            def write(tmp: str, _blob: bytes = blob, _ftp: FTP = ftp) -> None:
                _ftp.storbinary("STOR " + tmp, io.BytesIO(_blob), blocksize=1024 * 1024)

            _place(ftp, remote, write)
            return
        except Exception as exc:
            last = exc
        finally:
            if ftp is not None:
                try:
                    ftp.close()
                except Exception:
                    pass
    raise unavailable("文件写入失败") from last


def remove(key: str) -> None:
    # author:AI_orion 删镜像时主文件和 .note.json 都走这里；550 视为已经不在
    settings = _live()
    if settings is None:
        _object(key).unlink(missing_ok=True)
        return
    remote = "/" + str(key or "").strip("/")
    last: Exception | None = None
    for pasv in (settings.ftp_passive, not settings.ftp_passive):
        ftp = None
        try:
            ftp = _connect(settings, pasv)
            ftp.delete(remote)
            return
        except error_perm as exc:
            if str(exc).startswith("550"):
                return
            last = exc
        except Exception as exc:
            last = exc
        finally:
            if ftp is not None:
                try:
                    ftp.close()
                except Exception:
                    pass
    raise unavailable("删除文件失败") from last
