"""按日志时间只读采集监控记录。作者：连茂森（AI）。"""
from __future__ import annotations

import ipaddress
import json
import re
from datetime import datetime, timedelta, timezone

from pucaibot.services.puc_version.ssh_scan import RELAY_DIR, RELAY_HOST, shell_quote

_TIMEZONE = timezone(timedelta(hours=8))
_FILENAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,179}\.log(?:\.zst)?")


def validate_time_range(start_time: str, end_time: str) -> tuple[str, str]:
    """接受 datetime-local 或 ISO 时间；无时区按北京时间解释。"""
    values = []
    for value in (start_time, end_time):
        if not isinstance(value, str) or not value.strip():
            raise ValueError("请选择开始时间和结束时间")
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?(?:Z|[+-]\d{2}:\d{2})?", value.strip()):
            raise ValueError("时间格式无效，请使用日期和时分秒")
        try:
            parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("时间格式无效，请使用日期和时分秒") from exc
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=_TIMEZONE)
        values.append(parsed.astimezone(_TIMEZONE).replace(microsecond=0))
    if values[0] > values[1]:
        raise ValueError("结束时间不能早于开始时间")
    if values[1] - values[0] > timedelta(hours=24):
        raise ValueError("单次分析时间范围不能超过 24 小时")
    return tuple(value.strftime("%Y-%m-%d %H:%M:%S") for value in values)


def validate_filename(filename: str) -> str:
    if not isinstance(filename, str) or not _FILENAME.fullmatch(filename) or ".." in filename:
        raise ValueError("日志文件名无效，只支持监控目录中的 .log 或 .log.zst 文件")
    return filename


# 同一解析核心同时用于本地测试与目标机器，目标机只需 Python 标准库。
_PARSER_SOURCE = r'''
import re
import time
from datetime import datetime, timedelta

_HEAD = re.compile(r"^(?:\[[^\]\r\n]{1,100}\])?\[?(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2}:\d{2})(?=$|[^0-9])")
_VMTAIL = re.compile(r"^\s*\d+(?:\s+\d+){6,}\s+(\d{4}-\d{2}-\d{2})\s+(\d{2}:\d{2}:\d{2})\s*$")
_CLOCK = re.compile(r"^\s*(\d{2}:\d{2}:\d{2})(?=\s|$)")
_MAX_LINE = 16384


def _range_stamp(line, previous):
    match = _HEAD.match(line) or _VMTAIL.match(line)
    if match:
        try:
            return datetime.strptime(match.group(1) + ' ' + match.group(2), '%Y-%m-%d %H:%M:%S'), True
        except ValueError:
            return None, False
    match = _CLOCK.match(line)
    if match and previous is not None:
        try:
            clock = datetime.strptime(match.group(1), '%H:%M:%S').time()
        except ValueError:
            return None, False
        parsed = datetime.combine(previous.date(), clock)
        # pidstat 跨午夜后通常没有新的完整日期头；小幅倒序不能误判为次日。
        if parsed < previous and previous - parsed > timedelta(hours=12):
            parsed += timedelta(days=1)
        return parsed, True
    return previous, False


def select_time_range(source, start_time, end_time, max_bytes=180000, max_lines=4000, scan_seconds=90):
    start_at = datetime.strptime(start_time, '%Y-%m-%d %H:%M:%S')
    end_at = datetime.strptime(end_time, '%Y-%m-%d %H:%M:%S')
    if end_at < start_at or end_at - start_at > timedelta(hours=24):
        raise ValueError('Invalid time range')
    max_bytes = max(1, min(int(max_bytes), 250000))
    max_lines = max(1, min(int(max_lines), 4000))
    result = {'lines': [], 'line_numbers': [], 'start': 1, 'total': 0,
              'truncated': False, 'observed_start': '', 'observed_end': '',
              'matched_start': '', 'matched_end': '', 'included_start': '', 'included_end': '', 'matched_lines': 0,
              'range_start': start_time, 'range_end': end_time, 'error': ''}
    previous = None
    first_seen = last_seen = first_match = last_match = None
    total_bytes = 0
    over_limit = False
    since = time.monotonic()
    for number, item in enumerate(source, 1):
        if time.monotonic() - since > scan_seconds:
            raise TimeoutError('Log scan exceeded time limit; narrow the selected files')
        # 有界读取器以 (行前缀, 是否截断) 形式传递超长物理行。
        if isinstance(item, tuple):
            raw_line, line_cut = item
        else:
            raw_line, line_cut = item, False
        if isinstance(raw_line, bytes):
            raw_line = raw_line.decode('utf-8', 'replace')
        line = str(raw_line).rstrip('\r\n')
        parsed, explicit = _range_stamp(line, previous)
        result['total'] = number
        if parsed is not None:
            previous = parsed
        if explicit:
            first_seen = parsed if first_seen is None else min(first_seen, parsed)
            last_seen = parsed if last_seen is None else max(last_seen, parsed)
        if previous is None or not start_at <= previous <= end_at:
            continue
        result['matched_lines'] += 1
        first_match = previous if first_match is None else min(first_match, previous)
        last_match = previous if last_match is None else max(last_match, previous)
        encoded = line.encode('utf-8')
        if len(encoded) > _MAX_LINE:
            line = encoded[:_MAX_LINE].decode('utf-8', 'ignore')
            encoded = line.encode('utf-8')
            line_cut = True
        if over_limit or len(result['lines']) >= max_lines or total_bytes + len(encoded) + 1 > max_bytes:
            result['truncated'] = True
            over_limit = True
            continue
        if not result['included_start']:
            result['included_start'] = previous.strftime('%Y-%m-%d %H:%M:%S')
        result['included_end'] = previous.strftime('%Y-%m-%d %H:%M:%S')
        result['lines'].append(line)
        result['line_numbers'].append(number)
        total_bytes += len(encoded) + 1
        if line_cut:
            result['truncated'] = True
    if result['line_numbers']:
        result['start'] = result['line_numbers'][0]
    for key, value in [('observed_start', first_seen), ('observed_end', last_seen),
                       ('matched_start', first_match), ('matched_end', last_match)]:
        result[key] = value.strftime('%Y-%m-%d %H:%M:%S') if value is not None else ''
    if first_seen is None:
        result['error'] = 'No recognizable outer timestamp; cannot select this log by time'
    elif not result['matched_lines']:
        result['note'] = 'No records in the selected time range'
    elif not result['lines']:
        result['error'] = 'Selected records exceed the snapshot byte limit'
    return result


def bounded_lines(stream):
    while True:
        part = stream.readline(_MAX_LINE + 1)
        if not part:
            return
        cut = len(part) > _MAX_LINE
        complete = part.endswith(b'\n')
        prefix = part[:_MAX_LINE]
        while not complete:
            rest = stream.readline(_MAX_LINE + 1)
            if not rest:
                break
            complete = rest.endswith(b'\n')
            cut = True
        yield prefix, cut
'''

