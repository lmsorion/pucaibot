"""author:AI_orion 解析缓存：正文和路径在数据库，文件字节在 FTP。删除时先删文件再删记录。"""
from __future__ import annotations

import io
import re
import sqlite3
import tempfile
import threading
from datetime import datetime, timezone
from ftplib import FTP, error_perm
from pathlib import Path

_ID = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
DOC_LIMIT = 10
_LOCK = threading.Lock()
_SQLITE: sqlite3.Connection | None = None
_PG_READY = False


def _check_id(value: str) -> str:
    text = str(value or "").strip()
    if not _ID.match(text):
        raise RuntimeError("缓存编号无效")
    return text


def _root() -> Path:
    path = Path(tempfile.gettempdir()) / "pucaibot-parse-hold" / "files"
    path.mkdir(parents=True, exist_ok=True)
    return path


def local_root() -> Path:
    return _root()


def _source_key(task_id: str) -> str:
    return f"pucaibot/parse-cache/{task_id}/source"


def _page_key(task_id: str, page: int) -> str:
    return f"pucaibot/parse-cache/{task_id}/page-{int(page):04d}.jpg"


def _dir_key(task_id: str) -> str:
    return f"pucaibot/parse-cache/{task_id}"


def _settings():
    from pucaibot.common.live_pg import LiveError, load_settings

    try:
        return load_settings()
    except LiveError:
        return None


def _sqlite() -> sqlite3.Connection:
    global _SQLITE
    if _SQLITE is not None:
        return _SQLITE
    path = Path(tempfile.gettempdir()) / "pucaibot-parse-hold" / "hold.sqlite"
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS kb_parse_hold (
            task_id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS kb_parse_hold_item (
            task_id TEXT NOT NULL,
            role TEXT NOT NULL,
            page_no INTEGER NOT NULL,
            filename TEXT NOT NULL DEFAULT '',
            body TEXT NOT NULL DEFAULT '',
            ftp_path TEXT NOT NULL DEFAULT '',
            PRIMARY KEY (task_id, role, page_no)
        )
        """
    )
    conn.commit()
    _SQLITE = conn
    return conn


def _ensure_pg(conn) -> None:
    global _PG_READY
    if _PG_READY:
        return
    with conn.cursor() as cur:
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS puc_aibot.kb_parse_hold (
                task_id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                created_at TIMESTAMPTZ NOT NULL
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS puc_aibot.kb_parse_hold_item (
                task_id TEXT NOT NULL REFERENCES puc_aibot.kb_parse_hold(task_id) ON DELETE CASCADE,
                role TEXT NOT NULL,
                page_no INT NOT NULL,
                filename TEXT NOT NULL DEFAULT '',
                body TEXT NOT NULL DEFAULT '',
                ftp_path TEXT NOT NULL DEFAULT '',
                PRIMARY KEY (task_id, role, page_no)
            )
            """
        )
        cur.execute(
            """
            CREATE INDEX IF NOT EXISTS kb_parse_hold_user_idx
            ON puc_aibot.kb_parse_hold (user_id, created_at)
            """
        )
    _PG_READY = True


def _stamp() -> str:
    return datetime.now(timezone.utc).isoformat()


def _cell(row, name: str, index: int):
    if isinstance(row, sqlite3.Row) or isinstance(row, dict):
        return row[name]
    return row[index]


def _ensure_hold(conn, pg: bool, task_id: str, user_id: str) -> None:
    table = "puc_aibot.kb_parse_hold" if pg else "kb_parse_hold"
    marker = "%s" if pg else "?"
    cur = conn.cursor()
    cur.execute(f"SELECT user_id FROM {table} WHERE task_id = {marker}", (task_id,))
    row = cur.fetchone()
    if row is None:
        cur.execute(
            f"INSERT INTO {table} (task_id, user_id, created_at) VALUES ({marker}, {marker}, {marker})",
            (task_id, user_id or "", _stamp()),
        )
        return
    current = _cell(row, "user_id", 0)
    if user_id and current != user_id:
        cur.execute(
            f"UPDATE {table} SET user_id = {marker} WHERE task_id = {marker}",
            (user_id, task_id),
        )


def _upsert_item(conn, pg: bool, task_id: str, role: str, page_no: int, filename: str, body: str, ftp_path: str) -> None:
    table = "puc_aibot.kb_parse_hold_item" if pg else "kb_parse_hold_item"
    marker = "%s" if pg else "?"
    sql = f"""
        INSERT INTO {table} (task_id, role, page_no, filename, body, ftp_path)
        VALUES ({marker}, {marker}, {marker}, {marker}, {marker}, {marker})
        ON CONFLICT (task_id, role, page_no) DO UPDATE SET
            filename = excluded.filename,
            body = excluded.body,
            ftp_path = excluded.ftp_path
    """
    if pg:
        sql = sql.replace("excluded.", "EXCLUDED.")
    conn.cursor().execute(sql, (task_id, role, page_no, filename or "", body or "", ftp_path or ""))


