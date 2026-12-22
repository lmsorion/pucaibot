"""author:AI_orion /api/v1 登录、退出、心跳和改密。"""
from __future__ import annotations

import grpc
from fastapi import APIRouter, HTTPException, Request

from pucaibot.pb.common.v1 import common_pb2
from pucaibot.pb.iam.v1 import iam_pb2
from pucaibot.services.has.account_directory import remember_account
from pucaibot.services.has.clients import _call, _http, _token, _user, iam

router = APIRouter(prefix="/api/v1/auth")


@router.post("/login")
async def login(request: Request):
    body = await request.json()
    try:
        result = iam().Login(iam_pb2.LoginRequest(username=body.get("username", ""), password=body.get("password", "")))
    except grpc.RpcError as exc:
        _http(exc)
    user = {"id": result.user.id, "username": result.user.username, "display_name": result.user.display_name, "role": result.user.role}
    await remember_account(user)
    return {
        "ok": True,
        "token": result.token,
        "heartbeat_seconds": result.heartbeat_seconds,
        "ws_path": result.ws_path,
        "auth_source": result.auth_source,
        "user": user,
    }


@router.post("/logout")
async def logout(request: Request):
    # author:AI_orion 先按当前用户停掉他的模拟工具，再作废令牌
    try:
        user = await _user(request)
    except HTTPException:
        user = None
    if user:
        from pucaibot.services.has.sim_release import release_user_sessions

        release_user_sessions(user)
    _call(iam().Logout, iam_pb2.TokenRequest(token=_token(request)))
    return {"ok": True}


@router.post("/heartbeat")
async def heartbeat(request: Request):
    try:
        result = iam().Heartbeat(iam_pb2.TokenRequest(token=_token(request)))
    except grpc.RpcError as exc:
        _http(exc)
    return {"ok": True, "next_heartbeat_seconds": result.next_heartbeat_seconds}


@router.get("/me")
async def me(request: Request):
    user = await _user(request)
    result = _call(iam().GetMe, common_pb2.Empty(), user)
    await remember_account(user)
    return {"ok": True, "user": {"id": result.user.id, "username": result.user.username, "display_name": result.user.display_name, "role": result.user.role}, "ws_connected": result.ws_connected}


@router.post("/password")
async def password(request: Request):
    user = await _user(request)
    body = await request.json()
    _call(
        iam().ChangePassword,
        iam_pb2.ChangePasswordRequest(
            old_password=body.get("old_password", ""),
            new_password=body.get("new_password", ""),
            new_password_confirm=body.get("new_password_confirm", ""),
        ),
        user,
    )
    return {"ok": True}
