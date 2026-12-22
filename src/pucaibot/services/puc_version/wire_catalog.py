"""监控日志目录与内容时间范围。作者：连茂森（AI）。"""
from __future__ import annotations

import ipaddress
import json

from pucaibot.services.puc_version.ssh_scan import RELAY_DIR, RELAY_HOST, shell_quote
from pucaibot.services.puc_version.wire_range import _PARSER_SOURCE, validate_filename

# 与目标机共享的纯标准库实现；只返回文件元数据，不返回日志正文。
_CATALOG_SOURCE = r'''
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time

_CATALOG_NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,179}\.log(?:\.zst)?')


def _file_metadata(path, stat):
    archived = path.name.endswith('.zst')
    identity = '%s:%s' % (stat.st_dev, stat.st_ino)
    return {
        'name': path.name, 'size': stat.st_size, 'mtime': stat.st_mtime,
        'mtime_ns': stat.st_mtime_ns, 'identity': identity,
        'fingerprint': '%s:%s:%s' % (identity, stat.st_size, stat.st_mtime_ns),
        'compressed': archived, 'sampling': False,
        'start_time': '', 'end_time': '', 'range_status': 'pending', 'error': '',
    }


def _safe_catalog_path(directory, name):
    if not isinstance(name, str) or not _CATALOG_NAME.fullmatch(name) or '..' in name:
        raise ValueError('Invalid monitoring log filename')
    directory = Path(directory).resolve()
    path = directory / name
    if path.is_symlink() or path.resolve().parent != directory or not path.is_file():
        raise FileNotFoundError('Log does not exist in the monitoring directory')
    return path


def writable_log_files(paths, proc_root='/proc'):
    """按目标inode和fdinfo访问模式确认写入句柄；不把只读进程当采样器。"""
    indexed = {}
    for path in paths:
        if path.name.endswith('.zst'):
            continue
        try:
            stat = path.stat()
            indexed[(stat.st_dev, stat.st_ino)] = path.name
        except OSError:
            continue
    found = set()
    if not indexed:
        return found
    try:
        processes = Path(proc_root).iterdir()
        for process in processes:
            if not process.name.isdigit():
                continue
            try:
                descriptors = (process / 'fd').iterdir()
                for descriptor in descriptors:
                    try:
                        stat = descriptor.stat()
                        name = indexed.get((stat.st_dev, stat.st_ino))
                        if name is None or name in found:
                            continue
                        info = (process / 'fdinfo' / descriptor.name).read_text(encoding='ascii', errors='replace')
                        match = re.search(r'^flags:\s*([0-7]+)\s*$', info, re.M)
                        if match and (int(match.group(1), 8) & getattr(os, 'O_ACCMODE', 3)) in (os.O_WRONLY, os.O_RDWR):
                            found.add(name)
                            if len(found) == len(indexed):
                                return found
                    except (OSError, ValueError):
                        continue
            except OSError:
                continue
    except OSError:
        pass
    return found


def catalog_directory(directory='/home/wire/topDir', proc_root='/proc'):
    directory = Path(directory).resolve()
    result = {'present': directory.is_dir(), 'running': False, 'files': [], 'error': ''}
    if not result['present']:
        return result
    paths = []
    for candidate in directory.iterdir():
        if not _CATALOG_NAME.fullmatch(candidate.name) or '..' in candidate.name:
            continue
        try:
            path = _safe_catalog_path(directory, candidate.name)
            metadata = _file_metadata(path, path.stat())
        except OSError:
            continue
        paths.append(path)
        result['files'].append(metadata)
    writing = writable_log_files(paths, proc_root)
    for item in result['files']:
        item['sampling'] = item['name'] in writing and not item['compressed']
    # 作者：连茂森（AI）。按文件名采样起点倒序，压缩后修改时间不能改变顺序。
    def suffix_key(item):
        match = re.search(r'_(\d{8}_\d{6})\.log(?:\.zst)?$', item['name'])
        if match:
            try:
                stamp = datetime.strptime(match.group(1), '%Y%m%d_%H%M%S')
                seconds = stamp.toordinal() * 86400 + stamp.hour * 3600 + stamp.minute * 60 + stamp.second
                return -seconds, item['name']
            except ValueError:
                pass
        return float('inf'), item['name']
    result['files'].sort(key=suffix_key)
    result['running'] = bool(writing)
    return result


def scan_log_times(source, scan_seconds=120, start_only=False):
    """只解析外层采样时间；pidstat时钟继承日期并处理跨午夜。"""
    began = time.monotonic()
    previous = first = last = None
    count = 0
    for item in source:
        if time.monotonic() - began > scan_seconds:
            raise TimeoutError('Log time-range scan exceeded time limit')
        line = item[0] if isinstance(item, tuple) else item
        if isinstance(line, bytes):
            line = line.decode('utf-8', 'replace')
        stamp, explicit = _range_stamp(str(line).rstrip('\r\n'), previous)
        if stamp is not None:
            previous = stamp
        if explicit:
            first = stamp if first is None else min(first, stamp)
            last = stamp if last is None else max(last, stamp)
        count += 1
        if start_only and first is not None:
            break
    if first is None:
        raise ValueError('No recognizable sampling timestamp in log content')
    return {
        'start_time': first.strftime('%Y-%m-%d %H:%M:%S'),
        'end_time': last.strftime('%Y-%m-%d %H:%M:%S'),
        'sampled_lines': count,
    }


def inspect_file(name, directory='/home/wire/topDir', proc_root='/proc', scan_seconds=120):
    """完整流式检查一份日志；压缩文件时间取自解压内容，活动日志无结束时间。"""
    path = _safe_catalog_path(directory, name)
    before = path.stat()
    result = _file_metadata(path, before)
    writing_before = name in writable_log_files([path], proc_root)
    process = None
    try:
        if result['compressed']:
            executable = shutil.which('zstd')
            if executable is None:
                raise ValueError('Reading .log.zst requires zstd on the target machine')
            process = subprocess.Popen([executable, '-dc', '--', str(path)], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            stream = process.stdout
        else:
            stream = path.open('rb')
        with stream:
            times = scan_log_times(bounded_lines(stream), scan_seconds, start_only=writing_before and not result['compressed'])
        if process is not None and process.wait(timeout=10) != 0:
            raise ValueError('Failed to decompress zstd log; time range is unavailable')
        after = path.stat()
        if (before.st_dev, before.st_ino) != (after.st_dev, after.st_ino):
            raise ValueError('Log rotated while identifying its time range; please refresh')
        changed = (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns)
        sampling = not result['compressed'] and (writing_before or changed or name in writable_log_files([path], proc_root))
        result.update(_file_metadata(path, after))
        result.update(times, sampling=sampling, range_status='ready')
        if sampling:
            result['end_time'] = ''
        return result
    except Exception as exc:
        result.update(range_status='error', error=str(exc)[:500], sampling=not result['compressed'] and writing_before)
        return result
    finally:
        if process is not None and process.poll() is None:
            process.kill()
            process.wait()
'''

