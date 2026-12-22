"""author:AI_orion /api/v1 模拟工具目录和启动会话。"""
from __future__ import annotations

from fastapi import APIRouter, Request

from pucaibot.pb.common.v1 import common_pb2
from pucaibot.pb.sim_control.v1 import sim_control_pb2
from pucaibot.services.has.clients import _body, _call, _user, sims

router = APIRouter(prefix="/api/v1/sim")


@router.get("/tools")
async def sim_tools(request: Request):
    user = await _user(request)
    return _body(_call(sims().ListTools, common_pb2.Empty(), user))


@router.post("/sessions")
async def sim_start(request: Request):
    user = await _user(request)
    body = await request.json()
    return _body(_call(sims().StartSession, sim_control_pb2.StartSessionRequest(tool_id=body.get("tool_id", "")), user))
