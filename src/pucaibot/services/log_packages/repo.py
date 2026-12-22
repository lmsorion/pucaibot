"""上传监控日志包元数据的持久化仓储。作者：连茂森（AI）。

生产配置存在时只使用 PostgreSQL；连接失败绝不回退本地库。
未配置现网数据库的开发/测试环境使用持久 SQLite，而非进程内存。
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path, PurePosixPath
import sqlite3
import tempfile
import uuid

from pucaibot.common.errors import AppError, conflict, forbidden, invalid, missing, unavailable
from pucaibot.common.live_pg import config_path

_SCHEMA = 'puc_aibot'
_TABLE = 'monitor_log_packages'
_COLUMNS = ('id', 'owner_id', 'filename', 'description', 'source_host', 'ftp_key',
            'size', 'sha256', 'status', 'error', 'last_analysis_id', 'created_at', 'updated_at', 'files')
_UPDATE_FIELDS = frozenset(('filename', 'description', 'source_host', 'ftp_key',
                            'size', 'sha256', 'status', 'error', 'files', 'last_analysis_id'))
_DDL = (
    '''CREATE TABLE IF NOT EXISTS puc_aibot.monitor_log_packages (
        id TEXT PRIMARY KEY,
        owner_id TEXT NOT NULL,
        filename TEXT NOT NULL,
        description TEXT NOT NULL DEFAULT '',
        source_host TEXT NOT NULL DEFAULT '',
        ftp_key TEXT NOT NULL DEFAULT '',
        size BIGINT NOT NULL DEFAULT 0,
        sha256 TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'uploading',
        error TEXT NOT NULL DEFAULT '',
        last_analysis_id TEXT NOT NULL DEFAULT '',
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        files JSONB NOT NULL DEFAULT '[]'::jsonb
    )''',
    '''ALTER TABLE puc_aibot.monitor_log_packages
       ADD COLUMN IF NOT EXISTS last_analysis_id TEXT NOT NULL DEFAULT '' ''',
    '''CREATE INDEX IF NOT EXISTS monitor_log_packages_owner_created_idx
       ON puc_aibot.monitor_log_packages (owner_id, created_at DESC)''',
)
_SQLITE_DDL = (
    '''CREATE TABLE IF NOT EXISTS monitor_log_packages (
        id TEXT PRIMARY KEY,
        owner_id TEXT NOT NULL,
        filename TEXT NOT NULL,
        description TEXT NOT NULL DEFAULT '',
        source_host TEXT NOT NULL DEFAULT '',
        ftp_key TEXT NOT NULL DEFAULT '',
        size INTEGER NOT NULL DEFAULT 0,
        sha256 TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'uploading',
        error TEXT NOT NULL DEFAULT '',
        last_analysis_id TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        files TEXT NOT NULL DEFAULT '[]'
    )''',
    '''CREATE INDEX IF NOT EXISTS monitor_log_packages_owner_created_idx
       ON monitor_log_packages (owner_id, created_at DESC)''',
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _text(value, field: str, maximum: int, required: bool = False) -> str:
    if value is None:
        value = ''
    if not isinstance(value, str):
        raise invalid(field + ' 必须为文本')
    value = value.strip()
    if (required and not value) or len(value) > maximum or '\x00' in value:
        raise invalid(field + ' 无效或过长')
    return value


def _owner(value) -> str:
    if not value:
        raise forbidden('缺少日志包所有者身份')
    return _text(value, 'owner_id', 200, True)


def _id(value) -> str:
    return _text(value, 'id', 200, True)


def _size(value) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= (1 << 63) - 1:
        raise invalid('日志包大小无效')
    return value


def _ftp_key(value) -> str:
    value = _text(value, 'ftp_key', 2048)
    if not value:
        return value
    # 对象键由服务生成，不接受 URL、绝对路径、路径穿越或 Windows 分隔符。
    if (value.startswith('/') or '\\' in value or ':' in value
            or any(ord(char) < 32 for char in value)
            or any(part in ('', '.', '..') for part in value.split('/'))):
        raise invalid('FTP 对象键必须是安全的相对路径')
    return str(PurePosixPath(value))


def _files(value) -> list[dict]:
    if not isinstance(value, list) or len(value) > 512 or any(not isinstance(item, dict) for item in value):
        raise invalid('日志包文件元数据无效')
    # 通过JSON复制，避免调用方后续修改影响存储；拒绝NaN/Inf等非JSON元数据。
    try:
        copied = json.loads(json.dumps(value, ensure_ascii=False, allow_nan=False))
    except (TypeError, ValueError) as exc:
        raise invalid('日志包文件元数据必须可序列化') from exc
    for item in copied:
        if item.get('ftp_key') is not None:
            item['ftp_key'] = _ftp_key(item['ftp_key'])
        if item.get('size') is not None:
            item['size'] = _size(item['size'])
    return copied


def _values(fields: dict) -> dict:
    result = {}
    limits = {'filename': 1024, 'description': 4000, 'source_host': 255,
              'sha256': 128, 'status': 60, 'error': 8000, 'last_analysis_id': 200}
    for name, value in fields.items():
        if name in limits:
            result[name] = _text(value, name, limits[name], name in ('filename', 'status'))
        elif name == 'size':
            result[name] = _size(value)
        elif name == 'ftp_key':
            result[name] = _ftp_key(value)
        elif name == 'files':
            result[name] = _files(value)
    return result


def _sqlite_path() -> Path:
    raw = os.environ.get('LOG_PACKAGE_DB')
    path = Path(raw) if raw else Path(tempfile.gettempdir()) / 'pucaibot-log-packages' / 'metadata.sqlite3'
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _pg():
    import tomllib
    import psycopg
    from psycopg.rows import dict_row

    with open(config_path(), 'rb') as handle:
        data = tomllib.load(handle)
    pg = (data.get('storage') or {}).get('postgres') or {}
    if str(pg.get('schema') or '').strip() != _SCHEMA or not pg.get('host') or not pg.get('user') or not pg.get('database'):
        raise unavailable('日志包 PostgreSQL 配置不完整')
    return psycopg.connect(host=str(pg['host']), port=int(pg.get('port') or 5432),
        dbname=str(pg['database']), user=str(pg['user']), password=str(pg.get('password') or ''),
        sslmode=str(pg.get('sslmode') or 'disable'), connect_timeout=8, row_factory=dict_row)


@contextmanager
def _db():
    live = os.path.isfile(config_path())
    conn = None
    try:
        if live:
            conn = _pg()
        else:
            conn = sqlite3.connect(str(_sqlite_path()), timeout=8)
            conn.row_factory = sqlite3.Row
            conn.execute('PRAGMA busy_timeout=8000')
        for statement in (_DDL if live else _SQLITE_DDL):
            cur = conn.cursor()
            try:
                cur.execute(statement)
            finally:
                cur.close()
        if not live:
            columns = {row['name'] for row in conn.execute('PRAGMA table_info(monitor_log_packages)').fetchall()}
            if 'last_analysis_id' not in columns:
                conn.execute("ALTER TABLE monitor_log_packages ADD COLUMN last_analysis_id TEXT NOT NULL DEFAULT ''")
        yield conn, live
        conn.commit()
    except AppError:
        if conn is not None:
            conn.rollback()
        raise
    except Exception as exc:
        if conn is not None:
            conn.rollback()
        if getattr(exc, 'sqlstate', None) == '23505' or isinstance(exc, sqlite3.IntegrityError):
            raise conflict('日志包编号已经存在') from exc
        raise unavailable('日志包数据库操作失败，请检查数据库配置和连接') from exc
    finally:
        if conn is not None:
            conn.close()


def _table(live: bool) -> str:
    return _SCHEMA + '.' + _TABLE if live else _TABLE


def _query(conn, live: bool, statement: str, params=()) -> list[dict]:
    cur = conn.cursor()
    try:
        cur.execute(statement if live else statement.replace('%s', '?'), params)
        return [dict(row) for row in cur.fetchall()] if cur.description else []
    finally:
        cur.close()


def _row(value: dict) -> dict:
    result = {name: value.get(name) for name in _COLUMNS}
    for name in ('created_at', 'updated_at'):
        if isinstance(result[name], datetime):
            result[name] = result[name].isoformat()
        else:
            result[name] = str(result[name] or '')
    if isinstance(result['files'], str):
        result['files'] = json.loads(result['files'])
    if not isinstance(result['files'], list):
        raise unavailable('日志包文件元数据损坏')
    result['size'] = int(result['size'] or 0)
    return result


def _get(conn, live: bool, package_id: str, owner_id: str) -> dict:
    rows = _query(conn, live, 'SELECT '+', '.join(_COLUMNS)+' FROM '+_table(live)+' WHERE id=%s AND owner_id=%s', (package_id, owner_id))
    if not rows:
        raise missing('日志包不存在或无权访问')
    return _row(rows[0])


def create(row: dict) -> dict:
    if not isinstance(row, dict):
        raise invalid('日志包元数据格式无效')
    owner_id = _owner(row.get('owner_id'))
    package_id = _id(row.get('id') or uuid.uuid4().hex)
    fields = _values(row)
    if not fields.get('filename'):
        raise invalid('缺少日志包文件名')
    now = _now()
    values = {'id': package_id, 'owner_id': owner_id, 'description': '', 'source_host': '',
              'ftp_key': '', 'size': 0, 'sha256': '', 'status': 'uploading', 'error': '',
              'files': [], 'last_analysis_id': '', **fields, 'created_at': now, 'updated_at': now}
    with _db() as (conn, live):
        params = [json.dumps(values[name], ensure_ascii=False) if name == 'files' else values[name] for name in _COLUMNS]
        markers = ['%s::jsonb' if live and name == 'files' else '%s' for name in _COLUMNS]
        _query(conn, live, 'INSERT INTO '+_table(live)+' ('+', '.join(_COLUMNS)+') VALUES ('+', '.join(markers)+')', params)
        return _get(conn, live, package_id, owner_id)


def update(package_id: str, owner_id: str, fields: dict) -> dict:
    package_id, owner_id = _id(package_id), _owner(owner_id)
    if not isinstance(fields, dict) or set(fields) - _UPDATE_FIELDS:
        raise invalid('日志包更新字段无效')
    changes = _values(fields)
    with _db() as (conn, live):
        _get(conn, live, package_id, owner_id)
        if changes:
            changes['updated_at'] = _now()
            assignments, params = [], []
            for name, value in changes.items():
                assignments.append(name+'=%s'+('::jsonb' if live and name == 'files' else ''))
                params.append(json.dumps(value, ensure_ascii=False) if name == 'files' else value)
            params.extend((package_id, owner_id))
            _query(conn, live, 'UPDATE '+_table(live)+' SET '+', '.join(assignments)+' WHERE id=%s AND owner_id=%s', params)
        return _get(conn, live, package_id, owner_id)


def get(package_id: str, owner_id: str) -> dict:
    package_id, owner_id = _id(package_id), _owner(owner_id)
    with _db() as (conn, live):
        return _get(conn, live, package_id, owner_id)


def delete(package_id: str, owner_id: str) -> None:
    """删除已完成FTP清理的单个所属记录，调用方先核验清理成功。"""
    package_id, owner_id = _id(package_id), _owner(owner_id)
    with _db() as (conn, live):
        _get(conn, live, package_id, owner_id)
        _query(conn, live, 'DELETE FROM '+_table(live)+' WHERE id=%s AND owner_id=%s', (package_id, owner_id))


def list_packages(owner_id: str, query: str = '', page: int = 1, page_size: int = 20) -> dict:
    owner_id = _owner(owner_id)
    query = _text(query, '搜索词', 500)
    if not isinstance(page, int) or isinstance(page, bool) or page < 1:
        raise invalid('页码必须为正整数')
    if not isinstance(page_size, int) or isinstance(page_size, bool) or not 1 <= page_size <= 100:
        raise invalid('每页数量必须为1—100')
    with _db() as (conn, live):
        where = 'owner_id=%s'
        params = [owner_id]
        if query:
            literal = query.replace('!', '!!').replace('%', '!%').replace('_', '!_')
            pattern = '%' + literal + '%'
            operator = 'ILIKE' if live else 'LIKE'
            files_text = 'files::text' if live else 'files'
            terms = [name+' '+operator+" %s ESCAPE '!'" for name in ('filename', 'description', 'source_host', files_text)]
            where += ' AND ('+' OR '.join(terms)+')'
            params.extend([pattern] * len(terms))
        counted = _query(conn, live, 'SELECT COUNT(*) AS total FROM '+_table(live)+' WHERE '+where, params)
        total = int(counted[0]['total'])
        total_pages = max(1, math.ceil(total / page_size))
        page = min(page, total_pages)
        rows = _query(conn, live, 'SELECT '+', '.join(_COLUMNS)+' FROM '+_table(live)+' WHERE '+where+
                      ' ORDER BY created_at DESC, id DESC LIMIT %s OFFSET %s', [*params, page_size, (page-1)*page_size])
        return {'items': [_row(row) for row in rows], 'total': total, 'page': page,
                'page_size': page_size, 'total_pages': total_pages}
