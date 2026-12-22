"""完整时间窗口日志的有界分块传输。作者：连茂森（AI）。"""
from __future__ import annotations

import ipaddress
import json
import time

from pucaibot.services.puc_version.ssh_scan import RELAY_DIR, RELAY_HOST, shell_quote
from pucaibot.services.puc_version.wire_range import _PARSER_SOURCE, validate_filename, validate_time_range

MAX_FILE_BYTES = 64 * 1024 * 1024
MAX_EVENT_BYTES = 128 * 1024
CHUNK_BYTES = 48 * 1024

# 此代码连同共享时间解析器发送到目标机；没有项目依赖，只需 Python 标准库。
_STREAM_SOURCE = r'''
import json

_STREAM_MAX_FILE = 64 * 1024 * 1024
_STREAM_MAX_EVENT = 128 * 1024
_STREAM_CHUNK = 48 * 1024
# 对监控长行允许 64KiB，但不得静默截断；超过即明确失败。
_MAX_LINE = 64 * 1024


def stream_time_range(source, start_time, end_time, chunk_bytes=_STREAM_CHUNK,
                      max_bytes=_STREAM_MAX_FILE, scan_seconds=180):
    start_at = datetime.strptime(start_time, '%Y-%m-%d %H:%M:%S')
    end_at = datetime.strptime(end_time, '%Y-%m-%d %H:%M:%S')
    if end_at < start_at or end_at - start_at > timedelta(hours=24):
        raise ValueError('Invalid time range')
    chunk_bytes = max(256, min(int(chunk_bytes), _STREAM_MAX_EVENT - 1))
    max_bytes = max(1, min(int(max_bytes), _STREAM_MAX_FILE))
    started = time.monotonic()
    previous = None
    first_seen = last_seen = first_match = last_match = None
    total = matched = used = 0
    lines, line_numbers = [], []
    # JSON 的列表逗号、元数据等也计入边界，避免转义后的大行突破 gRPC 分块限制。
    empty_bytes = len(json.dumps({'kind': 'chunk', 'lines': [], 'line_numbers': []}, ensure_ascii=False).encode('utf-8'))
    payload_bytes = empty_bytes
    for number, item in enumerate(source, 1):
        if time.monotonic() - started > scan_seconds:
            raise TimeoutError('Log scan exceeded 180 seconds; reduce the selected time range')
        raw, cut = item if isinstance(item, tuple) else (item, False)
        if cut:
            raise ValueError('Physical log line exceeds 64KiB at source line %d; no partial file accepted' % number)
        if isinstance(raw, bytes):
            raw = raw.decode('utf-8', 'replace')
        line = str(raw).rstrip('\r\n')
        encoded = line.encode('utf-8')
        if len(encoded) > _MAX_LINE:
            raise ValueError('Physical log line exceeds 64KiB at source line %d; no partial file accepted' % number)
        total = number
        stamp, explicit = _range_stamp(line, previous)
        if stamp is not None:
            previous = stamp
        if explicit:
            first_seen = stamp if first_seen is None else min(first_seen, stamp)
            last_seen = stamp if last_seen is None else max(last_seen, stamp)
        if previous is None or not start_at <= previous <= end_at:
            continue
        size = len(encoded) + 1
        if used + size > max_bytes:
            raise ValueError('Selected time window exceeds %d bytes per file; reduce the time range. No truncated file accepted' % max_bytes)
        row_bytes = len(json.dumps(line, ensure_ascii=False).encode('utf-8')) + len(str(number))
        if row_bytes + empty_bytes + 1 > _STREAM_MAX_EVENT:
            raise ValueError('Encoded log line exceeds 128KiB transfer limit at source line %d' % number)
        if lines and payload_bytes + row_bytes + 4 > chunk_bytes:
            yield {'kind': 'chunk', 'lines': lines, 'line_numbers': line_numbers}
            lines, line_numbers, payload_bytes = [], [], empty_bytes
        if lines:
            payload_bytes += 4
        lines.append(line)
        line_numbers.append(number)
        payload_bytes += row_bytes
        used += size
        matched += 1
        first_match = previous if first_match is None else min(first_match, previous)
        last_match = previous if last_match is None else max(last_match, previous)
    if first_seen is None:
        raise ValueError('No recognizable outer timestamp; cannot select this log by time')
    if lines:
        yield {'kind': 'chunk', 'lines': lines, 'line_numbers': line_numbers}
    result = {
        'kind': 'done', 'total': total, 'lines': matched, 'bytes': used,
        'observed_start': first_match.strftime('%Y-%m-%d %H:%M:%S') if first_match else '',
        'observed_end': last_match.strftime('%Y-%m-%d %H:%M:%S') if last_match else '',
        'file_start': first_seen.strftime('%Y-%m-%d %H:%M:%S') if first_seen else '',
        'file_end': last_seen.strftime('%Y-%m-%d %H:%M:%S') if last_seen else '',
        'range_start': start_time, 'range_end': end_time, 'truncated': False,
    }
    if not matched:
        result['note'] = 'No records in the selected time range'
    yield result
'''

