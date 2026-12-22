"""author:AI_orion 可扩展交付版本字段与版本记录持久化。"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime, timezone
import json
import os
from pathlib import Path
import re
import sqlite3
from threading import Lock
import tomllib
import unicodedata
import uuid

from pucaibot.common.errors import conflict, invalid, missing, unavailable
from pucaibot.common.live_pg import config_path

_SCHEMA = "puc_aibot"
_SCHEMA_LOCK = 0x505543564552534E
_SCHEMA_SETUP_LOCK = Lock()
_SCHEMA_READY: set[tuple] = set()
_KEY_RE = re.compile(r"[a-z][a-z0-9_]{0,62}\Z")
_DEFAULT_FIELDS = (
    ("branch", "分支"),
    ("box_version", "盒子版本"),
    ("hbp_version", "PUC HBP版本"),
    ("basic_3rd", "Basic-3rd"),
    ("ms_version", "MS版本"),
    ("cgw_version", "CGW版本"),
    ("dbs_version", "DBS版本"),
    ("sip_version", "SIP版本"),
    ("ysp_version", "YSP版本"),
    ("remarks", "备注"),
    ("x86_pg_zh_sensitive", "X86+PG 中文版（带敏感词）"),
    ("x86_pg_zh_pure", "X86+PG 中文版（不带敏感词）"),
    ("x86_hg", "X86+HG"),
    ("arm_pg", "Arm+PG"),
    ("arm_hg", "Arm+HG"),
    ("x86_pg_without_chinese", "X86+PG 去中文版本"),
    ("compact_zh", "小型化（默认中文去敏感词）"),
    ("compact_pure", "小型化（去中文去敏感词）"),
)
_BUILTIN_FIELDS = frozenset(key for key, _ in _DEFAULT_FIELDS)
_BASE_COLUMNS = frozenset({"release_date", "name"})
_VERSION_COLUMNS = "id, release_date, name, attributes, created_by, created_at, updated_at"
_DDL = (
    """CREATE TABLE IF NOT EXISTS {prefix}release_version_fields (
        key TEXT PRIMARY KEY,
        label TEXT NOT NULL,
        position INTEGER NOT NULL,
        active BOOLEAN NOT NULL DEFAULT TRUE,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )""",
    """CREATE UNIQUE INDEX IF NOT EXISTS release_version_fields_label_key
        ON {prefix}release_version_fields (label)""",
    """CREATE TABLE IF NOT EXISTS {prefix}release_versions (
        id TEXT PRIMARY KEY,
        release_date TEXT NOT NULL,
        name TEXT NOT NULL,
        name_key TEXT NOT NULL UNIQUE,
        attributes {json_type} NOT NULL,
        created_by TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )""",
    """CREATE UNIQUE INDEX IF NOT EXISTS release_versions_version_no_unique_idx
        ON {prefix}release_versions (name_key)""",
    """CREATE INDEX IF NOT EXISTS release_versions_date_idx
        ON {prefix}release_versions (release_date DESC, name)""",
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _text(value, field: str, limit: int, *, required: bool = False) -> str:
    if not isinstance(value, str) or "\0" in value:
        raise invalid(f"{field}须为有效文本")
    value = value.strip()
    if len(value) > limit or (required and not value):
        raise invalid(f"{field}为空或过长")
    return value


def _date(value) -> str:
    text = _text(value, "发布时间", 10, required=True)
    try:
        parsed = date.fromisoformat(text)
    except ValueError as exc:
        raise invalid("发布时间格式无效") from exc
    return parsed.isoformat()


def _name_key(value: str) -> str:
    return unicodedata.normalize("NFKC", value).casefold().strip()


def _sqlite_path() -> Path:
    override = os.environ.get("VERSION_MANAGEMENT_DB")
    data_home = os.environ.get("LOCALAPPDATA") if os.name == "nt" else os.environ.get("XDG_DATA_HOME")
    base = Path(data_home) if data_home else Path.home() / ".local" / "share"
    path = Path(override) if override else base / "pucaibot" / "version-management.sqlite3"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _postgres(path: str):
    import psycopg
    from psycopg.rows import dict_row

    with open(path, "rb") as handle:
        settings = tomllib.load(handle)
    pg = (settings.get("storage") or {}).get("postgres") or {}
    if pg.get("schema", "").strip() != _SCHEMA or not all(pg.get(key) for key in ("host", "database", "user")):
        raise unavailable("版本管理 PostgreSQL 配置不完整")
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

    def query(self, statement: str, params=()) -> list[dict]:
        sql = statement.replace("{prefix}", self.prefix)
        cursor = self.conn.cursor()
        try:
            cursor.execute(sql if self.live else sql.replace("%s", "?"), params)
            return [dict(row) for row in cursor.fetchall()] if cursor.description else []
        finally:
            cursor.close()

    def ensure_schema(self) -> None:
        from pucaibot.services.version_management import build_guides, projects

        if self.live:
            self.query("SELECT pg_advisory_xact_lock(%s)", (_SCHEMA_LOCK,))
        else:
            self.query("BEGIN IMMEDIATE")
        for statement in _DDL:
            self.query(statement.replace("{json_type}", "JSONB" if self.live else "TEXT"))
        now = _now()
        placeholders = ", ".join(["(%s, %s, %s, %s, %s, %s)"] * len(_DEFAULT_FIELDS))
        defaults = [
            value
            for position, (key, label) in enumerate(_DEFAULT_FIELDS, 1)
            for value in (key, label, position, True, now, now)
        ]
        self.query(
            """INSERT INTO {prefix}release_version_fields (key, label, position, active, created_at, updated_at)
               VALUES """ + placeholders + " ON CONFLICT (key) DO NOTHING",
            defaults,
        )
        projects.ensure_schema(self)
        build_guides.ensure_schema(self)
        self.conn.commit()


@contextmanager
def _database():
    path = config_path()
    live = os.path.lexists(path)
    local_path = None if live else _sqlite_path().resolve()
    conn = _postgres(path) if live else sqlite3.connect(local_path, timeout=8)
    try:
        if live:
            info = conn.info
            key = ("postgres", info.host, info.port, info.dbname, info.user)
        else:
            conn.row_factory = sqlite3.Row
            conn.create_function("version_lower", 1, lambda value: value.lower() if value is not None else None, deterministic=True)
            identity = local_path.stat()
            key = ("sqlite", local_path, identity.st_dev, identity.st_ino)
        db = _Connection(conn, live)
        # author:AI_orion 同一进程中并发首访共享一次建表和默认字段初始化。
        with _SCHEMA_SETUP_LOCK:
            if key not in _SCHEMA_READY:
                db.ensure_schema()
                _SCHEMA_READY.add(key)
        yield db
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _decode_attributes(value) -> dict:
    if isinstance(value, dict):
        return value
    try:
        parsed = json.loads(value or "{}")
    except (TypeError, ValueError):
        parsed = {}
    return parsed if isinstance(parsed, dict) else {}


def _public(row: dict, active_fields: set[str]) -> dict:
    attributes = _decode_attributes(row.get("attributes"))
    return {
        "id": row["id"], "release_date": row["release_date"], "name": row["name"],
        "attributes": {key: value for key, value in attributes.items() if key in active_fields},
        "created_by": row["created_by"], "created_at": row["created_at"], "updated_at": row["updated_at"],
    }


def _list_fields(db: _Connection) -> list[dict]:
    fields = db.query(
        "SELECT key, label, position FROM {prefix}release_version_fields WHERE active = %s ORDER BY position, key",
        (True,),
    )
    return [{**field, "deletable": field["key"] not in _BUILTIN_FIELDS} for field in fields]


def list_fields() -> list[dict]:
    with _database() as db:
        return _list_fields(db)


def create_field(key, label) -> dict:
    key = _text(key, "字段标识", 63, required=True).lower()
    label = _text(label, "字段名称", 120, required=True)
    if not _KEY_RE.fullmatch(key) or key in {"id", "name", "release_date", "attributes"}:
        raise invalid("字段标识须以小写字母开头，且只能包含小写字母、数字和下划线")
    with _database() as db:
        position = int(db.query("SELECT COALESCE(MAX(position), 0) + 1 AS value FROM {prefix}release_version_fields")[0]["value"])
        now = _now()
        try:
            db.query(
                "INSERT INTO {prefix}release_version_fields (key, label, position, active, created_at, updated_at) VALUES (%s, %s, %s, %s, %s, %s)",
                (key, label, position, True, now, now),
            )
        except Exception as exc:
            raise conflict("字段标识或名称已存在") from exc
        return {"key": key, "label": label, "position": position, "deletable": True}


def delete_field(key: str) -> None:
    key = _text(key, "字段标识", 63, required=True)
    if key in _BASE_COLUMNS or key in _BUILTIN_FIELDS:
        raise invalid("内置字段不可删除")
    with _database() as db:
        rows = db.query(
            """UPDATE {prefix}release_version_fields SET active = %s, updated_at = %s
               WHERE key = %s AND active = %s RETURNING key""",
            (False, _now(), key, True),
        )
        if not rows:
            raise missing("自定义字段不存在或已删除")


def _attributes(value, fields: list[dict], archived: set[str] | frozenset[str] = frozenset()) -> dict:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise invalid("扩展字段格式无效")
    labels = {item["key"]: item["label"] for item in fields}
    unknown = sorted(set(value) - labels.keys() - archived)
    if unknown:
        raise invalid("存在未定义的扩展字段：" + "、".join(unknown[:5]))
    result = {}
    for key, raw in value.items():
        if key not in labels:
            continue
        text = _text(raw, labels[key], 4000)
        if text:
            result[key] = text
    return result


def list_versions(q: str = "") -> list[dict]:
    q = _text(q, "检索内容", 200)
    with _database() as db:
        items = _filtered_versions(db, _list_fields(db), "")
    if not q:
        return items
    needle = _name_key(q)
    return [item for item in items if needle in _name_key(" ".join([item["release_date"], item["name"], *item["attributes"].values()]))]


def _date_part(value, label: str, upper: int, digits: int) -> str | None:
    if value is None:
        return None
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,4}", value):
        value = int(value)
    if type(value) is not int or not 1 <= value <= upper:
        raise invalid(f"{label}格式无效")
    return str(value).zfill(digits)


def _column_text(db: _Connection, key: str) -> str:
    if key == "name":
        return "name_key"
    if key == "release_date":
        return "release_date"
    # author:AI_orion 动态标识已通过活动字段白名单和字符校验，只插入 JSON 取值表达式。
    raw = f"(attributes ->> '{key}')" if db.live else f"json_extract(attributes, '$.{key}')"
    return f"lower({raw})" if db.live else f"version_lower(CAST({raw} AS TEXT))"


def _query_rules(
    db: _Connection, fields: list[dict], version: str, filters=None, sort=None, year=None, month=None,
) -> tuple[str, list[str], str]:
    allowed = _BASE_COLUMNS | {field["key"] for field in fields if _KEY_RE.fullmatch(field["key"])}
    filters = {} if filters is None else filters
    sort = [] if sort is None else sort
    if not isinstance(filters, dict) or any(key not in allowed for key in filters):
        raise invalid("存在未知的筛选列")
    if not isinstance(sort, list) or len(sort) > len(allowed):
        raise invalid("排序格式无效")

    conditions = []
    params = []

    def add_contains(key: str, value: str) -> None:
        value = _name_key(value) if key == "name" else value.lower()
        if value:
            literal = value.replace("!", "!!").replace("%", "!%").replace("_", "!_")
            conditions.append(f"{_column_text(db, key)} LIKE %s ESCAPE '!'")
            params.append(f"%{literal}%")

    version = _text(version, "版本查询", 200)
    add_contains("name", version)
    for key, value in filters.items():
        add_contains(key, _text(value, "筛选内容", 200))
    year_part = _date_part(year, "年份", 9999, 4)
    month_part = _date_part(month, "月份", 12, 2)
    if year_part:
        conditions.append("substr(release_date, 1, 4) = %s")
        params.append(year_part)
    if month_part:
        conditions.append("substr(release_date, 6, 2) = %s")
        params.append(month_part)

    ordering = []
    seen = set()
    for item in sort:
        if not isinstance(item, dict):
            raise invalid("排序格式无效")
        key = item.get("key")
        direction = item.get("direction")
        if not isinstance(key, str) or key not in allowed or key in seen:
            raise invalid("存在未知或重复的排序列")
        if direction not in ("asc", "desc"):
            raise invalid("排序方向无效")
        ordering.append(f"NULLIF({_column_text(db, key)}, '') {direction.upper()} NULLS LAST")
        seen.add(key)
    for key, expression in (("release_date", "release_date DESC"), ("name", "name")):
        if key not in seen:
            ordering.append(expression)
    ordering.append("id")
    where = "WHERE " + " AND ".join(conditions) if conditions else ""
    return where, params, ", ".join(ordering)


def list_versions_page(
    version: str = "", page: int = 1, page_size: int = 20, *, filters=None, sort=None, year=None, month=None,
) -> dict:
    try:
        page = int(page)
        page_size = int(page_size)
    except (TypeError, ValueError) as exc:
        raise invalid("分页参数无效") from exc
    if page < 1 or page_size not in {20, 50, 100}:
        raise invalid("分页参数无效")
    requested_offset = min((page - 1) * page_size, (1 << 63) - 1)
    with _database() as db:
        fields = _list_fields(db)
        where, params, ordering = _query_rules(db, fields, version, filters, sort, year, month)
        rows = db.query(
            f"""WITH summary AS (
                    SELECT count(*) AS total FROM {{prefix}}release_versions {where}
                ), version_page AS (
                    SELECT {_VERSION_COLUMNS}, name_key
                    FROM {{prefix}}release_versions {where}
                    ORDER BY {ordering} LIMIT %s OFFSET (
                        SELECT CASE WHEN total = 0 THEN 0
                                    WHEN total <= %s THEN ((total - 1) / %s) * %s
                                    ELSE %s END
                        FROM summary
                    )
                )
                SELECT summary.total, version_page.*
                FROM summary LEFT JOIN version_page ON TRUE
                ORDER BY {ordering}""",
            tuple(params + params + [page_size, requested_offset, page_size, page_size, requested_offset]),
        )
    total = int(rows[0]["total"])
    pages = max(1, (total + page_size - 1) // page_size)
    active = {field["key"] for field in fields}
    return {
        "items": [_public(row, active) for row in rows if row["id"] is not None], "fields": fields,
        "total": total, "page": min(page, pages), "page_size": page_size, "pages": pages,
    }


def list_version_options() -> list[dict]:
    with _database() as db:
        return db.query(
            "SELECT id, name, release_date FROM {prefix}release_versions ORDER BY release_date DESC, name",
        )


def _filtered_versions(
    db: _Connection, fields: list[dict], version: str, filters=None, sort=None, year=None, month=None,
) -> list[dict]:
    where, params, ordering = _query_rules(db, fields, version, filters, sort, year, month)
    rows = db.query(
        f"SELECT {_VERSION_COLUMNS} FROM {{prefix}}release_versions {where} ORDER BY {ordering}",
        params,
    )
    active = {field["key"] for field in fields}
    return [_public(row, active) for row in rows]


def list_versions_by_name(version: str = "") -> list[dict]:
    with _database() as db:
        return _filtered_versions(db, _list_fields(db), version)


def versions_for_export(
    columns, version: str = "", *, filters=None, sort=None, year=None, month=None,
) -> tuple[list[tuple[str, str]], list[dict]]:
    if not isinstance(columns, list):
        raise invalid("导出列格式无效")
    with _database() as db:
        fields = _list_fields(db)
        field_map = {field["key"]: field["label"] for field in fields}
        columns = [str(key or "") for key in columns]
        if any(key not in field_map for key in columns):
            raise invalid("包含未知导出列")
        items = _filtered_versions(db, fields, version, filters, sort, year, month)
    return [(key, field_map[key]) for key in dict.fromkeys(columns)], items


def create_version(payload: dict, created_by: str) -> dict:
    release_date = _date(payload.get("release_date"))
    name = _text(payload.get("name"), "版本名", 200, required=True)
    fields = list_fields()
    attributes = _attributes(payload.get("attributes"), fields)
    now = _now()
    row = (uuid.uuid4().hex, release_date, name, _name_key(name), json.dumps(attributes, ensure_ascii=False), created_by, now, now)
    with _database() as db:
        try:
            db.query(
                """INSERT INTO {prefix}release_versions
                   (id, release_date, name, name_key, attributes, created_by, created_at, updated_at)
                   VALUES (%s, %s, %s, %s, %s{json_cast}, %s, %s, %s)""".replace("{json_cast}", "::jsonb" if db.live else ""),
                row,
            )
        except Exception as exc:
            raise conflict("版本名已存在") from exc
    return get_version(row[0])


def get_version(version_id: str) -> dict:
    with _database() as db:
        row = _version_row(db, version_id)
        return _public(row, {field["key"] for field in _list_fields(db)})


def _version_row(db: _Connection, version_id: str, *, for_update: bool = False) -> dict:
    lock = " FOR UPDATE" if db.live and for_update else ""
    rows = db.query(
        f"SELECT {_VERSION_COLUMNS} FROM {{prefix}}release_versions WHERE id = %s{lock}",
        (version_id,),
    )
    if not rows:
        raise missing("版本不存在")
    return rows[0]


def update_version(version_id: str, payload: dict) -> dict:
    with _database() as db:
        if not db.live:
            db.query("BEGIN IMMEDIATE")
        row = _version_row(db, version_id, for_update=True)
        release_date = _date(payload.get("release_date"))
        name = _text(payload.get("name"), "版本名", 200, required=True)
        field_lock = " FOR SHARE" if db.live else ""
        fields = db.query("SELECT key, label, active FROM {prefix}release_version_fields" + field_lock)
        active = [field for field in fields if field["active"]]
        archived = {field["key"] for field in fields if not field["active"]}
        attributes = {
            key: value for key, value in _decode_attributes(row["attributes"]).items() if key in archived
        }
        attributes.update(_attributes(payload.get("attributes"), active, archived))
        updated_at = _now()
        try:
            db.query(
                """UPDATE {prefix}release_versions SET release_date = %s, name = %s, name_key = %s,
                   attributes = %s{json_cast}, updated_at = %s WHERE id = %s""".replace("{json_cast}", "::jsonb" if db.live else ""),
                (release_date, name, _name_key(name), json.dumps(attributes, ensure_ascii=False), updated_at, version_id),
            )
        except Exception as exc:
            raise conflict("版本名已存在") from exc
        row.update(release_date=release_date, name=name, attributes=attributes, updated_at=updated_at)
        return _public(row, {field["key"] for field in active})


def delete_version(version_id: str) -> None:
    get_version(version_id)
    with _database() as db:
        db.query("DELETE FROM {prefix}release_versions WHERE id = %s", (version_id,))