def _with_db(fn):
    settings = _settings()
    if settings is None:
        with _LOCK:
            conn = _sqlite()
            try:
                result = fn(conn, False)
                conn.commit()
                return result
            except Exception:
                conn.rollback()
                raise
    import psycopg
    from psycopg.rows import dict_row

    conn = psycopg.connect(
        host=settings.host,
        port=settings.port,
        dbname=settings.database,
        user=settings.user,
        password=settings.password,
        sslmode=settings.sslmode,
        connect_timeout=8,
        row_factory=dict_row,
    )
    try:
        _ensure_pg(conn)
        result = fn(conn, True)
        conn.commit()
        return result
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _connect_ftp(settings, pasv: bool) -> FTP:
    ftp = FTP()
    ftp.connect(settings.ftp_host, settings.ftp_port, timeout=60)
    ftp.login(settings.ftp_user, settings.ftp_password)
    ftp.encoding = "utf-8"
    try:
        ftp.sendcmd("OPTS UTF8 ON")
    except Exception:
        pass
    ftp.set_pasv(pasv)
    return ftp


def _local_path(key: str) -> Path:
    parts = [part for part in key.split("/") if part and part not in {".", ".."}]
    path = _root()
    for part in parts:
        path = path / part
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _store_file(key: str, blob: bytes) -> None:
    settings = _settings()
    if settings is None:
        _local_path(key).write_bytes(blob)
        return
    remote = "/" + key.strip("/")
    last: Exception | None = None
    for pasv in (settings.ftp_passive, not settings.ftp_passive):
        ftp = None
        try:
            ftp = _connect_ftp(settings, pasv)
            folder = remote.rsplit("/", 1)[0]
            built = ""
            for part in [item for item in folder.split("/") if item]:
                built += "/" + part
                try:
                    ftp.mkd(built)
                except error_perm:
                    pass
            tmp = remote + ".uploading"
            ftp.storbinary("STOR " + tmp, io.BytesIO(blob), blocksize=1024 * 1024)
            try:
                ftp.delete(remote)
            except error_perm:
                pass
            ftp.rename(tmp, remote)
            return
        except Exception as exc:
            last = exc
        finally:
            if ftp is not None:
                try:
                    ftp.close()
                except Exception:
                    pass
    raise RuntimeError("解析文件写入失败") from last


def _read_file(key: str) -> bytes | None:
    settings = _settings()
    if settings is None:
        path = _local_path(key)
        if not path.is_file():
            return None
        return path.read_bytes()
    remote = "/" + key.strip("/")
    last: Exception | None = None
    for pasv in (settings.ftp_passive, not settings.ftp_passive):
        ftp = None
        buf = io.BytesIO()
        try:
            ftp = _connect_ftp(settings, pasv)
            ftp.retrbinary("RETR " + remote, buf.write, blocksize=1024 * 1024)
            return buf.getvalue()
        except error_perm as exc:
            if str(exc).startswith("550"):
                return None
            last = exc
        except Exception as exc:
            last = exc
        finally:
            if ftp is not None:
                try:
                    ftp.close()
                except Exception:
                    pass
    raise RuntimeError("解析文件读取失败") from last


def _remove_file(key: str) -> None:
    # author:AI_orion 550 表示文件已经不在，可以继续删记录
    if not key:
        return
    settings = _settings()
    if settings is None:
        path = _local_path(key)
        if path.is_file():
            path.unlink()
        return
    remote = "/" + key.strip("/")
    last: Exception | None = None
    for pasv in (settings.ftp_passive, not settings.ftp_passive):
        ftp = None
        try:
            ftp = _connect_ftp(settings, pasv)
            ftp.delete(remote)
            return
        except error_perm as exc:
            if str(exc).startswith("550"):
                return
            last = exc
        except Exception as exc:
            last = exc
        finally:
            if ftp is not None:
                try:
                    ftp.close()
                except Exception:
                    pass
    raise RuntimeError("解析文件删除失败") from last


def _ftp_list_kind(exc: error_perm) -> str:
    # author:AI_orion 550 是目录不存在；500/502 是服务器没有 MLSD
    text = str(exc).strip()
    if text.startswith("550"):
        return "missing"
    if text.startswith("500") or text.startswith("502"):
        return "unsupported"
    return ""


def _names_from_nlst(folder: str, names: list[str]) -> list[str]:
    found = []
    for name in names:
        base = str(name).rstrip("/").split("/")[-1]
        if base in {"", ".", ".."}:
            continue
        found.append(folder + "/" + base)
    return found


