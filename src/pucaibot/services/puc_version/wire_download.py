"""监控原文件的双跳 SSH 流式下载。作者：连茂森（AI）。

.log 与 .log.zst 原样传输；下载大小固定为目标文件打开时的长度，
不跟随采样追加，也不把整个文件缓存在中转机或 HTTP 服务中。
"""
from __future__ import annotations

import ipaddress
import json
import threading

from pucaibot.services.puc_version.ssh_scan import RELAY_DIR, RELAY_HOST, shell_quote
from pucaibot.services.puc_version.wire_range import validate_filename

CHUNK_BYTES = 64 * 1024
MAX_HEADER_BYTES = 4096
MAX_FILE_SIZE = (1 << 63) - 1

# 只需中转机已有的 paramiko。目标机 SFTP 不落盘、不解压、不执行下载文件。
_RELAY_CORE = r'''
import errno
import json
import posixpath
import re
import stat

_DIRECTORY = '/home/wire/topDir'
_CHUNK = 64 * 1024
_MAX_SIZE = (1 << 63) - 1
_NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,179}\.log(?:\.zst)?')


def _header(output, value):
    output.write(json.dumps(value, ensure_ascii=True).encode('ascii') + b'\n')
    output.flush()


def _regular(attributes):
    mode = getattr(attributes, 'st_mode', None)
    return isinstance(mode, int) and stat.S_ISREG(mode)


def _open_snapshot(sftp, name):
    if not isinstance(name, str) or not _NAME.fullmatch(name) or '..' in name:
        raise ValueError('Invalid monitoring log filename')
    # normalize confines the final file to this directory; lstat rejects links.
    root_info = sftp.lstat(_DIRECTORY)
    if stat.S_ISLNK(root_info.st_mode) or not stat.S_ISDIR(root_info.st_mode):
        raise ValueError('Monitoring directory is not a regular directory')
    directory = sftp.normalize(_DIRECTORY).rstrip('/')
    path = posixpath.join(directory, name)
    before = sftp.lstat(path)
    if not _regular(before):
        raise ValueError('Only regular monitoring files can be downloaded')
    normalized = sftp.normalize(path)
    if normalized != path or posixpath.dirname(normalized) != directory:
        raise ValueError('Monitoring log path escapes the directory')
    handle = None
    try:
        handle = sftp.open(path, 'rb')
        attributes = handle.stat()
        if not _regular(attributes):
            raise ValueError('Opened monitoring file is not regular')
        # Recheck after open so a concurrently replaced symlink is rejected too.
        after = sftp.lstat(path)
        if not _regular(after) or sftp.normalize(path) != path:
            raise ValueError('Monitoring file changed to an invalid path')
        size = attributes.st_size
        if not isinstance(size, int) or isinstance(size, bool) or not 0 <= size <= _MAX_SIZE:
            raise ValueError('Invalid monitoring file size')
        return handle, size
    except Exception:
        if handle is not None:
            handle.close()
        raise


def _send_snapshot(sftp, name, output, transfer):
    handle, size = _open_snapshot(sftp, name)
    try:
        transfer['started'] = True
        _header(output, {'ok': True, 'size': size, 'name': name})
        remaining = size
        while remaining:
            data = handle.read(min(_CHUNK, remaining))
            if not data:
                raise RuntimeError('Monitoring file became shorter during download')
            if not isinstance(data, bytes) or len(data) > remaining:
                raise RuntimeError('Invalid monitoring file data')
            output.write(data)
            output.flush()
            remaining -= len(data)
    finally:
        handle.close()


def _failure_kind(error):
    if isinstance(error, ValueError):
        return 'invalid', 'Monitoring log path or file is invalid'
    if isinstance(error, FileNotFoundError) or getattr(error, 'errno', None) == errno.ENOENT:
        return 'not_found', 'Monitoring log does not exist'
    return 'unavailable', 'Unable to open monitoring log download'
'''

_RELAY_SOURCE = _RELAY_CORE + r'''
from pathlib import Path
import sys
import paramiko

ssh = None
sftp = None
transfer = {'started': False}
exit_code = 0
try:
    cfg = json.loads(Path('config.json').read_text(encoding='utf-8'))
    ssh = paramiko.SSHClient()
    ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    timeout = max(int(cfg.get('timeout_seconds') or 8), 8)
    ssh.connect(hostname=REQUEST['ip'], port=int(cfg.get('port') or 22),
        username=str(cfg.get('username') or ''), password=str(cfg.get('password') or ''),
        timeout=timeout, banner_timeout=timeout, auth_timeout=timeout,
        look_for_keys=False, allow_agent=False)
    sftp = ssh.open_sftp()
    sftp.get_channel().settimeout(60)
    _send_snapshot(sftp, REQUEST['filename'], sys.stdout.buffer, transfer)
except Exception as exc:
    exit_code = 1
    if not transfer['started']:
        kind, message = _failure_kind(exc)
        _header(sys.stdout.buffer, {'ok': False, 'kind': kind, 'error': message})
    else:
        # Never append an error message to a partially sent binary file.
        sys.stderr.write('Monitoring log transfer failed before completion\n')
finally:
    for resource in (sftp, ssh):
        if resource is not None:
            try:
                resource.close()
            except Exception:
                pass
raise SystemExit(exit_code)
'''


