"""author:AI_orion 先 SSH 到中转机，再由中转机上的脚本读取目标机 Version.json。"""
from __future__ import annotations

import ipaddress
import json
import os
import re

# author:AI_orion 页面没有 SSH 配置项，账号与现网 data/puc_version 的实验室默认一致
LAB_SSH = {
    "username": os.environ.get("PUC_VERSION_SSH_USER", "root"),
    "password": os.environ.get("PUC_VERSION_SSH_PASSWORD", ""),
    "port": 22,
    "timeout_seconds": 6,
    "remote_package_root": "/home/dp/packages",
    "puc_dir_regex": "^PUC-[0-9]+$",
}

# author:AI_orion 当前版本服务所在机器到不了全部目标，统一从这台中转机扫描
RELAY_HOST = "192.168.53.167"
RELAY_DIR = "/home/get_puc_version_web"
_RELAY_PROGRAM = """
import json
import sys
from pathlib import Path
from get_puc_version import collect_server, load_config

cfg = load_config(Path("config.json"))
row = collect_server(sys.argv[1], cfg)
print(json.dumps({
    "ip": row.ip,
    "version": row.version,
    "product_type": row.product_type,
    "puc_dir": row.puc_dir,
    "version_file": row.version_file,
    "status": row.status,
    "error": row.error,
}, ensure_ascii=False))
"""


def shell_quote(value: str) -> str:
    return "'" + str(value).replace("'", "'\"'\"'") + "'"


def find_puc_dir(ssh, package_root: str, dir_regex: str, timeout: int) -> str:
    command = (
        f"find {shell_quote(package_root)} -maxdepth 1 -mindepth 1 -type d "
        f"| awk -F/ '$NF ~ /{dir_regex}/ {{ print }}' "
        "| while IFS= read -r dir; do "
        "if [ -f \"$dir/Version.json\" ]; then printf '%s\\n' \"$dir\"; break; fi; "
        "done"
    )
    _, stdout, stderr = ssh.exec_command(command, timeout=timeout)
    output = stdout.read().decode("utf-8", errors="replace").strip()
    err = stderr.read().decode("utf-8", errors="replace").strip()
    if not output:
        raise FileNotFoundError(f"PUC directory not found under {package_root}. {err}".strip())
    return output.splitlines()[0].strip()


def find_latest_fallback_version_file(ssh, package_root: str, timeout: int) -> str:
    command = (
        f"find {shell_quote(package_root)} -maxdepth 1 -mindepth 1 -type d "
        "| awk -F/ '$NF ~ /^PUC-[0-9]+$/ { print }' "
        "| while IFS= read -r dir; do "
        "find \"$dir\" -maxdepth 1 -type f -name 'Version_PUC_*.json'; "
        "done "
        "| while IFS= read -r file; do "
        "birth=$(stat -c %W \"$file\" 2>/dev/null || echo 0); "
        "if [ \"$birth\" = \"-\" ] || [ \"$birth\" = \"0\" ]; then birth=$(stat -c %Y \"$file\" 2>/dev/null || echo 0); fi; "
        "printf \"%s\\t%s\\n\" \"$birth\" \"$file\"; "
        "done "
        "| sort -nr | head -n 1 | cut -f2-"
    )
    _, stdout, stderr = ssh.exec_command(command, timeout=timeout)
    output = stdout.read().decode("utf-8", errors="replace").strip()
    err = stderr.read().decode("utf-8", errors="replace").strip()
    if not output:
        raise FileNotFoundError(f"Version_PUC_*.json not found under {package_root}. {err}".strip())
    return output.splitlines()[0].strip()


def read_version_json(ssh, version_path: str, timeout: int) -> dict:
    _, stdout, stderr = ssh.exec_command(f"cat {shell_quote(version_path)}", timeout=timeout)
    raw = stdout.read().decode("utf-8", errors="replace")
    err = stderr.read().decode("utf-8", errors="replace").strip()
    if not raw.strip():
        raise FileNotFoundError(f"{version_path} is empty or unreadable. {err}".strip())
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"{version_path} is not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{version_path} is not a JSON object")
    return data


