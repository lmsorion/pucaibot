"""现网外场镜像。列表读 FTP，说明在旁路文件和 image_note；删除时两边一起去掉。"""
from __future__ import annotations

import io
import json
import os
import queue
import re
import threading
import time
from dataclasses import dataclass
from ftplib import FTP, error_perm
from urllib.parse import quote

from pucaibot.common.errors import AppError, invalid, missing, unavailable

_SCHEMA = "puc_aibot"
_SIDECAR_SUFFIXES = (".note.json", ".uploading", ".downloading")
_CACHE: tuple[float, list[dict], dict] | None = None
_CACHE_TTL = 60.0
_CATALOG: dict = {}


@dataclass(frozen=True)
class _Settings:
    host: str
    port: int
    database: str
    user: str
    password: str
    sslmode: str
    ftp_host: str
    ftp_port: int
    ftp_user: str
    ftp_password: str
    ftp_passive: bool


def config_path() -> str:
    return os.environ.get("LEGACY_AIBOT_CONFIG") or "/etc/legacy-aibot/config.toml"


def load_settings() -> _Settings:
    # author:AI_orion 连接参数只读现网配置，不经过 database-gateway
    raw_path = config_path()
    if not os.path.isfile(raw_path):
        raise unavailable("没有现网镜像配置")
    import tomllib

    with open(raw_path, "rb") as handle:
        data = tomllib.load(handle)
    pg = (data.get("storage") or {}).get("postgres") or {}
    ftp = data.get("ftp") or {}
    if str(pg.get("schema") or "").strip() != _SCHEMA or not pg.get("host") or not ftp.get("enabled"):
        raise unavailable("现网镜像库未配置")
    return _Settings(
        host=str(pg.get("host")),
        port=int(pg.get("port") or 5432),
        database=str(pg.get("database")),
        user=str(pg.get("user")),
        password=str(pg.get("password") or ""),
        sslmode=str(pg.get("sslmode") or "disable"),
        ftp_host=str(ftp.get("host")),
        ftp_port=int(ftp.get("port") or 21),
        ftp_user=str(ftp.get("user")),
        ftp_password=str(ftp.get("password") or ""),
        ftp_passive=bool(ftp.get("passive", True)),
    )


def available() -> bool:
    try:
        load_settings()
    except AppError:
        return False
    return True


def _note(raw) -> dict:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError:
            return {}
    if not isinstance(raw, dict):
        return {}
    note = raw.get("note") if isinstance(raw.get("note"), dict) else raw
    if not isinstance(note, dict):
        return {}
    return note


def _sidecar(name: str) -> bool:
    lower = name.lower()
    if lower in {"_options.json", ".", ".."}:
        return True
    return any(lower.endswith(suffix) for suffix in _SIDECAR_SUFFIXES)


def ftp_dir() -> str:
    return _ftp_dir()


def invalidate() -> None:
    # author:AI_orion 上传入库后丢掉目录缓存，列表才能看到新文件
    global _CACHE
    _CACHE = None


def _ftp_dir() -> str:
    import tomllib

    with open(config_path(), "rb") as handle:
        data = tomllib.load(handle)
    ftp = data.get("ftp") or {}
    onsite = data.get("onsite") or {}
    base = str(ftp.get("base_path") or "/puc-aibot").strip().strip("/")
    prefix = str(onsite.get("images_ftp_prefix") or "onsite-images").strip().strip("/") or "onsite-images"
    return "/".join(part for part in (base, prefix) if part)