_catalog_namespace = {}
exec(_PARSER_SOURCE + _CATALOG_SOURCE, _catalog_namespace)
catalog_directory = _catalog_namespace['catalog_directory']
scan_log_times = _catalog_namespace['scan_log_times']
inspect_file = _catalog_namespace['inspect_file']
writable_log_files = _catalog_namespace['writable_log_files']

_TARGET_SOURCE = r'''
import signal
import sys


def _expired(_signum, _frame):
    raise TimeoutError('Log metadata scan exceeded time limit')


signal.signal(signal.SIGALRM, _expired)
signal.alarm(125)
try:
    if REQUEST['operation'] == 'catalog':
        result = catalog_directory()
    elif REQUEST['operation'] == 'inspect':
        result = inspect_file(REQUEST['filename'])
    else:
        raise ValueError('Unknown metadata operation')
    print(json.dumps(result, ensure_ascii=True))
except Exception as exc:
    print(json.dumps({'error': str(exc)[:500], 'range_status': 'error'}, ensure_ascii=True))
finally:
    signal.alarm(0)
'''

_RELAY_SOURCE = r'''
import json
from pathlib import Path
import paramiko
import sys

cfg = json.loads(Path('config.json').read_text(encoding='utf-8'))
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
timeout = max(int(cfg.get('timeout_seconds') or 8), 8)
try:
    ssh.connect(hostname=REQUEST['ip'], port=int(cfg.get('port') or 22),
        username=str(cfg.get('username') or ''), password=str(cfg.get('password') or ''),
        timeout=timeout, banner_timeout=timeout, auth_timeout=timeout,
        look_for_keys=False, allow_agent=False)
    stdin, stdout, stderr = ssh.exec_command('python3 -u -', timeout=140)
    stdin.write(REQUEST['program'])
    stdin.channel.shutdown_write()
    raw = stdout.read(8000000).decode('utf-8', 'replace')
    if stdout.channel.recv_exit_status() != 0 or not raw.strip():
        raise RuntimeError('Target log metadata scan failed')
    result = json.loads(raw)
    print(json.dumps(result, ensure_ascii=True))
except Exception as exc:
    print(json.dumps({'error': str(exc)[:500], 'range_status': 'error'}, ensure_ascii=True))
finally:
    ssh.close()
'''