def _list_files(task_id: str) -> list[str]:
    folder = _dir_key(task_id)
    settings = _settings()
    if settings is None:
        path = _local_path(folder)
        if not path.is_dir():
            return []
        return [folder + "/" + item.name for item in path.iterdir() if item.is_file()]
    remote = "/" + folder
    last: Exception | None = None
    for pasv in (settings.ftp_passive, not settings.ftp_passive):
        ftp = None
        try:
            ftp = _connect_ftp(settings, pasv)
            try:
                found = []
                for name, facts in ftp.mlsd(remote):
                    if name in {".", ".."}:
                        continue
                    if str((facts or {}).get("type") or "") == "file":
                        found.append(folder + "/" + name)
                return found
            except error_perm as exc:
                kind = _ftp_list_kind(exc)
                if kind == "missing":
                    return []
                if kind != "unsupported":
                    raise
                try:
                    return _names_from_nlst(folder, list(ftp.nlst(remote)))
                except error_perm as nested:
                    if _ftp_list_kind(nested) == "missing":
                        return []
                    raise
        except error_perm as exc:
            if _ftp_list_kind(exc) == "missing":
                return []
            last = exc
        except Exception as exc:
            last = exc
        finally:
            if ftp is not None:
                try:
                    ftp.close()
                except Exception:
                    pass
    raise RuntimeError("解析文件目录读取失败") from last


def _remove_dir(task_id: str) -> None:
    settings = _settings()
    if settings is None:
        path = _local_path(_dir_key(task_id))
        if path.is_dir():
            try:
                path.rmdir()
            except OSError:
                return
        return
    remote = "/" + _dir_key(task_id)
    for pasv in (settings.ftp_passive, not settings.ftp_passive):
        ftp = None
        try:
            ftp = _connect_ftp(settings, pasv)
            try:
                ftp.rmd(remote)
            except error_perm:
                return
            return
        except Exception:
            continue
        finally:
            if ftp is not None:
                try:
                    ftp.close()
                except Exception:
                    pass


def put_source(task_id: str, user_id: str, filename: str, blob: bytes) -> None:
    task_id = _check_id(task_id)
    key = _source_key(task_id)
    _store_file(key, blob)

    def write(conn, pg: bool) -> None:
        _ensure_hold(conn, pg, task_id, user_id)
        _upsert_item(conn, pg, task_id, "source", -1, filename, "", key)

    _with_db(write)


def get_source(task_id: str) -> tuple[str, bytes] | None:
    task_id = _check_id(task_id)

    def read(conn, pg: bool):
        table = "puc_aibot.kb_parse_hold_item" if pg else "kb_parse_hold_item"
        marker = "%s" if pg else "?"
        cur = conn.cursor()
        cur.execute(
            f"SELECT filename, ftp_path FROM {table} WHERE task_id = {marker} AND role = 'source' AND page_no = -1",
            (task_id,),
        )
        return cur.fetchone()

    row = _with_db(read)
    if not row:
        return None
    filename = _cell(row, "filename", 0)
    path = _cell(row, "ftp_path", 1)
    if not path:
        return None
    blob = _read_file(str(path))
    if blob is None:
        return None
    return str(filename or ""), blob


def put_page(task_id: str, page: int, text: str, image: bytes | None) -> None:
    task_id = _check_id(task_id)
    key = ""
    if image:
        key = _page_key(task_id, page)
        _store_file(key, image)

    def write(conn, pg: bool) -> None:
        _ensure_hold(conn, pg, task_id, "")
        _upsert_item(conn, pg, task_id, "page", int(page), "", text or "", key)

    _with_db(write)


def put_media(task_id: str, page_index: int, items: list[dict]) -> None:
    # author:AI_orion 表格和插图的裁图按页存下来，入库时再写成独立切块
    task_id = _check_id(task_id)
    base = int(page_index) * 100
    stored = []
    for offset, item in enumerate(items or []):
        if offset >= 100:
            break
        blob = item.get("image")
        text = str(item.get("text") or "")
        has_image = isinstance(blob, (bytes, bytearray)) and bool(blob)
        if not has_image and not text.strip():
            continue
        kind = "table" if item.get("kind") == "table" else "figure"
        key = ""
        if has_image:
            key = _dir_key(task_id) + f"/media-{base + offset:04d}.jpg"
            _store_file(key, bytes(blob))
        stored.append((base + offset, kind, text, key))

    def write(conn, pg: bool) -> None:
        table = "puc_aibot.kb_parse_hold_item" if pg else "kb_parse_hold_item"
        marker = "%s" if pg else "?"
        _ensure_hold(conn, pg, task_id, "")
        cur = conn.cursor()
        cur.execute(
            f"DELETE FROM {table} WHERE task_id = {marker} AND role = 'media' AND page_no >= {marker} AND page_no < {marker}",
            (task_id, base, base + 100),
        )
        for page_no, kind, text, key in stored:
            _upsert_item(conn, pg, task_id, "media", page_no, kind, text, key)

    _with_db(write)