def _ftp_snapshot() -> tuple[list[str], dict[str, dict], dict]:
    # author:AI_orion 说明写在同目录的「文件名.note.json」，一次连接读完
    settings = load_settings()
    folder = "/" + _ftp_dir()
    last: Exception | None = None
    for pasv in (settings.ftp_passive, not settings.ftp_passive):
        ftp = FTP()
        try:
            ftp.connect(settings.ftp_host, settings.ftp_port, timeout=30)
            ftp.login(settings.ftp_user, settings.ftp_password)
            ftp.encoding = "utf-8"
            try:
                ftp.sendcmd("OPTS UTF8 ON")
            except Exception:
                pass
            ftp.set_pasv(pasv)
            try:
                listed = list(ftp.nlst(folder))
            except error_perm:
                listed = []
            names: list[str] = []
            notes: dict[str, dict] = {}
            catalog: dict = {}
            for item in listed:
                base = str(item or "").replace("\\", "/").rstrip("/").split("/")[-1]
                if not base or base in {".", ".."}:
                    continue
                remote = item if str(item).startswith("/") else folder + "/" + base
                if base.lower() == "_options.json":
                    # author:AI_orion 下拉用已入库的词表，不把说明原文里的顿号串再当成一个新标签
                    bio = io.BytesIO()
                    try:
                        ftp.retrbinary("RETR " + remote, bio.write)
                        payload = json.loads(bio.getvalue().decode("utf-8"))
                    except Exception:
                        payload = None
                    if isinstance(payload, dict):
                        catalog = payload
                    continue
                if base.lower().endswith(".uploading") or base.lower().endswith(".downloading"):
                    continue
                if base.lower().endswith(".note.json"):
                    image = base[: -len(".note.json")]
                    if not image:
                        continue
                    bio = io.BytesIO()
                    try:
                        ftp.retrbinary("RETR " + remote, bio.write)
                        payload = json.loads(bio.getvalue().decode("utf-8"))
                    except Exception:
                        continue
                    if isinstance(payload, dict):
                        notes[image.lower()] = _note(payload)
                    continue
                names.append(base)
            return names, notes, catalog
        except Exception as exc:
            last = exc
        finally:
            try:
                ftp.close()
            except Exception:
                pass
    if last is not None:
        raise unavailable(f"读取镜像目录失败: {last.__class__.__name__}") from last
    return [], {}, {}


def load_items() -> list[dict]:
    # author:AI_orion 短时间复用目录，翻页不再重复连 FTP
    global _CACHE, _CATALOG
    now = time.monotonic()
    if _CACHE and now - _CACHE[0] < _CACHE_TTL:
        _CATALOG = _CACHE[2]
        return [dict(item, note=dict(item.get("note") or {})) for item in _CACHE[1]]
    names, ftp_notes, catalog = _ftp_snapshot()
    pg_notes = _pg_notes()
    seen: set[str] = set()
    items: list[dict] = []
    for name in names:
        key = name.lower()
        if key in seen:
            continue
        seen.add(key)
        # author:AI_orion 旧站列表和导表以库里的镜像说明为准，库里没有才用 FTP 旁路文件
        items.append(_item(name, _pick_note(key, ftp_notes, pg_notes)))
    _CATALOG = catalog
    _CACHE = (now, items, catalog)
    return [dict(item, note=dict(item.get("note") or {})) for item in items]


def _onsite_schema() -> str:
    import tomllib

    with open(config_path(), "rb") as handle:
        data = tomllib.load(handle)
    raw = str((data.get("onsite") or {}).get("schema") or "puc_aibot_field").strip().lower()
    if not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", raw):
        return ""
    return raw


def _pg_notes() -> dict[str, dict] | None:
    # author:AI_orion 读现网 image_note。连不上就返回 None，调用方继续用 FTP 说明
    schema = ""
    try:
        settings = load_settings()
        schema = _onsite_schema()
        if not schema:
            return None
        import psycopg
        from psycopg import sql

        notes: dict[str, dict] = {}
        query = sql.SQL(
            "SELECT filename, meta_json FROM {}.docs "
            "WHERE lower(coalesce(format, '')) = 'image_note' "
            "OR lower(coalesce(meta_json->>'kind', '')) = 'image_note'"
        ).format(sql.Identifier(schema))
        with psycopg.connect(
            host=settings.host,
            port=settings.port,
            dbname=settings.database,
            user=settings.user,
            password=settings.password,
            sslmode=settings.sslmode,
            connect_timeout=15,
        ) as conn:
            with conn.cursor() as cur:
                cur.execute(query)
                for filename, meta in cur.fetchall():
                    name = str(filename or "").strip().lower()
                    payload = meta if isinstance(meta, dict) else {}
                    note = payload.get("note") if isinstance(payload.get("note"), dict) else {}
                    if name and note:
                        notes[name] = _note(note)
        return notes
    except Exception:
        import logging

        logging.getLogger("pucaibot").warning("load image notes failed schema=%s", schema or "-")
        return None