_namespace = {}
exec(_PARSER_SOURCE + _STREAM_SOURCE, _namespace)
stream_time_range = _namespace['stream_time_range']
bounded_stream_lines = _namespace['bounded_lines']

_TARGET_SOURCE = r'''
from pathlib import Path
import shutil
import signal
import subprocess
import sys


def emit(event):
    print(json.dumps(event, ensure_ascii=False), flush=True)


def main():
    request = REQUEST
    name = request['filename']
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,179}\.log(?:\.zst)?', name) or '..' in name:
        raise ValueError('Invalid log filename')
    directory = Path('/home/wire/topDir').resolve()
    path = (directory / name).resolve()
    if path.parent != directory or not path.is_file():
        raise FileNotFoundError('Log does not exist in the monitoring directory')
    def timeout(_signal, _frame):
        raise TimeoutError('Log scan exceeded 180 seconds; reduce the selected time range')
    signal.signal(signal.SIGALRM, timeout)
    signal.alarm(180)
    process = None
    try:
        if name.endswith('.zst'):
            executable = shutil.which('zstd')
            if not executable:
                raise ValueError('Compressed log requires zstd on the target machine')
            process = subprocess.Popen([executable, '-dc', '--', str(path)], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            stream = process.stdout
        else:
            stream = path.open('rb')
        done = None
        with stream:
            for event in stream_time_range(bounded_lines(stream), request['start_time'], request['end_time']):
                if event['kind'] == 'done':
                    done = event
                else:
                    emit(event)
        if process is not None and process.wait(timeout=10) != 0:
            raise ValueError('Failed to decompress zstd log; partial data rejected')
        if done is None:
            raise ValueError('Log scan did not complete')
        emit(done)
    finally:
        signal.alarm(0)
        if process is not None and process.poll() is None:
            process.kill()
            process.wait()


try:
    main()
except Exception as exc:
    emit({'kind': 'error', 'error': str(exc)[:500]})
'''

_RELAY_SOURCE = r'''
import json
from pathlib import Path
import sys
import paramiko

_MAX_EVENT = 128 * 1024
cfg = json.loads(Path('config.json').read_text(encoding='utf-8'))
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
timeout = max(int(cfg.get('timeout_seconds') or 8), 8)
seen_done = False
seen_error = False
try:
    ssh.connect(hostname=REQUEST['ip'], port=int(cfg.get('port') or 22),
        username=str(cfg.get('username') or ''), password=str(cfg.get('password') or ''),
        timeout=timeout, banner_timeout=timeout, auth_timeout=timeout,
        look_for_keys=False, allow_agent=False)
    stdin, stdout, stderr = ssh.exec_command('python3 -u -', timeout=200)
    stdin.write(REQUEST['program'])
    stdin.channel.shutdown_write()
    while True:
        raw = stdout.readline(_MAX_EVENT + 1)
        if not raw:
            break
        text = raw.decode('utf-8', 'replace') if isinstance(raw, bytes) else raw
        if len(text.encode('utf-8')) > _MAX_EVENT:
            raise ValueError('Target chunk exceeds transfer limit')
        event = json.loads(text)
        if not isinstance(event, dict) or event.get('kind') not in ('chunk', 'done', 'error'):
            raise ValueError('Invalid target streaming event')
        print(json.dumps(event, ensure_ascii=False), flush=True)
        if event['kind'] == 'error':
            seen_error = True
            break
        if event['kind'] == 'done':
            seen_done = True
            break
    if not seen_done and not seen_error:
        raise ValueError('Target stream ended without complete time-window metadata')
except Exception as exc:
    print(json.dumps({'kind': 'error', 'error': str(exc)[:500]}, ensure_ascii=False), flush=True)
finally:
    ssh.close()
'''


