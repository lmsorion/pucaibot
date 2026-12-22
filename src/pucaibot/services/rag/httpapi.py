"""author:AI_orion 给 agent 的预处理 HTTP。健康检查仍走 19090，这里只提供采样。"""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from pucaibot.common.errors import AppError, HTTP_STATUS


class _Handler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        path = self.path.split("?", 1)[0]
        if path != "/preprocess/sample":
            self._send(404, {"message": "不存在"})
            return
        length = int(self.headers.get("Content-Length") or "0")
        raw = self.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(raw.decode("utf-8") or "{}")
            if not isinstance(body, dict):
                raise ValueError("body")
            from pucaibot.services.rag.preprocess import sample_request

            self._send(200, sample_request(body))
        except AppError as exc:
            self._send(HTTP_STATUS.get(exc.name, 502), {"message": exc.message, "code": exc.name})
        except Exception as exc:
            self._send(500, {"message": str(exc)[:300]})

    def log_message(self, fmt: str, *args) -> None:
        return

    def _send(self, status: int, payload: dict) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def serve_http(port: int) -> None:
    server = ThreadingHTTPServer(("0.0.0.0", port), _Handler)
    threading.Thread(target=server.serve_forever, name="rag-http", daemon=True).start()