def _pick_note(key: str, ftp_notes: dict, pg_notes: dict | None) -> dict:
    # author:AI_orion 库里有这条说明就用库；没有则用刚写入的 FTP 旁路，避免上传成功后检索为空
    if pg_notes is not None and key in pg_notes:
        return pg_notes[key]
    return dict(ftp_notes.get(key) or {})


def save_note(name: str, note: dict) -> None:
    # author:AI_orion 镜像检索读的是 image_note 文档，只写 FTP 旁路文件检索不到
    schema = _onsite_schema()
    if not schema:
        raise unavailable("镜像说明库未配置")
    settings = load_settings()
    import hashlib

    import psycopg
    from psycopg import sql

    filename = str(name or "").strip()
    doc_id = "imgnote" + hashlib.sha256(filename.lower().encode("utf-8")).hexdigest()[:16]
    meta = {"kind": "image_note", "note": note, "image_filename": filename}
    query = sql.SQL(
        "INSERT INTO {}.docs (id, filename, format, status, uploaded_at, file_path, meta_json) "
        "VALUES (%s, %s, 'image_note', 'ready', now(), %s, %s::jsonb) "
        "ON CONFLICT (id) DO UPDATE SET "
        "filename = EXCLUDED.filename, format = EXCLUDED.format, status = EXCLUDED.status, "
        "uploaded_at = now(), file_path = EXCLUDED.file_path, meta_json = EXCLUDED.meta_json"
    ).format(sql.Identifier(schema))
    try:
        with psycopg.connect(
            host=settings.host,
            port=settings.port,
            dbname=settings.database,
            user=settings.user,
            password=settings.password,
            sslmode=settings.sslmode,
            connect_timeout=15,
        ) as conn:
            with conn.cursor() as cur:
                cur.execute(query, (doc_id, filename, image_ftp_path(filename), json.dumps(meta, ensure_ascii=False)))
    except Exception as exc:
        raise unavailable("镜像说明没有写入检索库") from exc


def image_ftp_path(name: str) -> str:
    return _ftp_dir() + "/" + str(name or "").strip()


def _tag_list(tags: dict, kind: str) -> list[str]:
    for key, vals in (tags or {}).items():
        if str(key).strip().lower() != kind.lower():
            continue
        raw = vals if isinstance(vals, list) else [vals]
        out: list[str] = []
        seen: set[str] = set()
        for item in raw:
            text = str(item or "").strip()
            low = text.lower()
            if not text or low in seen:
                continue
            seen.add(low)
            out.append(text)
        return out
    return []


def merge_image_note(existing: dict | None, incoming: dict | None) -> dict:
    # author:AI_orion 改说明只覆盖表单字段；操作人沿用上传时写入的值
    old = existing if isinstance(existing, dict) else {}
    src = incoming if isinstance(incoming, dict) else {}
    note: dict = {}
    for key in ("项目", "现场版本", "描述", "补充"):
        if key in src:
            text = str(src.get(key) or "").strip()
            if text:
                note[key] = text
        elif str(old.get(key) or "").strip():
            note[key] = str(old.get(key) or "").strip()
    op = str(src.get("操作时间") or "").strip() or str(old.get("操作时间") or "").strip()
    if op:
        note["操作时间"] = op.replace("T", " ")
    guid = str(src.get("guid") or "").strip() or str(old.get("guid") or "").strip()
    if guid:
        note["guid"] = guid
    tags = dict(src.get("标签") or {}) if isinstance(src.get("标签"), dict) else {}
    old_tags = old.get("标签") if isinstance(old.get("标签"), dict) else {}
    prev = _tag_list(old_tags, "操作人")
    cleaned: dict[str, list[str]] = {}
    for key, vals in tags.items():
        name = str(key or "").strip()
        if not name or name == "操作人":
            continue
        got = _tag_list({name: vals}, name)
        if got:
            cleaned[name] = got
    if prev:
        cleaned["操作人"] = prev
    if cleaned:
        note["标签"] = cleaned
    operator = prev[0] if len(prev) == 1 else ("、".join(prev) if prev else str(old.get("操作人") or "").strip())
    if operator:
        note["操作人"] = operator
    return note