def list_media(task_id: str) -> list[dict]:
    task_id = _check_id(task_id)

    def read(conn, pg: bool):
        table = "puc_aibot.kb_parse_hold_item" if pg else "kb_parse_hold_item"
        marker = "%s" if pg else "?"
        cur = conn.cursor()
        cur.execute(
            f"SELECT page_no, filename, body, ftp_path FROM {table} WHERE task_id = {marker} AND role = 'media' ORDER BY page_no",
            (task_id,),
        )
        return cur.fetchall()

    rows = _with_db(read) or []
    found = []
    for row in rows:
        path = str(_cell(row, "ftp_path", 3) or "")
        text = str(_cell(row, "body", 2) or "")
        blob = _read_file(path) if path else b""
        if not blob and not text.strip():
            continue
        kind = str(_cell(row, "filename", 1) or "")
        found.append({
            "kind": "table" if kind == "table" else "figure",
            "text": text,
            "image": blob or b"",
            "page_no": int(_cell(row, "page_no", 0) or 0),
        })
    return found


def get_page(task_id: str, page: int) -> dict | None:
    task_id = _check_id(task_id)

    def read(conn, pg: bool):
        table = "puc_aibot.kb_parse_hold_item" if pg else "kb_parse_hold_item"
        marker = "%s" if pg else "?"
        cur = conn.cursor()
        cur.execute(
            f"SELECT body FROM {table} WHERE task_id = {marker} AND role = 'page' AND page_no = {marker}",
            (task_id, int(page)),
        )
        return cur.fetchone()

    row = _with_db(read)
    if not row:
        return None
    body = _cell(row, "body", 0)
    return {"text": str(body or "")}


def _paths(task_id: str) -> list[str]:
    def read(conn, pg: bool):
        table = "puc_aibot.kb_parse_hold_item" if pg else "kb_parse_hold_item"
        marker = "%s" if pg else "?"
        cur = conn.cursor()
        cur.execute(
            f"SELECT ftp_path FROM {table} WHERE task_id = {marker} AND ftp_path <> ''",
            (task_id,),
        )
        return cur.fetchall()

    rows = _with_db(read) or []
    found = []
    for row in rows:
        path = _cell(row, "ftp_path", 0)
        if path:
            found.append(str(path))
    return found


def _user_ids(user_id: str) -> list[str]:
    def read(conn, pg: bool):
        table = "puc_aibot.kb_parse_hold" if pg else "kb_parse_hold"
        marker = "%s" if pg else "?"
        cur = conn.cursor()
        cur.execute(
            f"SELECT task_id FROM {table} WHERE user_id = {marker} ORDER BY created_at DESC, task_id DESC",
            (user_id,),
        )
        return cur.fetchall()

    rows = _with_db(read) or []
    ids = []
    for row in rows:
        task_id = _cell(row, "task_id", 0)
        ids.append(str(task_id))
    return ids


def _delete_rows(task_id: str) -> None:
    def write(conn, pg: bool) -> None:
        item = "puc_aibot.kb_parse_hold_item" if pg else "kb_parse_hold_item"
        hold = "puc_aibot.kb_parse_hold" if pg else "kb_parse_hold"
        marker = "%s" if pg else "?"
        cur = conn.cursor()
        cur.execute(f"DELETE FROM {item} WHERE task_id = {marker}", (task_id,))
        cur.execute(f"DELETE FROM {hold} WHERE task_id = {marker}", (task_id,))

    _with_db(write)


def drop_doc(task_id: str) -> None:
    task_id = _check_id(task_id)
    targets = []
    for path in _paths(task_id) + _list_files(task_id):
        if path and path not in targets:
            targets.append(path)
    for path in targets:
        _remove_file(path)
    _remove_dir(task_id)
    _delete_rows(task_id)


def admit(user_id: str, task_id: str, still_running) -> None:
    # author:AI_orion 每个用户最多 10 份。正在解析的优先留下，多出来的连文件一起删
    if not user_id or not task_id:
        return
    task_id = _check_id(task_id)

    def ensure(conn, pg: bool) -> None:
        _ensure_hold(conn, pg, task_id, user_id)

    _with_db(ensure)
    ids = [item for item in _user_ids(user_id) if item != task_id]
    ids.insert(0, task_id)
    running = [item for item in ids[1:] if still_running(item)]
    idle = [item for item in ids[1:] if item not in running]
    keep = {task_id}
    for item in running + idle:
        if len(keep) < DOC_LIMIT:
            keep.add(item)
            continue
        drop_doc(item)
