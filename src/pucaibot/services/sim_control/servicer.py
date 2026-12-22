from __future__ import annotations

import copy
import json
import secrets
import threading
import time
import uuid
from contextlib import suppress

import grpc

from pucaibot.common.config import env, public_host
from pucaibot.common.dc import exec_op
from pucaibot.common.errors import AppError, conflict, forbidden, missing, unauthorized, unavailable
from pucaibot.common.rpc import channel, guard, split_status, user_from_context
from pucaibot.pb.sim_control.v1 import sim_control_pb2, sim_control_pb2_grpc
from pucaibot.services.authorization import catalog

_start_lock = threading.Lock()


def _tools():
    raw = env("SIM_TOOLS_JSON", "[]")
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return []


def _json(obj):
    return sim_control_pb2.Json(payload=json.dumps(obj, ensure_ascii=False))


def _authenticated_id(user: dict) -> str:
    if not user.get("id"):
        raise unauthorized()
    return user["id"]


def _session_view(row: dict, user: dict) -> dict:
    if row.get("owner_id") == user["id"] or user.get("role") == "admin":
        return {key: value for key, value in row.items() if key != "tool_access_key"}
    return {key: row[key] for key in ("id", "tool_id", "owner_id", "owner_name", "status") if key in row}


def stop_session(session_id: str) -> dict:
    # author:AI_orion 先停进程，再把会话标成已关闭；进程已经没了也照样销账
    try:
        from pucaibot.pb.sim_worker.v1 import sim_worker_pb2, sim_worker_pb2_grpc

        sim_worker_pb2_grpc.SimWorkerStub(channel("sim-worker")).Stop(
            sim_worker_pb2.StopRequest(session_id=session_id)
        )
    except grpc.RpcError:
        pass
    return exec_op("sim.sessions.update", {"id": session_id, "fields": {"status": "stopped"}}) or {}