def missing_note_parts(note: dict) -> list[str]:
    # author:AI_orion 与页面必填一致：项目、现场版本、服务、业务
    miss: list[str] = []
    for key in ("项目", "现场版本"):
        if not str((note or {}).get(key) or "").strip():
            miss.append(key)
    tags = (note or {}).get("标签") if isinstance((note or {}).get("标签"), dict) else {}
    for kind in ("服务", "业务"):
        if not _tag_list(tags, kind):
            miss.append(kind)
    return miss


def update_note(name: str, incoming: dict) -> dict:
    # author:AI_orion 保存说明同时写 FTP 旁路和检索库，列表读的是库
    filename = image_name(name)
    found = None
    for item in load_items():
        if str(item.get("filename") or "").lower() == filename.lower():
            found = item
            break
    if not found:
        raise missing("镜像不存在")
    real = str(found.get("filename") or filename)
    note = merge_image_note(found.get("note") or {}, incoming)
    miss = missing_note_parts(note)
    if miss:
        raise invalid("请选择必填项：" + "、".join(miss))
    from pucaibot.services.frs import client as frs

    frs.put_object(image_ftp_path(real) + ".note.json", json.dumps(note, ensure_ascii=False).encode("utf-8"))
    save_note(real, note)
    invalidate()
    return {"ok": True, "image": _item(real, note)}


def _item(filename: str, note: dict) -> dict:
    return {
        "filename": filename,
        "download_url": "/api/onsite/images/dl/" + quote(filename, safe=""),
        "note": note,
    }


def _blob(item: dict) -> str:
    note = item.get("note") or {}
    parts = [item.get("filename") or "", note.get("描述") or "", note.get("项目") or "", note.get("现场版本") or "", note.get("补充") or ""]
    tags = note.get("标签") if isinstance(note.get("标签"), dict) else {}
    for vals in tags.values():
        if isinstance(vals, list):
            parts.extend(str(val) for val in vals)
        else:
            parts.append(str(vals or ""))
    return " ".join(str(part) for part in parts).lower()


_SPLIT = re.compile(r"[,，、;/|]+")
_DAY = re.compile(r"(\d{4})\D(\d{1,2})\D(\d{1,2})")


def _parts(raw) -> list[str]:
    if isinstance(raw, (list, tuple)):
        items = list(raw)
    else:
        items = _SPLIT.split(str(raw or ""))
    out: list[str] = []
    seen: set[str] = set()
    for item in items:
        text = str(item or "").strip()
        low = text.lower()
        if not text or low in seen:
            continue
        seen.add(low)
        out.append(text)
    return out


def _wanted(raw) -> list[str]:
    # author:AI_orion 选中的每一个值保持原样，顿号属于这个值，不再拆开
    if isinstance(raw, (list, tuple)):
        items = list(raw)
    else:
        text = str(raw or "").strip()
        parsed = None
        if text.startswith("["):
            try:
                parsed = json.loads(text)
            except json.JSONDecodeError:
                parsed = None
        items = parsed if isinstance(parsed, list) else ([text] if text else [])
    out: list[str] = []
    seen: set[str] = set()
    for item in items:
        text = str(item or "").strip()
        low = text.lower()
        if not text or low in seen:
            continue
        seen.add(low)
        out.append(text)
    return out