_parser_namespace = {}
exec(_PARSER_SOURCE, _parser_namespace)
select_time_range = _parser_namespace["select_time_range"]

_TARGET_MAIN = r'''
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys


def main():
    request = REQUEST
    name = request['filename']
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,179}\.log(?:\.zst)?', name) or '..' in name:
        raise ValueError('Invalid log filename')
    directory = Path('/home/wire/topDir').resolve()
    path = (directory / name).resolve()
    if path.parent != directory or not path.is_file():
        raise FileNotFoundError('Log does not exist in the monitoring directory')
    def alarm(_signum, _frame):
        raise TimeoutError('Log scan exceeded time limit')
    signal.signal(signal.SIGALRM, alarm)
    signal.alarm(90)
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
        with stream:
            result = select_time_range(bounded_lines(stream), request['start_time'], request['end_time'], request['max_bytes'])
        if process is not None and process.wait(timeout=10) != 0:
            raise ValueError('Failed to decompress zstd log')
        print(json.dumps(result, ensure_ascii=True))
    finally:
        signal.alarm(0)
        if process is not None and process.poll() is None:
            process.kill()
            process.wait()

try:
    main()
except Exception as exc:
    print(json.dumps({'lines': [], 'line_numbers': [], 'start': 1, 'total': 0,
        'truncated': False, 'observed_start': '', 'observed_end': '', 'error': str(exc)[:500]}, ensure_ascii=True))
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
    stdin, stdout, stderr = ssh.exec_command('python3 -', timeout=105)
    stdin.write(REQUEST['program'])
    stdin.channel.shutdown_write()
    raw = stdout.read(2000000).decode('utf-8', 'replace')
    if stdout.channel.recv_exit_status() != 0 or not raw.strip():
        raise RuntimeError('Target log scan failed')
    parsed = json.loads(raw)
    print(json.dumps(parsed, ensure_ascii=True))
except Exception as exc:
    print(json.dumps({'error':str(exc)[:500], 'lines':[], 'line_numbers':[]}, ensure_ascii=True))
finally:
    ssh.close()
'''


def read_wire_range(ip: str, config: dict, filename: str, start_time: str,
                    end_time: str, max_bytes: int = 180000) -> dict:
    """只读扫描目标日志并返回所选时间范围，原始行号通过 line_numbers 保留。"""
    empty = {"error": "", "lines": [], "line_numbers": [], "start": 1, "total": 0,
             "truncated": False, "observed_start": "", "observed_end": ""}
    try:
        address = str(ipaddress.ip_address(ip))
        name = validate_filename(filename)
        start_at, end_at = validate_time_range(start_time, end_time)
        byte_limit = max(1, min(int(max_bytes), 250000))
    except (TypeError, ValueError) as exc:
        return {**empty, "error": str(exc)}
    request = {"filename": name, "start_time": start_at, "end_time": end_at, "max_bytes": byte_limit}
    program = "REQUEST = " + repr(request) + "\n" + _PARSER_SOURCE + _TARGET_MAIN
    relay_request = {"ip": address, "program": program}
    relay = "REQUEST = " + repr(relay_request) + "\n" + _RELAY_SOURCE
    import paramiko
    ssh = paramiko.SSHClient()
    ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    timeout = max(int(config.get("timeout_seconds") or 8), 8)
    try:
        ssh.connect(hostname=RELAY_HOST, port=22, username=str(config.get("username") or ""),
            password=str(config.get("password") or ""), timeout=timeout, banner_timeout=timeout,
            auth_timeout=timeout, look_for_keys=False, allow_agent=False)
        command = "cd " + shell_quote(RELAY_DIR) + " && python3 -"
        stdin, stdout, stderr = ssh.exec_command(command, timeout=120)
        stdin.write(relay)
        stdin.channel.shutdown_write()
        raw = stdout.read(2000000).decode("utf-8", "replace")
        if stdout.channel.recv_exit_status() != 0 or not raw.strip():
            return {**empty, "error": "中转采集失败，请检查目标连接和日志读取权限"}
        result = json.loads(raw)
        if not isinstance(result, dict) or not isinstance(result.get("lines"), list):
            raise ValueError("日志采集返回格式无效")
        return {**empty, **result, "range_start": start_at, "range_end": end_at}
    except Exception as exc:
        return {**empty, "error": str(exc)[:500]}
    finally:
        ssh.close()
