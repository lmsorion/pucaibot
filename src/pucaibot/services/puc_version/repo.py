"""author:AI_orion 巡检清单和扫描结果写入现网 PostgreSQL 的 puc_aibot。没有配置文件时仍走内存，方便单测。"""
from __future__ import annotations

import os
from datetime import date, datetime

from pucaibot.common.dc import exec_op
from pucaibot.common.errors import AppError, unavailable
from pucaibot.common.live_pg import config_path

_SCHEMA = "puc_aibot"

_DDL = (
    """
    CREATE TABLE IF NOT EXISTS puc_aibot.version_servers (
        ip TEXT PRIMARY KEY,
        description TEXT NOT NULL DEFAULT '',
        owner TEXT NOT NULL DEFAULT '',
        phone TEXT NOT NULL DEFAULT '',
        expires_at DATE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS puc_aibot.version_ssh (
        id INT PRIMARY KEY CHECK (id = 1),
        username TEXT NOT NULL DEFAULT '',
        password TEXT NOT NULL DEFAULT '',
        port INT NOT NULL DEFAULT 22,
        timeout_seconds INT NOT NULL DEFAULT 15,
        remote_package_root TEXT NOT NULL DEFAULT '/home/dp/packages',
        puc_dir_regex TEXT NOT NULL DEFAULT '^PUC-[0-9]+$'
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS puc_aibot.version_scans (
        id TEXT PRIMARY KEY,
        scope TEXT NOT NULL,
        status TEXT NOT NULL,
        started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        finished_at TIMESTAMPTZ,
        message TEXT NOT NULL DEFAULT ''
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS puc_aibot.version_results (
        scan_id TEXT NOT NULL REFERENCES puc_aibot.version_scans(id) ON DELETE CASCADE,
        ip TEXT NOT NULL,
        version TEXT NOT NULL DEFAULT '',
        product_type TEXT NOT NULL DEFAULT '',
        puc_dir TEXT NOT NULL DEFAULT '',
        version_file TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL,
        error TEXT NOT NULL DEFAULT '',
        PRIMARY KEY (scan_id, ip)
    )
    """,
)


def available() -> bool:
    return os.path.isfile(config_path())


def _blank(value) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def _pg():
    import tomllib

    import psycopg
    from psycopg.rows import dict_row

    with open(config_path(), "rb") as handle:
        data = tomllib.load(handle)
    pg = (data.get("storage") or {}).get("postgres") or {}
    schema = str(pg.get("schema") or "").strip()
    if schema != _SCHEMA or not pg.get("host") or not pg.get("user") or not pg.get("database"):
        raise unavailable("现网 PostgreSQL 未配置完整")
    return psycopg.connect(
        host=str(pg["host"]),
        port=int(pg.get("port") or 5432),
        dbname=str(pg["database"]),
        user=str(pg["user"]),
        password=str(pg.get("password") or ""),
        sslmode=str(pg.get("sslmode") or "disable"),
        connect_timeout=8,
        row_factory=dict_row,
    )


def _ensure(conn) -> None:
    with conn.cursor() as cur:
        for statement in _DDL:
            cur.execute(statement)


def _run(sql: str, params=()):
    try:
        conn = _pg()
    except AppError:
        raise
    try:
        _ensure(conn)
        with conn.cursor() as cur:
            cur.execute(sql, params)
            rows = list(cur.fetchall()) if cur.description else []
        conn.commit()
        return rows
    except AppError:
        raise
    except Exception as exc:
        raise unavailable("版本巡检没有写入数据库") from exc
    finally:
        conn.close()


def _server(row: dict) -> dict:
    return {
        "ip": _blank(row.get("ip")),
        "description": _blank(row.get("description")),
        "owner": _blank(row.get("owner")),
        "phone": _blank(row.get("phone")),
        "expires_at": _blank(row.get("expires_at")),
    }