def _field_hit(note: dict, key: str, raw) -> bool:
    want = _wanted(raw)
    if not want:
        return True
    if key == "操作人":
        return any(_operator_hit(note, val) for val in want)
    stored = str(note.get(key) or "").strip().lower()
    atoms = {part.lower() for part in _parts(note.get(key))}
    for val in want:
        low = val.lower()
        if low == stored or low in atoms:
            return True
    return False


def _operator_hit(note: dict, want: str) -> bool:
    need = str(want or "").strip().lower()
    if not need:
        return True
    tags = note.get("标签") if isinstance(note.get("标签"), dict) else {}
    values = tags.get("操作人") or []
    if isinstance(values, str):
        values = _parts(values)
    for item in values:
        text = str(item or "").strip().lower()
        if not text:
            continue
        if need == text or need in text:
            return True
        token = need.split()[0]
        if token and token == text.split()[0]:
            return True
    return False


def _norm_day(raw: str) -> str:
    match = _DAY.search(str(raw or ""))
    if not match:
        return ""
    year, month, day = int(match.group(1)), int(match.group(2)), int(match.group(3))
    if month < 1 or month > 12 or day < 1 or day > 31:
        return ""
    return f"{year:04d}-{month:02d}-{day:02d}"


def _date_hit(note: dict, start: str, end: str) -> bool:
    start_day = _norm_day(start)
    end_day = _norm_day(end)
    if start_day and end_day and start_day > end_day:
        start_day, end_day = end_day, start_day
    if not start_day and not end_day:
        return True
    day = _norm_day(note.get("操作时间"))
    if not day:
        return False
    if start_day and day < start_day:
        return False
    if end_day and day > end_day:
        return False
    return True


def _tags_hit(note: dict, raw: str) -> bool:
    if not raw:
        return True
    try:
        wanted = json.loads(raw)
    except json.JSONDecodeError:
        return True
    if not isinstance(wanted, dict):
        return True
    tags = note.get("标签") if isinstance(note.get("标签"), dict) else {}
    for kind, vals in wanted.items():
        have = {str(item).strip().lower() for item in (tags.get(kind) or [])}
        need = vals if isinstance(vals, list) else [vals]
        if not any(str(val).strip().lower() in have for val in need if str(val).strip()):
            return False
    return True


def filter_items(items: list[dict], query: dict) -> list[dict]:
    q = str(query.get("q") or "").strip().lower()
    project = str(query.get("project") or "")
    version = str(query.get("site_version") or "")
    operator = str(query.get("operator") or "")
    start = str(query.get("date_from") or "")
    end = str(query.get("date_to") or "")
    tags = str(query.get("tags") or "")
    out = []
    for item in items:
        note = item.get("note") or {}
        if q and q not in _blob(item):
            continue
        if not _field_hit(note, "项目", project):
            continue
        if not _field_hit(note, "现场版本", version):
            continue
        if not _field_hit(note, "操作人", operator):
            continue
        if not _date_hit(note, start, end):
            continue
        if not _tags_hit(note, tags):
            continue
        out.append(item)
    out.sort(key=lambda item: str(item.get("filename") or "").lower())
    out.sort(key=lambda item: str((item.get("note") or {}).get("操作时间") or ""), reverse=True)
    return out


