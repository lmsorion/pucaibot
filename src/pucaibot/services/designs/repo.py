"""author:AI_orion 设计文档、原件和预览资源的事务存储。"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from contextlib import contextmanager
from datetime import datetime, timezone
import logging
import os
from pathlib import Path, PurePosixPath
import re
import sqlite3
import threading
import tomllib
import unicodedata
import uuid

from pucaibot.common.errors import AppError, conflict, forbidden, invalid, missing, too_large, unauthorized, unavailable
from pucaibot.common.live_pg import config_path

_LOG = logging.getLogger(__name__)
_SCHEMA = "puc_aibot"
_SCHEMA_LOCK = 0x5055434445534947
_SCHEMA_SETUP_LOCK = threading.Lock()
_SCHEMA_READY: set[tuple] = set()
_LABEL_COLUMNS = ("project_id", "project_name", "branch_id", "branch_name", "base_version_id", "base_version_name")
_DESIGN_COLUMNS = ", ".join(("id", "title", "filename", "uploader", "updated_at", "size", "created_by", *_LABEL_COLUMNS))
_PUBLIC_DESIGN_COLUMNS = ", ".join("d." + column for column in _DESIGN_COLUMNS.split(", ")) + (
    ", (SELECT count(*) FROM {prefix}design_document_attachments a WHERE a.design_id = d.id) AS attachment_count"
)
_IMAGE_TYPE = re.compile(r"image/[a-z0-9][a-z0-9.+-]{0,80}\Z")
MAX_ORIGINAL_SIZE = 30 * 1024 * 1024
MAX_MARKDOWN_SIZE = 2 * 1024 * 1024
MAX_ASSETS_SIZE = 64 * 1024 * 1024
MAX_ATTACHMENT_COUNT = 10
MAX_ATTACHMENT_SIZE = 30 * 1024 * 1024
MAX_ATTACHMENTS_SIZE = 60 * 1024 * 1024
_DDL = (
    """CREATE TABLE IF NOT EXISTS {prefix}design_documents (
        id TEXT PRIMARY KEY,
        title TEXT NOT NULL,
        filename TEXT NOT NULL,
        uploader TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        size BIGINT NOT NULL,
        created_by TEXT NOT NULL,
        project_id TEXT,
        project_name TEXT,
        branch_id TEXT,
        branch_name TEXT,
        base_version_id TEXT,
        base_version_name TEXT,
        search_key TEXT NOT NULL
    )""",
    """CREATE INDEX IF NOT EXISTS design_documents_updated_idx
        ON {prefix}design_documents (updated_at DESC, id)""",
    """CREATE TABLE IF NOT EXISTS {prefix}design_document_content (
        design_id TEXT PRIMARY KEY REFERENCES {prefix}design_documents (id) ON DELETE CASCADE,
        original {binary} NOT NULL,
        markdown TEXT NOT NULL,
        base_path TEXT NOT NULL DEFAULT '',
        search_key TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS {prefix}design_document_assets (
        design_id TEXT NOT NULL REFERENCES {prefix}design_documents (id) ON DELETE CASCADE,
        path TEXT NOT NULL,
        media TEXT NOT NULL,
        content {binary} NOT NULL,
        PRIMARY KEY (design_id, path)
    )""",
    """CREATE TABLE IF NOT EXISTS {prefix}design_document_attachments (
        id TEXT PRIMARY KEY,
        design_id TEXT NOT NULL REFERENCES {prefix}design_documents (id) ON DELETE CASCADE,
        filename TEXT NOT NULL,
        filename_key TEXT NOT NULL,
        size BIGINT NOT NULL,
        content {binary} NOT NULL,
        UNIQUE (design_id, filename_key)
    )""",
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _search_key(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def _metadata_key(row: Mapping) -> str:
    keys = ("title", "filename", "uploader", "created_by", "project_name", "branch_name", "base_version_name")
    return _search_key(" ".join(row.get(key) or "" for key in keys))


def _text(value, label: str, limit: int, *, required: bool = True) -> str:
    if not isinstance(value, str) or any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise invalid(f"{label}须为有效文本")
    value = value.strip()
    if len(value) > limit or (required and not value):
        raise invalid(f"{label}为空或过长")
    return value


def _filename(value: str) -> str:
    filename = _text(value, "文件名", 255)
    if any(char in filename for char in "/\\:"):
        raise invalid("设计文档文件名无效")
    suffix = PurePosixPath(filename).suffix.lower()
    if suffix not in {".md", ".markdown", ".zip"}:
        raise invalid("仅支持 Markdown 文件和 ZIP 文件")
    return filename


def _asset_path(path: str) -> str:
    if (
        not isinstance(path, str) or len(path.encode("utf-8")) > 1024 or "\\" in path or ":" in path
        or any(ord(char) < 32 or ord(char) == 127 for char in path)
        or any(part in ("", ".", "..") for part in path.split("/"))
    ):
        raise invalid("图片路径无效")
    return path


def _validated_content(original: bytes, markdown: str, assets: Mapping) -> list[tuple[str, str, bytes]]:
    if not isinstance(original, bytes) or not original or not isinstance(markdown, str) or not markdown.strip():
        raise invalid("设计文档内容为空或无效")
    if "\0" in markdown:
        raise invalid("Markdown 包含无效字符")
    if len(original) > MAX_ORIGINAL_SIZE or len(markdown.encode("utf-8")) > MAX_MARKDOWN_SIZE:
        raise too_large("设计文档超过大小限制")
    if not isinstance(assets, Mapping):
        raise invalid("设计文档图片格式无效")
    size = 0
    files = []
    for path, item in assets.items():
        if not isinstance(item, tuple) or len(item) != 2:
            raise invalid("设计文档图片格式无效")
        media, data = item
        if not isinstance(media, str) or not _IMAGE_TYPE.fullmatch(media) or not isinstance(data, bytes) or not data:
            raise invalid("设计文档图片内容无效")
        size += len(data)
        if size > MAX_ASSETS_SIZE:
            raise too_large("设计文档图片超过大小限制")
        files.append((_asset_path(path), media, data))
    return files


def _attachment_key(filename: str) -> str:
    return unicodedata.normalize("NFKC", filename).casefold().rstrip(". ")


def _validate_attachments(attachments: Sequence[tuple[str, bytes]]) -> list[tuple[str, str, bytes]]:
    if not isinstance(attachments, (tuple, list)):
        raise invalid("附件格式无效")
    if len(attachments) > MAX_ATTACHMENT_COUNT:
        raise too_large("每份方案最多可保存 10 个附件")
    files = []
    seen = set()
    for attachment in attachments:
        if not isinstance(attachment, tuple) or len(attachment) != 2:
            raise invalid("附件格式无效")
        filename, data = attachment
        filename = _text(filename, "附件文件名", 255)
        if filename in {".", ".."} or any(char in filename for char in '<>:"/\\|?*'):
            raise invalid("附件文件名无效")
        if not isinstance(data, bytes) or not data:
            raise invalid("附件内容为空或无效")
        if len(data) > MAX_ATTACHMENT_SIZE:
            raise too_large("单个附件不能超过 30 MiB")
        key = _attachment_key(filename)
        if not key:
            raise invalid("附件文件名无效")
        if key in seen:
            raise conflict("已有同名附件")
        seen.add(key)
        files.append((filename, key, data))
    if sum(len(data) for _, _, data in files) > MAX_ATTACHMENTS_SIZE:
        raise too_large("附件总大小不能超过 60 MiB")
    return files


def _actor_id(actor: dict) -> str:
    if not actor or not actor.get("id"):
        raise unauthorized()
    return _text(actor["id"], "账号", 200)


def _sqlite_path() -> Path:
    data_home = os.environ.get("LOCALAPPDATA") if os.name == "nt" else os.environ.get("XDG_DATA_HOME")
    base = Path(data_home) if data_home else Path.home() / ".local" / "share"
    path = Path(os.environ.get("DESIGNS_DB") or base / "pucaibot" / "designs.sqlite3").resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _postgres(path: str):
    import psycopg
    from psycopg.rows import dict_row

    with open(path, "rb") as config:
        settings = tomllib.load(config)
    pg = (settings.get("storage") or {}).get("postgres") or {}
    if str(pg.get("schema") or "").strip() != _SCHEMA or not all(pg.get(key) for key in ("host", "database", "user")):
        raise unavailable("设计文档 PostgreSQL 配置不完整")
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
        if self.live:
            names = self.query(
                """SELECT column_name AS name FROM information_schema.columns
                   WHERE table_schema = %s AND table_name = 'design_documents'""",
                (_SCHEMA,),
            )
        else:
            names = self.query("PRAGMA table_info(design_documents)")
        columns = {row["name"] for row in names}
        for name in _LABEL_COLUMNS:
            if name not in columns:
                self.query(f"ALTER TABLE {{prefix}}design_documents ADD COLUMN {name} TEXT")
        self.conn.commit()


@contextmanager
def _database(*, write: bool = False, with_catalog: bool = False):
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
        if with_catalog:
            from pucaibot.services.version_management import projects

            projects.attach_catalog(db)
        if write and not live:
            db.query("BEGIN IMMEDIATE")
        yield db
        conn.commit()
    except Exception as exc:
        if conn is not None:
            conn.rollback()
        if isinstance(exc, AppError):
            raise
        _LOG.warning("设计文档数据库操作失败（%s）", type(exc).__name__)
        raise unavailable("设计文档数据库操作失败") from exc
    finally:
        if conn is not None:
            conn.close()


def initialize() -> None:
    with _database():
        pass


def _find_design(db: _Connection, design_id: str, *, lock: str = "") -> dict:
    rows = db.query(
        f"SELECT {_DESIGN_COLUMNS} FROM {{prefix}}design_documents WHERE id = %s" + (lock if db.live else ""),
        (design_id,),
    )
    if not rows:
        raise missing("设计文档不存在")
    return rows[0]


def _owned_design(db: _Connection, design_id: str, actor: dict) -> dict:
    owner = _actor_id(actor)
    row = _find_design(db, design_id, lock=" FOR UPDATE")
    if row["created_by"] != owner and actor.get("role") != "admin":
        raise forbidden("只能管理自己上传的设计文档")
    return row


def list_designs(q: str = "") -> list[dict]:
    query = _search_key(_text(q, "搜索内容", 200, required=False))
    with _database() as db:
        if not query:
            return db.query(
                f"SELECT {_PUBLIC_DESIGN_COLUMNS} FROM {{prefix}}design_documents d ORDER BY d.updated_at DESC, d.id",
            )
        pattern = "%" + query.replace("!", "!!").replace("%", "!%").replace("_", "!_") + "%"
        return db.query(
            f"""SELECT {_PUBLIC_DESIGN_COLUMNS} FROM {{prefix}}design_documents d
                WHERE d.search_key LIKE %s ESCAPE '!' OR EXISTS (
                    SELECT 1 FROM {{prefix}}design_document_content c
                    WHERE c.design_id = d.id AND c.search_key LIKE %s ESCAPE '!'
                )
                ORDER BY d.updated_at DESC, d.id""",
            (pattern, pattern),
        )


def _write_content(db: _Connection, design_id: str, original: bytes, markdown: str, base_path: str, assets: list[tuple]) -> None:
    db.query(
        """INSERT INTO {prefix}design_document_content (design_id, original, markdown, base_path, search_key)
           VALUES (%s, %s, %s, %s, %s)
           ON CONFLICT (design_id) DO UPDATE SET original = excluded.original, markdown = excluded.markdown,
               base_path = excluded.base_path, search_key = excluded.search_key""",
        (design_id, original, markdown, base_path, _search_key(markdown)),
    )
    for path, media, content in assets:
        db.query(
            """INSERT INTO {prefix}design_document_assets (design_id, path, media, content)
               VALUES (%s, %s, %s, %s)""",
            (design_id, path, media, content),
        )


def _attachments(db: _Connection, design_id: str) -> list[dict]:
    return db.query(
        """SELECT id, filename, size FROM {prefix}design_document_attachments
           WHERE design_id = %s ORDER BY filename_key, id""",
        (design_id,),
    )


def _append_attachments(db: _Connection, design_id: str, files: list[tuple[str, str, bytes]]) -> int:
    existing = _attachments(db, design_id)
    if len(existing) + len(files) > MAX_ATTACHMENT_COUNT:
        raise too_large("每份方案最多可保存 10 个附件")
    if sum(row["size"] for row in existing) + sum(len(data) for _, _, data in files) > MAX_ATTACHMENTS_SIZE:
        raise too_large("附件总大小不能超过 60 MiB")
    existing_names = {_attachment_key(row["filename"]) for row in existing}
    if any(key in existing_names for _, key, _ in files):
        raise conflict("已有同名附件")
    for filename, key, data in files:
        db.query(
            """INSERT INTO {prefix}design_document_attachments (id, design_id, filename, filename_key, size, content)
               VALUES (%s, %s, %s, %s, %s, %s)""",
            (uuid.uuid4().hex, design_id, filename, key, len(data), data),
        )
    return len(existing) + len(files)


def _resolve_labels(db: _Connection, project_id: str, base_version_id: str, branch_id: str) -> dict:
    from pucaibot.services.version_management import projects

    project_id = _text(project_id, "项目编号", 100, required=False)
    base_version_id = _text(base_version_id, "基础版本编号", 100, required=False)
    branch_id = _text(branch_id, "主分支编号", 100, required=False)
    return projects.resolve_labels(db, project_id, base_version_id, branch_id)


def create_design(
    filename, original, markdown, assets, actor: dict, *, title: str = "", project_id: str = "", base_version_id: str = "",
    branch_id: str = "", base_path: str = "",
    attachments: Sequence[tuple[str, bytes]] = (),
) -> dict:
    creator = _actor_id(actor)
    filename = _filename(filename)
    title = _text(title or PurePosixPath(filename).stem, "设计文档标题", 255)
    uploader = _text(actor.get("display_name") or actor.get("username") or creator, "上传人", 255)
    files = _validated_content(original, markdown, assets)
    attachment_files = _validate_attachments(attachments)
    base_path = _asset_path(base_path) if base_path != "" else ""
    design_id = uuid.uuid4().hex
    with _database(write=True, with_catalog=bool(project_id or base_version_id or branch_id)) as db:
        labels = _resolve_labels(db, project_id, base_version_id, branch_id)
        search_key = _metadata_key({
            "title": title, "filename": filename, "uploader": uploader, "created_by": creator, **labels,
        })
        row = db.query(
            f"""INSERT INTO {{prefix}}design_documents ({_DESIGN_COLUMNS}, search_key)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING {_DESIGN_COLUMNS}""",
            (design_id, title, filename, uploader, _now(), len(original), creator,
             *(labels[key] for key in _LABEL_COLUMNS), search_key),
        )[0]
        _write_content(db, design_id, original, markdown, base_path, files)
        row["attachment_count"] = _append_attachments(db, design_id, attachment_files)
        return row


def rename_design(design_id: str, title: str, actor: dict) -> dict:
    return update_design(design_id, actor, title=title)


def update_design(
    design_id: str, actor: dict, *, title: str | None = None, project_id: str | None = None,
    base_version_id: str | None = None, branch_id: str | None = None,
) -> dict:
    design_id = _text(design_id, "设计文档编号", 200)
    classification_changed = any(value is not None for value in (project_id, base_version_id, branch_id))
    if title is not None:
        title = _text(title, "设计文档标题", 255)
    elif not classification_changed:
        raise invalid("请输入标题或修改分类")
    with _database(write=True, with_catalog=classification_changed) as db:
        row = _owned_design(db, design_id, actor)
        updated = dict(row)
        if title is not None:
            updated["title"] = title
        if classification_changed:
            project = (row["project_id"] or "") if project_id is None else project_id
            version = (row["base_version_id"] or "") if base_version_id is None else base_version_id
            branch = branch_id
            if branch is None:
                branch = "" if project or version else (row["branch_id"] or "")
            updated.update(_resolve_labels(db, project, version, branch))
        if updated != row:
            row = db.query(
                f"""UPDATE {{prefix}}design_documents SET title = %s, updated_at = %s, search_key = %s,
                        project_id = %s, project_name = %s, branch_id = %s, branch_name = %s,
                        base_version_id = %s, base_version_name = %s
                    WHERE id = %s RETURNING {_DESIGN_COLUMNS}""",
                (updated["title"], _now(), _metadata_key(updated),
                 *(updated[key] for key in _LABEL_COLUMNS), design_id),
            )[0]
        row["attachment_count"] = len(_attachments(db, design_id))
        return row


def replace_design(
    design_id: str, filename, original, markdown, assets, actor: dict, *, base_path: str = "",
    attachments: Sequence[tuple[str, bytes]] = (),
) -> dict:
    design_id = _text(design_id, "设计文档编号", 200)
    filename = _filename(filename)
    files = _validated_content(original, markdown, assets)
    attachment_files = _validate_attachments(attachments)
    base_path = _asset_path(base_path) if base_path != "" else ""
    with _database(write=True) as db:
        row = _owned_design(db, design_id, actor)
        attachment_count = _append_attachments(db, design_id, attachment_files)
        db.query("DELETE FROM {prefix}design_document_assets WHERE design_id = %s", (design_id,))
        _write_content(db, design_id, original, markdown, base_path, files)
        updated = db.query(
            f"""UPDATE {{prefix}}design_documents SET filename = %s, updated_at = %s, size = %s, search_key = %s
                WHERE id = %s RETURNING {_DESIGN_COLUMNS}""",
            (filename, _now(), len(original), _metadata_key({**row, "filename": filename}),
             design_id),
        )[0]
        updated["attachment_count"] = attachment_count
        return updated


def delete_design(design_id: str, actor: dict) -> None:
    design_id = _text(design_id, "设计文档编号", 200)
    with _database(write=True) as db:
        _owned_design(db, design_id, actor)
        db.query("DELETE FROM {prefix}design_documents WHERE id = %s", (design_id,))


def get_preview(
    design_id: str, *, include_attachments: bool = False,
) -> tuple[str, list[str], str] | tuple[str, list[str], str, list[dict]]:
    design_id = _text(design_id, "设计文档编号", 200)
    with _database() as db:
        if not db.live:
            db.query("BEGIN")
        # author:AI_orion 两次读取使用同一文档版本，避免替换时混入旧正文或新图片清单。
        lock = " FOR SHARE OF d" if db.live else ""
        rows = db.query(
            """SELECT c.markdown, c.base_path FROM {prefix}design_document_content c
               JOIN {prefix}design_documents d ON d.id = c.design_id WHERE d.id = %s""" + lock,
            (design_id,),
        )
        if not rows:
            raise missing("设计文档不存在")
        assets = db.query(
            "SELECT path FROM {prefix}design_document_assets WHERE design_id = %s ORDER BY path",
            (design_id,),
        )
        preview = rows[0]["markdown"], [item["path"] for item in assets], rows[0]["base_path"]
        return (*preview, _attachments(db, design_id)) if include_attachments else preview


def get_original(design_id: str) -> tuple[str, bytes]:
    design_id = _text(design_id, "设计文档编号", 200)
    with _database() as db:
        return _original(db, design_id)


def _original(db: _Connection, design_id: str) -> tuple[str, bytes]:
    rows = db.query(
        """SELECT d.filename, c.original FROM {prefix}design_documents d
           JOIN {prefix}design_document_content c ON c.design_id = d.id WHERE d.id = %s""",
        (design_id,), binary=True,
    )
    if not rows:
        raise missing("设计文档不存在")
    return rows[0]["filename"], bytes(rows[0]["original"])


def _attachment(db: _Connection, design_id: str, attachment_id: str) -> tuple[str, bytes]:
    rows = db.query(
        """SELECT filename, content FROM {prefix}design_document_attachments
           WHERE design_id = %s AND id = %s""",
        (design_id, attachment_id), binary=True,
    )
    if not rows:
        raise missing("方案附件不存在")
    return rows[0]["filename"], bytes(rows[0]["content"])


def get_attachment(design_id: str, attachment_id: str) -> tuple[str, bytes]:
    design_id = _text(design_id, "设计文档编号", 200)
    attachment_id = _text(attachment_id, "附件编号", 200)
    with _database() as db:
        return _attachment(db, design_id, attachment_id)


@contextmanager
def _read_snapshot():
    with _database() as db:
        if db.live:
            db.query("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            db.query("SET LOCAL statement_timeout = '45s'")
        else:
            db.query("BEGIN")
        yield db


@contextmanager
def get_download_bundle(design_id: str):
    design_id = _text(design_id, "设计文档编号", 200)
    with _read_snapshot() as db:
        filename, original = _original(db, design_id)
        yield filename, original, _attachments(db, design_id), lambda attachment_id: _attachment(db, design_id, attachment_id)[1]


@contextmanager
def export_documents(ids: list[str], branch_id: str, limit: int, *, include_attachments: bool = False):
    with _read_snapshot() as db:
        if ids:
            where = "id IN (" + ", ".join(["%s"] * len(ids)) + ")"
            params = ids
        elif branch_id == "unclassified":
            where, params = "branch_id IS NULL", []
        else:
            where, params = "branch_id = %s", [branch_id]
        documents = db.query(
            """SELECT id, title, filename, branch_name, size FROM {prefix}design_documents WHERE """
            + where + " ORDER BY updated_at DESC, id LIMIT %s", (*params, limit + 1),
        )
        if ids and len(documents) != len(ids):
            raise missing("有选中的方案已不存在，请刷新后重试")
        def read_original(design_id):
            return _original(db, design_id)[1]

        if not include_attachments:
            yield documents, read_original
            return
        if documents:
            by_id = {document["id"]: [] for document in documents}
            placeholders = ", ".join(["%s"] * len(by_id))
            attachments = db.query(
                f"""SELECT id, design_id, filename, size FROM {{prefix}}design_document_attachments
                    WHERE design_id IN ({placeholders}) ORDER BY filename_key, id""",
                tuple(by_id),
            )
            for attachment in attachments:
                by_id[attachment.pop("design_id")].append(attachment)
            for document in documents:
                document["attachments"] = by_id[document["id"]]

        def read_attachment(design_id, attachment_id):
            return _attachment(db, design_id, attachment_id)[1]

        yield documents, read_original, read_attachment


def get_asset(design_id: str, path: str) -> tuple[str, bytes]:
    design_id = _text(design_id, "设计文档编号", 200)
    path = _asset_path(path)
    with _database() as db:
        rows = db.query(
            "SELECT media, content FROM {prefix}design_document_assets WHERE design_id = %s AND path = %s",
            (design_id, path), binary=True,
        )
        if not rows:
            raise missing("设计文档图片不存在")
        return rows[0]["media"], bytes(rows[0]["content"])