def list_servers() -> list[dict]:
    if not available():
        found = exec_op("version.servers.list", {}) or {"items": []}
        return list(found.get("items") or [])
    rows = _run("SELECT ip, description, owner, phone, expires_at FROM puc_aibot.version_servers")
    return [_server(row) for row in rows]


def upsert_server(row: dict) -> dict:
    if not available():
        return exec_op("version.servers.upsert", row)
    expires = _blank(row.get("expires_at")) or None
    _run(
        """
        INSERT INTO puc_aibot.version_servers (ip, description, owner, phone, expires_at)
        VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT (ip) DO UPDATE SET
            description = EXCLUDED.description,
            owner = EXCLUDED.owner,
            phone = EXCLUDED.phone,
            expires_at = EXCLUDED.expires_at
        """,
        (
            row.get("ip"),
            _blank(row.get("description")),
            _blank(row.get("owner")),
            _blank(row.get("phone")),
            expires,
        ),
    )
    return _server(row)


def delete_server(ip: str) -> dict:
    if not available():
        return exec_op("version.servers.delete", {"ip": ip}) or {"ok": True}
    _run("DELETE FROM puc_aibot.version_servers WHERE ip = %s", (ip,))
    return {"ok": True}


def get_ssh() -> dict:
    if not available():
        return exec_op("version.ssh.get", {}) or {}
    rows = _run(
        """
        SELECT username, password, port, timeout_seconds, remote_package_root, puc_dir_regex
        FROM puc_aibot.version_ssh WHERE id = 1
        """
    )
    if not rows:
        return {
            "username": "",
            "password": "",
            "port": 22,
            "timeout_seconds": 15,
            "remote_package_root": "/home/dp/packages",
            "puc_dir_regex": "^PUC-[0-9]+$",
        }
    row = rows[0]
    return {
        "username": _blank(row.get("username")),
        "password": _blank(row.get("password")),
        "port": int(row.get("port") or 22),
        "timeout_seconds": int(row.get("timeout_seconds") or 15),
        "remote_package_root": _blank(row.get("remote_package_root")) or "/home/dp/packages",
        "puc_dir_regex": _blank(row.get("puc_dir_regex")) or "^PUC-[0-9]+$",
    }


def put_ssh(row: dict) -> dict:
    if not available():
        return exec_op("version.ssh.put", row) or {}
    _run(
        """
        INSERT INTO puc_aibot.version_ssh
            (id, username, password, port, timeout_seconds, remote_package_root, puc_dir_regex)
        VALUES (1, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (id) DO UPDATE SET
            username = EXCLUDED.username,
            password = EXCLUDED.password,
            port = EXCLUDED.port,
            timeout_seconds = EXCLUDED.timeout_seconds,
            remote_package_root = EXCLUDED.remote_package_root,
            puc_dir_regex = EXCLUDED.puc_dir_regex
        """,
        (
            _blank(row.get("username")),
            _blank(row.get("password")),
            int(row.get("port") or 22),
            int(row.get("timeout_seconds") or 15),
            _blank(row.get("remote_package_root")) or "/home/dp/packages",
            _blank(row.get("puc_dir_regex")) or "^PUC-[0-9]+$",
        ),
    )
    return get_ssh()


def _scan(row: dict) -> dict:
    return {
        "id": _blank(row.get("id")),
        "scope": _blank(row.get("scope")),
        "status": _blank(row.get("status")),
        "started_at": _blank(row.get("started_at")),
        "finished_at": _blank(row.get("finished_at")),
        "message": _blank(row.get("message")),
    }


def insert_scan(row: dict) -> dict:
    if not available():
        return exec_op("version.scans.insert", row)
    finished = _blank(row.get("finished_at")) or None
    _run(
        """
        INSERT INTO puc_aibot.version_scans (id, scope, status, started_at, finished_at, message)
        VALUES (%s, %s, %s, %s, %s, %s)
        """,
        (
            row.get("id"),
            _blank(row.get("scope")) or "full",
            _blank(row.get("status")) or "running",
            _blank(row.get("started_at")) or None,
            finished,
            _blank(row.get("message")),
        ),
    )
    return row


