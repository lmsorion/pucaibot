"""author:AI_orion 现网页面的登录、心跳和改密。"""
from __future__ import annotations

import grpc
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from pucaibot.common.errors import AppError
from pucaibot.pb.iam.v1 import iam_pb2
from pucaibot.services.authorization.catalog import effective_permissions
from pucaibot.services.has.account_directory import remember_account
from pucaibot.services.has.clients import _http, _user, iam
from pucaibot.services.has.v1.auth import password as change_password

router = APIRouter()


def _public(user: dict | None) -> dict | None:
    if not user:
        return None
    return {
        "id": user.get("id"),
        "username": user.get("username"),
        "display_name": user.get("display_name") or user.get("username"),
        "role": user.get("role"),
        "is_admin": user.get("role") == "admin",
    }


def _detail(exc) -> JSONResponse:
    detail = exc.detail
    if isinstance(detail, dict):
        message = (detail.get("error") or {}).get("message") or str(detail)
    else:
        message = str(detail)
    return JSONResponse({"detail": message}, status_code=exc.status_code)


@router.post("/api/auth/login")
async def legacy_login(request: Request):
    body = await request.json()
    try:
        result = iam().Login(iam_pb2.LoginRequest(username=body.get("username", ""), password=body.get("password", "")))
    except grpc.RpcError as exc:
        try:
            _http(exc)
        except HTTPException as http_exc:
            return _detail(http_exc)
    user = _public({"id": result.user.id, "username": result.user.username, "display_name": result.user.display_name, "role": result.user.role})
    await remember_account(user)
    response = JSONResponse({"ok": True, "user": user, "auth_source": result.auth_source})
    response.set_cookie("aibot_session", result.token, httponly=True, samesite="lax", max_age=14 * 24 * 3600, path="/")
    return response


@router.post("/api/auth/logout")
async def legacy_logout(request: Request):
    header = request.headers.get("authorization", "")
    token = header[7:].strip() if header.startswith("Bearer ") else request.cookies.get("aibot_session", "")
    if token:
        try:
            found = iam().Introspect(iam_pb2.TokenRequest(token=token))
            from pucaibot.services.has.sim_release import release_user_sessions

            release_user_sessions(
                {
                    "id": found.id,
                    "username": found.username,
                    "display_name": found.display_name,
                    "role": found.role,
                }
            )
        except Exception:
            pass
        try:
            iam().Logout(iam_pb2.TokenRequest(token=token))
        except Exception:
            pass
    response = JSONResponse({"ok": True})
    response.delete_cookie("aibot_session", path="/")
    return response


@router.post("/api/auth/heartbeat")
async def legacy_auth_beat(request: Request):
    # author:AI_orion 页面开着就续上登录；令牌失效时让前端回登录页
    header = request.headers.get("authorization", "")
    token = header[7:].strip() if header.startswith("Bearer ") else request.cookies.get("aibot_session", "")
    if not token:
        return JSONResponse({"detail": "未登录"}, status_code=401)
    try:
        result = iam().Heartbeat(iam_pb2.TokenRequest(token=token))
    except Exception:
        return JSONResponse({"detail": "未登录"}, status_code=401)
    return {"ok": True, "next_heartbeat_seconds": result.next_heartbeat_seconds}


@router.get("/api/auth/gate")
async def legacy_gate(request: Request):
    # author:AI_orion 给网页入口用：没有有效会话时返回 401，由前端入口跳到登录页
    try:
        await _user(request)
    except Exception:
        return JSONResponse({"ok": False}, status_code=401)
    return {"ok": True}


@router.get("/api/auth/me")
async def legacy_me(request: Request):
    try:
        user = await _user(request)
    except Exception:
        user = None
    from pucaibot.services.iam.jenkins import settings

    public = _public(user)
    if public:
        await remember_account(user)
        try:
            public["permissions"] = await run_in_threadpool(effective_permissions, user)
        except AppError:
            # author:AI_orion 授权库暂不可用时，已有会话仍可使用普通功能。
            public["permissions"] = []
    return {"ok": True, "auth_enabled": True, "jenkins_login": settings().is_configured, "user": public}


@router.post("/api/auth/register")
async def legacy_register():
    return JSONResponse({"detail": "已关闭本地建号，请用 Jenkins 工号登录"}, status_code=403)


@router.post("/api/auth/change-password")
async def legacy_password(request: Request):
    return await change_password(request)