def _error(message):
    return {'kind': 'error', 'error': str(message)[:500]}


def iter_wire_range(ip: str, config: dict, filename: str, start_time: str, end_time: str):
    """生成 chunk/done/error；仅收到 done 才能把此前分块视为完整文件。"""
    try:
        address = str(ipaddress.ip_address(ip))
        name = validate_filename(filename)
        start_at, end_at = validate_time_range(start_time, end_time)
    except (TypeError, ValueError) as exc:
        yield _error(exc)
        return
    request = {'filename': name, 'start_time': start_at, 'end_time': end_at}
    program = 'REQUEST = ' + repr(request) + '\n' + _PARSER_SOURCE + _STREAM_SOURCE + _TARGET_SOURCE
    relay = 'REQUEST = ' + repr({'ip': address, 'program': program}) + '\n' + _RELAY_SOURCE
    import paramiko
    ssh = paramiko.SSHClient()
    ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    timeout = max(int(config.get('timeout_seconds') or 8), 8)
    done = False
    try:
        ssh.connect(hostname=RELAY_HOST, port=22, username=str(config.get('username') or ''),
            password=str(config.get('password') or ''), timeout=timeout,
            banner_timeout=timeout, auth_timeout=timeout, look_for_keys=False, allow_agent=False)
        command = 'cd ' + shell_quote(RELAY_DIR) + ' && python3 -u -'
        stdin, stdout, stderr = ssh.exec_command(command, timeout=220)
        stdin.write(relay)
        stdin.channel.shutdown_write()
        begun = time.monotonic()
        received = 0
        received_lines = 0
        previous_line = 0
        while True:
            if time.monotonic() - begun > 215:
                raise TimeoutError('Log transfer exceeded time limit')
            raw = stdout.readline(MAX_EVENT_BYTES + 1)
            if not raw:
                break
            text = raw.decode('utf-8', 'replace') if isinstance(raw, bytes) else raw
            if len(text.encode('utf-8')) > MAX_EVENT_BYTES:
                raise ValueError('Log chunk exceeds transfer limit')
            event = json.loads(text)
            if not isinstance(event, dict):
                raise ValueError('Invalid log streaming event')
            kind = event.get('kind')
            if kind == 'chunk':
                lines, numbers = event.get('lines'), event.get('line_numbers')
                if not isinstance(lines, list) or not lines or not isinstance(numbers, list) or len(lines) != len(numbers):
                    raise ValueError('Invalid log chunk or original-line mapping')
                for line, number in zip(lines, numbers):
                    if not isinstance(line, str) or not isinstance(number, int) or number <= previous_line:
                        raise ValueError('Invalid log line or out-of-order source line')
                    previous_line = number
                    received += len(line.encode('utf-8')) + 1
                    received_lines += 1
                if received > MAX_FILE_BYTES:
                    raise ValueError('Selected time window exceeds 64MiB per file; no partial file accepted')
                yield event
            elif kind == 'done':
                if event.get('truncated') is not False or event.get('bytes') != received or event.get('lines') != received_lines:
                    raise ValueError('Incomplete or mismatched time-window metadata')
                done = True
                yield event
                return
            elif kind == 'error':
                yield _error(event.get('error') or 'Remote log collection failed')
                return
            else:
                raise ValueError('Unknown log streaming event')
        if not done:
            raise ValueError('Log stream ended without complete time-window metadata')
    except Exception as exc:
        yield _error(exc)
    finally:
        ssh.close()