def _group_key(item: dict) -> str:
    # author:AI_orion 有 guid 合成一条；旧数据按项目、说明、版本、当天和标签区分
    note = item.get("note") or {}
    guid = str(note.get("guid") or "").strip()
    if guid:
        return "g:" + guid
    name = str(item.get("filename") or "").replace("\\", "/").split("/")[-1].strip().lower()
    described = any(str(note.get(key) or "").strip() for key in ("项目", "描述", "现场版本", "补充", "操作时间"))
    tags = note.get("标签") if isinstance(note.get("标签"), dict) else {}
    if not described and not tags:
        return "f:" + (name or "unknown")
    parts: list[str] = []
    for kind in sorted(tags, key=lambda key: str(key).lower()):
        vals = sorted({str(val).strip().lower() for val in (tags.get(kind) or []) if str(val).strip()})
        if vals:
            parts.append(str(kind).strip().lower() + ":" + ",".join(vals))
    return "n:" + "\n".join(
        [
            str(note.get("项目") or "").strip().lower(),
            str(note.get("描述") or "").strip().lower(),
            str(note.get("现场版本") or "").strip().lower(),
            str(note.get("操作时间") or "")[:10],
            "|".join(parts),
        ]
    )


def page_items(items: list[dict], query: dict) -> dict:
    # author:AI_orion 先按条目分页，再把这一页的文件行交给卡片
    filtered = filter_items(items, query)
    groups: dict[str, list[dict]] = {}
    order: list[str] = []
    for item in filtered:
        key = _group_key(item)
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(item)
    try:
        page = max(int(query.get("page") or 1), 1)
    except (TypeError, ValueError):
        page = 1
    try:
        page_size = min(max(int(query.get("page_size") or 10), 1), 100)
    except (TypeError, ValueError):
        page_size = 10
    total = len(order)
    pages = (total + page_size - 1) // page_size if total else 0
    if pages and page > pages:
        page = pages
    start = (page - 1) * page_size
    chosen = order[start:start + page_size]
    rows = []
    for key in chosen:
        for item in groups[key]:
            row = dict(item)
            row["note"] = dict(item.get("note") or {})
            row["list_group"] = key
            rows.append(row)
    return {
        "ok": True,
        "images": rows,
        "total": total,
        "total_files": len({str(item.get("filename") or "").lower() for item in filtered if item.get("filename")}),
        "page": page,
        "page_size": page_size,
        "pages": pages,
        "backend": "ftp",
        "options": _options(items),
        "items": rows,
    }


def _push(bucket: list[str], mark: set[str], values) -> None:
    for val in values:
        text = str(val or "").strip()
        low = text.lower()
        if not text or low in mark:
            continue
        mark.add(low)
        bucket.append(text)


def _options(items: list[dict]) -> dict:
    # author:AI_orion 词表以入库的 _options.json 为准；说明里的顿号串拆成已有取值，不再单独成标签
    projects: list[str] = []
    versions: list[str] = []
    tags: dict[str, list[str]] = {"服务": [], "业务": [], "操作人": []}
    seen = {"项目": set(), "现场版本": set(), "tags": {kind: set() for kind in tags}}
    stored = _CATALOG if isinstance(_CATALOG, dict) else {}
    _push(projects, seen["项目"], stored.get("项目") or [])
    _push(versions, seen["现场版本"], stored.get("现场版本") or [])
    stored_tags = stored.get("tags") if isinstance(stored.get("tags"), dict) else {}
    for kind, vals in stored_tags.items():
        name = str(kind or "").strip()
        if not name:
            continue
        bucket = tags.setdefault(name, [])
        mark = seen["tags"].setdefault(name, set())
        _push(bucket, mark, vals if isinstance(vals, list) else [vals])
    for item in items:
        note = item.get("note") or {}
        _push(projects, seen["项目"], _parts(note.get("项目")))
        _push(versions, seen["现场版本"], _parts(note.get("现场版本")))
        raw_tags = note.get("标签") if isinstance(note.get("标签"), dict) else {}
        for kind, vals in raw_tags.items():
            name = str(kind or "").strip()
            if not name:
                continue
            bucket = tags.setdefault(name, [])
            mark = seen["tags"].setdefault(name, set())
            _push(bucket, mark, vals if isinstance(vals, list) else [vals])
    return {"项目": projects, "现场版本": versions, "tags": tags}


def list_page(query: dict) -> dict:
    return page_items(load_items(), query)


