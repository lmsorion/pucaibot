"""Persistence layer for MCP Server tokens, permissions, audit logs, and personal MCP-Client configs.

Supports:
1. Explicit PostgreSQL DSN via MCP_DATABASE_URL / DATABASE_URL
2. Live pucaibot PostgreSQL config via LEGACY_AIBOT_CONFIG (/etc/legacy-aibot/config.toml, schema puc_aibot)
3. Local SQLite fallback via MCP_CONTROL_DB (for unit tests and local development)
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import sqlite3
import threading
import tomllib
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .client_probe import MASK, normalize_headers, normalize_transport, validate_name, validate_url
from .crypto import SecretBox, get_secret_box

_SCHEMA = "puc_aibot"
_PG_LOCK_KEY = 81008229
_INIT_LOCK = threading.Lock()


def _now_dt() -> datetime:
    return datetime.now(timezone.utc)


def _now_iso() -> str:
    return _now_dt().isoformat(timespec="seconds")


def _to_iso(value: Any) -> str | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        dt = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).isoformat(timespec="seconds")
    return str(value)


def _parse_dt(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    text = str(value).strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    dt = datetime.fromisoformat(text)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def mask_token(raw: str) -> str:
    text = str(raw or "")
    if len(text) <= 12:
        return "*" * len(text)
    return f"{text[:12]}…{text[-4:]}"


def _config_path() -> str:
    return os.getenv("LEGACY_AIBOT_CONFIG") or "/etc/legacy-aibot/config.toml"


def _sqlite_path() -> Path:
    explicit = os.getenv("MCP_CONTROL_DB", "").strip()
    if explicit:
        path = Path(explicit).resolve()
    elif Path("/data").is_dir() and os.access("/data", os.W_OK):
        path = Path("/data/mcp_control.sqlite3")
    else:
        base = Path(os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share"))
        path = (base / "pucaibot" / "mcp_control.sqlite3").resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _postgres_from_toml(path: str):
    import psycopg
    from psycopg.rows import dict_row

    with open(path, "rb") as handle:
        settings = tomllib.load(handle)
    pg = (settings.get("storage") or {}).get("postgres") or {}
    schema = str(pg.get("schema") or _SCHEMA).strip() or _SCHEMA
    if not all(pg.get(k) for k in ("host", "database", "user")):
        raise RuntimeError("PostgreSQL 配置不完整")
    conn = psycopg.connect(
        host=pg["host"],
        port=int(pg.get("port") or 5432),
        dbname=pg["database"],
        user=pg["user"],
        password=pg.get("password") or "",
        sslmode=pg.get("sslmode") or "disable",
        connect_timeout=8,
        row_factory=dict_row,
    )
    return conn, f"{schema}."


class _DB:
    def __init__(self, conn: Any, is_pg: bool, prefix: str) -> None:
        self.conn = conn
        self.is_pg = is_pg
        self.prefix = prefix

    def execute(self, sql: str, params: tuple[Any, ...] = ()):
        rendered = sql.replace("{prefix}", self.prefix)
        if not self.is_pg:
            rendered = rendered.replace("%s", "?")
        cur = self.conn.cursor()
        cur.execute(rendered, params)
        return cur

    def fetchall(self, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        cur = self.execute(sql, params)
        try:
            return [dict(row) for row in cur.fetchall()] if cur.description else []
        finally:
            cur.close()

    def fetchone(self, sql: str, params: tuple[Any, ...] = ()) -> dict[str, Any] | None:
        cur = self.execute(sql, params)
        try:
            row = cur.fetchone()
            return dict(row) if row is not None else None
        finally:
            cur.close()

    def run(self, sql: str, params: tuple[Any, ...] = ()) -> int:
        cur = self.execute(sql, params)
        try:
            return cur.rowcount
        finally:
            cur.close()


class Store:
    def __init__(
        self,
        dsn: str | None = None,
        *,
        sqlite_path: str | Path | None = None,
        secret_box: SecretBox | None = None,
    ) -> None:
        self.dsn = dsn
        self._explicit_sqlite = Path(sqlite_path).resolve() if sqlite_path else None
        self._secret_box = secret_box
        self._initialized_targets: set[str] = set()

    @property
    def secrets(self) -> SecretBox:
        if self._secret_box is not None:
            return self._secret_box
        return get_secret_box()

    @contextmanager
    def _connect(self, *, auto_init: bool = True):
        dsn = (self.dsn or os.getenv("MCP_DATABASE_URL") or os.getenv("DATABASE_URL") or "").strip()
        conn = None
        is_pg = False
        prefix = ""
        target_key = ""
        try:
            if dsn and self._explicit_sqlite is None:
                import psycopg
                from psycopg.rows import dict_row

                conn = psycopg.connect(dsn, connect_timeout=8, row_factory=dict_row)
                is_pg = True
                schema = os.getenv("MCP_DB_SCHEMA", "").strip()
                prefix = f"{schema}." if schema else ""
                target_key = f"pg-dsn:{prefix}:{dsn[:32]}"
            elif self._explicit_sqlite is None and os.path.isfile(_config_path()):
                conn, prefix = _postgres_from_toml(_config_path())
                is_pg = True
                target_key = f"pg-toml:{prefix}:{_config_path()}"
            else:
                db_path = self._explicit_sqlite or _sqlite_path()
                db_path.parent.mkdir(parents=True, exist_ok=True)
                conn = sqlite3.connect(str(db_path), timeout=8)
                conn.row_factory = sqlite3.Row
                conn.execute("PRAGMA foreign_keys = ON")
                is_pg = False
                prefix = ""
                target_key = f"sqlite:{db_path}"

            db = _DB(conn, is_pg, prefix)
            if auto_init and target_key not in self._initialized_targets:
                with _INIT_LOCK:
                    if target_key not in self._initialized_targets:
                        self._ensure_schema(db)
                        conn.commit()
                        self._initialized_targets.add(target_key)
            yield db
            conn.commit()
        except Exception:
            if conn is not None:
                try:
                    conn.rollback()
                except Exception:
                    pass
            raise
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass

    def _ensure_schema(self, db: _DB) -> None:
        if db.is_pg:
            db.run("SELECT pg_advisory_xact_lock(%s)", (_PG_LOCK_KEY,))
            ts_type = "timestamptz"
            bool_type = "boolean"
            bool_true = "true"
            audit_id = "bigserial PRIMARY KEY"
        else:
            ts_type = "text"
            bool_type = "integer"
            bool_true = "1"
            audit_id = "integer PRIMARY KEY AUTOINCREMENT"

        stmts = [
            f"""CREATE TABLE IF NOT EXISTS {{prefix}}mcp_tokens (
                id text PRIMARY KEY,
                user_id text NOT NULL,
                username text NOT NULL,
                display_name text NOT NULL DEFAULT '',
                role text NOT NULL DEFAULT 'user',
                name text NOT NULL,
                token_prefix text UNIQUE NOT NULL,
                token_masked text NOT NULL DEFAULT '',
                token_hash text UNIQUE NOT NULL,
                token_encrypted text,
                status text NOT NULL DEFAULT 'active',
                expires_at {ts_type},
                last_used_at {ts_type},
                last_used_ip text,
                created_at {ts_type} NOT NULL,
                revoked_at {ts_type},
                revoked_by text
            )""",
            "CREATE INDEX IF NOT EXISTS idx_mcp_tokens_user ON {prefix}mcp_tokens(user_id)",
            "CREATE INDEX IF NOT EXISTS idx_mcp_tokens_status ON {prefix}mcp_tokens(status)",
            f"""CREATE TABLE IF NOT EXISTS {{prefix}}mcp_user_servers (
                id text PRIMARY KEY,
                user_id text NOT NULL,
                username text NOT NULL,
                name text NOT NULL,
                transport text NOT NULL DEFAULT 'http',
                url text NOT NULL,
                headers_encrypted text NOT NULL DEFAULT '',
                header_keys_json text NOT NULL DEFAULT '[]',
                enabled {bool_type} NOT NULL DEFAULT {bool_true},
                description text NOT NULL DEFAULT '',
                last_status text NOT NULL DEFAULT 'unknown',
                last_error text NOT NULL DEFAULT '',
                last_tools_json text NOT NULL DEFAULT '[]',
                last_checked_at {ts_type},
                created_at {ts_type} NOT NULL,
                updated_at {ts_type} NOT NULL,
                UNIQUE (user_id, name)
            )""",
            "CREATE INDEX IF NOT EXISTS idx_mcp_user_servers_user ON {prefix}mcp_user_servers(user_id)",
            f"""CREATE TABLE IF NOT EXISTS {{prefix}}mcp_tool_permissions (
                user_id text NOT NULL,
                tool_name text NOT NULL,
                action text NOT NULL DEFAULT 'call',
                granted {bool_type} NOT NULL DEFAULT {bool_true},
                granted_by text,
                created_at {ts_type} NOT NULL,
                PRIMARY KEY (user_id, tool_name, action)
            )""",
            f"""CREATE TABLE IF NOT EXISTS {{prefix}}mcp_audit_logs (
                id {audit_id},
                user_id text,
                username text,
                token_id text,
                operation text NOT NULL,
                tool_name text,
                result text NOT NULL,
                client_ip text,
                error_code text,
                created_at {ts_type} NOT NULL
            )""",
            "CREATE INDEX IF NOT EXISTS idx_mcp_audit_time ON {prefix}mcp_audit_logs(created_at)",
            f"""CREATE TABLE IF NOT EXISTS {{prefix}}mcp_user_prefs (
                user_id text PRIMARY KEY,
                auto_mount_sim_tools {bool_type} NOT NULL DEFAULT {bool_true},
                disabled_sim_tools_json text NOT NULL DEFAULT '[]',
                disabled_functions_json text NOT NULL DEFAULT '[]',
                updated_at {ts_type} NOT NULL
            )""",
        ]
        for stmt in stmts:
            db.run(stmt)

        if db.is_pg:
            migrations = [
                "ALTER TABLE {prefix}mcp_tokens ADD COLUMN IF NOT EXISTS display_name text NOT NULL DEFAULT ''",
                "ALTER TABLE {prefix}mcp_tokens ADD COLUMN IF NOT EXISTS role text NOT NULL DEFAULT 'user'",
                "ALTER TABLE {prefix}mcp_tokens ADD COLUMN IF NOT EXISTS token_masked text NOT NULL DEFAULT ''",
                "ALTER TABLE {prefix}mcp_tokens ADD COLUMN IF NOT EXISTS token_encrypted text",
                "ALTER TABLE {prefix}mcp_tokens ADD COLUMN IF NOT EXISTS last_used_ip text",
                "ALTER TABLE {prefix}mcp_tokens ADD COLUMN IF NOT EXISTS revoked_at timestamptz",
                "ALTER TABLE {prefix}mcp_tokens ADD COLUMN IF NOT EXISTS revoked_by text",
                "ALTER TABLE {prefix}mcp_audit_logs ADD COLUMN IF NOT EXISTS username text",
            ]
            for mig in migrations:
                db.run(mig)

    def init(self) -> None:
        with self._connect(auto_init=False) as db:
            self._ensure_schema(db)

    @staticmethod
    def _digest(raw: str) -> str:
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    @staticmethod
    def _is_expired(expires_at: Any) -> bool:
        dt = _parse_dt(expires_at)
        return bool(dt is not None and dt <= _now_dt())

    def _public_token_row(self, row: dict[str, Any]) -> dict[str, Any]:
        expired = self._is_expired(row.get("expires_at"))
        status = str(row.get("status") or "active")
        effective_status = "expired" if (status == "active" and expired) else status
        prefix = str(row.get("token_prefix") or "")
        masked = str(row.get("token_masked") or "") or (f"{prefix}…" if prefix else "")
        return {
            "id": str(row["id"]),
            "user_id": str(row["user_id"]),
            "username": str(row.get("username") or row["user_id"]),
            "display_name": str(row.get("display_name") or row.get("username") or row["user_id"]),
            "role": str(row.get("role") or "user"),
            "name": str(row.get("name") or ""),
            "token_prefix": prefix,
            "token_masked": masked,
            "status": status,
            "effective_status": effective_status,
            "expired": expired,
            "recoverable": bool(row.get("token_encrypted")) and effective_status == "active",
            "expires_at": _to_iso(row.get("expires_at")),
            "last_used_at": _to_iso(row.get("last_used_at")),
            "last_used_ip": str(row["last_used_ip"]) if row.get("last_used_ip") else None,
            "created_at": _to_iso(row.get("created_at")),
            "revoked_at": _to_iso(row.get("revoked_at")),
            "revoked_by": str(row["revoked_by"]) if row.get("revoked_by") else None,
        }

    # ---------- MCP Server Token CRUD ----------

    def create_token(
        self,
        user: dict[str, Any],
        name: str,
        expires_at: Any = None,
        *,
        rotate_existing: bool = False,
        actor_id: str | None = None,
    ) -> dict[str, Any]:
        clean_name = str(name or "").strip()[:128] or "Cursor / IDE"
        exp_dt = _parse_dt(expires_at)
        if exp_dt is not None and exp_dt <= _now_dt():
            raise ValueError("到期时间必须晚于当前时间")
        exp_val = exp_dt.astimezone(timezone.utc).isoformat(timespec="seconds") if exp_dt else None

        raw = "puc_mcp_" + secrets.token_urlsafe(32)
        tid = str(uuid.uuid4())
        prefix = raw[:16]
        masked = mask_token(raw)
        encrypted = self.secrets.encrypt(raw)
        now = _now_iso()
        uid = str(user["user_id"])
        username = str(user.get("username") or uid)
        display_name = str(user.get("display_name") or username)
        role = str(user.get("role") or "user")
        revoker = actor_id or uid

        with self._connect() as db:
            revoked_count = 0
            if rotate_existing:
                revoked_count = db.run(
                    "UPDATE {prefix}mcp_tokens SET status='revoked', revoked_at=%s, revoked_by=%s, token_encrypted=NULL "
                    "WHERE user_id=%s AND status='active'",
                    (now, revoker, uid),
                )
            db.run(
                "INSERT INTO {prefix}mcp_tokens("
                "id, user_id, username, display_name, role, name, token_prefix, token_masked, "
                "token_hash, token_encrypted, status, expires_at, created_at"
                ") VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'active',%s,%s)",
                (tid, uid, username, display_name, role, clean_name, prefix, masked, self._digest(raw), encrypted, exp_val, now),
            )
        return {
            "id": tid,
            "user_id": uid,
            "username": username,
            "display_name": display_name,
            "role": role,
            "name": clean_name,
            "token": raw,
            "token_prefix": prefix,
            "token_masked": masked,
            "status": "active",
            "effective_status": "active",
            "recoverable": True,
            "expires_at": exp_val,
            "created_at": now,
            "rotated_count": revoked_count,
        }

    def reveal_token(self, owner_user_id: str, token_id: str | None = None) -> dict[str, Any] | None:
        with self._connect() as db:
            if token_id:
                row = db.fetchone(
                    "SELECT * FROM {prefix}mcp_tokens WHERE id=%s AND user_id=%s AND status='active'",
                    (str(token_id), str(owner_user_id)),
                )
            else:
                rows = db.fetchall(
                    "SELECT * FROM {prefix}mcp_tokens WHERE user_id=%s AND status='active' ORDER BY created_at DESC",
                    (str(owner_user_id),),
                )
                row = next((r for r in rows if not self._is_expired(r.get("expires_at"))), None)
            if not row or self._is_expired(row.get("expires_at")):
                return None
            plaintext = self.secrets.decrypt(row.get("token_encrypted"))
            if not plaintext:
                return None
            pub = self._public_token_row(row)
            pub["token"] = plaintext
            return pub

    def verify(self, raw: str, ip: str | None = None) -> dict[str, Any] | None:
        if not raw or len(raw) < 16:
            return None
        prefix = raw[:16]
        digest = self._digest(raw)
        clean_ip = (str(ip).strip()[:64] if ip else None) or None
        with self._connect() as db:
            row = db.fetchone(
                "SELECT * FROM {prefix}mcp_tokens WHERE token_prefix=%s AND token_hash=%s AND status='active'",
                (prefix, digest),
            )
            if not row or self._is_expired(row.get("expires_at")):
                return None
            db.run(
                "UPDATE {prefix}mcp_tokens SET last_used_at=%s, last_used_ip=%s WHERE id=%s",
                (_now_iso(), clean_ip, row["id"]),
            )
            return {
                "id": str(row["id"]),
                "user_id": str(row["user_id"]),
                "username": str(row.get("username") or row["user_id"]),
                "display_name": str(row.get("display_name") or row.get("username") or row["user_id"]),
                "role": str(row.get("role") or "user"),
                "name": str(row.get("name") or ""),
            }

    def list_tokens(
        self,
        user_id: str | None = None,
        *,
        status: str | None = None,
        q: str | None = None,
    ) -> list[dict[str, Any]]:
        with self._connect() as db:
            if user_id is not None:
                rows = db.fetchall(
                    "SELECT id,user_id,username,display_name,role,name,token_prefix,token_masked,"
                    "token_encrypted,status,expires_at,last_used_at,last_used_ip,created_at,revoked_at,revoked_by "
                    "FROM {prefix}mcp_tokens WHERE user_id=%s ORDER BY created_at DESC",
                    (str(user_id),),
                )
            else:
                rows = db.fetchall(
                    "SELECT id,user_id,username,display_name,role,name,token_prefix,token_masked,"
                    "token_encrypted,status,expires_at,last_used_at,last_used_ip,created_at,revoked_at,revoked_by "
                    "FROM {prefix}mcp_tokens ORDER BY created_at DESC"
                )
        items = [self._public_token_row(row) for row in rows]
        if status in {"active", "revoked", "expired"}:
            items = [item for item in items if item["effective_status"] == status]
        elif status == "inactive":
            items = [item for item in items if item["effective_status"] != "active"]
        needle = (q or "").strip().casefold()
        if needle:
            items = [
                item for item in items
                if needle in item["user_id"].casefold()
                or needle in item["username"].casefold()
                or needle in item["display_name"].casefold()
                or needle in item["name"].casefold()
                or needle in item["token_prefix"].casefold()
            ]
        return items

    def count_active_tokens(self, user_id: str | None = None) -> int:
        return sum(1 for item in self.list_tokens(user_id=user_id) if item["effective_status"] == "active")

    def revoke(self, tid: Any, actor_id: str, owner: str | None = None) -> bool:
        now = _now_iso()
        with self._connect() as db:
            if owner is not None:
                count = db.run(
                    "UPDATE {prefix}mcp_tokens SET status='revoked', revoked_at=%s, revoked_by=%s, token_encrypted=NULL "
                    "WHERE id=%s AND user_id=%s AND status='active'",
                    (now, str(actor_id), str(tid), str(owner)),
                )
            else:
                count = db.run(
                    "UPDATE {prefix}mcp_tokens SET status='revoked', revoked_at=%s, revoked_by=%s, token_encrypted=NULL "
                    "WHERE id=%s AND status='active'",
                    (now, str(actor_id), str(tid)),
                )
        return count > 0

    def revoke_all_for_user(self, target_user_id: str, actor_id: str) -> int:
        now = _now_iso()
        with self._connect() as db:
            return db.run(
                "UPDATE {prefix}mcp_tokens SET status='revoked', revoked_at=%s, revoked_by=%s, token_encrypted=NULL "
                "WHERE user_id=%s AND status='active'",
                (now, str(actor_id), str(target_user_id)),
            )

    def delete_token(self, tid: Any, owner: str | None = None) -> bool:
        with self._connect() as db:
            if owner is not None:
                row = db.fetchone(
                    "SELECT id, status, expires_at FROM {prefix}mcp_tokens WHERE id=%s AND user_id=%s",
                    (str(tid), str(owner)),
                )
            else:
                row = db.fetchone(
                    "SELECT id, status, expires_at FROM {prefix}mcp_tokens WHERE id=%s",
                    (str(tid),),
                )
            if not row:
                return False
            if row["status"] == "active" and not self._is_expired(row.get("expires_at")):
                raise ValueError("有效 Token 请先吊销后再删除记录")
            return db.run("DELETE FROM {prefix}mcp_tokens WHERE id=%s", (str(tid),)) > 0

    # ---------- Tool Permissions ----------

    def set_permissions(self, uid: str, items: list[dict[str, Any]], actor_id: str) -> None:
        now = _now_iso()
        with self._connect() as db:
            for item in items:
                tool_name = str(item.get("tool_name") or "").strip()
                if not tool_name:
                    continue
                action = str(item.get("action") or "call").strip() or "call"
                if item.get("granted") is None:
                    db.run(
                        "DELETE FROM {prefix}mcp_tool_permissions WHERE user_id=%s AND tool_name=%s AND action=%s",
                        (str(uid), tool_name, action),
                    )
                    continue
                granted = bool(item.get("granted", True))
                granted_db = granted if db.is_pg else (1 if granted else 0)
                db.run(
                    "INSERT INTO {prefix}mcp_tool_permissions(user_id, tool_name, action, granted, granted_by, created_at) "
                    "VALUES(%s,%s,%s,%s,%s,%s) "
                    "ON CONFLICT(user_id, tool_name, action) "
                    "DO UPDATE SET granted=excluded.granted, granted_by=excluded.granted_by",
                    (str(uid), tool_name, action, granted_db, str(actor_id), now),
                )

    def permissions_map(self, uid: str, action: str = "call") -> dict[str, bool]:
        with self._connect() as db:
            rows = db.fetchall(
                "SELECT tool_name, granted FROM {prefix}mcp_tool_permissions WHERE user_id=%s AND action=%s",
                (str(uid), str(action)),
            )
        return {str(r["tool_name"]): bool(r["granted"]) for r in rows}

    @staticmethod
    def resolve_permission(
        perm_map: dict[str, bool],
        tool: str,
        *,
        role: str = "user",
        default_allow: bool = False,
    ) -> bool:
        if tool in perm_map:
            return perm_map[tool]
        if "*" in perm_map:
            return perm_map["*"]
        return role == "admin" or default_allow

    @staticmethod
    def _parse_user_prefs(row: dict[str, Any] | None) -> dict[str, Any]:
        if not row:
            return {
                "auto_mount_sim_tools": True,
                "disabled_sim_tools": [],
                "disabled_functions": [],
                "updated_at": None,
            }
        try:
            disabled_sims = json.loads(row.get("disabled_sim_tools_json") or "[]")
            if not isinstance(disabled_sims, list):
                disabled_sims = []
        except ValueError:
            disabled_sims = []
        try:
            disabled_funcs = json.loads(row.get("disabled_functions_json") or "[]")
            if not isinstance(disabled_funcs, list):
                disabled_funcs = []
        except ValueError:
            disabled_funcs = []
        return {
            "auto_mount_sim_tools": bool(row.get("auto_mount_sim_tools", True)),
            "disabled_sim_tools": sorted({str(x).strip() for x in disabled_sims if str(x).strip()}),
            "disabled_functions": sorted({str(x).strip() for x in disabled_funcs if str(x).strip()}),
            "updated_at": _to_iso(row.get("updated_at")),
        }

    def get_user_prefs(self, uid: str) -> dict[str, Any]:
        with self._connect() as db:
            row = db.fetchone(
                "SELECT user_id, auto_mount_sim_tools, disabled_sim_tools_json, disabled_functions_json, updated_at "
                "FROM {prefix}mcp_user_prefs WHERE user_id=%s",
                (str(uid),),
            )
        return self._parse_user_prefs(row)

    def set_user_prefs(
        self,
        uid: str,
        *,
        auto_mount_sim_tools: bool | None = None,
        disabled_sim_tools: list[str] | None = None,
        disabled_functions: list[str] | None = None,
    ) -> dict[str, Any]:
        current = self.get_user_prefs(uid)
        auto_mount = current["auto_mount_sim_tools"] if auto_mount_sim_tools is None else bool(auto_mount_sim_tools)
        sim_list = (
            current["disabled_sim_tools"]
            if disabled_sim_tools is None
            else sorted({str(x).strip()[:128] for x in disabled_sim_tools if str(x).strip()})[:200]
        )
        func_list = (
            current["disabled_functions"]
            if disabled_functions is None
            else sorted({str(x).strip()[:160] for x in disabled_functions if str(x).strip()})[:500]
        )
        now = _now_iso()
        with self._connect() as db:
            auto_db = auto_mount if db.is_pg else (1 if auto_mount else 0)
            db.run(
                "INSERT INTO {prefix}mcp_user_prefs("
                "user_id, auto_mount_sim_tools, disabled_sim_tools_json, disabled_functions_json, updated_at"
                ") VALUES(%s,%s,%s,%s,%s) "
                "ON CONFLICT(user_id) DO UPDATE SET "
                "auto_mount_sim_tools=excluded.auto_mount_sim_tools, "
                "disabled_sim_tools_json=excluded.disabled_sim_tools_json, "
                "disabled_functions_json=excluded.disabled_functions_json, "
                "updated_at=excluded.updated_at",
                (
                    str(uid),
                    auto_db,
                    json.dumps(sim_list, ensure_ascii=False),
                    json.dumps(func_list, ensure_ascii=False),
                    now,
                ),
            )
        return {
            "auto_mount_sim_tools": auto_mount,
            "disabled_sim_tools": sim_list,
            "disabled_functions": func_list,
            "updated_at": now,
        }

    def me_snapshot(self, uid: str, *, is_admin: bool = False) -> dict[str, Any]:
        """Single-connection snapshot for /api/mcp/me (fast over remote PostgreSQL)."""
        with self._connect() as db:
            my_rows = db.fetchall(
                "SELECT id,user_id,username,display_name,role,name,token_prefix,token_masked,"
                "token_encrypted,status,expires_at,last_used_at,last_used_ip,created_at,revoked_at,revoked_by "
                "FROM {prefix}mcp_tokens WHERE user_id=%s ORDER BY created_at DESC",
                (str(uid),),
            )
            perm_rows = db.fetchall(
                "SELECT tool_name, granted FROM {prefix}mcp_tool_permissions WHERE user_id=%s AND action='call'",
                (str(uid),),
            )
            prefs_row = db.fetchone(
                "SELECT user_id, auto_mount_sim_tools, disabled_sim_tools_json, disabled_functions_json, updated_at "
                "FROM {prefix}mcp_user_prefs WHERE user_id=%s",
                (str(uid),),
            )
            total_active = None
            if is_admin:
                all_active = db.fetchall(
                    "SELECT expires_at FROM {prefix}mcp_tokens WHERE status='active'"
                )
                total_active = sum(1 for row in all_active if not self._is_expired(row.get("expires_at")))
        my_tokens = [self._public_token_row(r) for r in my_rows]
        perm_map = {str(r["tool_name"]): bool(r["granted"]) for r in perm_rows}
        return {
            "my_tokens": my_tokens,
            "perm_map": perm_map,
            "prefs": self._parse_user_prefs(prefs_row),
            "total_active": total_active,
        }

    def permission(
        self,
        uid: str,
        tool: str,
        action: str = "call",
        *,
        role: str = "user",
        default_allow: bool = False,
    ) -> bool:
        with self._connect() as db:
            row = db.fetchone(
                "SELECT granted FROM {prefix}mcp_tool_permissions WHERE user_id=%s AND tool_name=%s AND action=%s",
                (str(uid), str(tool), str(action)),
            )
            if row is not None:
                return bool(row["granted"])
            wildcard = db.fetchone(
                "SELECT granted FROM {prefix}mcp_tool_permissions WHERE user_id=%s AND tool_name='*' AND action=%s",
                (str(uid), str(action)),
            )
            if wildcard is not None:
                return bool(wildcard["granted"])
        if role == "admin" or default_allow:
            return True
        return False

    def permissions(self, uid: str) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.fetchall(
                "SELECT tool_name, action, granted, granted_by, created_at "
                "FROM {prefix}mcp_tool_permissions WHERE user_id=%s ORDER BY tool_name, action",
                (str(uid),),
            )
        return [
            {
                "tool_name": str(r["tool_name"]),
                "action": str(r["action"]),
                "granted": bool(r["granted"]),
                "granted_by": str(r["granted_by"]) if r.get("granted_by") else None,
                "created_at": _to_iso(r.get("created_at")),
            }
            for r in rows
        ]

    # ---------- Audit Logs ----------

    def audit(self, **kw: Any) -> None:
        with self._connect() as db:
            db.run(
                "INSERT INTO {prefix}mcp_audit_logs("
                "user_id, username, token_id, operation, tool_name, result, client_ip, error_code, created_at"
                ") VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (
                    kw.get("user_id"),
                    kw.get("username"),
                    str(kw["token_id"]) if kw.get("token_id") else None,
                    kw["operation"],
                    kw.get("tool_name"),
                    kw.get("result", "ok"),
                    kw.get("client_ip"),
                    kw.get("error_code"),
                    _now_iso(),
                ),
            )

    def audits(self, user_id: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        capped = min(max(int(limit), 1), 500)
        with self._connect() as db:
            if user_id is not None:
                rows = db.fetchall(
                    "SELECT id, user_id, username, token_id, operation, tool_name, result, client_ip, error_code, created_at "
                    "FROM {prefix}mcp_audit_logs WHERE user_id=%s ORDER BY created_at DESC, id DESC LIMIT %s",
                    (str(user_id), capped),
                )
            else:
                rows = db.fetchall(
                    "SELECT id, user_id, username, token_id, operation, tool_name, result, client_ip, error_code, created_at "
                    "FROM {prefix}mcp_audit_logs ORDER BY created_at DESC, id DESC LIMIT %s",
                    (capped,),
                )
        return [
            {
                "id": r["id"],
                "user_id": r.get("user_id"),
                "username": r.get("username") or r.get("user_id"),
                "token_id": r.get("token_id"),
                "operation": r.get("operation"),
                "tool_name": r.get("tool_name"),
                "result": r.get("result"),
                "client_ip": r.get("client_ip"),
                "error_code": r.get("error_code"),
                "created_at": _to_iso(r.get("created_at")),
            }
            for r in rows
        ]

    # ---------- Personal MCP-Client Servers ----------

    def _public_client_row(self, row: dict[str, Any]) -> dict[str, Any]:
        try:
            header_keys = json.loads(row.get("header_keys_json") or "[]")
            if not isinstance(header_keys, list):
                header_keys = []
        except ValueError:
            header_keys = []
        try:
            tools = json.loads(row.get("last_tools_json") or "[]")
            if not isinstance(tools, list):
                tools = []
        except ValueError:
            tools = []
        return {
            "id": str(row["id"]),
            "user_id": str(row["user_id"]),
            "name": str(row["name"]),
            "transport": str(row.get("transport") or "http"),
            "url": str(row["url"]),
            "headers": {str(k): MASK for k in header_keys},
            "header_keys": [str(k) for k in header_keys],
            "enabled": bool(row.get("enabled", True)),
            "description": str(row.get("description") or ""),
            "status": "disabled" if not bool(row.get("enabled", True)) else str(row.get("last_status") or "unknown"),
            "last_status": str(row.get("last_status") or "unknown"),
            "last_error": str(row.get("last_error") or ""),
            "tools": tools,
            "tools_count": len(tools),
            "last_checked_at": _to_iso(row.get("last_checked_at")),
            "created_at": _to_iso(row.get("created_at")),
            "updated_at": _to_iso(row.get("updated_at")),
        }

    def list_client_servers(self, user_id: str) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.fetchall(
                "SELECT * FROM {prefix}mcp_user_servers WHERE user_id=%s ORDER BY updated_at DESC, name ASC",
                (str(user_id),),
            )
        return [self._public_client_row(r) for r in rows]

    def upsert_client_server(
        self,
        user: dict[str, Any],
        data: dict[str, Any],
        *,
        server_id: str | None = None,
    ) -> dict[str, Any]:
        uid = str(user["user_id"])
        username = str(user.get("username") or uid)
        name = validate_name(data.get("name"))
        url = validate_url(data.get("url"))
        transport = normalize_transport(data.get("transport") or data.get("type"), url)
        enabled = bool(data.get("enabled", True))
        description = str(data.get("description") or "").strip()[:300]
        now = _now_iso()

        with self._connect() as db:
            existing = None
            if server_id:
                existing = db.fetchone(
                    "SELECT * FROM {prefix}mcp_user_servers WHERE id=%s AND user_id=%s",
                    (str(server_id), uid),
                )
                if not existing:
                    raise KeyError("未找到对应的个人 MCP Server")
                conflict = db.fetchone(
                    "SELECT id FROM {prefix}mcp_user_servers WHERE user_id=%s AND name=%s AND id<>%s",
                    (uid, name, str(server_id)),
                )
                if conflict:
                    raise ValueError(f"已存在同名 MCP Server：{name}")
            else:
                existing = db.fetchone(
                    "SELECT * FROM {prefix}mcp_user_servers WHERE user_id=%s AND name=%s",
                    (uid, name),
                )
                if not existing:
                    count_row = db.fetchone(
                        "SELECT COUNT(*) AS cnt FROM {prefix}mcp_user_servers WHERE user_id=%s",
                        (uid,),
                    )
                    if int((count_row or {}).get("cnt") or 0) >= 32:
                        raise ValueError("个人 MCP Server 数量已达上限（32 个）")

            prior_headers = (
                self.secrets.decrypt_json(existing.get("headers_encrypted"), default={}) if existing else {}
            )
            incoming_headers = data.get("headers") if "headers" in data else data.get("header")
            remove_headers = data.get("remove_headers") or data.get("__remove_headers")
            merged_headers = normalize_headers(incoming_headers, prior_headers, remove_headers)
            headers_encrypted = self.secrets.encrypt_json(merged_headers) if merged_headers else ""
            header_keys_json = json.dumps(list(merged_headers.keys()), ensure_ascii=False)
            enabled_db = enabled if db.is_pg else (1 if enabled else 0)

            if existing:
                sid = str(existing["id"])
                reset_status = existing["url"] != url or existing["transport"] != transport or merged_headers != prior_headers
                last_status = "unknown" if reset_status else str(existing.get("last_status") or "unknown")
                last_error = "" if reset_status else str(existing.get("last_error") or "")
                last_tools = "[]" if reset_status else str(existing.get("last_tools_json") or "[]")
                db.run(
                    "UPDATE {prefix}mcp_user_servers SET "
                    "name=%s, transport=%s, url=%s, headers_encrypted=%s, header_keys_json=%s, "
                    "enabled=%s, description=%s, last_status=%s, last_error=%s, last_tools_json=%s, updated_at=%s "
                    "WHERE id=%s AND user_id=%s",
                    (
                        name, transport, url, headers_encrypted, header_keys_json,
                        enabled_db, description, last_status, last_error, last_tools, now,
                        sid, uid,
                    ),
                )
            else:
                sid = str(uuid.uuid4())
                db.run(
                    "INSERT INTO {prefix}mcp_user_servers("
                    "id, user_id, username, name, transport, url, headers_encrypted, header_keys_json, "
                    "enabled, description, last_status, last_error, last_tools_json, created_at, updated_at"
                    ") VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'unknown','','[]',%s,%s)",
                    (
                        sid, uid, username, name, transport, url, headers_encrypted, header_keys_json,
                        enabled_db, description, now, now,
                    ),
                )
            row = db.fetchone("SELECT * FROM {prefix}mcp_user_servers WHERE id=%s", (sid,))
        assert row is not None
        return self._public_client_row(row)

    def toggle_client_server(self, user_id: str, server_id: str, enabled: bool) -> dict[str, Any] | None:
        now = _now_iso()
        with self._connect() as db:
            enabled_db = bool(enabled) if db.is_pg else (1 if enabled else 0)
            count = db.run(
                "UPDATE {prefix}mcp_user_servers SET enabled=%s, updated_at=%s WHERE id=%s AND user_id=%s",
                (enabled_db, now, str(server_id), str(user_id)),
            )
            if count == 0:
                return None
            row = db.fetchone("SELECT * FROM {prefix}mcp_user_servers WHERE id=%s", (str(server_id),))
        return self._public_client_row(row) if row else None

    def delete_client_server(self, user_id: str, server_id: str) -> bool:
        with self._connect() as db:
            return db.run(
                "DELETE FROM {prefix}mcp_user_servers WHERE id=%s AND user_id=%s",
                (str(server_id), str(user_id)),
            ) > 0

    def get_client_server_secret(self, user_id: str, server_id: str) -> dict[str, Any] | None:
        with self._connect() as db:
            row = db.fetchone(
                "SELECT * FROM {prefix}mcp_user_servers WHERE id=%s AND user_id=%s",
                (str(server_id), str(user_id)),
            )
        if not row:
            return None
        headers = self.secrets.decrypt_json(row.get("headers_encrypted"), default={})
        return {
            "id": str(row["id"]),
            "name": str(row["name"]),
            "transport": str(row.get("transport") or "http"),
            "url": str(row["url"]),
            "headers": headers if isinstance(headers, dict) else {},
            "enabled": bool(row.get("enabled", True)),
        }

    def reveal_client_header(self, user_id: str, server_id: str, key: str) -> str | None:
        secret = self.get_client_server_secret(user_id, server_id)
        if not secret:
            return None
        headers = secret["headers"]
        target = str(key or "").lower()
        for k, v in headers.items():
            if k.lower() == target:
                return str(v)
        return None

    def save_client_probe(
        self,
        user_id: str,
        server_id: str,
        *,
        ok: bool,
        error: str = "",
        tools: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any] | None:
        now = _now_iso()
        status = "connected" if ok else "error"
        tools_json = json.dumps(tools or [], ensure_ascii=False)
        with self._connect() as db:
            count = db.run(
                "UPDATE {prefix}mcp_user_servers SET "
                "last_status=%s, last_error=%s, last_tools_json=%s, last_checked_at=%s, updated_at=%s "
                "WHERE id=%s AND user_id=%s",
                (status, str(error or "")[:500], tools_json, now, now, str(server_id), str(user_id)),
            )
            if count == 0:
                return None
            row = db.fetchone("SELECT * FROM {prefix}mcp_user_servers WHERE id=%s", (str(server_id),))
        return self._public_client_row(row) if row else None

    def export_client_mcp_json(self, user_id: str, *, include_secrets: bool = False) -> dict[str, Any]:
        with self._connect() as db:
            rows = db.fetchall(
                "SELECT * FROM {prefix}mcp_user_servers WHERE user_id=%s ORDER BY name ASC",
                (str(user_id),),
            )
        servers: dict[str, Any] = {}
        for row in rows:
            entry: dict[str, Any] = {"url": str(row["url"])}
            if row.get("transport") == "sse":
                entry["transport"] = "sse"
            if include_secrets:
                headers = self.secrets.decrypt_json(row.get("headers_encrypted"), default={})
                if isinstance(headers, dict) and headers:
                    entry["headers"] = headers
            else:
                try:
                    keys = json.loads(row.get("header_keys_json") or "[]")
                except ValueError:
                    keys = []
                if keys:
                    entry["headers"] = {str(k): f"<YOUR_{str(k).upper()}>" for k in keys}
            servers[str(row["name"])] = entry
        return {"mcpServers": servers}