def _remote_metadata(ip: str, config: dict, operation: str, filename: str = '') -> dict:
    try:
        address = str(ipaddress.ip_address(ip))
        request = {'operation': operation}
        if operation == 'inspect':
            request['filename'] = validate_filename(filename)
    except (TypeError, ValueError) as exc:
        return {'error': str(exc), 'range_status': 'error'}
    program = 'REQUEST = ' + repr(request) + '\n' + _PARSER_SOURCE + _CATALOG_SOURCE + _TARGET_SOURCE
    relay = 'REQUEST = ' + repr({'ip': address, 'program': program}) + '\n' + _RELAY_SOURCE
    import paramiko
    ssh = paramiko.SSHClient()
    ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    timeout = max(int(config.get('timeout_seconds') or 8), 8)
    try:
        ssh.connect(hostname=RELAY_HOST, port=22, username=str(config.get('username') or ''),
            password=str(config.get('password') or ''), timeout=timeout,
            banner_timeout=timeout, auth_timeout=timeout, look_for_keys=False, allow_agent=False)
        stdin, stdout, stderr = ssh.exec_command('cd ' + shell_quote(RELAY_DIR) + ' && python3 -u -', timeout=155)
        stdin.write(relay)
        stdin.channel.shutdown_write()
        raw = stdout.read(8000000).decode('utf-8', 'replace')
        if stdout.channel.recv_exit_status() != 0 or not raw.strip():
            raise RuntimeError('Relay log metadata scan failed')
        result = json.loads(raw)
        if not isinstance(result, dict):
            raise ValueError('Invalid metadata response')
        return result
    except Exception as exc:
        return {'error': str(exc)[:500], 'range_status': 'error'}
    finally:
        ssh.close()


def collect_wire_catalog(ip: str, config: dict) -> dict:
    """快速列目录、文件指纹和写入状态；不扫描日志正文。"""
    result = _remote_metadata(ip, config, 'catalog')
    return {'ip': str(ip), 'present': False, 'running': False, 'files': [], **result}


def inspect_wire_file(ip: str, config: dict, filename: str) -> dict:
    """后台检查一份文件内容的时间范围，返回元数据而不返回日志正文。"""
    result = _remote_metadata(ip, config, 'inspect', filename)
    return {'name': filename, 'start_time': '', 'end_time': '', 'sampling': False, 'range_status': 'error', 'error': '', **result}
