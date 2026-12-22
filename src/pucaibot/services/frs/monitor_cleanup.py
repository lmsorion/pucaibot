"""仅清理指定监控日志包的固定FTP对象目录。作者：连茂森（AI）。"""
from __future__ import annotations

from ftplib import error_perm
import posixpath
import re
import stat

from pucaibot.common.errors import AppError, invalid, unavailable
from pucaibot.services.frs import ftp as storage

_ID = re.compile(r'[a-f0-9]{32}')
_MEMBER = re.compile(r'[0-9]{4}\.log(?:\.uploading)?')
_ROOT_FILES = {'original.bin', 'original.bin.uploading'}
_PREFIX = 'pucaibot/monitor-packages/'
_MAX_ENTRIES = 2048


def _package_id(value):
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise invalid('日志包编号无效')
    return value


def _remote_child(base, name):
    if (not isinstance(name, str) or not name or name in ('.', '..')
            or '/' in name or '\\' in name or any(ord(char) < 32 for char in name)):
        raise unavailable('日志包目录包含不安全条目，未执行清理')
    target = posixpath.join(base, name)
    if posixpath.dirname(target) != base:
        raise unavailable('日志包清理路径越界')
    return target


def _listing(connection, path):
    """优先MLSD；仅在命令不支持时回退可识别类型的Unix LIST。"""
    try:
        items = []
        for name, facts in connection.mlsd(path):
            kind = str(facts.get('type') or '').lower()
            if kind in ('cdir', 'pdir'):
                continue
            _remote_child(path, name)
            items.append((name, kind))
            if len(items) > _MAX_ENTRIES:
                raise unavailable('日志包目录条目异常过多')
        return items
    except (AttributeError, NotImplementedError):
        pass
    except error_perm as exc:
        if str(exc)[:3] not in ('500', '501', '502', '504'):
            raise
    items = []
    def add(line):
        if not line.strip() or line.startswith('total '):
            return
        parts = line.split(None, 8)
        if len(parts) != 9 or len(parts[0]) < 10 or parts[0][0] not in ('-', 'd', 'l'):
            raise unavailable('FTP目录类型无法确认，未执行清理')
        kind = {'-': 'file', 'd': 'dir', 'l': 'link'}[parts[0][0]]
        name = parts[8]
        if kind == 'link':
            name = name.split(' -> ', 1)[0]
        if name in ('.', '..'):
            return
        _remote_child(path, name)
        items.append((name, kind))
        if len(items) > _MAX_ENTRIES:
            raise unavailable('日志包目录条目异常过多')
    connection.retrlines('LIST ' + path, add)
    return items


def _entries_or_missing(connection, path, depth=0):
    try:
        return _listing(connection, path)
    except error_perm as exc:
        if str(exc)[:3] != '550' or path == '/' or depth > 8:
            raise
        # 550也可能是权限不足，只有父目录清单确认不存在时才视为幂等成功。
        parent, name = posixpath.dirname(path) or '/', posixpath.basename(path)
        siblings = _entries_or_missing(connection, parent, depth + 1)
        if siblings is None or name not in {item[0] for item in siblings}:
            return None
        raise