def filenames(query: dict) -> dict:
    # author:AI_orion 核对重名只扫一次目录，避免确认上传时按文件反复连 FTP
    items = load_items()
    data = page_items(items, {**query, "page": 1, "page_size": 100})
    filtered = filter_items(items, query)
    names = []
    seen: set[str] = set()
    for item in filtered:
        name = str(item.get("filename") or "")
        key = name.lower()
        if not name or key in seen:
            continue
        seen.add(key)
        names.append(name)
    return {"ok": True, "names": names, "total_files": len(names), "total": data["total"]}


def image_name(name: str) -> str:
    filename = str(name or "").replace("\\", "/").split("/")[-1].strip()
    if not filename or _sidecar(filename) or "/" in filename or ".." in filename:
        raise invalid("文件名无效")
    return filename


_DELETE_MAX = 30


def batch_names(names) -> list[str]:
    # author:AI_orion 与页面一致，一次最多删 30 个，重复文件名只处理一次
    if not isinstance(names, list):
        raise invalid("请勾选要删除的镜像")
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in names:
        filename = image_name(raw)
        key = filename.lower()
        if key in seen:
            continue
        seen.add(key)
        cleaned.append(filename)
    if not cleaned:
        raise invalid("请勾选要删除的镜像")
    if len(cleaned) > _DELETE_MAX:
        raise invalid(f"一次最多删除 {_DELETE_MAX} 个镜像")
    return cleaned


def delete_image(name: str) -> bool:
    data = delete_images([name])
    return bool(data["deleted"])


def delete_images(names) -> dict:
    # author:AI_orion 先删 FTP 上的包和说明文件，再删检索库里的 image_note
    cleaned = batch_names(names)
    stored = {str(item.get("filename") or "").lower(): str(item.get("filename") or "") for item in load_items()}
    deleted: list[str] = []
    missing_names: list[str] = []
    for name in cleaned:
        found = stored.get(name.lower())
        if not found:
            missing_names.append(name)
            continue
        _remove_pair(found)
        drop_note(found)
        deleted.append(found)
    if deleted:
        invalidate()
    return {"ok": True, "deleted": deleted, "missing": missing_names, "count": len(deleted)}


def _remove_pair(filename: str) -> None:
    from pucaibot.services.frs import ftp as frs_ftp

    key = _ftp_dir() + "/" + filename
    frs_ftp.remove(key)
    frs_ftp.remove(key + ".note.json")


def drop_note(name: str) -> None:
    schema = _onsite_schema()
    if not schema:
        return
    settings = load_settings()
    import hashlib

    import psycopg
    from psycopg import sql

    filename = str(name or "").strip()
    doc_id = "imgnote" + hashlib.sha256(filename.lower().encode("utf-8")).hexdigest()[:16]
    query = sql.SQL(
        "DELETE FROM {}.docs WHERE id = %s OR ("
        "lower(filename) = lower(%s) AND ("
        "lower(coalesce(format, '')) = 'image_note' "
        "OR lower(coalesce(meta_json->>'kind', '')) = 'image_note'))"
    ).format(sql.Identifier(schema))
    try:
        with psycopg.connect(
            host=settings.host,
            port=settings.port,
            dbname=settings.database,
            user=settings.user,
            password=settings.password,
            sslmode=settings.sslmode,
            connect_timeout=15,
        ) as conn:
            with conn.cursor() as cur:
                cur.execute(query, (doc_id, filename))
    except Exception:
        import logging

        logging.getLogger("pucaibot").warning("drop image note failed name=%s", filename)