class WireDownload:
    """已完成握手的单次流；HTTP 取消时应显式 close()，close 可以重复调用。"""

    def __init__(self, filename, size, client, stdin, stdout, stderr):
        self.filename = filename
        self.size = size
        self._client = client
        self._stdin = stdin
        self._stdout = stdout
        self._stderr = stderr
        self._channel = stdout.channel
        self._closed = False
        self._iterated = False
        self._lock = threading.Lock()

    def _complete(self):
        extra = self._stdout.read(1)
        if extra:
            raise RuntimeError('下载失败：收到超过文件快照长度的数据')
        if self._channel.recv_exit_status() != 0:
            raise RuntimeError('下载失败：远端文件传输未正常完成')

    def iter_bytes(self):
        """每次最多64KiB；最后一块仅在远端正常完成后交给HTTP客户端。"""
        with self._lock:
            if self._closed:
                raise RuntimeError('下载流已经关闭')
            if self._iterated:
                raise RuntimeError('下载流不可重复读取')
            self._iterated = True
        try:
            remaining = self.size
            if remaining == 0:
                self._complete()
            while remaining:
                if self._closed:
                    raise RuntimeError('下载已取消')
                data = self._stdout.read(min(CHUNK_BYTES, remaining))
                if not data:
                    raise RuntimeError('下载中断：文件数据短于声明长度')
                if not isinstance(data, bytes) or len(data) > remaining:
                    raise RuntimeError('下载失败：文件数据格式无效')
                remaining -= len(data)
                if remaining == 0:
                    self._complete()
                yield data
        finally:
            self.close()

    def close(self):
        with self._lock:
            if self._closed:
                return
            self._closed = True
        # Close the channel first to unblock a worker waiting in stdout.read().
        seen = set()
        for resource in (self._channel, self._stdin, self._stdout, self._stderr, self._client):
            if resource is None or id(resource) in seen:
                continue
            seen.add(id(resource))
            try:
                resource.close()
            except Exception:
                pass

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.close()


def _read_header(stdout, filename):
    raw = stdout.readline(MAX_HEADER_BYTES + 1)
    if isinstance(raw, str):
        raw = raw.encode('utf-8')
    if not isinstance(raw, bytes) or len(raw) > MAX_HEADER_BYTES or not raw.endswith(b'\n'):
        raise RuntimeError('下载握手失败：远端返回格式无效')
    try:
        header = json.loads(raw)
    except (TypeError, ValueError) as exc:
        raise RuntimeError('下载握手失败：远端返回格式无效') from exc
    if not isinstance(header, dict):
        raise RuntimeError('下载握手失败：远端返回格式无效')
    if header.get('ok') is not True:
        kind = header.get('kind')
        if kind == 'not_found':
            raise FileNotFoundError('监控日志不存在或已轮转，请刷新文件列表')
        if kind == 'invalid':
            raise ValueError('日志文件路径或类型无效')
        raise RuntimeError('无法打开监控日志下载，请稍后重试')
    size = header.get('size')
    if header.get('name') != filename or not isinstance(size, int) or isinstance(size, bool) or not 0 <= size <= MAX_FILE_SIZE:
        raise RuntimeError('下载握手失败：文件名或大小无效')
    return size


def open_wire_download(ip: str, config: dict, filename: str) -> WireDownload:
    """返回前完成首行握手，可用于设置Content-Length，异常时不会泄露连接。"""
    address = str(ipaddress.ip_address(ip))
    name = validate_filename(filename)
    request = {'ip': address, 'filename': name}
    program = 'REQUEST = ' + repr(request) + '\n' + _RELAY_SOURCE
    import paramiko

    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    resources = []
    try:
        timeout = max(8, min(60, int(config.get('timeout_seconds') or 8)))
        client.connect(hostname=RELAY_HOST, port=22,
            username=str(config.get('username') or ''), password=str(config.get('password') or ''),
            timeout=timeout, banner_timeout=timeout, auth_timeout=timeout,
            look_for_keys=False, allow_agent=False)
        stdin, stdout, stderr = client.exec_command('cd ' + shell_quote(RELAY_DIR) + ' && python3 -u -', timeout=60)
        resources = [getattr(stdout, 'channel', None), stdin, stdout, stderr]
        stdin.write(program)
        stdin.channel.shutdown_write()
        size = _read_header(stdout, name)
        return WireDownload(name, size, client, stdin, stdout, stderr)
    except (FileNotFoundError, ValueError):
        for resource in resources + [client]:
            if resource is not None:
                try:
                    resource.close()
                except Exception:
                    pass
        raise
    except Exception as exc:
        for resource in resources + [client]:
            if resource is not None:
                try:
                    resource.close()
                except Exception:
                    pass
        raise RuntimeError('无法连接监控日志下载或握手失败') from exc
