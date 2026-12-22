"""author:AI_orion 仅删除指定配置手册在 FRS 中的已登记对象。"""
from __future__ import annotations

from collections.abc import Sequence
from ftplib import error_perm
import posixpath
import re

from pucaibot.common.errors import AppError, invalid, unavailable
from pucaibot.services.frs import ftp as storage
from pucaibot.services.frs.monitor_cleanup import _checked_local, _entries_or_missing

_MANUAL_ID = re.compile(r"[a-f0-9]{32}")
_MAX_KEYS = 401


def _validated_keys(manual_id: str, keys: Sequence[str]) -> list[str]:
    if not isinstance(manual_id, str) or not _MANUAL_ID.fullmatch(manual_id):
        raise invalid("配置手册编号无效")
    if len(keys) > _MAX_KEYS:
        raise invalid("配置手册清理文件过多")
    base = f"configuration-manuals/{manual_id}/"
    preview = base + "preview/"
    for key in keys:
        if not isinstance(key, str):
            raise invalid("配置手册清理文件路径无效")
        if key == base + "original":
            continue
        if not key.startswith(preview):
            raise invalid("配置手册清理文件路径越界")
        path = key[len(preview):]
        if (len(path.encode("utf-8")) > 1024 or "\\" in path or ":" in path
                or any(ord(char) < 32 or ord(char) == 127 for char in path)
                or any(part in {"", ".", ".."} for part in path.split("/"))):
            raise invalid("配置手册清理文件路径无效")
    return list(dict.fromkeys(keys))


def _remove_local(keys: list[str]) -> None:
    root = storage._root().resolve()
    targets = []
    for key in keys:
        relative = ("objects", *key.split("/"))
        path = root
        for part in relative[:-1]:
            path /= part
            if _checked_local(path, root, directory=True) is None:
                break
            if path.resolve() != path:
                raise unavailable("配置手册目录包含重定向，无法清理")
        else:
            target = path / relative[-1]
            if _checked_local(target, root) is not None:
                if target.resolve() != target:
                    raise unavailable("配置手册文件路径包含重定向，无法清理")
                targets.append(target)
    for target in targets:
        target.unlink(missing_ok=True)


def _remove_remote(connection, keys: list[str]) -> None:
    parents: dict[str, dict[str, str]] = {}
    targets = []
    for key in keys:
        path = "/"
        parts = key.split("/")
        for index, part in enumerate(parts):
            if path not in parents:
                parents[path] = dict(_entries_or_missing(connection, path) or ())
            kind = parents[path].get(part)
            if kind is None:
                break
            is_file = index == len(parts) - 1
            if kind != ("file" if is_file else "dir"):
                raise unavailable("配置手册文件类型无效，无法清理")
            path = posixpath.join(path, part)
        else:
            targets.append(path)

    for target in targets:
        try:
            connection.delete(target)
        except error_perm as exc:
            if str(exc)[:3] != "550":
                raise
            # author:AI_orion FTP 的 550 也可能表示无权限，只有确认缺失才视为删除完成。
            parent = posixpath.dirname(target)
            found = dict(_entries_or_missing(connection, parent) or ())
            if posixpath.basename(target) in found:
                raise


def delete_manual_files(manual_id: str, keys: Sequence[str]) -> None:
    paths = _validated_keys(manual_id, keys)
    if not paths:
        return
    try:
        settings = storage._live()
        if settings is None:
            _remove_local(paths)
            return
        last = None
        for passive in (settings.ftp_passive, not settings.ftp_passive):
            connection = None
            try:
                connection = storage._connect(settings, passive)
                _remove_remote(connection, paths)
                return
            except AppError:
                raise
            except Exception as exc:
                last = exc
            finally:
                if connection is not None:
                    try:
                        connection.close()
                    except OSError:
                        pass
        raise unavailable("配置手册 FTP 文件清理失败，请稍后重试") from last
    except AppError:
        raise
    except Exception as exc:
        raise unavailable("配置手册文件清理失败，请稍后重试") from exc