class SimControlServicer(sim_control_pb2_grpc.SimControlServicer):
    def __init__(self):
        self._tag_snapshot = None
        self._tag_lock = threading.Lock()

    def _load_tag_catalog(self):
        from pucaibot.services.sim_control import tags as live_tags

        if live_tags.available():
            try:
                stored = live_tags.catalog()
            except live_tags.LegacyKnowledgeError:
                pass
            else:
                with self._tag_lock:
                    self._tag_snapshot = copy.deepcopy(stored)
                return stored, "db"
        # author:AI_orion 临时断库或配置挂载异常不能让用户已维护的标签变成默认分类。
        with self._tag_lock:
            if self._tag_snapshot is not None:
                return copy.deepcopy(self._tag_snapshot), "cached"
        raise unavailable("标签库暂时不可用，无法读取已保存的标签，请稍后重试")

    def ListTools(self, request, context):
        items = [
            {
                "id": t["id"], "name": t.get("name", t["id"]),
                "summary": t.get("summary", ""), "tags": [],
                "exclusive": bool(t.get("exclusive", False)),
                "max_per_user": max(1, int(t.get("max_per_user") or 1)),
            }
            for t in _tools()
        ]
        stored, tag_store = guard(context, lambda: self._load_tag_catalog())
        payload = {"items": items, "tag_store": tag_store, "tag_catalog": stored["tags"]}
        for item in items:
            item["tags"] = stored["by_tool"].get(item["id"], [])
        return _json(payload)

    def GetTool(self, request, context):
        def run():
            tool = next((t for t in _tools() if t["id"] == request.id), None)
            if not tool:
                raise missing("工具不存在")
            stored, _tag_store = self._load_tag_catalog()
            return _json({"id": tool["id"], "name": tool.get("name"), "summary": tool.get("summary", ""), "tags": stored["by_tool"].get(tool["id"], []), "documents": []})
        return guard(context, run)

    def ListSessions(self, request, context):
        user = user_from_context(context)
        def run():
            actor_id = _authenticated_id(user)
            try:
                permissions = catalog.effective_permissions(user)
            except AppError as exc:
                if exc.name != "unavailable":
                    raise
                # author:AI_orion 授权库异常时仍显示自己的会话。
                permissions = []
            can_manage = catalog.SIM_SESSIONS_MANAGE in permissions
            owner = "" if can_manage else actor_id
            found = exec_op("sim.sessions.list", {"owner_id": owner} if owner else {}) or {"items": []}
            total = exec_op("sim.sessions.list", {"status": "running"}) if owner else found
            running = [r for r in (total or {"items": []})["items"] if r["status"] == "running"]
            items = [_session_view(row, user) for row in found["items"]]
            # author:AI_orion 公开占用状态供多人页面判断独占，不向普通用户返回他人的入口或访问密钥。
            occupancy = [
                {
                    "tool_id": row.get("tool_id"), "user_id": row.get("owner_id"),
                    "display_name": row.get("owner_name") or row.get("owner_id"),
                    "session_id": row["id"] if not owner or row.get("owner_id") == owner else "",
                }
                for row in running
            ]
            return _json({
                "items": items, "occupancy": occupancy,
                "can_manage_sessions": can_manage,
                "can_manage_tags": catalog.SIM_TAGS_MANAGE in permissions,
                "quota": {
                    "mine": sum(row.get("owner_id") == actor_id for row in running),
                    "mine_limit": 3, "total": len(running), "total_limit": 16,
                },
            })
        return guard(context, run)

    def StartSession(self, request, context):
        user = user_from_context(context)
        def run():
            spec = next((t for t in _tools() if t["id"] == request.tool_id), None)
            if spec is None or spec.get("enabled") is False:
                raise missing("工具不存在")
            mine = exec_op("sim.sessions.list", {"owner_id": user["id"], "status": "running"}) or {"items": []}
            total = exec_op("sim.sessions.list", {"status": "running"}) or {"items": []}
            if len(mine["items"]) >= 3 or len(total["items"]) >= 16:
                raise conflict("超过配额")
            # author:AI_orion 与原站点一致：独占工具全库一路，同一人默认同一种只开一路
            same = [row for row in total["items"] if row.get("tool_id") == request.tool_id]
            if spec.get("exclusive") and same:
                owner = same[0].get("owner_name") or "其他人"
                raise conflict(f"「{spec.get('name') or request.tool_id}」正在被 {owner} 使用，请等待其关闭")
            mine_same = [row for row in same if row.get("owner_id") == user["id"]]
            per_user = max(1, int(spec.get("max_per_user") or 1))
            if len(mine_same) >= per_user:
                raise conflict(f"你已经开启了「{spec.get('name') or request.tool_id}」")
            used = {r["port"] for r in total["items"]}
            port = next((p for p in range(19200, 19300) if p not in used), None)
            if port is None:
                raise conflict("没有空闲端口")
            session_id = uuid.uuid4().hex
            host = public_host()
            access_key = secrets.token_urlsafe(32) if request.tool_id in ("mrpsproxy", "puc_rabbitmq") else ""
            try:
                from pucaibot.pb.sim_worker.v1 import sim_worker_pb2, sim_worker_pb2_grpc

                sim_worker_pb2_grpc.SimWorkerStub(channel("sim-worker")).Spawn(
                    sim_worker_pb2.SpawnRequest(
                        session_id=session_id,
                        tool_id=request.tool_id,
                        port=port,
                        public_host=host,
                    ),
                    metadata=(("x-sim-tool-access", access_key),) if access_key else (),
                )
            except grpc.RpcError as exc:
                _name, message = split_status(exc.details() or "")
                raise unavailable(message or "模拟进程启动失败") from exc
            row = {
                "id": session_id,
                "tool_id": request.tool_id,
                "owner_id": user["id"],
                "owner_name": user.get("display_name") or user.get("username"),
                "status": "running",
                "port": port,
                "public_url": (
                    f"/api/sim/sessions/{session_id}/tool/" if access_key else f"http://{host}:{port}/"
                ),
                "idle_deadline": "",
                "heartbeat_at": int(time.time()),
            }
            try:
                exec_op("sim.sessions.allocate", {**row, "tool_access_key": access_key} if access_key else row)
            except Exception:
                with suppress(grpc.RpcError):
                    sim_worker_pb2_grpc.SimWorkerStub(channel("sim-worker")).Stop(
                        sim_worker_pb2.StopRequest(session_id=session_id)
                    )
                raise
            return _json(row)
        with _start_lock:
            return guard(context, run)

    def Heartbeat(self, request, context):
        user = user_from_context(context)

        def run():
            actor_id = _authenticated_id(user)
            row = exec_op("sim.sessions.get", {"id": request.id})
            if not row or row.get("status") not in ("running", "starting"):
                raise missing("会话不存在或已关闭")
            if row.get("owner_id") != actor_id and not catalog.has_permission(user, catalog.SIM_SESSIONS_MANAGE):
                raise forbidden("只能维持自己的模拟会话心跳")
            now = int(time.time())
            updated = exec_op("sim.sessions.update", {"id": request.id, "fields": {"heartbeat_at": now}}) or row
            return _json(_session_view(updated, user))

        return guard(context, run)

    def StopSession(self, request, context):
        user = user_from_context(context)

        def run():
            actor_id = _authenticated_id(user)
            row = exec_op("sim.sessions.get", {"id": request.id})
            if not row:
                raise missing("会话不存在")
            if row.get("owner_id") != actor_id and not catalog.has_permission(user, catalog.SIM_SESSIONS_MANAGE):
                raise forbidden("只能关闭自己的模拟会话")
            return _json(_session_view(stop_session(request.id), user))
        return guard(context, run)

    def CreateTag(self, request, context):
        user = user_from_context(context)

        def run():
            from pucaibot.services.sim_control import tags as live_tags

            catalog.require_permission(user, catalog.SIM_TAGS_MANAGE)
            body = json.loads(request.payload or "{}")
            return _json({"ok": True, "tag": live_tags.create_tag(body.get("name") or "")})

        return guard(context, run)

    def RenameTag(self, request, context):
        user = user_from_context(context)

        def run():
            from pucaibot.services.sim_control import tags as live_tags

            catalog.require_permission(user, catalog.SIM_TAGS_MANAGE)
            body = json.loads(request.payload or "{}")
            return _json({"ok": True, "tag": live_tags.rename_tag(body.get("id") or "", body.get("name") or "")})

        return guard(context, run)

    def DeleteTag(self, request, context):
        user = user_from_context(context)

        def run():
            from pucaibot.services.sim_control import tags as live_tags

            catalog.require_permission(user, catalog.SIM_TAGS_MANAGE)
            live_tags.delete_tag(request.id)
            return _json({"ok": True, "id": request.id})

        return guard(context, run)

    def SetToolTags(self, request, context):
        user = user_from_context(context)

        def run():
            from pucaibot.services.sim_control import tags as live_tags

            catalog.require_permission(user, catalog.SIM_TAGS_MANAGE)
            body = json.loads(request.payload or "{}")
            tool_id = body.get("tool_id") or ""
            if not any(tool["id"] == tool_id for tool in _tools()):
                raise missing("工具不存在")
            live_tags.set_tool_tags(tool_id, body.get("tag_ids") or [])
            return _json({"ok": True, "tool_id": tool_id})

        return guard(context, run)


def register(server: grpc.Server) -> None:
    sim_control_pb2_grpc.add_SimControlServicer_to_server(SimControlServicer(), server)
