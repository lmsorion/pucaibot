from __future__ import annotations

import ipaddress
import json
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import logging

import grpc

from pucaibot.common.errors import conflict, invalid, missing
from pucaibot.common.rpc import guard, setup_logging, user_from_context
from pucaibot.pb.puc_version.v1 import puc_version_pb2, puc_version_pb2_grpc
from pucaibot.services.puc_version import repo
from pucaibot.services.puc_version.ssh_scan import LAB_SSH, collect_server
from pucaibot.services.puc_version.sweeper import release_stale

_CHINA = timezone(timedelta(hours=8))
# author:AI_orion 同时查的台数。再多会把中转机的 SSH 打满
_SCAN_WORKERS = 6


def _json(obj):
    return puc_version_pb2.Json(payload=json.dumps(obj, ensure_ascii=False, default=str))


def _ssh_view(row: dict) -> dict:
    return {
        "username": row.get("username", ""),
        "password_set": bool(row.get("password")),
        "port": row.get("port", 22),
        "timeout_seconds": row.get("timeout_seconds", 15),
        "remote_package_root": row.get("remote_package_root", ""),
        "puc_dir_regex": row.get("puc_dir_regex", ""),
    }


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _ipv4(value: str) -> str:
    text = str(value or "").strip()
    try:
        parsed = ipaddress.ip_address(text)
    except ValueError as exc:
        raise invalid("IP 地址格式不正确") from exc
    if parsed.version != 4:
        raise invalid("IP 地址格式不正确")
    return str(parsed)


def _servers() -> list[dict]:
    return repo.list_servers()


def _ssh() -> dict:
    # Stored settings override deployment environment defaults.
    stored = repo.get_ssh()
    cfg = dict(LAB_SSH)
    if str(stored.get("username") or "").strip():
        cfg["username"] = str(stored["username"]).strip()
    if str(stored.get("password") or "").strip():
        cfg["password"] = str(stored["password"])
    if stored.get("port"):
        cfg["port"] = int(stored["port"])
    if stored.get("timeout_seconds"):
        cfg["timeout_seconds"] = int(stored["timeout_seconds"])
    if str(stored.get("remote_package_root") or "").strip():
        cfg["remote_package_root"] = str(stored["remote_package_root"]).strip()
    if str(stored.get("puc_dir_regex") or "").strip():
        cfg["puc_dir_regex"] = str(stored["puc_dir_regex"]).strip()
    return cfg


def _hide_expired(row: dict) -> dict:
    item = dict(row)
    expires = str(item.get("expires_at") or "")[:10]
    today = datetime.now(_CHINA).strftime("%Y-%m-%d")
    if expires and expires < today:
        item["description"] = ""
        item["owner"] = ""
        item["phone"] = ""
    return item


def _with_server_fields(results: list[dict]) -> list[dict]:
    meta = {str(row.get("ip") or ""): row for row in _servers()}
    merged = []
    for row in results:
        item = dict(row)
        server = meta.get(str(item.get("ip") or ""), {})
        item["description"] = server.get("description") or ""
        item["owner"] = server.get("owner") or ""
        item["phone"] = server.get("phone") or ""
        item["expires_at"] = server.get("expires_at") or ""
        merged.append(_hide_expired(item))
    return merged


def _save_one(row: dict) -> None:
    latest = repo.get_scan("latest")
    now = _now()
    if latest and latest.get("id"):
        scan_id = latest["id"]
        if latest.get("status") != "running":
            repo.update_scan(scan_id, {"status": "completed", "finished_at": now, "message": ""})
    else:
        scan_id = uuid.uuid4().hex
        repo.insert_scan(
            {
                "id": scan_id,
                "scope": "single",
                "status": "completed",
                "started_at": now,
                "finished_at": now,
                "message": "",
            }
        )
    stored = dict(row)
    stored["scan_id"] = scan_id
    repo.upsert_result(stored)


def _push(user_id: str, payload: dict) -> None:
    # author:AI_orion 结果由 wsas 推给页面，has 不用再轮询这条慢查询
    if not user_id:
        return
    try:
        from pucaibot.common.rpc import channel
        from pucaibot.pb.wsas.v1 import wsas_pb2, wsas_pb2_grpc

        wsas_pb2_grpc.WsasStub(channel("wsas")).Publish(
            wsas_pb2.PublishRequest(
                user_id=user_id,
                type="puc-version.scan",
                payload_json=json.dumps(payload, ensure_ascii=False, default=str),
            ),
            timeout=1,
        )
    except Exception as exc:
        setup_logging()
        logging.getLogger("pucaibot.puc_version").warning("scan push skipped: %s", type(exc).__name__)


def _emit(
    user_id: str,
    status: str,
    row: dict | None,
    scan: dict | None,
    message: str = "",
    done: int = 0,
    total: int = 0,
) -> None:
    found = scan or {}
    results = _with_server_fields([row]) if row else []
    payload = {
        "status": status,
        "scan_id": found.get("id") or "",
        "started_at": found.get("started_at") or "",
        "finished_at": found.get("finished_at") or "",
        "message": message or found.get("message") or "",
        "result": results[0] if results else None,
    }
    if total:
        payload["done"] = done
        payload["total"] = total
    _push(user_id, payload)