def _error_result(ip: str, error: str) -> dict:
    return {
        "ip": ip,
        "version": "",
        "product_type": "",
        "puc_dir": "",
        "version_file": "",
        "status": "ERROR",
        "error": error,
    }


def collect_server(ip: str, config: dict) -> dict:
    # author:AI_orion 单台失败记 ERROR。扫描在中转机上执行，不从本机直连目标
    text = str(ip or "").strip()
    try:
        ipaddress.ip_address(text)
    except ValueError:
        return _error_result(text, "IP 地址格式不正确")
    import paramiko

    ssh = paramiko.SSHClient()
    ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    timeout = int(config.get("timeout_seconds") or 8)
    connect_timeout = max(timeout, 8)
    try:
        ssh.connect(
            hostname=RELAY_HOST,
            port=22,
            username=str(config.get("username") or ""),
            password=str(config.get("password") or ""),
            timeout=connect_timeout,
            banner_timeout=connect_timeout,
            auth_timeout=connect_timeout,
            look_for_keys=False,
            allow_agent=False,
        )
        command = f"cd {shell_quote(RELAY_DIR)} && python3 - {shell_quote(text)}"
        stdin, stdout, stderr = ssh.exec_command(command, timeout=max(timeout * 4, 40))
        stdin.write(_RELAY_PROGRAM)
        stdin.channel.shutdown_write()
        raw = stdout.read().decode("utf-8", errors="replace").strip()
        err = stderr.read().decode("utf-8", errors="replace").strip()
        line = ""
        for item in raw.splitlines():
            if item.strip().startswith("{"):
                line = item.strip()
        if not line:
            detail = err or raw or "中转扫描没有返回结果"
            return _error_result(text, detail[:500])
        data = json.loads(line)
    except Exception as exc:
        return _error_result(text, str(exc)[:500])
    finally:
        ssh.close()
    return {
        "ip": text,
        "version": str(data.get("version") or ""),
        "product_type": str(data.get("product_type") or ""),
        "puc_dir": str(data.get("puc_dir") or ""),
        "version_file": str(data.get("version_file") or ""),
        "status": str(data.get("status") or "ERROR"),
        "error": str(data.get("error") or ""),
    }


_WIRE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,180}$")


def wire_filename(value: str) -> str:
    text = str(value or "").strip()
    if not _WIRE_NAME.fullmatch(text) or "/" in text or "\\" in text:
        return ""
    return text


