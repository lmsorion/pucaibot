"""author:AI_orion 配置手册、预览文件和版本关联的持久化存储。"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import tomllib
import unicodedata
import uuid

from pucaibot.common.errors import AppError, conflict, forbidden, invalid, missing, too_large, unavailable
from pucaibot.common.live_pg import config_path
from pucaibot.services.frs import client as frs

_LOG = logging.getLogger(__name__)
_SCHEMA = "puc_aibot"
_SCHEMA_LOCK = 0x5055434D414E554C
_SCHEMA_SETUP_LOCK = threading.Lock()
_SCHEMA_READY: set[tuple] = set()
_FILENAME_LOCK_NAMESPACE = 0x4D414E55
_PREVIEW_CACHE_LIMIT = 32 * 1024 * 1024
_PREVIEW_CACHE: dict[tuple[str, str], tuple[str, tuple[str, bytes]]] = {}
_PREVIEW_CACHE_BYTES = 0
_PREVIEW_CACHE_LOCK = threading.Lock()
MAX_FILE_SIZE = 30 * 1024 * 1024
MAX_PREVIEW_SIZE = 80 * 1024 * 1024
MAX_PREVIEW_FILES = 400
_MANUAL_COLUMNS = (
    "id", "title", "description", "filename", "content_type", "size",
    "preview_entry", "created_by", "created_by_name", "created_at", "updated_at",
)
_VERSION_COLUMNS = ("id", "name", "created_by", "created_at", "updated_at")
_DDL = (
    """CREATE TABLE IF NOT EXISTS {prefix}configuration_manuals (
        id TEXT PRIMARY KEY,
        title TEXT NOT NULL,
        description TEXT NOT NULL,
        filename TEXT NOT NULL,
        content_type TEXT NOT NULL,
        size BIGINT NOT NULL,
        preview_entry TEXT NOT NULL,
        created_by TEXT NOT NULL,
        created_by_name TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        metadata_search TEXT NOT NULL,
        body_search TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS {prefix}configuration_manual_versions (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        name_key TEXT NOT NULL UNIQUE,
        created_by TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS {prefix}configuration_manual_version_links (
        manual_id TEXT NOT NULL REFERENCES {prefix}configuration_manuals (id) ON DELETE CASCADE,
        version_id TEXT NOT NULL REFERENCES {prefix}configuration_manual_versions (id) ON DELETE CASCADE,
        PRIMARY KEY (manual_id, version_id)
    )""",
    """CREATE INDEX IF NOT EXISTS configuration_manual_links_version_idx
        ON {prefix}configuration_manual_version_links (version_id, manual_id)""",
    """CREATE TABLE IF NOT EXISTS {prefix}configuration_manual_files (
        manual_id TEXT NOT NULL REFERENCES {prefix}configuration_manuals (id) ON DELETE CASCADE,
        path TEXT NOT NULL,
        content_type TEXT NOT NULL,
        ftp_key TEXT NOT NULL DEFAULT '',
        size BIGINT NOT NULL DEFAULT 0,
        content {binary} NOT NULL,
        PRIMARY KEY (manual_id, path)
    )""",
    """CREATE TABLE IF NOT EXISTS {prefix}configuration_manual_cleanup (
        manual_id TEXT PRIMARY KEY,
        object_keys TEXT NOT NULL,
        created_at TEXT NOT NULL,
        attempted_at TEXT NOT NULL DEFAULT ''
    )""",
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _search_key(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def _filename_key(filename: str) -> str:
    folded = unicodedata.normalize("NFKC", filename).casefold()
    return unicodedata.normalize("NFKC", folded).strip()


def _text(value: str, field: str, limit: int, *, required: bool = False) -> str:
    if not isinstance(value, str) or "\0" in value:
        raise invalid(f"{field}须为有效文本")
    value = value.strip()
    if len(value) > limit or (required and not value):
        raise invalid(f"{field}为空或过长")
    return value


def _file_path(value: str) -> str:
    if (
        not isinstance(value, str) or len(value.encode("utf-8")) > 1024 or "\\" in value or ":" in value
        or any(ord(char) < 32 or ord(char) == 127 for char in value)
        or any(part in {"", ".", ".."} for part in value.split("/"))
    ):
        raise invalid("预览文件路径无效")
    return value


def _cache_get(key: tuple[str, str], ftp_key: str | None = None) -> tuple[str, bytes] | None:
    with _PREVIEW_CACHE_LOCK:
        cached = _PREVIEW_CACHE.get(key)
        if cached and (ftp_key is None or ftp_key == cached[0]):
            return cached[1]
    return None


def _cache_put(key: tuple[str, str], ftp_key: str, value: tuple[str, bytes]) -> None:
    global _PREVIEW_CACHE_BYTES
    size = len(value[1])
    if size > _PREVIEW_CACHE_LIMIT:
        return
    with _PREVIEW_CACHE_LOCK:
        previous = _PREVIEW_CACHE.pop(key, None)
        if previous:
            _PREVIEW_CACHE_BYTES -= len(previous[1][1])
        while _PREVIEW_CACHE and _PREVIEW_CACHE_BYTES + size > _PREVIEW_CACHE_LIMIT:
            _, removed = _PREVIEW_CACHE.popitem()
            _PREVIEW_CACHE_BYTES -= len(removed[1][1])
        _PREVIEW_CACHE[key] = (ftp_key, value)
        _PREVIEW_CACHE_BYTES += size


def _cache_invalidate(manual_id: str) -> None:
    global _PREVIEW_CACHE_BYTES
    with _PREVIEW_CACHE_LOCK:
        for key in [key for key in _PREVIEW_CACHE if key[0] == manual_id]:
            _PREVIEW_CACHE_BYTES -= len(_PREVIEW_CACHE.pop(key)[1][1])


def _ftp_key(manual_id: str, path: str) -> str:
    suffix = "original" if path == "" else "preview/" + path.strip("/")
    return f"configuration-manuals/{manual_id}/{suffix}"


def _store_blob(key: str, filename: str, content: bytes, user_id: str) -> None:
    # author:AI_orion 手册字节统一交给 FRS 写 FTP，PG 只记录 ftp_key、大小和检索索引。
    temp = None
    try:
        with tempfile.NamedTemporaryFile(prefix="manual-", suffix=".bin", delete=False) as handle:
            handle.write(content)
            temp = Path(handle.name)
        frs.stage_file(user_id or "system", uuid.uuid4().hex, filename, key, temp)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def _pull_blob(key: str, *, timeout: float | None = None) -> bytes:
    temp = Path(tempfile.gettempdir()) / ("manual-read-" + uuid.uuid4().hex + ".bin")
    try:
        frs.pull_to(key, temp, timeout=timeout)
        return temp.read_bytes()
    finally:
        temp.unlink(missing_ok=True)


def _store_files(manual_id: str, files: Mapping[str, tuple[str, bytes]], user_id: str) -> dict[str, tuple[str, int, str]]:
    stored = {}
    for path, (media, content) in files.items():
        key = _ftp_key(manual_id, path)
        filename = Path(path).name if path else "original.bin"
        _store_blob(key, filename, content, user_id)
        stored[path] = (media, len(content), key)
    return stored


def _sqlite_path() -> Path:
    override = os.environ.get("MANUALS_DB")
    data_home = os.environ.get("LOCALAPPDATA") if os.name == "nt" else os.environ.get("XDG_DATA_HOME")
    default_base = Path(data_home) if data_home else Path.home() / ".local" / "share"
    path = Path(override) if override else default_base / "pucaibot" / "manuals.sqlite3"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _postgres(path: str):
    import psycopg
    from psycopg.rows import dict_row

    with open(path, "rb") as handle:
        settings = tomllib.load(handle)
    pg = (settings.get("storage") or {}).get("postgres") or {}
    if pg.get("schema", "").strip() != _SCHEMA or not all(pg.get(key) for key in ("host", "database", "user")):
        raise unavailable("配置手册 PostgreSQL 配置不完整")
    return psycopg.connect(
        host=pg["host"], port=int(pg.get("port") or 5432), dbname=pg["database"],
        user=pg["user"], password=pg.get("password") or "", sslmode=pg.get("sslmode") or "disable",
        connect_timeout=8, row_factory=dict_row,
    )


class _Connection:
    def __init__(self, conn, live: bool) -> None:
        self.conn = conn
        self.live = live
        self.prefix = f"{_SCHEMA}." if live else ""

    def query(self, statement: str, params=(), *, binary: bool = False) -> list[dict]:
        sql = statement.replace("{prefix}", self.prefix)
        cursor = self.conn.cursor(binary=True) if self.live and binary else self.conn.cursor()
        try:
            cursor.execute(sql if self.live else sql.replace("%s", "?"), params)
            return [dict(row) for row in cursor.fetchall()] if cursor.description else []
        finally:
            cursor.close()

    def insert_files(self, manual_id: str, files: Mapping[str, tuple[str, int, str]]) -> None:
        statement = """INSERT INTO {prefix}configuration_manual_files
                       (manual_id, path, content_type, size, ftp_key, content)
                       VALUES (%s, %s, %s, %s, %s, %s)"""
        sql = statement.replace("{prefix}", self.prefix)
        cursor = self.conn.cursor()
        try:
            if not self.live:
                sql = sql.replace("%s", "?")
            for path, (media, size, ftp_key) in files.items():
                cursor.execute(sql, (manual_id, path, media, size, ftp_key, b""))
        finally:
            cursor.close()

    def ensure_schema(self) -> None:
        if self.live:
            self.query("SELECT pg_advisory_xact_lock(%s)", (_SCHEMA_LOCK,))
            names = tuple(
                self.prefix + name for name in (
                    "configuration_manuals", "configuration_manual_versions",
                    "configuration_manual_version_links", "configuration_manual_files",
                    "configuration_manual_links_version_idx", "configuration_manual_cleanup",
                )
            )
            present = self.query(
                """SELECT count(*) AS count FROM unnest(%s::text[]) AS names(name)
                   WHERE to_regclass(name) IS NOT NULL""",
                (list(names),),
            )[0]["count"]
            columns = {(row["table_name"], row["column_name"]) for row in self.query(
                """SELECT table_name, column_name FROM information_schema.columns
                   WHERE table_schema = %s
                   AND ((table_name = 'configuration_manual_files' AND column_name IN ('ftp_key', 'size'))
                     OR (table_name = 'configuration_manuals' AND column_name = 'created_by_name'))""",
                (_SCHEMA,),
            )}
            if present == len(names) and len(columns) == 3:
                self.conn.commit()
                return
        else:
            self.query("BEGIN IMMEDIATE")
        binary = "BYTEA" if self.live else "BLOB"
        for statement in _DDL:
            self.query(statement.replace("{binary}", binary))
        if not self.live:
            columns = {
                (table, row["name"])
                for table in ("configuration_manuals", "configuration_manual_files")
                for row in self.query(f"PRAGMA table_info({table})")
            }
        missing_columns = (
            ("configuration_manual_files", "ftp_key", "TEXT NOT NULL DEFAULT ''"),
            ("configuration_manual_files", "size", "BIGINT NOT NULL DEFAULT 0"),
            ("configuration_manuals", "created_by_name", "TEXT NOT NULL DEFAULT ''"),
        )
        for table, column_name, column_type in missing_columns:
            if (table, column_name) not in columns:
                exists = " IF NOT EXISTS" if self.live else ""
                self.query(f"ALTER TABLE {{prefix}}{table} ADD COLUMN{exists} {column_name} {column_type}")
        self.conn.commit()


def _ensure_new_filename(db: _Connection, filename: str, excluded_id: str = "") -> None:
    key = _filename_key(filename)
    if db.live:
        db.query("SELECT pg_advisory_xact_lock(%s, hashtext(%s))", (_FILENAME_LOCK_NAMESPACE, key))
    elif not db.conn.in_transaction:
        db.query("BEGIN IMMEDIATE")
    # author:AI_orion 同时校验历史文件名，保留已有记录。
    rows = db.query("SELECT filename FROM {prefix}configuration_manuals WHERE id <> %s", (excluded_id,))
    if any(_filename_key(row["filename"]) == key for row in rows):
        if excluded_id:
            raise conflict("同名配置手册已存在，请使用其他文件名")
        raise conflict("同名配置手册已存在，请改名后重新上传")


@contextmanager
def _database(*, new_filename: str | None = None, write: bool = False):
    path = config_path()
    live = os.path.lexists(path)
    conn = None
    try:
        if live:
            conn = _postgres(path)
            if new_filename is not None or write:
                from psycopg import IsolationLevel

                # author:AI_orion 获得文件名锁后重新读取其他上传已提交的记录。
                conn.isolation_level = IsolationLevel.READ_COMMITTED
            info = conn.info
            schema_key = ("postgres", info.host, info.port, info.dbname, info.user)
        else:
            local_path = _sqlite_path().resolve()
            conn = sqlite3.connect(local_path, timeout=8)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            identity = local_path.stat()
            schema_key = ("sqlite", local_path, identity.st_dev, identity.st_ino)
        db = _Connection(conn, live)
        # author:AI_orion 每个进程只对同一数据库检查一次手册表，避免目录查询被 ALTER TABLE 阻塞。
        with _SCHEMA_SETUP_LOCK:
            if schema_key not in _SCHEMA_READY:
                db.ensure_schema()
                _SCHEMA_READY.add(schema_key)
        if new_filename is not None:
            _ensure_new_filename(db, new_filename)
        elif write and not live:
            db.query("BEGIN IMMEDIATE")
        yield db
        conn.commit()
    except AppError:
        if conn is not None:
            conn.rollback()
        raise
    except Exception as exc:
        if conn is not None:
            conn.rollback()
        _LOG.warning("配置手册数据库操作失败（%s）", type(exc).__name__)
        raise unavailable("配置手册数据库操作失败") from exc
    finally:
        if conn is not None:
            conn.close()


def _manual_rows(db: _Connection, conditions: str = "", params=()) -> list[dict]:
    manual_fields = ", ".join("m." + name for name in _MANUAL_COLUMNS)
    rows = db.query(
        f"""SELECT {manual_fields}, (m.body_search <> '') AS preview_has_text,
                   v.id AS version_id, v.name AS version_name
            FROM {{prefix}}configuration_manuals m
            LEFT JOIN {{prefix}}configuration_manual_version_links l ON l.manual_id = m.id
            LEFT JOIN {{prefix}}configuration_manual_versions v ON v.id = l.version_id
            {conditions}
            ORDER BY m.created_at DESC, m.id, v.name_key, v.id""",
        params,
    )
    manuals: dict[str, dict] = {}
    for row in rows:
        manual = manuals.get(row["id"])
        if manual is None:
            manual = {name: row[name] for name in _MANUAL_COLUMNS}
            manual["preview_has_text"] = bool(row["preview_has_text"])
            manual["version_ids"] = []
            manual["versions"] = []
            manuals[row["id"]] = manual
        if row["version_id"] is not None:
            manual["version_ids"].append(row["version_id"])
            manual["versions"].append({"id": row["version_id"], "name": row["version_name"]})
    return list(manuals.values())


def _list_manuals(db: _Connection, version_id: str | None, q: str) -> list[dict]:
    conditions = []
    params = []
    if version_id:
        conditions.append(
            """EXISTS (SELECT 1 FROM {prefix}configuration_manual_version_links f
                       WHERE f.manual_id = m.id AND f.version_id = %s)"""
        )
        params.append(_text(version_id, "版本编号", 200, required=True))
    key = _search_key(_text(q, "搜索词", 200))
    if key:
        literal = key.replace("!", "!!").replace("%", "!%").replace("_", "!_")
        pattern = f"%{literal}%"
        conditions.append(
            """(m.metadata_search LIKE %s ESCAPE '!' OR m.body_search LIKE %s ESCAPE '!'
                OR EXISTS (
                    SELECT 1 FROM {prefix}configuration_manual_version_links s
                    JOIN {prefix}configuration_manual_versions sv ON sv.id = s.version_id
                    WHERE s.manual_id = m.id AND sv.name_key LIKE %s ESCAPE '!'
                ))"""
        )
        params.extend((pattern, pattern, pattern))
    where = "WHERE " + " AND ".join(conditions) if conditions else ""
    return _manual_rows(db, where, params)


def list_manuals(version_id: str | None = None, q: str = "") -> list[dict]:
    with _database() as db:
        return _list_manuals(db, version_id, q)


def list_catalog(q: str = "", page: int = 1, page_size: int = 10) -> dict:
    with _database() as db:
        if not db.live:
            db.query("BEGIN")
        manuals = _list_manuals(db, None, q)
        matched_ids = {identifier for manual in manuals for identifier in manual["version_ids"]}
        versions = [row for row in _list_versions(db) if row["id"] in matched_ids]
        if db.live and versions and db.query("SELECT to_regclass('puc_aibot.release_versions') AS table_name")[0]["table_name"]:
            releases = db.query("SELECT id, name_key, release_date FROM {prefix}release_versions")
            dates = {row["name_key"]: row["release_date"] for row in releases}
            dates_by_id = {row["id"]: row["release_date"] for row in releases}
            versions.sort(key=lambda row: dates_by_id.get(row["id"], dates.get(_search_key(row["name"]), "")), reverse=True)
        pages = max(1, (len(versions) + page_size - 1) // page_size)
        page = min(page, pages)
        visible = versions[(page - 1) * page_size:page * page_size]
        visible_ids = {row["id"] for row in visible}
        return {
            "manuals": [row for row in manuals if visible_ids.intersection(row["version_ids"])],
            "versions": visible,
            "pagination": {"page": page, "pages": pages, "total": len(versions)},
        }


def backfill_uploader_names() -> None:
    from pucaibot.services.authorization import repo as accounts

    with _database() as db:
        rows = db.query(
            """SELECT DISTINCT created_by FROM {prefix}configuration_manuals
               WHERE created_by <> '' AND created_by_name = ''""",
        )
    if not rows:
        return
    names = {row["username"]: row["display_name"] for row in accounts.directory_users()}
    names.update({row["id"]: row["display_name"] for row in accounts.remembered_accounts()
                  if row["display_name"] and row["display_name"] != row["id"]})
    with _database() as db:
        for row in rows:
            user_id = row["created_by"]
            name = (names.get(user_id) or "").strip()
            if name and name != user_id:
                db.query(
                    """UPDATE {prefix}configuration_manuals SET created_by_name = %s
                       WHERE created_by = %s AND created_by_name = ''""",
                    (name, user_id),
                )


def _get_manual(db: _Connection, manual_id: str) -> dict:
    rows = _manual_rows(db, "WHERE m.id = %s", (manual_id,))
    if not rows:
        raise missing("配置手册不存在")
    return rows[0]


def get_manual(manual_id: str) -> dict:
    manual_id = _text(manual_id, "手册编号", 200, required=True)
    with _database() as db:
        return _get_manual(db, manual_id)


def _manual_for_change(db: _Connection, manual_id: str, actor_id: str, is_admin: bool) -> dict:
    lock = " FOR UPDATE" if db.live else ""
    rows = db.query(
        """SELECT created_by, filename, description FROM {prefix}configuration_manuals
           WHERE id = %s""" + lock,
        (manual_id,),
    )
    if not rows:
        raise missing("配置手册不存在")
    row = rows[0]
    if not actor_id or (row["created_by"] != actor_id and not is_admin):
        raise forbidden("只能管理自己上传的配置手册")
    return row


def rename_manual(manual_id: str, filename: str, *, actor_id: str, is_admin: bool) -> dict:
    manual_id = _text(manual_id, "手册编号", 200, required=True)
    filename = _text(filename, "文件名", 255, required=True)
    if any(char in filename for char in "/\\:") or any(ord(char) < 32 or ord(char) == 127 for char in filename):
        raise invalid("配置手册文件名无效")
    with _database(write=True) as db:
        current = _manual_for_change(db, manual_id, actor_id, is_admin)
        old_filename = current["filename"]
        stem, suffix = os.path.splitext(filename)
        old_suffix = os.path.splitext(old_filename)[1]
        if not stem.strip(". ") or not suffix or suffix.casefold() != old_suffix.casefold():
            raise invalid("改名时须保留文件扩展名")
        filename = stem + old_suffix
        if filename == old_filename:
            return _get_manual(db, manual_id)
        _ensure_new_filename(db, filename, manual_id)
        metadata = _search_key(" ".join((filename, filename, current["description"])))
        db.query(
            """UPDATE {prefix}configuration_manuals
               SET title = %s, filename = %s, metadata_search = %s, updated_at = %s
               WHERE id = %s""",
            (filename, filename, metadata, _now(), manual_id),
        )
        return _get_manual(db, manual_id)


def update_manual(
    manual_id: str, filename: str, version_ids: Iterable[str], *, actor_id: str, is_admin: bool,
) -> dict:
    manual_id = _text(manual_id, "手册编号", 200, required=True)
    filename = _text(filename, "文件名", 255, required=True)
    ids = _version_ids(version_ids)
    if not ids:
        raise invalid("请至少选择一个适用版本")
    if any(char in filename for char in "/\\:") or any(ord(char) < 32 or ord(char) == 127 for char in filename):
        raise invalid("配置手册文件名无效")
    with _database(write=True) as db:
        current = _manual_for_change(db, manual_id, actor_id, is_admin)
        old_filename = current["filename"]
        stem, suffix = os.path.splitext(filename)
        old_suffix = os.path.splitext(old_filename)[1]
        if not stem.strip(". ") or not suffix or suffix.casefold() != old_suffix.casefold():
            raise invalid("改名时须保留文件扩展名")
        filename = stem + old_suffix
        if filename != old_filename:
            _ensure_new_filename(db, filename, manual_id)
            metadata = _search_key(" ".join((filename, filename, current["description"])))
            db.query(
                """UPDATE {prefix}configuration_manuals
                   SET title = %s, filename = %s, metadata_search = %s, updated_at = %s WHERE id = %s""",
                (filename, filename, metadata, _now(), manual_id),
            )
        ids = _sync_release_versions(db, ids)
        db.query("DELETE FROM {prefix}configuration_manual_version_links WHERE manual_id = %s", (manual_id,))
        _add_links(db, manual_id, ids)
        return _get_manual(db, manual_id)


def cleanup_manual_files(manual_id: str, object_keys: str) -> bool:
    try:
        keys = json.loads(object_keys)
        batch_size = MAX_PREVIEW_FILES + 1
        for offset in range(0, len(keys), batch_size):
            frs.delete_manual_files(manual_id, keys[offset:offset + batch_size])
        with _database() as db:
            db.query("DELETE FROM {prefix}configuration_manual_cleanup WHERE manual_id = %s", (manual_id,))
    except Exception as exc:
        _LOG.warning("配置手册文件清理暂未完成 manual=%s error=%s", manual_id, type(exc).__name__)
        try:
            with _database() as db:
                db.query(
                    "UPDATE {prefix}configuration_manual_cleanup SET attempted_at = %s WHERE manual_id = %s",
                    (_now(), manual_id),
                )
        except AppError:
            pass
        return False
    return True


def drain_manual_cleanup(limit: int = 8) -> int:
    with _database() as db:
        rows = db.query(
            """SELECT manual_id, object_keys FROM {prefix}configuration_manual_cleanup
               ORDER BY attempted_at, created_at, manual_id LIMIT %s""",
            (max(1, min(limit, 50)),),
        )
    return sum(cleanup_manual_files(row["manual_id"], row["object_keys"]) for row in rows)


def delete_manual(manual_id: str, *, actor_id: str, is_admin: bool) -> str:
    manual_id = _text(manual_id, "手册编号", 200, required=True)
    object_keys = ""
    with _database(write=True) as db:
        _manual_for_change(db, manual_id, actor_id, is_admin)
        files = db.query(
            """SELECT DISTINCT ftp_key FROM {prefix}configuration_manual_files
               WHERE manual_id = %s AND ftp_key <> '' ORDER BY ftp_key""",
            (manual_id,),
        )
        if files:
            object_keys = json.dumps([row["ftp_key"] for row in files], ensure_ascii=False)
            db.query(
                """INSERT INTO {prefix}configuration_manual_cleanup (manual_id, object_keys, created_at)
                   VALUES (%s, %s, %s)""",
                (manual_id, object_keys, _now()),
            )
        db.query("DELETE FROM {prefix}configuration_manuals WHERE id = %s", (manual_id,))
    _cache_invalidate(manual_id)
    return object_keys


def _version_ids(version_ids: Iterable[str]) -> tuple[str, ...]:
    if isinstance(version_ids, (str, bytes)):
        raise invalid("关联版本必须为编号列表")
    try:
        return tuple(dict.fromkeys(_text(value, "版本编号", 200, required=True) for value in version_ids))
    except TypeError as exc:
        raise invalid("关联版本必须为编号列表") from exc


def _add_links(db: _Connection, manual_id: str, version_ids: tuple[str, ...]) -> None:
    for version_id in sorted(version_ids):
        rows = db.query(
            """INSERT INTO {prefix}configuration_manual_version_links (manual_id, version_id)
               SELECT %s, id FROM {prefix}configuration_manual_versions WHERE id = %s
               RETURNING version_id""",
            (manual_id, version_id),
        )
        if not rows:
            raise invalid("所选版本不存在")


def _sync_release_versions(db: _Connection, version_ids: tuple[str, ...]) -> tuple[str, ...]:
    # author:AI_orion 配置手册版本选择以独立版本管理为源，本表只保留关联所需快照。
    from pucaibot.services.version_management import repo as version_repo

    synced = []
    now = _now()
    for version_id in version_ids:
        legacy = db.query(
            "SELECT id FROM {prefix}configuration_manual_versions WHERE id = %s",
            (version_id,),
        )
        if legacy:
            synced.append(version_id)
            continue
        try:
            release = version_repo.get_version(version_id)
        except (AppError, OSError):
            raise invalid("所选版本不存在")
        name = _text(release["name"], "版本名称", 200, required=True)
        key = _search_key(name)
        existing = db.query(
            "SELECT id FROM {prefix}configuration_manual_versions WHERE id = %s OR name_key = %s ORDER BY CASE WHEN id = %s THEN 0 ELSE 1 END LIMIT 1",
            (version_id, key, version_id),
        )
        if existing:
            link_id = existing[0]["id"]
            db.query(
                "UPDATE {prefix}configuration_manual_versions SET name = %s, name_key = %s, updated_at = %s WHERE id = %s",
                (name, key, now, link_id),
            )
        else:
            link_id = version_id
            db.query(
                """INSERT INTO {prefix}configuration_manual_versions
                   (id, name, name_key, created_by, created_at, updated_at)
                   VALUES (%s, %s, %s, %s, %s, %s)""",
                (link_id, name, key, "version-management", now, now),
            )
        synced.append(link_id)
    return tuple(dict.fromkeys(synced))


def _preview_files(assets: Mapping[str, tuple[str, bytes]]) -> dict[str, tuple[str, bytes]]:
    if not isinstance(assets, Mapping):
        raise invalid("手册预览文件无效")
    if len(assets) > MAX_PREVIEW_FILES:
        raise too_large("手册预览文件数量超出限制")
    total = 0
    files = {}
    for path, file in assets.items():
        if not isinstance(file, tuple) or len(file) != 2 or not isinstance(file[1], bytes):
            raise invalid("手册预览文件无效")
        media, content = file
        total += len(content)
        if len(content) > MAX_FILE_SIZE or total > MAX_PREVIEW_SIZE:
            raise too_large("手册预览文件超出大小限制")
        files[_file_path(path)] = (_text(media, "文件类型", 255, required=True), content)
    return files


def create_manual(
    *, title: str, filename: str, content_type: str, original: bytes, preview_entry: str,
    assets: Mapping[str, tuple[str, bytes]], version_ids: Iterable[str] = (),
    description: str = "", created_by: str = "", created_by_name: str = "", search_text: str = "",
    replace_id: str = "", is_admin: bool = False,
) -> dict:
    title = _text(title, "手册名称", 255, required=True)
    filename = _text(filename, "文件名", 255, required=True)
    content_type = _text(content_type, "文件类型", 255, required=True)
    description = _text(description, "手册说明", 4000)
    created_by = _text(created_by, "上传人", 200)
    created_by_name = _text(created_by_name, "上传人名称", 255)
    ids = _version_ids(version_ids)
    if not ids and not replace_id:
        raise invalid("请选择至少一个适用版本")
    preview_entry = _file_path(preview_entry)
    if not isinstance(original, bytes) or not original:
        raise invalid("手册原始文件为空或无效")
    if len(original) > MAX_FILE_SIZE:
        raise too_large("手册原始文件超出大小限制")
    files = _preview_files(assets)
    if preview_entry not in files:
        raise invalid("缺少预览入口文件")
    if not isinstance(search_text, str):
        raise invalid("手册正文索引无效")

    if replace_id:
        with _database() as db:
            _manual_for_change(db, replace_id, created_by, is_admin)
    manual_id = replace_id or uuid.uuid4().hex
    now = _now()
    metadata = _search_key(" ".join((title, filename, description)))
    body = _search_key(search_text[:1024 * 1024].replace("\0", " "))
    if replace_id:
        generation = "_replacement/" + uuid.uuid4().hex
        original_key = _ftp_key(manual_id, generation + "/_original")
        _store_blob(original_key, filename, original, created_by)
        stored = {"": (content_type, len(original), original_key)}
        for path, (media, content) in files.items():
            key = original_key
            if content != original:
                key = _ftp_key(manual_id, generation + "/" + path)
                _store_blob(key, filename, content, created_by)
            stored[path] = (media, len(content), key)
        with _database(write=True) as db:
            current = _manual_for_change(db, manual_id, created_by, is_admin)
            download_name = current["filename"]
            if Path(download_name).suffix.lower() not in {".html", ".htm"}:
                download_name = str(Path(download_name).with_suffix(".html"))
                _ensure_new_filename(db, download_name, manual_id)
            old = db.query(
                "SELECT DISTINCT ftp_key FROM {prefix}configuration_manual_files WHERE manual_id = %s AND ftp_key <> ''",
                (manual_id,),
            )
            db.query("DELETE FROM {prefix}configuration_manual_files WHERE manual_id = %s", (manual_id,))
            db.insert_files(manual_id, stored)
            db.query(
                """UPDATE {prefix}configuration_manuals SET content_type = %s, size = %s,
                   preview_entry = %s, updated_at = %s, body_search = %s, filename = %s,
                   title = %s, metadata_search = %s WHERE id = %s""",
                (content_type, len(original), preview_entry, now, body, download_name, download_name,
                 _search_key(" ".join((download_name, current["description"]))), manual_id),
            )
            result = _get_manual(db, manual_id)
        _cache_invalidate(manual_id)
        if old:
            try:
                frs.delete_manual_files(manual_id, [row["ftp_key"] for row in old])
            except Exception:
                _LOG.warning("配置手册旧文件清理失败 manual=%s", manual_id)
        return result
    original_rows = _store_files(manual_id, {"": (content_type, original)}, created_by)
    original_key = original_rows[""][2]
    stored_files = dict(original_rows)
    for path, (media, content) in files.items():
        if content == original:
            stored_files[path] = (media, len(content), original_key)
        else:
            stored_files.update(_store_files(manual_id, {path: (media, content)}, created_by))
    with _database(new_filename=filename) as db:
        db.query(
            """INSERT INTO {prefix}configuration_manuals (
                   id, title, description, filename, content_type, size, preview_entry,
                   created_by, created_by_name, created_at, updated_at, metadata_search, body_search
               ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            (manual_id, title, description, filename, content_type, len(original),
             preview_entry, created_by, created_by_name, now, now, metadata, body),
        )
        ids = _sync_release_versions(db, ids)
        _add_links(db, manual_id, ids)
        db.insert_files(manual_id, stored_files)
        return _get_manual(db, manual_id)


def get_original(manual_id: str, *, timeout: float | None = None) -> tuple[str, str, bytes]:
    manual_id = _text(manual_id, "手册编号", 200, required=True)
    with _database(write=True) as db:
        lock = " FOR SHARE OF m" if db.live else ""
        rows = db.query(
            """SELECT m.filename, f.content_type, f.ftp_key, f.content
               FROM {prefix}configuration_manuals m
               JOIN {prefix}configuration_manual_files f ON f.manual_id = m.id
               WHERE m.id = %s AND f.path = ''""" + lock,
            (manual_id,), binary=True,
        )
        if not rows:
            raise missing("配置手册不存在")
        row = rows[0]
        key = str(row.get("ftp_key") or "")
        if key:
            content = _pull_blob(key) if timeout is None else _pull_blob(key, timeout=timeout)
            return row["filename"], row["content_type"], content
        content = bytes(row["content"])
        if not content:
            raise missing("配置手册原文件不存在")
        key = _ftp_key(manual_id, "")
        _store_blob(key, row["filename"], content, "system")
        db.query(
            "UPDATE {prefix}configuration_manual_files SET ftp_key = %s, size = %s, content = %s WHERE manual_id = %s AND path = ''",
            (key, len(content), b"", manual_id),
        )
        return row["filename"], row["content_type"], content


def get_preview_asset(manual_id: str, path: str) -> tuple[str, bytes]:
    manual_id = _text(manual_id, "手册编号", 200, required=True)
    path = _file_path(path)
    cache_key = (manual_id, path)
    cached = _cache_get(cache_key)
    # author:AI_orion 每次确认手册和资源仍存在，其他副本的缓存也会随删除失效。
    with _database(write=cached is None) as db:
        lock = " FOR SHARE OF m" if db.live else ""
        rows = db.query(
            """SELECT f.content_type, f.ftp_key, f.content FROM {prefix}configuration_manual_files f
                JOIN {prefix}configuration_manuals m ON m.id = f.manual_id
                WHERE m.id = %s AND f.path = %s""" + lock,
            (manual_id, path), binary=True,
        )
        if not rows:
            _cache_invalidate(manual_id)
            raise missing("配置手册预览文件不存在")
        media = rows[0]["content_type"]
        ftp_key = str(rows[0].get("ftp_key") or "")
        cached = _cache_get(cache_key, ftp_key) if ftp_key else None
        if cached is not None:
            return cached
        content = _pull_blob(ftp_key) if ftp_key else bytes(rows[0]["content"])
        if not content:
            raise missing("配置手册预览文件不存在")
        if not ftp_key:
            key = _ftp_key(manual_id, path)
            _store_blob(key, Path(path).name, content, "system")
            db.query(
                """UPDATE {prefix}configuration_manual_files
                   SET ftp_key = %s, size = %s, content = %s WHERE manual_id = %s AND path = %s""",
                (key, len(content), b"", manual_id, path),
            )
        value = (media, content)
        if ftp_key:
            _cache_put(cache_key, ftp_key, value)
        return value


def migrate_legacy_files() -> dict:
    # author:AI_orion HAS 启动后把历史 PG 二进制搬到 FRS/FTP；单条失败不阻塞其余手册。
    with _database() as db:
        rows = db.query(
            """SELECT f.manual_id, f.path, m.filename
               FROM {prefix}configuration_manual_files f
               JOIN {prefix}configuration_manuals m ON m.id = f.manual_id
               WHERE f.ftp_key = '' AND length(f.content) > 0
               ORDER BY f.manual_id, CASE WHEN f.path = '' THEN 0 ELSE 1 END, f.path"""
        )
    moved = 0
    failed = 0
    for row in rows:
        try:
            if row["path"] == "":
                get_original(row["manual_id"])
            else:
                get_preview_asset(row["manual_id"], row["path"])
            moved += 1
        except Exception:
            failed += 1
            _LOG.exception("manual file migration failed manual=%s path=%s", row["manual_id"], row["path"])
    with _database() as db:
        resources = db.query(
            "SELECT manual_id, path FROM {prefix}configuration_manual_files WHERE path <> '' ORDER BY manual_id, path"
        )

    def warm(row: dict) -> bool:
        try:
            get_preview_asset(row["manual_id"], row["path"])
            return True
        except Exception:
            _LOG.exception("manual preview warmup failed manual=%s path=%s", row["manual_id"], row["path"])
            return False

    warmed = 0
    # author:AI_orion FTP 首次连接有固定耗时，启动后并行预热全部预览资源，避免首位用户等待。
    with ThreadPoolExecutor(max_workers=4, thread_name_prefix="manual-warm") as workers:
        futures = [workers.submit(warm, row) for row in resources]
        for future in as_completed(futures):
            warmed += int(future.result())
    return {"found": len(rows), "moved": moved, "failed": failed, "warmed": warmed}


def _list_versions(db: _Connection) -> list[dict]:
    fields = ", ".join("v." + name for name in _VERSION_COLUMNS)
    group = fields + ", v.name_key"
    return db.query(
        f"""SELECT {fields}, count(l.manual_id) AS manual_count
            FROM {{prefix}}configuration_manual_versions v
            LEFT JOIN {{prefix}}configuration_manual_version_links l ON l.version_id = v.id
            GROUP BY {group}
            ORDER BY v.name_key, v.id"""
    )


def list_versions() -> list[dict]:
    with _database() as db:
        return _list_versions(db)


def create_version(name: str, *, created_by: str = "") -> dict:
    name = _text(name, "版本名称", 120, required=True)
    created_by = _text(created_by, "创建人", 200)
    identifier = uuid.uuid4().hex
    now = _now()
    with _database() as db:
        rows = db.query(
            """INSERT INTO {prefix}configuration_manual_versions
                   (id, name, name_key, created_by, created_at, updated_at)
               VALUES (%s, %s, %s, %s, %s, %s)
               ON CONFLICT (name_key) DO NOTHING
               RETURNING id, name, created_by, created_at, updated_at""",
            (identifier, name, _search_key(name), created_by, now, now),
        )
        if not rows:
            raise conflict("版本名称已存在")
        return dict(rows[0], manual_count=0)