def _remove_remote(connection, package_id):
    base = '/' + _PREFIX + package_id
    parent = '/'
    for part in ('pucaibot', 'monitor-packages', package_id):
        siblings = _entries_or_missing(connection, parent)
        if siblings is None:
            return
        kind = next((kind for name, kind in siblings if name == part), None)
        if kind is None:
            return
        if kind != 'dir':
            raise unavailable('日志包目录包含链接或类型不明确，未执行清理')
        parent = _remote_child(parent, part)
    entries = _entries_or_missing(connection, base)
    if entries is None:
        return
    paths = []
    directories = []
    for name, kind in entries:
        target = _remote_child(base, name)
        if name in _ROOT_FILES and kind == 'file':
            paths.append(target)
        elif name == 'files' and kind == 'dir':
            children = _entries_or_missing(connection, target)
            if children is not None:
                for child, child_kind in children:
                    if not _MEMBER.fullmatch(child) or child_kind != 'file':
                        raise unavailable('日志包文件目录包含未知对象，未执行清理')
                    paths.append(_remote_child(target, child))
                directories.append(target)
        else:
            raise unavailable('日志包目录包含未知对象，未执行清理')
    # 所有对象先列出并校验，再逐个删除；没有通配符和递归删除。
    for target in paths:
        try:
            connection.delete(target)
        except error_perm as exc:
            if str(exc)[:3] != '550':
                raise
            parent = posixpath.dirname(target)
            entries = _entries_or_missing(connection, parent)
            if entries is not None and posixpath.basename(target) in {item[0] for item in entries}:
                raise
    for target in directories + [base]:
        try:
            connection.rmd(target)
        except error_perm as exc:
            if str(exc)[:3] != '550' or _entries_or_missing(connection, target) is not None:
                raise


def _checked_local(path, root, directory=False):
    try:
        data = path.lstat()
    except FileNotFoundError:
        return None
    if path.is_symlink() or not path.resolve().is_relative_to(root):
        raise unavailable('日志包清理路径包含符号链接或越界')
    if directory and not stat.S_ISDIR(data.st_mode):
        raise unavailable('日志包清理目录类型无效')
    if not directory and not stat.S_ISREG(data.st_mode):
        raise unavailable('日志包清理文件类型无效')
    return data


def _local_entries(directory):
    found = []
    for item in directory.iterdir():
        found.append(item)
        if len(found) > _MAX_ENTRIES:
            raise unavailable('日志包目录条目异常过多')
    return found


def _remove_local(package_id):
    root = storage._root().resolve()
    base = root / 'objects' / 'pucaibot' / 'monitor-packages' / package_id
    current = root
    for name in ('objects', 'pucaibot', 'monitor-packages', package_id):
        current = current / name
        if _checked_local(current, root, directory=True) is None:
            return
    paths = []
    directories = []
    entries = _local_entries(base)
    if len(entries) > _MAX_ENTRIES:
        raise unavailable('日志包目录条目异常过多')
    for path in entries:
        if path.name in _ROOT_FILES:
            _checked_local(path, root)
            paths.append(path)
        elif path.name == 'files':
            _checked_local(path, root, directory=True)
            children = _local_entries(path)
            if len(children) > _MAX_ENTRIES:
                raise unavailable('日志包目录条目异常过多')
            for child in children:
                if not _MEMBER.fullmatch(child.name):
                    raise unavailable('日志包文件目录包含未知对象，未执行清理')
                _checked_local(child, root)
                paths.append(child)
            directories.append(path)
        else:
            raise unavailable('日志包目录包含未知对象，未执行清理')
    # 只对经过核验的具体文件unlink，目录只用rmdir确保为空。
    for path in paths:
        if _checked_local(path, root) is not None:
            path.unlink()
    for path in directories + [base]:
        if _checked_local(path, root, directory=True) is not None:
            path.rmdir()


def delete_monitor_package(package_id):
    package_id = _package_id(package_id)
    settings = storage._live()
    try:
        if settings is None:
            _remove_local(package_id)
            return
        last = None
        for passive in dict.fromkeys((settings.ftp_passive, not settings.ftp_passive)):
            connection = None
            try:
                connection = storage._connect(settings, passive)
                _remove_remote(connection, package_id)
                return
            except AppError:
                raise
            except Exception as exc:
                last = exc
            finally:
                if connection is not None:
                    try:
                        connection.close()
                    except Exception:
                        pass
        raise unavailable('日志包FTP文件清理失败，请检查权限后重试') from last
    except AppError:
        raise
    except Exception as exc:
        raise unavailable('日志包文件清理失败，请稍后重试') from exc