_SERIES_LIB = r'''
import json
import re
from datetime import datetime, timedelta

_DATE = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})")
_LOAD = re.compile(r"load average:\s*([0-9.]+)")
_CPU = re.compile(r"([0-9.]+)\s+us,\s*([0-9.]+)\s+sy,.*?([0-9.]+)\s+id,\s*([0-9.]+)\s+wa")
_MEM = re.compile(r"(KiB|MiB)\s+Mem\s*:\s*([0-9.]+)\s+total,\s*([0-9.]+)\s+free,\s*([0-9.]+)\s+used")
_AVAIL = re.compile(r"([0-9.]+)\s+avail Mem")
_PROC = re.compile(r"^\s*(\d+)\s+\S+\s+\S+\s+\S+\s+\S+\s+\S+\s+\S+\s+\S+\s+([0-9.]+)\s+[0-9.]+\s+\S+\s+(\S+)")


def _mb(unit, value):
    number = float(value)
    if unit == "KiB":
        return number / 1024.0
    return number


def fold_points(points, limit=480):
    if len(points) <= limit:
        return points
    step = (len(points) + limit - 1) // limit
    picked = points[::step]
    if picked[-1] is not points[-1]:
        picked.append(points[-1])
    return picked


class TopReader(object):
    def __init__(self):
        self.ts = ""
        self.line = 0
        self.load = 0.0
        self.cpu = None
        self.total = 0.0
        self.used = 0.0
        self.avail = None
        self.unit = "MiB"
        self.points = []

    def _emit(self, hot, hotcpu):
        if not self.cpu or not self.ts or self.avail is None:
            self.cpu = None
            return
        us, sy, idle, wa = self.cpu
        self.points.append({
            "line": self.line,
            "t": self.ts,
            "us": round(us, 2),
            "sy": round(sy, 2),
            "wa": round(wa, 2),
            "id": round(idle, 2),
            "load": round(self.load, 2),
            "total": round(self.total, 1),
            "used": round(self.used, 1),
            "avail": round(self.avail, 1),
            "hot": hot,
            "hotcpu": round(hotcpu, 1),
        })
        if len(self.points) >= 4000:
            last = self.points[-1]
            self.points = self.points[::2]
            if self.points[-1] is not last:
                self.points.append(last)
        self.cpu = None

    def feed(self, nr, line):
        found = _DATE.match(line)
        if found:
            self._emit("", 0.0)
            self.ts = found.group(1)
            self.line = nr
            return
        if line.startswith("top -"):
            got = _LOAD.search(line)
            if got:
                self.load = float(got.group(1))
            if not self.line:
                self.line = nr
            return
        if line.startswith("%Cpu"):
            got = _CPU.search(line)
            if got:
                self.cpu = tuple(float(item) for item in got.groups())
            return
        got = _MEM.search(line)
        if got:
            self.unit = got.group(1)
            self.total = _mb(self.unit, got.group(2))
            self.used = _mb(self.unit, got.group(4))
            return
        got = _AVAIL.search(line)
        if got:
            self.avail = _mb(self.unit, got.group(1))
            return
        if self.cpu and self.avail is not None:
            got = _PROC.match(line)
            if got:
                name = got.group(3).rsplit("/", 1)[-1][:32]
                self._emit(name, float(got.group(2)))

    def finish(self):
        self._emit("", 0.0)
        self.points = fold_points(self.points, 480)


class DiskReader(object):
    def __init__(self):
        self.start = None
        self.idx = 0
        self.in_cpu = False
        self.in_dev = False
        self.pending = False
        self.block_line = 0
        self.best = None
        self.points = []

    def _close(self):
        if not self.pending:
            return
        self.pending = False
        if self.idx < 2 or not self.best or self.start is None:
            self.best = None
            self.in_dev = False
            return
        moment = self.start + timedelta(seconds=self.idx - 1)
        util, await_ms, dev = self.best
        self.points.append({
            "line": self.block_line,
            "t": moment.strftime("%Y-%m-%d %H:%M:%S"),
            "dev": dev,
            "util": round(util, 2),
            "await": round(await_ms, 2),
        })
        if len(self.points) >= 4000:
            last = self.points[-1]
            self.points = self.points[::2]
            if self.points[-1] is not last:
                self.points.append(last)
        self.best = None
        self.in_dev = False

    def _consider(self, line):
        parts = line.split()
        if len(parts) < 6:
            return
        dev = parts[0]
        if dev.startswith("sr") or dev.startswith("loop"):
            return
        try:
            util = float(parts[-1])
        except ValueError:
            return
        if len(parts) >= 22:
            raw_await = parts[-12]
        elif len(parts) >= 14:
            raw_await = parts[-4]
        else:
            raw_await = "0"
        try:
            await_ms = float(raw_await)
        except ValueError:
            await_ms = 0.0
        if self.best is None or util >= self.best[0]:
            self.best = (util, await_ms, dev)

    def feed(self, nr, line):
        found = _DATE.match(line.strip())
        if found and self.start is None:
            try:
                self.start = datetime.strptime(found.group(1), "%Y-%m-%d %H:%M:%S")
            except ValueError:
                pass
            return
        if line.startswith("avg-cpu"):
            self._close()
            self.in_cpu = True
            self.in_dev = False
            self.block_line = nr
            return
        if self.in_cpu:
            if line.strip()[:1].isdigit():
                self.idx += 1
                self.pending = True
                self.in_cpu = False
            return
        if line.startswith("Device"):
            self.in_dev = True
            self.best = None
            return
        if self.in_dev:
            if not line.strip():
                self._close()
                return
            self._consider(line)

    def finish(self):
        self._close()
        self.points = fold_points(self.points, 480)
'''

