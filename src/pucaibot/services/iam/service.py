from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import time
import uuid

from pucaibot.common.config import orion_password, smoke_token
from pucaibot.common.dc import exec_op
from pucaibot.common.errors import forbidden, invalid, unauthorized

HEARTBEAT = 60


def hash_password(password: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 120_000).hex()
    return f"pbkdf2${salt}${digest}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, salt, digest = stored.split("$", 2)
    except ValueError:
        return False
    check = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 120_000).hex()
    return hmac.compare_digest(check, digest)


def token_hash(token: str) -> str:
    random_part = token.split(".", 1)[1]
    return hashlib.sha256(random_part.encode()).hexdigest()


def user_id_of(token: str) -> str:
    if "." not in token:
        raise unauthorized("令牌格式错误")
    return token.split(".", 1)[0]


def _read(user_id: str) -> dict | None:
    return exec_op("redis.hgetall", {"key": f"iam-{user_id}"})


def _write(user_id: str, fields: dict) -> None:
    exec_op("redis.hset", {"key": f"iam-{user_id}", "fields": fields, "ttl": 600})


def ensure_orion() -> None:
    password = orion_password()
    if not password:
        return
    existing = exec_op("iam.users.get_by_username", {"username": "orion"})
    if existing:
        return
    exec_op(
        "iam.users.insert",
        {
            "id": "orion",
            "username": "orion",
            "display_name": "orion",
            "role": "admin",
            "password_hash": hash_password(password),
            "auth_source": "local",
        },
    )


def login(username: str, password: str) -> dict:
    username = username.strip()
    password = password.strip()
    if not username or not password:
        raise invalid("用户名和口令不能为空")
    # author:AI_orion 仅 orion 走本地口令；其余工号用 Jenkins 校验，通过后自动建号
    if username.lower() == "orion":
        row = exec_op("iam.users.get_by_username", {"username": "orion"})
        if not row or row.get("auth_source") != "local" or not verify_password(password, row["password_hash"]):
            raise unauthorized("账号或口令错误")
        return _issue(row, "local")
    return _login_jenkins(username, password)


def _login_jenkins(username: str, password: str) -> dict:
    from pucaibot.services.iam.jenkins import JenkinsAuthError, fetch_jenkins_profile, settings, verify_jenkins_credentials

    cfg = settings()
    if not cfg.is_configured:
        raise unauthorized("账号或口令错误")
    try:
        ok = verify_jenkins_credentials(cfg, username, password)
    except JenkinsAuthError as exc:
        raise unavailable(str(exc)) from exc
    if not ok:
        raise unauthorized("账号或密码错误（请用 Jenkins 工号与密码登录）")
    profile = fetch_jenkins_profile(cfg, username, password)
    display = (profile.display_name if profile else "") or username
    row = exec_op("iam.users.get_by_username", {"username": username})
    if row:
        if display and display != (row.get("display_name") or ""):
            exec_op("iam.users.update_display", {"id": row["id"], "display_name": display})
            row["display_name"] = display
    else:
        row = exec_op(
            "iam.users.insert",
            {
                "id": username,
                "username": username,
                "display_name": display,
                "role": "admin" if cfg.is_admin_user(username) else "user",
                "password_hash": "",
                "auth_source": "jenkins",
            },
        )
    return _issue(row, "jenkins")


def _issue(row: dict, source: str) -> dict:
    old = _read(row["id"]) or {}
    if old.get("ws_conn_id"):
        _disconnect(old["ws_conn_id"], "replaced")
    raw = secrets.token_urlsafe(32)
    token = f"{row['id']}.{raw}"
    now = int(time.time())
    _write(
        row["id"],
        {
            "token_hash": token_hash(token),
            "role": row["role"],
            "username": row["username"],
            "display_name": row["display_name"],
            "expire_at": now + HEARTBEAT,
            "missed": 0,
            "ws_conn_id": "",
            "ws_missed": 0,
            "login_at": now,
            "last_heartbeat_at": now,
        },
    )
    return {
        "token": token,
        "user": _public(row),
        "auth_source": source,
        "heartbeat_seconds": HEARTBEAT,
        "ws_path": "/ws",
    }


def _public(row: dict) -> dict:
    return {
        "id": row["id"],
        "username": row["username"],
        "display_name": row.get("display_name") or row["username"],
        "role": row["role"],
    }


def _check(token: str) -> tuple[str, dict]:
    if smoke_token() and hmac.compare_digest(token, smoke_token()):
        return "smoke", {
            "token_hash": "",
            "role": "admin",
            "username": "smoke",
            "display_name": "smoke",
            "ws_conn_id": "",
        }
    user_id = user_id_of(token)
    fields = _read(user_id)
    if not fields or not hmac.compare_digest(fields.get("token_hash", ""), token_hash(token)):
        raise unauthorized("令牌无效")
    return user_id, fields


def introspect(token: str) -> dict:
    user_id, fields = _check(token)
    if user_id == "smoke":
        return {"id": "smoke", "username": "smoke", "display_name": "smoke", "role": "admin"}
    return {
        "id": user_id,
        "username": fields["username"],
        "display_name": fields["display_name"],
        "role": fields["role"],
    }