def _scan_added(ip: str, settings: dict, user_id: str) -> None:
    # author:AI_orion 添加接口先返回，SSH 放后台，页面靠推送更新这一行
    try:
        row = collect_server(ip, settings)
    except Exception as exc:
        row = {
            "ip": ip,
            "version": "",
            "product_type": "",
            "puc_dir": "",
            "version_file": "",
            "status": "ERROR",
            "error": str(exc),
        }
    _save_one(row)
    scan = repo.get_scan("latest") or {}
    _emit(user_id, scan.get("status") or "completed", row, scan)


def begin_full_scan(user_id: str) -> dict:
    # author:AI_orion 手动刷新和定时任务共用这一条，结果都写入数据库
    latest = release_stale(repo.get_scan("latest"))
    if latest and latest.get("status") == "running":
        raise conflict("正在刷新版本，请稍后")
    ips = [str(item.get("ip") or "") for item in _servers() if item.get("ip")]
    if not ips:
        raise invalid("请先添加服务器")
    settings = _ssh()
    if not str(settings.get("username") or "").strip():
        raise invalid("请先配置 SSH 用户名")
    scan_id = uuid.uuid4().hex
    repo.insert_scan(
        {
            "id": scan_id,
            "scope": "full",
            "status": "running",
            "started_at": _now(),
            "finished_at": "",
            "message": "",
        }
    )
    threading.Thread(
        target=_scan_many, args=(scan_id, ips, settings, user_id), name="puc-version-scan", daemon=True
    ).start()
    return {"scan_id": scan_id, "status": "running", "total": len(ips)}


def _scan_many(scan_id: str, ips: list[str], settings: dict, user_id: str) -> None:
    # author:AI_orion 多台一起查。一台超时只占一个名额，不再把后面的全部堵住
    message = ""
    total = len(ips)
    done = 0
    lock = threading.Lock()

    def one(ip: str) -> None:
        nonlocal done
        try:
            row = collect_server(ip, settings)
        except Exception as exc:
            row = {
                "ip": ip,
                "version": "",
                "product_type": "",
                "puc_dir": "",
                "version_file": "",
                "status": "ERROR",
                "error": str(exc)[:500],
            }
        row["scan_id"] = scan_id
        repo.upsert_result(row)
        with lock:
            done += 1
            current = done
        scan = repo.get_scan(scan_id) or {"id": scan_id, "status": "running"}
        _emit(user_id, "running", row, scan, done=current, total=total)

    try:
        workers = total if total < _SCAN_WORKERS else _SCAN_WORKERS
        if workers < 1:
            workers = 1
        with ThreadPoolExecutor(max_workers=workers) as pool:
            list(pool.map(one, ips))
    except Exception as exc:
        message = str(exc)
    finished = repo.update_scan(scan_id, {"status": "completed", "finished_at": _now(), "message": message})
    _emit(user_id, "completed", None, finished if isinstance(finished, dict) else {"id": scan_id}, message)


class PucVersionServicer(puc_version_pb2_grpc.PucVersionServicer):
    def ListServers(self, request, context):
        return guard(context, lambda: _json({"items": _servers()}))

    def AddServer(self, request, context):
        def run():
            body = json.loads(request.payload or "{}")
            ip = _ipv4(body.get("ip"))
            row = {
                "ip": ip,
                "description": str(body.get("description") or ""),
                "owner": str(body.get("owner") or ""),
                "phone": str(body.get("phone") or ""),
                "expires_at": body.get("expires_at") or "",
            }
            existing = next((item for item in _servers() if item.get("ip") == ip), None)
            if existing:
                # author:AI_orion 已有地址只改说明，不再单独扫这一台
                kept = dict(existing)
                kept.update(row)
                repo.upsert_server(kept)
                return _json({"created": False, "scanning": False, "item": kept, "result": None})
            repo.upsert_server(row)
            settings = _ssh()
            user_id = str(user_from_context(context).get("id") or "")
            threading.Thread(
                target=_scan_added, args=(ip, settings, user_id), name="puc-version-add", daemon=True
            ).start()
            return _json({"created": True, "scanning": True, "item": row, "result": None})
        return guard(context, run)

    def UpdateServer(self, request, context):
        def run():
            body = json.loads(request.payload or "{}")
            repo.upsert_server(body)
            return _json({"item": body})
        return guard(context, run)

    def DeleteServer(self, request, context):
        return guard(context, lambda: _json(repo.delete_server(request.ip)))

    def GetSsh(self, request, context):
        return guard(context, lambda: _json(_ssh_view(repo.get_ssh())))

    def PutSsh(self, request, context):
        def run():
            body = json.loads(request.payload or "{}")
            current = repo.get_ssh()
            if not body.get("password") and not body.get("clear_password"):
                body["password"] = current.get("password", "")
            if body.get("clear_password"):
                body["password"] = ""
            body.pop("clear_password", None)
            saved = repo.put_ssh(body)
            return _json(_ssh_view(saved))
        return guard(context, run)

    def StartScan(self, request, context):
        def run():
            user_id = str(user_from_context(context).get("id") or "")
            return _json(begin_full_scan(user_id))
        return guard(context, run)

    def GetScan(self, request, context):
        def run():
            scan = release_stale(repo.get_scan(request.id or "latest"))
            if not scan:
                raise missing("没有扫描")
            results = repo.list_results(scan["id"])
            return _json({**scan, "results": _with_server_fields(results)})
        return guard(context, run)


def register(server: grpc.Server) -> None:
    puc_version_pb2_grpc.add_PucVersionServicer_to_server(PucVersionServicer(), server)
