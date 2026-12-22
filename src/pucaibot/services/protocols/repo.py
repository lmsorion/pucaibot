"""协议速览文档的事务存储与服务分类管理。"""
from __future__ import annotations

from collections.abc import Mapping
from contextlib import contextmanager
from datetime import datetime, timezone
import html as html_lib
import logging
import os
from pathlib import Path, PurePosixPath
import re
import sqlite3
import threading
import tomllib
import unicodedata
import uuid

from pucaibot.common.errors import AppError, forbidden, invalid, missing, too_large, unauthorized, unavailable
from pucaibot.common.live_pg import config_path

_LOG = logging.getLogger(__name__)
_SCHEMA = "puc_aibot"
_SCHEMA_LOCK = 0x50554350524F544F
_SCHEMA_SETUP_LOCK = threading.Lock()
_SCHEMA_READY: set[tuple] = set()
_PROTOCOL_COLUMNS = ", ".join((
    "id", "service_name", "title", "description", "filename",
    "uploader", "updated_at", "size", "created_by",
))
_TITLE_RE = re.compile(r"<title\b[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
MAX_FILE_SIZE = 30 * 1024 * 1024
_DDL = (
    """CREATE TABLE IF NOT EXISTS {prefix}protocol_documents (
        id TEXT PRIMARY KEY,
        service_name TEXT NOT NULL,
        title TEXT NOT NULL,
        description TEXT NOT NULL DEFAULT '',
        filename TEXT NOT NULL,
        uploader TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        size BIGINT NOT NULL,
        created_by TEXT NOT NULL,
        search_key TEXT NOT NULL
    )""",
    """CREATE INDEX IF NOT EXISTS protocol_documents_service_idx
        ON {prefix}protocol_documents (service_name, updated_at DESC, id)""",
    """CREATE TABLE IF NOT EXISTS {prefix}protocol_document_content (
        protocol_id TEXT PRIMARY KEY REFERENCES {prefix}protocol_documents (id) ON DELETE CASCADE,
        original {binary} NOT NULL,
        html_text TEXT NOT NULL
    )""",
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _search_key(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def _metadata_key(row: Mapping) -> str:
    keys = ("service_name", "title", "description", "filename", "uploader", "created_by")
    return _search_key(" ".join(str(row.get(key) or "") for key in keys))


def _text(value, label: str, limit: int, *, required: bool = True) -> str:
    if not isinstance(value, str) or any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise invalid(f"{label}须为有效文本")
    value = value.strip()
    if len(value) > limit or (required and not value):
        raise invalid(f"{label}为空或过长")
    return value


def _description(value) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise invalid("协议说明须为有效文本")
    cleaned = value.replace("\r\n", "\n").replace("\r", "\n").strip()
    if any((ord(char) < 32 and char not in ("\n", "\t")) or ord(char) == 127 for char in cleaned):
        raise invalid("协议说明包含无效字符")
    if len(cleaned) > 500:
        raise invalid("协议说明不能超过 500 字")
    return cleaned


def _filename(value: str) -> str:
    raw = value.replace("\\", "/").rsplit("/", 1)[-1] if isinstance(value, str) else value
    filename = _text(raw, "文件名", 255)
    if any(char in filename for char in '/\\:*?"<>|'):
        raise invalid("协议文件名无效")
    suffix = PurePosixPath(filename).suffix.lower()
    if suffix not in {".html", ".htm"}:
        raise invalid("仅支持上传 HTML 格式协议文件（.html / .htm）")
    return filename


def decode_html(original: bytes) -> str:
    if not isinstance(original, bytes) or not original:
        raise invalid("协议文件内容为空")
    if len(original) > MAX_FILE_SIZE:
        raise too_large("单个协议文件不能超过 30 MiB")
    if b"\x00" in original:
        raise invalid("协议文件包含二进制空字节，请上传有效的 HTML 文本文件")
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            text = original.decode(encoding)
            if text.strip():
                return text
        except UnicodeDecodeError:
            continue
    text = original.decode("utf-8", errors="replace")
    if not text.strip():
        raise invalid("协议文件内容为空")
    return text


def extract_html_title(html_text: str, filename: str) -> str:
    match = _TITLE_RE.search(html_text[:65536])
    if match:
        candidate = " ".join(html_lib.unescape(match.group(1)).split()).strip()
        if candidate and not any(ord(c) < 32 or ord(c) == 127 for c in candidate):
            return candidate[:200]
    stem = PurePosixPath(filename).stem.strip()
    return (stem or filename)[:200]


def _actor_id(actor: dict) -> str:
    if not actor or not actor.get("id"):
        raise unauthorized()
    return _text(actor["id"], "账号", 200)


def _uploader_name(actor: dict) -> str:
    raw = actor.get("display_name") or actor.get("username") or actor.get("id") or ""
    return _text(str(raw), "上传人", 200)


def _sqlite_path() -> Path:
    data_home = os.environ.get("LOCALAPPDATA") if os.name == "nt" else os.environ.get("XDG_DATA_HOME")
    base = Path(data_home) if data_home else Path.home() / ".local" / "share"
    path = Path(os.environ.get("PROTOCOLS_DB") or base / "pucaibot" / "protocols.sqlite3").resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _postgres(path: str):
    import psycopg
    from psycopg.rows import dict_row

    with open(path, "rb") as config:
        settings = tomllib.load(config)
    pg = (settings.get("storage") or {}).get("postgres") or {}
    if str(pg.get("schema") or "").strip() != _SCHEMA or not all(pg.get(key) for key in ("host", "database", "user")):
        raise unavailable("协议速览 PostgreSQL 配置不完整")
    return psycopg.connect(
        host=pg["host"], port=int(pg.get("port") or 5432), dbname=pg["database"],
        user=pg["user"], password=pg.get("password") or "", sslmode=pg.get("sslmode") or "disable",
        connect_timeout=8, row_factory=dict_row,
    )


class _Connection:
    def __init__(self, connection, live: bool) -> None:
        self.conn = connection
        self.live = live
        self.prefix = f"{_SCHEMA}." if live else ""

    def query(self, template: str, params=(), *, binary: bool = False) -> list[dict]:
        sql = template.replace("{prefix}", self.prefix)
        cursor = self.conn.cursor(binary=True) if self.live and binary else self.conn.cursor()
        try:
            cursor.execute(sql if self.live else sql.replace("%s", "?"), params)
            return [dict(row) for row in cursor.fetchall()] if cursor.description else []
        finally:
            cursor.close()

    def ensure_schema(self) -> None:
        if self.live:
            self.query("SELECT pg_advisory_xact_lock(%s)", (_SCHEMA_LOCK,))
        else:
            self.query("BEGIN IMMEDIATE")
        binary = "BYTEA" if self.live else "BLOB"
        for statement in _DDL:
            self.query(statement.replace("{binary}", binary))
        self.conn.commit()


@contextmanager
def _database(*, write: bool = False):
    path = config_path()
    live = os.path.lexists(path)
    conn = None
    try:
        if live:
            conn = _postgres(path)
            info = conn.info
            identity = ("postgres", info.host, info.port, info.dbname, info.user)
        else:
            local_path = _sqlite_path()
            conn = sqlite3.connect(local_path, timeout=8)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            stat = local_path.stat()
            identity = ("sqlite", local_path, stat.st_dev, stat.st_ino)
        db = _Connection(conn, live)
        with _SCHEMA_SETUP_LOCK:
            if identity not in _SCHEMA_READY:
                db.ensure_schema()
                _SCHEMA_READY.add(identity)
        if write and not live:
            db.query("BEGIN IMMEDIATE")
        yield db
        conn.commit()
    except Exception as exc:
        if conn is not None:
            conn.rollback()
        if isinstance(exc, AppError):
            raise
        _LOG.warning("协议速览数据库操作失败（%s）", type(exc).__name__)
        raise unavailable("协议速览数据库操作失败") from exc
    finally:
        if conn is not None:
            conn.close()


def initialize() -> None:
    with _database():
        pass


def _find(db: _Connection, protocol_id: str, *, lock: str = "") -> dict:
    rows = db.query(
        f"SELECT {_PROTOCOL_COLUMNS} FROM {{prefix}}protocol_documents WHERE id = %s" + (lock if db.live else ""),
        (protocol_id,),
    )
    if not rows:
        raise missing("协议文档不存在")
    return rows[0]


def _require_manage(row: Mapping, actor: dict) -> None:
    actor_id = _actor_id(actor)
    if actor.get("role") != "admin" and row["created_by"] != actor_id:
        raise forbidden("只有上传人或管理员可以管理该协议")


def list_protocols(q: str = "", service: str = "") -> tuple[list[dict], list[dict]]:
    if not isinstance(q, str) or len(q) > 200:
        raise invalid("搜索关键词无效")
    if not isinstance(service, str) or len(service) > 120:
        raise invalid("服务筛选参数无效")
    terms = _search_key(q).split()
    service_filter = service.strip()
    with _database() as db:
        all_rows = db.query(
            f"SELECT {_PROTOCOL_COLUMNS}, search_key FROM {{prefix}}protocol_documents "
            "ORDER BY service_name ASC, updated_at DESC, id ASC"
        )
    counts: dict[str, int] = {}
    for row in all_rows:
        svc = row["service_name"]
        counts[svc] = counts.get(svc, 0) + 1
    services = [{"name": name, "count": counts[name]} for name in sorted(counts, key=str.casefold)]

    matched = []
    for row in all_rows:
        if service_filter and row["service_name"] != service_filter:
            continue
        if terms:
            haystack = row["search_key"]
            if not all(term in haystack for term in terms):
                continue
        row.pop("search_key", None)
        matched.append(row)
    return matched, services


def create_protocol(
    filename: str,
    original: bytes,
    service_name: str,
    actor: dict,
    *,
    title: str = "",
    description: str = "",
) -> dict:
    actor_id = _actor_id(actor)
    uploader = _uploader_name(actor)
    clean_filename = _filename(filename)
    clean_service = _text(service_name, "所属服务", 100)
    html_text = decode_html(original)
    clean_title = _text(title, "协议标题", 200) if (isinstance(title, str) and title.strip()) else extract_html_title(html_text, clean_filename)
    clean_desc = _description(description)

    row = {
        "id": uuid.uuid4().hex,
        "service_name": clean_service,
        "title": clean_title,
        "description": clean_desc,
        "filename": clean_filename,
        "uploader": uploader,
        "updated_at": _now(),
        "size": len(original),
        "created_by": actor_id,
    }
    search_key = _metadata_key(row)
    with _database(write=True) as db:
        db.query(
            f"INSERT INTO {{prefix}}protocol_documents ({_PROTOCOL_COLUMNS}, search_key) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (
                row["id"], row["service_name"], row["title"], row["description"], row["filename"],
                row["uploader"], row["updated_at"], row["size"], row["created_by"], search_key,
            ),
        )
        db.query(
            "INSERT INTO {prefix}protocol_document_content (protocol_id, original, html_text) VALUES (%s, %s, %s)",
            (row["id"], original, html_text),
        )
    return row


def update_protocol(
    protocol_id: str,
    actor: dict,
    *,
    title: str | None = None,
    service_name: str | None = None,
    description: str | None = None,
) -> dict:
    _actor_id(actor)
    with _database(write=True) as db:
        row = _find(db, protocol_id, lock=" FOR UPDATE")
        _require_manage(row, actor)
        if title is not None:
            row["title"] = _text(title, "协议标题", 200)
        if service_name is not None:
            row["service_name"] = _text(service_name, "所属服务", 100)
        if description is not None:
            row["description"] = _description(description)
        row["updated_at"] = _now()
        search_key = _metadata_key(row)
        db.query(
            "UPDATE {prefix}protocol_documents SET service_name = %s, title = %s, description = %s, "
            "updated_at = %s, search_key = %s WHERE id = %s",
            (row["service_name"], row["title"], row["description"], row["updated_at"], search_key, protocol_id),
        )
    return row


def replace_protocol(protocol_id: str, filename: str, original: bytes, actor: dict) -> dict:
    _actor_id(actor)
    clean_filename = _filename(filename)
    html_text = decode_html(original)
    with _database(write=True) as db:
        row = _find(db, protocol_id, lock=" FOR UPDATE")
        _require_manage(row, actor)
        row["filename"] = clean_filename
        row["size"] = len(original)
        row["updated_at"] = _now()
        search_key = _metadata_key(row)
        db.query(
            "UPDATE {prefix}protocol_documents SET filename = %s, size = %s, updated_at = %s, search_key = %s "
            "WHERE id = %s",
            (row["filename"], row["size"], row["updated_at"], search_key, protocol_id),
        )
        db.query(
            "UPDATE {prefix}protocol_document_content SET original = %s, html_text = %s WHERE protocol_id = %s",
            (original, html_text, protocol_id),
        )
    return row


def delete_protocol(protocol_id: str, actor: dict) -> None:
    _actor_id(actor)
    with _database(write=True) as db:
        row = _find(db, protocol_id, lock=" FOR UPDATE")
        _require_manage(row, actor)
        db.query("DELETE FROM {prefix}protocol_documents WHERE id = %s", (protocol_id,))


def get_preview(protocol_id: str) -> tuple[str, str]:
    with _database() as db:
        rows = db.query(
            "SELECT d.title, c.html_text FROM {prefix}protocol_documents d "
            "JOIN {prefix}protocol_document_content c ON c.protocol_id = d.id WHERE d.id = %s",
            (protocol_id,),
        )
        if not rows:
            raise missing("协议文档不存在")
        return rows[0]["title"], rows[0]["html_text"]


def get_download(protocol_id: str) -> tuple[str, bytes]:
    with _database() as db:
        rows = db.query(
            "SELECT d.filename, c.original FROM {prefix}protocol_documents d "
            "JOIN {prefix}protocol_document_content c ON c.protocol_id = d.id WHERE d.id = %s",
            (protocol_id,),
            binary=True,
        )
        if not rows:
            raise missing("协议文档不存在")
        return rows[0]["filename"], bytes(rows[0]["original"])