def save_image(name: str, dest) -> str:
    # author:AI_orion 打包时按文件落到磁盘，避免把整包读进内存
    filename = image_name(name)
    settings = load_settings()
    remote = "/" + _ftp_dir() + "/" + filename
    target = dest
    target.parent.mkdir(parents=True, exist_ok=True)
    last: Exception | None = None
    for pasv in (settings.ftp_passive, not settings.ftp_passive):
        ftp = FTP()
        try:
            ftp.connect(settings.ftp_host, settings.ftp_port, timeout=30)
            ftp.login(settings.ftp_user, settings.ftp_password)
            ftp.encoding = "utf-8"
            try:
                ftp.sendcmd("OPTS UTF8 ON")
            except Exception:
                pass
            ftp.set_pasv(pasv)
            with target.open("wb") as handle:
                ftp.retrbinary("RETR " + remote, handle.write)
            return filename
        except Exception as exc:
            last = exc
            try:
                target.unlink()
            except OSError:
                pass
        finally:
            try:
                ftp.close()
            except Exception:
                pass
    raise missing("镜像文件读取失败") from last


def image_size(name: str) -> tuple[str, int]:
    # author:AI_orion 先取二进制长度，浏览器才能在收齐后把文件从缓存写成本地文件
    filename = image_name(name)
    settings = load_settings()
    remote = "/" + _ftp_dir() + "/" + filename
    last: Exception | None = None
    for pasv in (settings.ftp_passive, not settings.ftp_passive):
        ftp = FTP()
        try:
            ftp.connect(settings.ftp_host, settings.ftp_port, timeout=30)
            ftp.login(settings.ftp_user, settings.ftp_password)
            ftp.set_pasv(pasv)
            ftp.voidcmd("TYPE I")
            size = ftp.size(remote)
            if size is None:
                raise missing("镜像文件读取失败")
            return filename, int(size)
        except AppError:
            raise
        except Exception as exc:
            last = exc
        finally:
            try:
                ftp.close()
            except Exception:
                pass
    raise missing("镜像文件读取失败") from last


def iter_image(name: str):
    # author:AI_orion 按块从 FTP 往外送，避免整包进内存把进程打满
    filename, size = image_size(name)
    settings = load_settings()
    remote = "/" + _ftp_dir() + "/" + filename
    box: queue.Queue = queue.Queue(maxsize=4)
    done = object()

    def pull(pasv: bool) -> Exception | None:
        ftp = FTP()
        try:
            ftp.connect(settings.ftp_host, settings.ftp_port, timeout=60)
            ftp.login(settings.ftp_user, settings.ftp_password)
            ftp.encoding = "utf-8"
            try:
                ftp.sendcmd("OPTS UTF8 ON")
            except Exception:
                pass
            ftp.set_pasv(pasv)

            def on_chunk(data: bytes) -> None:
                box.put(data)

            ftp.retrbinary("RETR " + remote, on_chunk, blocksize=1024 * 1024)
            return None
        except Exception as exc:
            return exc
        finally:
            try:
                ftp.close()
            except Exception:
                pass

    def run() -> None:
        err = pull(settings.ftp_passive)
        if err is not None and box.empty():
            err = pull(not settings.ftp_passive)
        if err is not None:
            box.put(err)
        box.put(done)

    threading.Thread(target=run, name="onsite-image", daemon=True).start()

    def chunks():
        while True:
            item = box.get()
            if item is done:
                return
            if isinstance(item, Exception):
                raise missing("镜像文件读取失败") from item
            yield item

    return filename, size, chunks()


def read_image(name: str) -> tuple[bytes, str]:
    filename = image_name(name)
    settings = load_settings()
    path = "/" + _ftp_dir() + "/" + filename
    last: Exception | None = None
    for pasv in (settings.ftp_passive, not settings.ftp_passive):
        ftp = FTP()
        try:
            ftp.connect(settings.ftp_host, settings.ftp_port, timeout=20)
            ftp.login(settings.ftp_user, settings.ftp_password)
            ftp.encoding = "utf-8"
            try:
                ftp.sendcmd("OPTS UTF8 ON")
            except Exception:
                pass
            ftp.set_pasv(pasv)
            bio = io.BytesIO()
            ftp.retrbinary("RETR " + path, bio.write)
            return bio.getvalue(), filename
        except Exception as exc:
            last = exc
        finally:
            try:
                ftp.close()
            except Exception:
                pass
    raise missing("镜像文件读取失败") from last
