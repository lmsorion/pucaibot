"""author:AI_orion 管理员读取权限目录、修改用户授权并查阅审计记录。"""
from __future__ import annotations

import unicodedata
from concurrent.futures import ThreadPoolExecutor

import grpc
from fastapi import APIRouter, HTTPException, Query, Request
from starlette.concurrency import run_in_threadpool

from pucaibot.common.dc import exec_op
from pucaibot.common.errors import AppError, HTTP_STATUS, invalid, missing
from pucaibot.services.authorization import catalog, repo
from pucaibot.services.has.clients import _http, _user

router = APIRouter(prefix="/api/authorization")
_DEFAULT_PAGE_SIZE = 20
_MAX_PAGE_SIZE = 100
_DIRECTORY_ID_PREFIX = "directory:"
_RESERVED_ACCOUNTS = {"orion", "smoke"}


async def _run(operation, *args):
    try:
        return await run_in_threadpool(operation, *args)
    except AppError as exc:
        raise HTTPException(HTTP_STATUS.get(exc.name, 502), exc.message) from exc
    except grpc.RpcError as exc:
        _http(exc)


def _list_users(payload: dict | None = None) -> list[dict] | None:
    try:
        return exec_op("iam.users.list", payload or {})
    except grpc.RpcError as exc:
        details = exc.details() or ""
        # author:AI_orion 旧 data-center 转发时会把下游 UNIMPLEMENTED 包成 UNKNOWN。
        legacy_proxy = (
            exc.code() == grpc.StatusCode.UNKNOWN
            and details.startswith("Exception calling application: <_InactiveRpcError of RPC that terminated with:")
            and '\n\tstatus = StatusCode.UNIMPLEMENTED\n\tdetails = "unimplemented|iam.users.list"\n' in details
        )
        if exc.code() != grpc.StatusCode.UNIMPLEMENTED and not legacy_proxy:
            raise
        return None


def _public_user(row: dict) -> dict:
    return {
        "id": row["id"], "username": row["username"],
        "display_name": row.get("display_name") or row["username"], "role": row["role"],
    }


def _lookup_user(username: str) -> dict | None:
    row = exec_op("iam.users.get_by_username", {"username": username})
    if row and row["username"] == username and row["role"] in {"user", "admin"}:
        return _public_user(row)
    return None


def _search_key(value: str) -> str:
    return unicodedata.normalize("NFKC", value).casefold()


def _directory_account(username: str, display_name: str, keys=(), *, can_pregrant: bool = False) -> dict:
    return {
        "id": _DIRECTORY_ID_PREFIX + username, "username": username, "display_name": display_name,
        "role": "user", "permissions": sorted(keys), "directory_only": True,
        "can_pregrant": can_pregrant, "login_status": "never", "user_attribute": "普通用户",
    }


def _can_pregrant(username: str) -> bool:
    return bool(username) and username == username.strip() and username.casefold() not in _RESERVED_ACCOUNTS


def _active_usernames() -> list[str]:
    try:
        result = exec_op("redis.scan", {"prefix": "iam-"}) or {}
    except grpc.RpcError:
        return []
    return [key[4:] for key in result.get("keys", []) if key.startswith("iam-") and len(key) > 4]


