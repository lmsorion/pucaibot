"""author:AI_orion /api/v1 版本巡检的服务器、SSH 和扫描。"""
from __future__ import annotations

from fastapi import APIRouter, Request

from pucaibot.pb.common.v1 import common_pb2
from pucaibot.pb.puc_version.v1 import puc_version_pb2
from pucaibot.services.has.clients import _body, _call, _user, versions

router = APIRouter(prefix="/api/v1/versions")


@router.get("/servers")
async def list_servers(request: Request):
    user = await _user(request)
    return _body(_call(versions().ListServers, common_pb2.Empty(), user))


@router.post("/servers")
async def add_server(request: Request):
    user = await _user(request)
    return _body(_call(versions().AddServer, puc_version_pb2.Json(payload=(await request.body()).decode()), user))


@router.get("/ssh")
async def get_ssh(request: Request):
    user = await _user(request)
    return _body(_call(versions().GetSsh, common_pb2.Empty(), user))


@router.post("/scans")
async def start_scan(request: Request):
    user = await _user(request)
    return _body(_call(versions().StartScan, common_pb2.Empty(), user))