def heartbeat(token: str) -> dict:
    user_id, fields = _check(token)
    if user_id == "smoke":
        return {"next_heartbeat_seconds": HEARTBEAT}
    fields["missed"] = "0"
    fields["expire_at"] = str(int(time.time()) + HEARTBEAT)
    fields["last_heartbeat_at"] = str(int(time.time()))
    _write(user_id, fields)
    return {"next_heartbeat_seconds": HEARTBEAT}


def logout(token: str) -> None:
    try:
        user_id, fields = _check(token)
    except Exception:
        return
    if user_id == "smoke":
        return
    if fields.get("ws_conn_id"):
        _disconnect(fields["ws_conn_id"], "logout")
    exec_op("redis.del", {"key": f"iam-{user_id}"})


def get_me(user: dict) -> dict:
    fields = _read(user["id"]) or {}
    return {"user": user, "ws_connected": bool(fields.get("ws_conn_id"))}


def change_password(user: dict, old: str, new: str, confirm: str) -> None:
    row = exec_op("iam.users.get_by_username", {"username": user["username"]})
    if not row or row.get("auth_source") != "local":
        raise forbidden("Jenkins 工号不能在这里改口令")
    if not new or new != confirm:
        raise invalid("新口令为空或两次不一致")
    if not verify_password(old, row["password_hash"]):
        raise unauthorized("旧口令错误")
    exec_op("iam.users.update_password", {"id": row["id"], "password_hash": hash_password(new)})


def bind_connection(token: str, conn_id: str) -> dict:
    user_id, fields = _check(token)
    if user_id != "smoke" and fields.get("ws_conn_id") and fields["ws_conn_id"] != conn_id:
        _disconnect(fields["ws_conn_id"], "replaced")
    if user_id != "smoke":
        fields["ws_conn_id"] = conn_id
        fields["ws_missed"] = "0"
        _write(user_id, fields)
    return introspect(token)


def report_link(conn_id: str, alive: bool) -> None:
    scanned = exec_op("redis.scan", {"prefix": "iam-"}) or {}
    for key in scanned.get("keys", []):
        fields = exec_op("redis.hgetall", {"key": key}) or {}
        if fields.get("ws_conn_id") != conn_id:
            continue
        missed = 0 if alive else int(fields.get("ws_missed") or 0) + 1
        fields["ws_missed"] = str(missed)
        if missed >= 3:
            fields["ws_conn_id"] = ""
            fields["ws_missed"] = "0"
            exec_op("redis.hset", {"key": key, "fields": fields, "ttl": 600})
            _disconnect(conn_id, "link_timeout")
            return
        exec_op("redis.hset", {"key": key, "fields": fields, "ttl": 600})
        return


def sweep_once() -> None:
    now = int(time.time())
    scanned = exec_op("redis.scan", {"prefix": "iam-"}) or {}
    for key in scanned.get("keys", []):
        fields = exec_op("redis.hgetall", {"key": key}) or {}
        if not fields or "expire_at" not in fields:
            continue
        if now <= int(fields["expire_at"]):
            continue
        missed = int(fields.get("missed") or 0) + 1
        fields["missed"] = str(missed)
        fields["expire_at"] = str(now + HEARTBEAT)
        if missed >= 3:
            conn = fields.get("ws_conn_id") or ""
            user_id = key[4:] if key.startswith("iam-") else ""
            if user_id:
                _release_sim_sessions(user_id, fields)
            exec_op("redis.del", {"key": key})
            if conn:
                _disconnect(conn, "expired")
        else:
            exec_op("redis.hset", {"key": key, "fields": fields, "ttl": 600})


def sweep_loop() -> None:
    import threading

    def _run() -> None:
        while True:
            time.sleep(20)
            try:
                sweep_once()
            except Exception:
                continue

    threading.Thread(target=_run, name="iam-sweep", daemon=True).start()


def _release_sim_sessions(user_id: str, fields: dict) -> None:
    # author:AI_orion 登录会话被清掉时，把这个人还开着的模拟进程一起停掉
    import json

    from pucaibot.common.rpc import channel, metadata_of
    from pucaibot.pb.common.v1 import common_pb2
    from pucaibot.pb.sim_control.v1 import sim_control_pb2_grpc

    user = {
        "id": user_id,
        "username": fields.get("username") or user_id,
        "display_name": fields.get("display_name") or fields.get("username") or user_id,
        "role": fields.get("role") or "user",
    }
    try:
        stub = sim_control_pb2_grpc.SimControlStub(channel("sim-control"))
        listed = stub.ListSessions(common_pb2.Empty(), metadata=metadata_of(user))
        data = json.loads(listed.payload or "{}")
        for row in data.get("items") or []:
            if row.get("owner_id") != user_id or row.get("status") not in ("running", "starting"):
                continue
            try:
                stub.StopSession(common_pb2.IdRequest(id=row["id"]), metadata=metadata_of(user))
            except Exception:
                continue
    except Exception:
        return


def _disconnect(conn_id: str, reason: str) -> None:
    from pucaibot.common.rpc import channel
    from pucaibot.pb.wsas.v1 import wsas_pb2, wsas_pb2_grpc

    try:
        wsas_pb2_grpc.WsasStub(channel("wsas")).Disconnect(wsas_pb2.DisconnectRequest(conn_id=conn_id, reason=reason))
    except Exception:
        return