def update_scan(scan_id: str, fields: dict) -> dict:
    if not available():
        return exec_op("version.scans.update", {"id": scan_id, "fields": fields})
    allowed = ("status", "finished_at", "message", "started_at", "scope")
    sets = []
    params = []
    for key in allowed:
        if key not in fields:
            continue
        sets.append(key + " = %s")
        value = _blank(fields.get(key))
        params.append(value or None if key == "finished_at" else value)
    if sets:
        params.append(scan_id)
        _run("UPDATE puc_aibot.version_scans SET " + ", ".join(sets) + " WHERE id = %s", tuple(params))
    found = get_scan(scan_id)
    return found or {"id": scan_id, **fields}


def fail_running(message: str) -> int:
    # author:AI_orion 进程重启后，上次没写完的扫描不能继续占着「正在刷新」
    if not available():
        found = exec_op(
            "version.scans.fail_running",
            {"message": message, "finished_at": datetime.now().astimezone().isoformat()},
        ) or {}
        return int(found.get("count") or 0)
    rows = _run(
        """
        UPDATE puc_aibot.version_scans
        SET status = 'failed', message = %s, finished_at = now()
        WHERE status = 'running'
        RETURNING id
        """,
        (message,),
    )
    return len(rows)


def get_scan(scan_id: str) -> dict | None:
    if not available():
        return exec_op("version.scans.get", {"id": scan_id or "latest"})
    if scan_id in (None, "", "latest"):
        rows = _run(
            """
            SELECT id, scope, status, started_at, finished_at, message
            FROM puc_aibot.version_scans
            ORDER BY started_at DESC
            LIMIT 1
            """
        )
    else:
        rows = _run(
            """
            SELECT id, scope, status, started_at, finished_at, message
            FROM puc_aibot.version_scans WHERE id = %s
            """,
            (scan_id,),
        )
    if not rows:
        return None
    return _scan(rows[0])


def upsert_result(row: dict) -> dict:
    if not available():
        return exec_op("version.results.upsert", row)
    _run(
        """
        INSERT INTO puc_aibot.version_results
            (scan_id, ip, version, product_type, puc_dir, version_file, status, error)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (scan_id, ip) DO UPDATE SET
            version = EXCLUDED.version,
            product_type = EXCLUDED.product_type,
            puc_dir = EXCLUDED.puc_dir,
            version_file = EXCLUDED.version_file,
            status = EXCLUDED.status,
            error = EXCLUDED.error
        """,
        (
            row.get("scan_id"),
            row.get("ip"),
            _blank(row.get("version")),
            _blank(row.get("product_type")),
            _blank(row.get("puc_dir")),
            _blank(row.get("version_file")),
            _blank(row.get("status")) or "ERROR",
            _blank(row.get("error")),
        ),
    )
    return row


def list_results(scan_id: str) -> list[dict]:
    if not available():
        found = exec_op("version.results.list", {"scan_id": scan_id}) or {"items": []}
        return list(found.get("items") or [])
    rows = _run(
        """
        SELECT scan_id, ip, version, product_type, puc_dir, version_file, status, error
        FROM puc_aibot.version_results WHERE scan_id = %s
        """,
        (scan_id,),
    )
    return [
        {
            "scan_id": _blank(row.get("scan_id")),
            "ip": _blank(row.get("ip")),
            "version": _blank(row.get("version")),
            "product_type": _blank(row.get("product_type")),
            "puc_dir": _blank(row.get("puc_dir")),
            "version_file": _blank(row.get("version_file")),
            "status": _blank(row.get("status")),
            "error": _blank(row.get("error")),
        }
        for row in rows
    ]
