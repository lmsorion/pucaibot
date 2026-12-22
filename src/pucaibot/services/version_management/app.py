"""author:AI_orion 独立版本管理 HTTP 服务，不把业务逻辑放入 HAS。"""
from __future__ import annotations

from asyncio import gather
from datetime import datetime
import json
from urllib.parse import quote
from zoneinfo import ZoneInfo

import grpc
from fastapi import APIRouter, FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool

from pucaibot.common.errors import AppError, HTTP_STATUS
from pucaibot.common.rpc import channel
from pucaibot.pb.iam.v1 import iam_pb2, iam_pb2_grpc
from pucaibot.services.authorization import catalog as authorization
from pucaibot.services.onsite.export import write_xlsx
from pucaibot.services.version_management import build_guides, jenkins_catalog, projects, repo, server_branches

app = FastAPI()
router = APIRouter(prefix="/api/version-management")


@app.exception_handler(HTTPException)
async def http_error(_request: Request, exc: HTTPException):
    return JSONResponse(status_code=exc.status_code, content={"detail": str(exc.detail)})


async def _user(request: Request) -> dict:
    if request.query_params.get("token"):
        raise HTTPException(401, "不接受查询参数令牌")
    header = request.headers.get("authorization", "")
    token = header[7:].strip() if header.startswith("Bearer ") else request.cookies.get("aibot_session", "")
    if not token:
        raise HTTPException(401, "请先登录")
    try:
        found = await run_in_threadpool(iam_pb2_grpc.IamStub(channel("iam")).Introspect, iam_pb2.TokenRequest(token=token))
    except grpc.RpcError as exc:
        raise HTTPException(401, "登录已失效") from exc
    return {"id": found.id, "username": found.username, "display_name": found.display_name, "role": found.role}


async def _run(operation, *args, **kwargs):
    try:
        return await run_in_threadpool(operation, *args, **kwargs)
    except AppError as exc:
        raise HTTPException(HTTP_STATUS.get(exc.name, 502), exc.message) from exc


async def _json(request: Request) -> dict:
    try:
        body = await request.json()
    except (ValueError, json.JSONDecodeError) as exc:
        raise HTTPException(400, "请求格式无效") from exc
    if not isinstance(body, dict):
        raise HTTPException(400, "请求格式无效")
    return body


def _json_param(value: str | None, label: str, expected_type: type):
    if value is None:
        return None
    try:
        parsed = json.loads(value)
    except (ValueError, RecursionError) as exc:
        raise HTTPException(400, f"{label}格式无效") from exc
    if not isinstance(parsed, expected_type):
        raise HTTPException(400, f"{label}格式无效")
    return parsed


@app.get("/health")
def health():
    return {"ok": True, "service": "version-management-server"}


@router.get("")
async def catalog(
    request: Request, version: str = "", page: int = 1, page_size: int = 20,
    filters: str | None = None, sort: str | None = None, year: str | None = None, month: str | None = None,
):
    user = await _user(request)
    filters_value = _json_param(filters, "筛选", dict)
    sort_value = _json_param(sort, "排序", list)
    result, permissions = await gather(
        _run(
            repo.list_versions_page, version, page, page_size,
            filters=filters_value, sort=sort_value, year=year, month=month,
        ),
        _run(authorization.display_permissions, user),
    )
    return {"versions": result.pop("items"), **result, "can_create": authorization.VERSION_MANAGEMENT_CREATE in permissions}


@router.get("/options")
async def version_options(request: Request, branch_id: str = ""):
    await _user(request)
    if branch_id:
        return {"versions": await _run(projects.version_options, branch_id)}
    return {"versions": await _run(repo.list_version_options)}


@router.get("/branches")
async def branches(request: Request):
    user = await _user(request)
    items, permissions = await gather(
        _run(projects.list_branches), _run(authorization.display_permissions, user),
    )
    return {
        "items": items,
        "can_create_branch": authorization.VERSION_BRANCH_CREATE in permissions,
        "can_create_project": authorization.VERSION_PROJECT_CREATE in permissions,
    }


@router.post("/branches", status_code=201)
async def create_branch(request: Request):
    user = await _user(request)
    await _run(authorization.require_permission, user, authorization.VERSION_BRANCH_CREATE)
    body = await _json(request)
    return await _run(projects.create_branch, body.get("name"), user["id"])


