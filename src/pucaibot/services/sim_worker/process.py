"""author:AI_orion 按 tool.toml 为每个会话拉起一个工具进程，停止时回收。"""
from __future__ import annotations

import os
import subprocess
import sys
import time
import tomllib
import urllib.error
import urllib.request
from pathlib import Path

from pucaibot.common.errors import invalid, unavailable

_PROCS: dict[str, tuple[subprocess.Popen, object]] = {}


def tools_dir() -> Path:
    return Path(os.environ.get("SIM_TOOLS_DIR", "/opt/sim/tools"))


def _render(command: list, mapping: dict[str, str]) -> list[str]:
    argv: list[str] = []
    for part in command:
        text = str(part)
        if text == "{python}":
            argv.append(sys.executable)
            continue
        for key, value in mapping.items():
            text = text.replace("{" + key + "}", value)
        argv.append(text)
    return argv


def _wait_health(proc: subprocess.Popen, url: str, log_path: Path, timeout: float = 12) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            detail = ""
            try:
                detail = log_path.read_text(encoding="utf-8", errors="replace")[-600:]
            except OSError:
                detail = ""
            raise unavailable(f"模拟进程启动后退出（code={proc.returncode}）{detail}")
        try:
            with urllib.request.urlopen(url, timeout=1) as resp:
                if 200 <= resp.status < 500:
                    return
        except urllib.error.HTTPError as exc:
            if exc.code < 500:
                return
        except (urllib.error.URLError, TimeoutError, OSError):
            time.sleep(0.2)
    proc.terminate()
    raise unavailable("模拟进程健康检查超时")


def spawn(session_id: str, tool_id: str, port: int, public_host: str, access_key: str = "") -> None:
    tool_dir = tools_dir() / tool_id
    manifest_path = tool_dir / "tool.toml"
    if not manifest_path.is_file():
        raise invalid(f"工具 {tool_id} 没有可执行清单")
    raw = tomllib.loads(manifest_path.read_text(encoding="utf-8"))
    command = raw.get("command") or []
    if not command:
        raise invalid(f"工具 {tool_id} 没有启动命令")
    work = Path(os.environ.get("SIM_DATA_DIR", "/tmp/pucaibot-sim")) / session_id
    work.mkdir(parents=True, exist_ok=True)
    mapping = {
        "http": str(port),
        "port": str(port),
        "public_host": public_host,
        "workdir": str(work),
        "tool_dir": str(tool_dir),
    }
    argv = _render(list(command), mapping)
    log_path = work / "tool.log"
    log_file = open(log_path, "ab")
    env = os.environ.copy()
    env["SIM_TOOL_DIR"] = str(tool_dir)
    env["SIM_WORKDIR"] = str(work)
    env["SIM_PUBLIC_HOST"] = public_host
    env["SIM_TOOL_ID"] = tool_id
    env["SIM_SESSION_ID"] = session_id
    env["SIM_TOOL_ACCESS_KEY"] = access_key
    env["SIM_PORT_HTTP"] = str(port)
    try:
        proc = subprocess.Popen(
            argv,
            cwd=str(tool_dir),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=log_file,
            stderr=subprocess.STDOUT,
        )
    except OSError as exc:
        log_file.close()
        raise unavailable(f"无法启动模拟进程：{exc}") from exc
    health = str(raw.get("health_path") or "/health")
    try:
        _wait_health(proc, f"http://127.0.0.1:{port}{health}", log_path)
    except Exception:
        log_file.close()
        raise
    old = _PROCS.get(session_id)
    _PROCS[session_id] = (proc, log_file)
    if old is not None:
        _stop_proc(old)


def stop(session_id: str) -> None:
    pair = _PROCS.pop(session_id, None)
    if pair is not None:
        _stop_proc(pair)


def _stop_proc(pair: tuple[subprocess.Popen, object]) -> None:
    proc, log_file = pair
    try:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
    finally:
        try:
            log_file.close()
        except OSError:
            pass