def _directory(actor: dict, term: str, page: int = 1, page_size: int = _DEFAULT_PAGE_SIZE):
    if len(term) > 200 or any(ord(char) < 32 or ord(char) == 127 for char in term):
        raise invalid("工号或账号无效")
    with ThreadPoolExecutor(max_workers=3) as pool:
        users_task = pool.submit(_list_users)
        presence_task = pool.submit(_active_usernames)
        snapshot_task = pool.submit(repo.directory_snapshot)
        users = users_task.result()
        active_usernames = set(presence_task.result())
        snapshot = snapshot_task.result()
    exact_lookup = users is None
    known = {actor["username"]: _public_user(actor)}
    for user in users or []:
        known[user["username"]] = _public_user(user)

    if exact_lookup:
        usernames = set(active_usernames)
        if term:
            usernames.add(term)
        with ThreadPoolExecutor(max_workers=8) as pool:
            resolved = list(pool.map(_lookup_user, sorted(usernames - known.keys())))
        for user in resolved:
            if user and user["id"] == user["username"]:
                known[user["username"]] = user

    grants = snapshot["grants"]
    alternate_ids = snapshot["alternate_ids"] | {
        entry["username"] for entry in [*snapshot["remembered"], *snapshot["previously"]]
        if entry["id"] != entry["username"]
    }
    base_accounts = {user["id"]: user for user in known.values()}
    for user in snapshot["previously"]:
        if grants.get(user["id"], set()):
            base_accounts.setdefault(user["id"], {**user, "revoke_only": True})
    accounts = {
        account["username"]: {
            **account,
            "permissions": catalog._effective_account(account, grants.get(account["id"], set())),
        }
        for account in base_accounts.values()
        if account["username"] not in known or account["id"] == known[account["username"]]["id"]
    }
    aliases: dict[str, set[str]] = {}
    # author:AI_orion 当前目录的工号可以预授权，历史登录快照只用于搜索和身份核对。
    for person in snapshot["remembered"]:
        username = person["username"]
        aliases.setdefault(username, set()).add(_search_key(person["display_name"]))
        accounts.setdefault(username, _directory_account(username, person["display_name"]))
    for person in snapshot["directory"]:
        username = person["username"]
        aliases.setdefault(username, set()).add(_search_key(person["display_name"]))
        if username in known:
            continue
        if username in alternate_ids or not _can_pregrant(username):
            accounts.setdefault(username, _directory_account(username, person["display_name"]))
            continue
        keys = catalog._effective_account({"role": "user"}, grants.get(username, set()))
        accounts[username] = _directory_account(username, person["display_name"], keys, can_pregrant=True)

    needle = _search_key(term)
    matches = [
        account for account in accounts.values()
        if needle in _search_key(account["username"]) or needle in _search_key(account["display_name"])
        or any(needle in alias for alias in aliases.get(account["username"], ()))
    ]
    matches.sort(key=lambda user: (_search_key(user["username"]) != needle, _search_key(user["username"]), user["username"], user["id"]))
    for account in matches:
        account["login_status"] = "never" if account.get("directory_only") else ("online" if account["username"] in active_usernames else "offline")
        account["user_attribute"] = "超级管理员" if account.get("role") == "admin" else "普通用户"
    last_page = max(1, (len(matches) + page_size - 1) // page_size)
    page = min(page, last_page)
    start = (page - 1) * page_size
    visible = matches[start:start + page_size]
    if exact_lookup:
        candidates = []
        for index, user in enumerate(visible):
            username = user["username"]
            if username in known or username in usernames:
                continue
            candidates.append((index, username))
        with ThreadPoolExecutor(max_workers=8) as pool:
            resolved = list(pool.map(_lookup_user, [username for _, username in candidates]))
        for (index, username), current in zip(candidates, resolved):
            if current and current["id"] == username:
                visible[index] = {
                    **current,
                    "permissions": catalog._effective_account(current, grants.get(current["id"], set())),
                    "login_status": "online" if username in active_usernames else "offline",
                    "user_attribute": "超级管理员" if current.get("role") == "admin" else "普通用户",
                }
    return {
        "permissions": catalog.definitions(),
        "users": visible,
        "matches": visible if needle else [],
        "audit": snapshot["audit"],
        "directory_exact_lookup": exact_lookup,
        "pagination": {"page": page, "page_size": page_size, "total": len(matches)},
    }


def _replace_from_directory(actor: dict, username: str, permissions: list[str]) -> dict | None:
    if not _can_pregrant(username):
        return None
    person = repo.directory_user(username)
    if person is None:
        return None
    result = catalog.replace_permissions(actor, person, permissions, pregrant=True)
    result["user"] = _directory_account(
        username, person["display_name"], result["user"]["permissions"], can_pregrant=True,
    )
    return result


def _replace(actor: dict, user_id: str, permissions: list[str]) -> dict:
    if user_id.startswith(_DIRECTORY_ID_PREFIX):
        username = user_id.removeprefix(_DIRECTORY_ID_PREFIX)
        if not _can_pregrant(username):
            raise missing("账号不在当前人员目录中")
        user = _lookup_user(username)
        if user:
            return catalog.replace_permissions(actor, user, permissions)
        result = _replace_from_directory(actor, username, permissions)
        if result is None:
            raise missing("未能在当前人员目录中确认该账号")
        return result

    users = _list_users({"id": user_id})
    if users is None:
        user = _lookup_user(user_id)
        users = [user] if user and user["id"] == user_id else []
    revoke_only = not users
    if revoke_only:
        result = _replace_from_directory(actor, user_id, permissions)
        if result is not None:
            return result
        users = repo.previously_granted_accounts(user_id)
    if not users:
        raise missing("未能在当前人员目录中确认该账号")
    return catalog.replace_permissions(actor, users[0], permissions, revoke_only=revoke_only)


@router.get("")
async def directory(
    request: Request, username: str = "", page: int = Query(1, ge=1),
    page_size: int = Query(_DEFAULT_PAGE_SIZE, ge=1, le=_MAX_PAGE_SIZE),
):
    actor = await _user(request)
    await _run(catalog.require_permission, actor, catalog.AUTHORIZATION_MANAGE)
    return await _run(_directory, actor, username.strip(), page, page_size)


@router.put("/users/{user_id}")
async def replace(user_id: str, request: Request):
    actor = await _user(request)
    await _run(catalog.require_permission, actor, catalog.AUTHORIZATION_MANAGE)
    try:
        payload = await request.json()
    except ValueError as exc:
        raise HTTPException(400, "请提交权限列表") from exc
    if not isinstance(payload, dict) or set(payload) != {"permissions"}:
        raise HTTPException(400, "请仅提交权限列表")
    return await _run(_replace, actor, user_id, payload["permissions"])
