"""author:AI_orion 按用户编号保存授权，授权变化和审计记录一起提交。"""
from __future__ import annotations

from collections import defaultdict
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import sqlite3
import tomllib
import uuid

from pucaibot.common.errors import AppError, forbidden, missing, unavailable
from pucaibot.common.live_pg import config_path

_LOG = logging.getLogger(__name__)
_SCHEMA = "puc_aibot"
_LOCK_NAMESPACE = 0x41555448
_SCHEMA_LOCK = 0x5055434155544801
_AUDIT_LIMIT = 100
_DDL = (
    """CREATE TABLE IF NOT EXISTS {prefix}authorization_directory (
        user_id TEXT PRIMARY KEY,
        username TEXT NOT NULL,
        display_name TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS {prefix}authorization_grants (
        user_id TEXT NOT NULL,
        permission_key TEXT NOT NULL,
        PRIMARY KEY (user_id, permission_key)
    )""",
    """CREATE TABLE IF NOT EXISTS {prefix}authorization_audit (
        id TEXT PRIMARY KEY,
        created_at TEXT NOT NULL,
        actor_id TEXT NOT NULL,
        actor_username TEXT NOT NULL,
        actor_display_name TEXT NOT NULL,
        user_id TEXT NOT NULL,
        username TEXT NOT NULL,
        display_name TEXT NOT NULL,
        added TEXT NOT NULL,
        removed TEXT NOT NULL
    )""",
    """CREATE INDEX IF NOT EXISTS authorization_audit_created_idx
        ON {prefix}authorization_audit (created_at DESC, id DESC)""",
)


def _connect_local():
    root = os.environ.get("LOCALAPPDATA") if os.name == "nt" else os.environ.get("XDG_DATA_HOME")
    base = Path(root) if root else Path.home() / ".local" / "share"
    default = base / "pucaibot" / "authorization.sqlite3"
    filename = Path(os.environ.get("AUTHORIZATION_DB") or default)
    filename.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(filename, timeout=8)
    connection.row_factory = sqlite3.Row
    return connection


def _connect_postgres(path: str):
    import psycopg
    from psycopg import IsolationLevel
    from psycopg.rows import dict_row

    with open(path, "rb") as handle:
        settings = tomllib.load(handle)
    pg = (settings.get("storage") or {}).get("postgres") or {}
    if str(pg.get("schema") or "").strip() != _SCHEMA or not all(pg.get(key) for key in ("host", "database", "user")):
        raise unavailable("授权存储 PostgreSQL 配置不完整")
    connection = psycopg.connect(
        host=pg["host"], port=int(pg.get("port") or 5432), dbname=pg["database"],
        user=pg["user"], password=pg.get("password") or "", sslmode=pg.get("sslmode") or "disable",
        connect_timeout=8, row_factory=dict_row,
    )
    connection.isolation_level = IsolationLevel.READ_COMMITTED
    return connection


class _Database:
    def __init__(self, connection, live: bool) -> None:
        self.connection = connection
        self.live = live
        self.prefix = f"{_SCHEMA}." if live else ""

    def query(self, statement: str, params=()) -> list[dict]:
        sql = statement.replace("{prefix}", self.prefix)
        cursor = self.connection.cursor()
        try:
            cursor.execute(sql if self.live else sql.replace("%s", "?"), params)
            return [dict(row) for row in cursor.fetchall()] if cursor.description else []
        finally:
            cursor.close()

    def ensure_schema(self) -> None:
        if self.live:
            names = [self.prefix + name for name in (
                "authorization_directory", "authorization_grants", "authorization_audit", "authorization_audit_created_idx",
            )]
            found = self.query(
                "SELECT count(*) AS total FROM unnest(%s::text[]) AS names(name) WHERE to_regclass(name) IS NOT NULL",
                (names,),
            )
            if found[0]["total"] == len(names):
                return
            self.query("SELECT pg_advisory_xact_lock(%s)", (_SCHEMA_LOCK,))
        for statement in _DDL:
            self.query(statement)
        self.connection.commit()

    def lock_user(self, user_id: str) -> None:
        if self.live:
            self.query("SELECT pg_advisory_xact_lock(%s, hashtext(%s))", (_LOCK_NAMESPACE, user_id))
        else:
            self.query("BEGIN IMMEDIATE")


