"""author:AI_orion 探活单独进程。业务线程堵住时，K8s 仍能打到这个端口。"""
from __future__ import annotations

import os
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(os.environ.get("HEALTH_PORT") or "19090")
_STARTED = False


def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.restype = ctypes.c_void_p
        kernel32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        handle = kernel32.OpenProcess(0x1000, False, pid)
        if not handle:
            return False
        kernel32.CloseHandle(handle)
        return True
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def probe_status() -> int:
    # author:AI_orion 只看业务进程还在不在，不进业务端口，所以慢请求不会让探针超时
    raw = os.environ.get("HEALTH_PARENT") or "0"
    try:
        parent = int(raw)
    except ValueError:
        parent = 0
    if parent and not pid_alive(parent):
        return 503
    return 200


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path != "/health":
            self.send_response(404)
            self.end_headers()
            return
        status = probe_status()
        body = b'{"ok":true}' if status == 200 else b'{"ok":false}'
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        return


def main() -> None:
    ThreadingHTTPServer(("0.0.0.0", PORT), _Handler).serve_forever()


def start() -> None:
    global _STARTED
    if _STARTED or os.environ.get("HEALTHD") == "1":
        return
    _STARTED = True
    env = os.environ.copy()
    env["HEALTHD"] = "1"
    env["HEALTH_PARENT"] = str(os.getpid())
    try:
        subprocess.Popen(
            [sys.executable, "-m", "pucaibot.common.healthd"],
            env=env,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
        )
    except Exception as exc:
        sys.stderr.write("healthd did not start: %s\n" % exc)


if __name__ == "__main__":
    main()