@router.get("/projects")
async def project_catalog(
    request: Request, branch_id: str, q: str = "", page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
):
    await _user(request)
    return await _run(projects.list_projects, branch_id, q, page, page_size)


@router.post("/projects", status_code=201)
async def create_project(request: Request):
    user = await _user(request)
    await _run(authorization.require_permission, user, authorization.VERSION_PROJECT_CREATE)
    body = await _json(request)
    return await _run(projects.create_project, body.get("branch_id"), body.get("name"), user["id"])


@router.post("/export")
async def export(request: Request):
    await _user(request)
    body = await _json(request)
    columns, items = await _run(
        repo.versions_for_export, body.get("columns"), str(body.get("version") or ""),
        filters=body.get("filters"), sort=body.get("sort"), year=body.get("year"), month=body.get("month"),
    )
    keys = [key for key, _ in columns]
    headers = ["序号", "发布时间", "版本名"] + [label for _, label in columns]
    rows = [[str(index), item["release_date"], item["name"]] + [str(item["attributes"].get(key) or "") for key in keys] for index, item in enumerate(items, 1)]
    blob = await _run(write_xlsx, headers, rows, "版本管理")
    filename = "版本管理-" + datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y%m%d-%H%M%S") + ".xlsx"
    return Response(blob, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"})


@router.get("/build-guides")
async def list_build_guides(request: Request, q: str = "", branch: str = ""):
    user = await _user(request)
    items, permissions = await gather(
        _run(build_guides.list_guides, q, branch=branch),
        _run(authorization.display_permissions, user),
    )
    return {"items": items, "can_manage": authorization.VERSION_BUILD_GUIDES_MANAGE in permissions}


@router.post("/build-guides", status_code=201)
async def create_build_guide(request: Request):
    user = await _user(request)
    await _run(authorization.require_permission, user, authorization.VERSION_BUILD_GUIDES_MANAGE)
    return await _run(build_guides.create_guide, await _json(request), user["id"])


@router.get("/build-guides/branch-options")
async def list_server_branch_options(request: Request, refresh: bool = False):
    user = await _user(request)
    await _run(authorization.require_permission, user, authorization.VERSION_BUILD_GUIDES_MANAGE)
    return await _run(server_branches.options, refresh=refresh)


@router.get("/build-guides/jenkins")
async def list_build_jenkins_jobs(request: Request, path: str = ""):
    user = await _user(request)
    await _run(authorization.require_permission, user, authorization.VERSION_BUILD_GUIDES_MANAGE)
    return await _run(jenkins_catalog.list_jobs, path)


@router.put("/build-guides/{guide_id}")
async def update_build_guide(guide_id: str, request: Request):
    user = await _user(request)
    await _run(authorization.require_permission, user, authorization.VERSION_BUILD_GUIDES_MANAGE)
    return await _run(build_guides.update_guide, guide_id, await _json(request), user["id"])


@router.delete("/build-guides/{guide_id}", status_code=204)
async def delete_build_guide(guide_id: str, request: Request):
    user = await _user(request)
    await _run(authorization.require_permission, user, authorization.VERSION_BUILD_GUIDES_MANAGE)
    await _run(build_guides.delete_guide, guide_id)


@router.get("/{version_id}")
async def detail(version_id: str, request: Request):
    await _user(request)
    return await _run(repo.get_version, version_id)


@router.post("", status_code=201)
async def create(request: Request):
    user = await _user(request)
    await _run(authorization.require_permission, user, authorization.VERSION_MANAGEMENT_CREATE)
    return await _run(repo.create_version, await _json(request), user["id"])


@router.put("/{version_id}")
async def update(version_id: str, request: Request):
    await _user(request)
    return await _run(repo.update_version, version_id, await _json(request))


@router.delete("/{version_id}", status_code=204)
async def delete(version_id: str, request: Request):
    await _user(request)
    await _run(repo.delete_version, version_id)


@router.post("/fields", status_code=201)
async def create_field(request: Request):
    await _user(request)
    body = await _json(request)
    return await _run(repo.create_field, body.get("key"), body.get("label"))


@router.delete("/fields/{key}", status_code=204)
async def delete_field(key: str, request: Request):
    await _user(request)
    await _run(repo.delete_field, key)


app.include_router(router)