@contextmanager
def _database():
    path = config_path()
    live = os.path.lexists(path)
    connection = None
    try:
        connection = _connect_postgres(path) if live else _connect_local()
        database = _Database(connection, live)
        database.ensure_schema()
        yield database
        connection.commit()
    except AppError:
        raise
    except Exception as exc:
        _LOG.warning("业务授权存储暂不可用（%s）", type(exc).__name__)
        raise unavailable("业务授权存储暂不可用") from exc
    finally:
        if connection is not None:
            connection.close()


def _grants(database: _Database, user_id: str) -> set[str]:
    return {row["permission_key"] for row in database.query(
        "SELECT permission_key FROM {prefix}authorization_grants WHERE user_id = %s", (user_id,),
    )}


def get_grants(user_id: str) -> set[str]:
    with _database() as database:
        return _grants(database, user_id)


def list_grants() -> dict[str, set[str]]:
    with _database() as database:
        rows = database.query("SELECT user_id, permission_key FROM {prefix}authorization_grants")
    grants = defaultdict(set)
    for row in rows:
        grants[row["user_id"]].add(row["permission_key"])
    return dict(grants)


def _directory_users(database: _Database, username: str | None = None) -> list[dict]:
    if not database.live or not database.query("SELECT to_regclass('puc_aibot.app_users') AS directory")[0]["directory"]:
        return []
    condition = "username <> ''" if username is None else "username = %s"
    params = () if username is None else (username,)
    return database.query(
        f"""SELECT username, COALESCE(NULLIF(display_name, ''), username) AS display_name
            FROM puc_aibot.app_users WHERE {condition}""",
        params,
    )


def directory_users() -> list[dict]:
    with _database() as database:
        return _directory_users(database)


def directory_user(username: str) -> dict | None:
    with _database() as database:
        return _directory_user(database, username)


def _directory_user(database: _Database, username: str) -> dict | None:
    accounts = _directory_users(database, username)
    if not accounts:
        return None
    # author:AI_orion Jenkins 首次登录以工号作为编号，已有其他编号的账号先由 IAM 核实。
    different_ids = database.query(
        """SELECT user_id FROM {prefix}authorization_directory WHERE username = %s AND user_id <> %s
           UNION ALL
           SELECT user_id FROM {prefix}authorization_audit WHERE username = %s AND user_id <> %s LIMIT 1""",
        (username, username, username, username),
    )
    if different_ids:
        return None
    return {"id": username, **accounts[0], "role": "user"}


def remember_account(user: dict) -> None:
    user_id, username = user.get("id"), user.get("username")
    if not user_id or not username or user_id == "smoke":
        return
    with _database() as database:
        database.query(
            """INSERT INTO {prefix}authorization_directory AS saved (user_id, username, display_name)
               VALUES (%s, %s, %s) ON CONFLICT (user_id) DO UPDATE
               SET username = excluded.username, display_name = excluded.display_name
               WHERE saved.username <> excluded.username OR saved.display_name <> excluded.display_name""",
            (user_id, username, user.get("display_name") or username),
        )


def remembered_accounts() -> list[dict]:
    with _database() as database:
        return database.query("SELECT user_id AS id, username, display_name FROM {prefix}authorization_directory")