_TARGET_SERIES = _SERIES_LIB + """
import glob
import os
import sys

def newest(pattern, skipped):
    folder = "/home/wire/topDir"
    found = []
    for path in glob.glob(folder + "/" + pattern):
        name = os.path.basename(path)
        if any(token in name for token in skipped):
            continue
        found.append(path)
    if not found:
        return ""
    found.sort(key=os.path.getmtime, reverse=True)
    return found[0]

def consume(path, reader):
    if not path:
        reader.finish()
        return
    handle = open(path, "r", errors="replace")
    try:
        number = 0
        for line in handle:
            number += 1
            reader.feed(number, line.rstrip("\\n"))
    finally:
        handle.close()
    reader.finish()

top_path = newest("top40Process_*.log", ["bymen"])
disk_path = newest("iostat_dxct_*.log", [])
top = TopReader()
disk = DiskReader()
consume(top_path, top)
consume(disk_path, disk)
sys.stdout.write(json.dumps({
    "cpu_file": os.path.basename(top_path) if top_path else "",
    "disk_file": os.path.basename(disk_path) if disk_path else "",
    "cpu": top.points,
    "disk": disk.points,
}))
"""

_RELAY_SERIES = """
import sys
from pathlib import Path
import paramiko

cfg = __import__("json").loads(Path("config.json").read_text(encoding="utf-8"))
ip = sys.argv[1]
worker = """ + repr(_TARGET_SERIES) + """
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
timeout = int(cfg.get("timeout_seconds") or 8)
ssh.connect(
    hostname=ip,
    port=int(cfg.get("port") or 22),
    username=str(cfg.get("username") or ""),
    password=str(cfg.get("password") or ""),
    timeout=max(timeout, 8),
    banner_timeout=max(timeout, 8),
    auth_timeout=max(timeout, 8),
    look_for_keys=False,
    allow_agent=False,
)
try:
    _stdin, stdout, stderr = ssh.exec_command("python3 -", timeout=120)
    _stdin.write(worker)
    _stdin.channel.shutdown_write()
    sys.stdout.write(stdout.read().decode("utf-8", "replace"))
    err = stderr.read().decode("utf-8", "replace").strip()
    if err:
        sys.stderr.write(err[:500])
finally:
    ssh.close()
"""

def read_wire_series(ip: str, config: dict) -> dict:
    # author:AI_orion 在目标机上抽样，只把曲线点送回页面
    text = str(ip or "").strip()
    empty = {"error": "", "cpu_file": "", "disk_file": "", "cpu": [], "disk": []}
    try:
        ipaddress.ip_address(text)
    except ValueError:
        empty["error"] = "IP 地址格式不正确"
        return empty
    import paramiko

    ssh = paramiko.SSHClient()
    ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    timeout = max(int(config.get("timeout_seconds") or 8), 8)
    try:
        ssh.connect(
            hostname=RELAY_HOST,
            port=22,
            username=str(config.get("username") or ""),
            password=str(config.get("password") or ""),
            timeout=timeout,
            banner_timeout=timeout,
            auth_timeout=timeout,
            look_for_keys=False,
            allow_agent=False,
        )
        command = f"cd {shell_quote(RELAY_DIR)} && python3 - {shell_quote(text)}"
        stdin, stdout, stderr = ssh.exec_command(command, timeout=150)
        stdin.write(_RELAY_SERIES)
        stdin.channel.shutdown_write()
        raw = stdout.read().decode("utf-8", "replace")
        err = stderr.read().decode("utf-8", "replace").strip()
        line = ""
        for item in raw.splitlines():
            if item.startswith("{"):
                line = item
        if not line:
            empty["error"] = (err or raw or "没有整理出性能曲线")[:500]
            return empty
        data = json.loads(line)
    except Exception as exc:
        empty["error"] = str(exc)[:500]
        return empty
    finally:
        ssh.close()
    data["error"] = ""
    return data
