"""author:AI_orion HTTP 入口。登录门在这里，/api/v1 在 v1，现网页面路径在 compat。"""
from __future__ import annotations

import grpc
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse

from pucaibot.pb.iam.v1 import iam_pb2
from pucaibot.services.has.clients import iam
from pucaibot.services.frs.http import install as install_frs
from pucaibot.services.has.compat import install as install_compat
from pucaibot.services.has.v1 import install as install_v1

app = FastAPI()


@app.exception_handler(HTTPException)
async def http_error(_request, exc: HTTPException):
    if isinstance(exc.detail, dict) and "error" in exc.detail:
        message = exc.detail["error"].get("message") or ""
        return JSONResponse(status_code=exc.status_code, content={**exc.detail, "detail": message})
    message = str(exc.detail)
    return JSONResponse(status_code=exc.status_code, content={"detail": message, "error": {"code": "bad_gateway", "message": message}})


_PUBLIC = {
    "/health", "/login.html", "/login.js", "/favicon.ico", "/favicon.png",
    "/api/version", "/api/status", "/api/auth/login",
    "/api/auth/register", "/api/auth/logout", "/api/auth/me", "/version.js",
}


@app.middleware("http")
async def auth_gate(request: Request, call_next):
    # author:AI_orion 现网页面靠 cookie 进站；/api/v1 仍只认 Authorization
    path = request.url.path
    if path.startswith("/api/v1") or path.startswith("/css/") or path.startswith("/js/") or path == "/ws":
        return await call_next(request)
    if path in _PUBLIC or path.startswith(("/api/auth/", "/api/manuals/preview-assets/")):
        return await call_next(request)
    if not path.startswith("/api/manuals/") and path.endswith((".ico", ".png", ".svg", ".woff2")):
        return await call_next(request)
    header = request.headers.get("authorization", "")
    token = header[7:].strip() if header.startswith("Bearer ") else request.cookies.get("aibot_session", "")
    user = None
    if token and not request.query_params.get("token"):
        try:
            found = iam().Introspect(iam_pb2.TokenRequest(token=token))
            user = {"id": found.id, "username": found.username, "display_name": found.display_name, "role": found.role}
        except grpc.RpcError:
            user = None
    request.state.pucaibot_user = user
    if user is None and (path == "/" or path.endswith(".html") or path.startswith("/api/") or path in {"/chat/stream", "/onsite/chat/stream", "/confirm", "/chat"}):
        accept = request.headers.get("accept") or ""
        if path == "/" or path.endswith(".html") or "text/html" in accept:
            return RedirectResponse("/login.html", status_code=302)
        return JSONResponse({"detail": "请先登录"}, status_code=401)
    return await call_next(request)


@app.get("/health")
def health():
    return {"ok": True}


install_v1(app)
install_compat(app)
install_frs(app)