def previously_granted_accounts(user_id: str | None = None) -> list[dict]:
    conditions = "" if user_id is None else "AND a.user_id = %s"
    params = () if user_id is None else (user_id,)
    with _database() as database:
        return database.query(
            f"""SELECT id, username, display_name, 'user' AS role
                FROM (
                    SELECT a.user_id AS id, a.username, a.display_name,
                           ROW_NUMBER() OVER (PARTITION BY a.user_id ORDER BY a.created_at DESC, a.id DESC) AS newest
                    FROM {{prefix}}authorization_audit a
                    WHERE EXISTS (
                        SELECT 1 FROM {{prefix}}authorization_grants g WHERE g.user_id = a.user_id
                    ) {conditions}
                ) AS accounts WHERE newest = 1""", params,
        )


def _audit(database: _Database) -> list[dict]:
    rows = database.query(
        "SELECT * FROM {prefix}authorization_audit ORDER BY created_at DESC, id DESC LIMIT %s", (_AUDIT_LIMIT,),
    )
    for row in rows:
        row["added"] = json.loads(row["added"])
        row["removed"] = json.loads(row["removed"])
    return rows


def list_audit() -> list[dict]:
    with _database() as database:
        return _audit(database)


def directory_snapshot() -> dict:
    # author:AI_orion 授权页一次 PG 连接读取目录、授权和审计，避免单次刷新重复握手。
    with _database() as database:
        remembered = database.query(
            "SELECT user_id AS id, username, display_name FROM {prefix}authorization_directory"
        )
        directory = _directory_users(database)
        grant_rows = database.query("SELECT user_id, permission_key FROM {prefix}authorization_grants")
        grants = defaultdict(set)
        for row in grant_rows:
            grants[row["user_id"]].add(row["permission_key"])
        previously = database.query(
            """SELECT id, username, display_name, 'user' AS role FROM (
                   SELECT a.user_id AS id, a.username, a.display_name,
                          ROW_NUMBER() OVER (PARTITION BY a.user_id ORDER BY a.created_at DESC, a.id DESC) AS newest
                   FROM {prefix}authorization_audit a
                   WHERE EXISTS (SELECT 1 FROM {prefix}authorization_grants g WHERE g.user_id = a.user_id)
               ) AS accounts WHERE newest = 1"""
        )
        alternate_ids = {
            row["username"]
            for row in database.query(
                "SELECT DISTINCT username FROM {prefix}authorization_audit WHERE user_id <> username",
            )
        }
        audit = _audit(database)
    return {"remembered": remembered, "directory": directory, "grants": dict(grants),
            "previously": previously, "alternate_ids": alternate_ids, "audit": audit}


def replace_grants(
    actor: dict, user: dict, selected: frozenset[str], *, revoke_only: bool = False, pregrant: bool = False,
) -> list[dict]:
    user_id = user["id"]
    with _database() as database:
        database.lock_user(user_id)
        if pregrant:
            current = _directory_user(database, user_id)
            if current is None:
                raise missing("未能在当前人员目录中确认该账号")
            user = current
        before = _grants(database, user_id)
        added, removed = sorted(selected - before), sorted(before - selected)
        if revoke_only and added:
            raise forbidden("账号重新登录工作台后才能添加权限")
        if not added and not removed:
            return _audit(database)
        for key in removed:
            database.query(
                "DELETE FROM {prefix}authorization_grants WHERE user_id = %s AND permission_key = %s", (user_id, key),
            )
        for key in added:
            database.query(
                "INSERT INTO {prefix}authorization_grants (user_id, permission_key) VALUES (%s, %s)", (user_id, key),
            )
        database.query(
            """INSERT INTO {prefix}authorization_audit (
                   id, created_at, actor_id, actor_username, actor_display_name, user_id, username, display_name,
                   added, removed
               ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            (uuid.uuid4().hex, datetime.now(timezone.utc).isoformat(timespec="microseconds"),
             actor["id"], actor["username"], actor.get("display_name") or actor["username"],
             user_id, user["username"], user.get("display_name") or user["username"],
             json.dumps(added), json.dumps(removed)),
        )
        return _audit(database)
