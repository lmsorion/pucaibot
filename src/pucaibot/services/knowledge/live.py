"""现网知识库：列表和下载读 puc_aibot.docs，上传完成后把正式记录写回同一张表。"""
from __future__ import annotations

import hashlib
import io
import logging
import re
import threading
import time
import zipfile
from ftplib import FTP
from pathlib import Path

from pucaibot.common.live_pg import LiveError as LegacyKnowledgeError
from pucaibot.common.live_pg import Settings as _Settings
from pucaibot.common.live_pg import config_path, load_settings
from pucaibot.services.authorization import catalog


def available() -> bool:
    import os

    return os.path.isfile(config_path())


_TOOL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
_DOC_RE = re.compile(r"^[0-9a-fA-F]{8,64}$")
_HEAD_RE = re.compile(r"<head[^>]*>", re.IGNORECASE)
_MEDIA = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".svg": "image/svg+xml",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".htm": "text/html; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".sh": "text/plain; charset=utf-8",
    ".bash": "text/plain; charset=utf-8",
    ".py": "text/plain; charset=utf-8",
    ".ps1": "text/plain; charset=utf-8",
    ".bat": "text/plain; charset=utf-8",
    ".cmd": "text/plain; charset=utf-8",
    ".md": "text/plain; charset=utf-8",
    ".pdf": "application/pdf",
}


def _logical(path: str) -> str:
    text = str(path or "").replace("\\", "/").strip()
    while text.startswith("/"):
        text = text[1:]
    parts = [part for part in text.split("/") if part and part != "."]
    if any(part == ".." for part in parts):
        raise LegacyKnowledgeError("资源路径无效", 400)
    return "/".join(parts)


def safe_site_rel(rel: str) -> str:
    text = str(rel or "").replace("\\", "/").strip()
    if not text or text.startswith(("/", "\\")):
        raise LegacyKnowledgeError("资源路径无效", 400)
    return _logical(text)


def media_type(name: str) -> str:
    return _MEDIA.get(Path(name).suffix.lower(), "application/octet-stream")


def with_preview_base(html: bytes, doc_id: str) -> bytes:
    # author:AI_orion 让手册里的相对图片走本站 site 路由，不回写 FTP
    text = html.decode("utf-8", errors="replace")
    href = f"/api/knowledge/docs/{doc_id}/site/"
    if f'href="{href}"' in text:
        return text.encode("utf-8")
    tag = f'<base href="{href}">'
    head = _HEAD_RE.search(text)
    if head:
        index = head.end()
        text = text[:index] + tag + text[index:]
    else:
        text = tag + text
    return text.encode("utf-8")


def _check_tool(tool_id: str) -> str:
    key = str(tool_id or "").strip()
    if not _TOOL_RE.match(key):
        raise LegacyKnowledgeError("未知的模拟工具类型", 404)
    return key


def _check_doc(doc_id: str) -> str:
    key = str(doc_id or "").strip()
    if not _DOC_RE.match(key):
        raise LegacyKnowledgeError("文档不存在", 404)
    return key


def _connect(settings: _Settings):
    import psycopg
    from psycopg.rows import dict_row

    kwargs = dict(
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
        return psycopg.connect(**kwargs, options="-c default_transaction_read_only=on")
    except Exception:
        return psycopg.connect(**kwargs)


_LIST_SQL = """
SELECT id, filename, format, status,
       COALESCE(meta_json->>'ftp_dir', '') AS ftp_dir,
       COALESCE(meta_json->>'has_html_preview', '') AS has_html,
       COALESCE(file_path, '') AS file_path
FROM puc_aibot.docs
WHERE status = 'ready'
  AND COALESCE(meta_json->'sim_tool_ids', '[]'::jsonb) @> %s::jsonb
ORDER BY uploaded_at DESC
"""

_ONE_SQL = """
SELECT id, filename, format, status,
       COALESCE(meta_json->>'ftp_dir', '') AS ftp_dir,
       COALESCE(meta_json->>'has_html_preview', '') AS has_html,
       COALESCE(file_path, '') AS file_path
FROM puc_aibot.docs
WHERE id = %s
"""


def execute(sql: str, params: tuple) -> None:
    # author:AI_orion 正式入库写现网 docs，列表读的就是这张表
    settings = load_settings()
    import psycopg

    try:
        with psycopg.connect(
            host=settings.host,
            port=settings.port,
            dbname=settings.database,
            user=settings.user,
            password=settings.password,
            sslmode=settings.sslmode,
            connect_timeout=8,
        ) as conn:
            with conn.cursor() as cur:
                cur.execute(sql, params)
            conn.commit()
    except LegacyKnowledgeError:
        raise
    except Exception as exc:
        raise LegacyKnowledgeError(f"写入现网知识库失败: {exc.__class__.__name__}") from exc


def purpose_values(purpose: str, aliases) -> tuple[str, list[str] | None]:
    # author:AI_orion 称呼可以是逗号分隔的字符串，入库时改成列表
    text = str(purpose or "").strip()
    if not text or len(text) > 300:
        raise LegacyKnowledgeError("用途提示词需要 1 到 300 字", 400)
    if aliases is None:
        return text, None
    if isinstance(aliases, str):
        parts = [part.strip() for part in aliases.replace("，", ",").split(",")]
    elif isinstance(aliases, list):
        parts = [str(part).strip() for part in aliases]
    else:
        parts = []
    names = [part for part in parts if part]
    if not names:
        raise LegacyKnowledgeError("请填写常用称呼（至少一个）", 400)
    return text, names


def update_purpose(doc_id: str, purpose: str, aliases) -> dict:
    # author:AI_orion 编辑写回 puc_aibot.docs，列表读的就是这张表
    key = _check_doc(doc_id)
    text, names = purpose_values(purpose, aliases)
    import json

    import psycopg

    if names is None:
        sql = """
            UPDATE puc_aibot.docs
            SET meta_json = COALESCE(meta_json, '{}'::jsonb)
                || jsonb_build_object('purpose_prompt', %s::text)
            WHERE id = %s
        """
        params = (text, key)
    else:
        sql = """
            UPDATE puc_aibot.docs
            SET meta_json = COALESCE(meta_json, '{}'::jsonb)
                || jsonb_build_object('purpose_prompt', %s::text, 'aliases', %s::jsonb)
            WHERE id = %s
        """
        params = (text, json.dumps(names, ensure_ascii=False), key)
    settings = load_settings()
    try:
        with psycopg.connect(
            host=settings.host,
            port=settings.port,
            dbname=settings.database,
            user=settings.user,
            password=settings.password,
            sslmode=settings.sslmode,
            connect_timeout=8,
        ) as conn:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                found = cur.rowcount
            conn.commit()
    except LegacyKnowledgeError:
        raise
    except Exception as exc:
        raise LegacyKnowledgeError(f"写入现网知识库失败: {exc.__class__.__name__}") from exc
    if found != 1:
        raise LegacyKnowledgeError("文档不存在", 404)
    return {"ok": True, "id": key, "purpose_prompt": text, "aliases": names or []}


def _change(sql: str, params: tuple) -> int:
    # author:AI_orion 现网写入返回影响行数，用来区分文档不存在
    settings = load_settings()
    import psycopg

    try:
        with psycopg.connect(
            host=settings.host,
            port=settings.port,
            dbname=settings.database,
            user=settings.user,
            password=settings.password,
            sslmode=settings.sslmode,
            connect_timeout=8,
        ) as conn:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                found = cur.rowcount
            conn.commit()
    except LegacyKnowledgeError:
        raise
    except Exception as exc:
        text = str(exc).lower()
        if "unique" in text or "duplicate" in text:
            raise LegacyKnowledgeError("标签已存在", 400) from exc
        raise LegacyKnowledgeError(f"写入现网知识库失败: {exc.__class__.__name__}") from exc
    return int(found or 0)


def _require_doc(doc_id: str) -> str:
    key = _check_doc(doc_id)
    rows = _rows("SELECT id FROM puc_aibot.docs WHERE id = %s", (key,))
    if not rows:
        raise LegacyKnowledgeError("文档不存在", 404)
    return key


def require_document_edit(user: dict, doc_id: str) -> None:
    key = _check_doc(doc_id)
    rows = _rows("SELECT meta_json->>'uploaded_by_id' AS uploaded_by_id FROM puc_aibot.docs WHERE id = %s", (key,))
    if not rows:
        raise LegacyKnowledgeError("文档不存在", 404)
    if not user.get("id") or str(rows[0].get("uploaded_by_id") or "") != str(user["id"]):
        catalog.require_permission(user, catalog.KNOWLEDGE_DOCUMENTS_EDIT)


def tag_ids_of(raw) -> list[int]:
    # author:AI_orion 页面传来的标签编号去重，非法值直接拒绝
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise LegacyKnowledgeError("tag_ids 须为数组", 400)
    ids: list[int] = []
    for item in raw:
        try:
            num = int(item)
        except (TypeError, ValueError):
            raise LegacyKnowledgeError("标签不正确", 400) from None
        if num > 0 and num not in ids:
            ids.append(num)
    return ids


def tool_ids_of(raw) -> list[str]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise LegacyKnowledgeError("tool_ids 须为数组", 400)
    ids: list[str] = []
    for item in raw:
        text = str(item or "").strip()
        if not text or text in ids:
            continue
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,80}", text):
            raise LegacyKnowledgeError("未知的模拟工具", 400)
        ids.append(text)
    return ids


def list_tags() -> dict:
    # author:AI_orion 标签目录在现网 kb_tags，不读本服务内存
    rows = _rows(
        """
        SELECT t.id, t.name, t.created_at, COUNT(dt.doc_id)::int AS doc_count
        FROM puc_aibot.kb_tags t
        LEFT JOIN puc_aibot.kb_doc_tags dt ON dt.tag_id = t.id
        GROUP BY t.id, t.name, t.created_at
        ORDER BY t.id
        """,
        None,
    )
    items = []
    for row in rows:
        created = row.get("created_at")
        if hasattr(created, "isoformat"):
            created = created.isoformat()
        items.append({
            "id": row.get("id"),
            "name": row.get("name") or "",
            "created_at": created,
            "doc_count": int(row.get("doc_count") or 0),
        })
    return {"items": items}


def create_tag(user: dict, name: str) -> dict:
    catalog.require_permission(user, catalog.KNOWLEDGE_TAGS_MANAGE)
    text = str(name or "").strip()
    if not text or len(text) > 64:
        raise LegacyKnowledgeError("标签名需要 1 到 64 字", 400)
    import psycopg
    from psycopg.rows import dict_row

    settings = load_settings()
    try:
        with psycopg.connect(
            host=settings.host,
            port=settings.port,
            dbname=settings.database,
            user=settings.user,
            password=settings.password,
            sslmode=settings.sslmode,
            connect_timeout=8,
            row_factory=dict_row,
        ) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO puc_aibot.kb_tags (name) VALUES (%s) RETURNING id, name, created_at",
                    (text,),
                )
                row = cur.fetchone() or {}
            conn.commit()
    except Exception as exc:
        low = str(exc).lower()
        if "unique" in low or "duplicate" in low:
            raise LegacyKnowledgeError("标签已存在", 400) from exc
        raise LegacyKnowledgeError(f"写入现网知识库失败: {exc.__class__.__name__}") from exc
    created = row.get("created_at")
    if hasattr(created, "isoformat"):
        created = created.isoformat()
    return {"item": {"id": row.get("id"), "name": row.get("name") or text, "created_at": created, "doc_count": 0}}


def delete_tag(user: dict, tag_id: str) -> dict:
    catalog.require_permission(user, catalog.KNOWLEDGE_TAGS_MANAGE)
    try:
        key = int(tag_id)
    except (TypeError, ValueError):
        raise LegacyKnowledgeError("标签不正确", 400) from None
    if key <= 0:
        raise LegacyKnowledgeError("标签不正确", 400)
    found = _change("DELETE FROM puc_aibot.kb_doc_tags WHERE tag_id = %s", (key,))
    removed = _change("DELETE FROM puc_aibot.kb_tags WHERE id = %s", (key,))
    if removed != 1:
        raise LegacyKnowledgeError("标签不存在", 404)
    return {"ok": True, "id": key, "cleared_doc_count": found}


def set_doc_tags(doc_id: str, raw_ids) -> dict:
    key = _require_doc(doc_id)
    ids = tag_ids_of(raw_ids)
    if ids:
        found = _rows("SELECT id FROM puc_aibot.kb_tags WHERE id = ANY(%s)", (ids,))
        if len(found) != len(ids):
            raise LegacyKnowledgeError("标签不存在", 400)
    import psycopg

    settings = load_settings()
    try:
        with psycopg.connect(
            host=settings.host,
            port=settings.port,
            dbname=settings.database,
            user=settings.user,
            password=settings.password,
            sslmode=settings.sslmode,
            connect_timeout=8,
        ) as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM puc_aibot.kb_doc_tags WHERE doc_id = %s", (key,))
                for tag_id in ids:
                    cur.execute(
                        """
                        INSERT INTO puc_aibot.kb_doc_tags (doc_id, tag_id)
                        VALUES (%s, %s)
                        ON CONFLICT DO NOTHING
                        """,
                        (key, tag_id),
                    )
            conn.commit()
    except LegacyKnowledgeError:
        raise
    except Exception as exc:
        raise LegacyKnowledgeError(f"写入现网知识库失败: {exc.__class__.__name__}") from exc
    tags = _tags_by_doc([key]).get(key) or []
    return {"ok": True, "id": key, "tags": tags}


def set_audit(doc_id: str, audited: bool, user: dict) -> dict:
    # author:AI_orion 审核标记写回现网 meta_json，列表读的就是这个字段
    catalog.require_permission(user, catalog.KNOWLEDGE_DOCUMENTS_AUDIT)
    key = _require_doc(doc_id)
    from datetime import datetime, timezone

    if audited:
        found = _change(
            """
            UPDATE puc_aibot.docs
            SET meta_json = COALESCE(meta_json, '{}'::jsonb)
                || jsonb_build_object(
                    'audited', true,
                    'audited_at', %s::text,
                    'audited_by_id', %s::text,
                    'audited_by_username', %s::text
                )
            WHERE id = %s
            """,
            (datetime.now(timezone.utc).isoformat(), str(user.get("id") or ""), str(user.get("username") or ""), key),
        )
    else:
        found = _change(
            """
            UPDATE puc_aibot.docs
            SET meta_json = (COALESCE(meta_json, '{}'::jsonb)
                - 'audited_at' - 'audited_by_id' - 'audited_by_username')
                || jsonb_build_object('audited', false)
            WHERE id = %s
            """,
            (key,),
        )
    if found != 1:
        raise LegacyKnowledgeError("文档不存在", 404)
    return {"ok": True, "id": key, "audited": bool(audited)}


def set_sim_tools(doc_id: str, raw_ids) -> dict:
    # author:AI_orion 关联模拟工具写回现网 meta_json.sim_tool_ids
    key = _require_doc(doc_id)
    ids = tool_ids_of(raw_ids)
    import json

    found = _change(
        """
        UPDATE puc_aibot.docs
        SET meta_json = COALESCE(meta_json, '{}'::jsonb)
            || jsonb_build_object('sim_tool_ids', %s::jsonb)
        WHERE id = %s
        """,
        (json.dumps(ids, ensure_ascii=False), key),
    )
    if found != 1:
        raise LegacyKnowledgeError("文档不存在", 404)
    return {"ok": True, "id": key, "sim_tool_ids": ids}


def _saved_image_rows(doc_id: str) -> list[dict]:
    return _rows(
        """
        SELECT ordinal, COALESCE(section, '') AS section, text, COALESCE(image_path, '') AS image_path
        FROM puc_aibot.chunks
        WHERE doc_id = %s AND COALESCE(image_path, '') <> ''
        ORDER BY ordinal
        """,
        (doc_id,),
    )


def _merge_saved_images(rows: list[tuple], saved: list[dict]) -> list[tuple]:
    # author:AI_orion 再次切块如果没带上图片，保留已经落库的插图和说明，避免过一会儿图片消失
    if any(item[4] for item in rows):
        return rows
    used = {int(item[1]) for item in rows}
    nxt = max(used or {-1}) + 1
    merged = list(rows)
    doc_id = rows[0][0] if rows else ""
    for old in saved or []:
        path = str(old.get("image_path") or "").strip()
        text = str(old.get("text") or "").strip()
        if not path or not text:
            continue
        ordinal = int(old.get("ordinal") or 0)
        if ordinal in used:
            ordinal = nxt
            nxt += 1
        used.add(ordinal)
        merged.append((doc_id or old.get("doc_id") or "", ordinal, str(old.get("section") or "插图")[:512], text, path))
    return merged


def attach_orphan_images(doc_id: str) -> int:
    # author:AI_orion 图片文件还在、切块记录被清掉时，按文件名补回插图块并重新生成说明
    key = _check_doc(doc_id)
    found = _rows(
        "SELECT COALESCE(meta_json->>'ftp_dir', '') AS ftp_dir FROM puc_aibot.docs WHERE id = %s",
        (key,),
    )
    if not found:
        raise LegacyKnowledgeError("文档不存在", 404)
    folder = str(found[0].get("ftp_dir") or "")
    if not folder:
        return 0
    names = _media_names(folder)
    current = _rows(
        "SELECT ordinal, COALESCE(image_path, '') AS image_path FROM puc_aibot.chunks WHERE doc_id = %s",
        (key,),
    )
    used = {int(row.get("ordinal") or 0) for row in current}
    have = set()
    for row in current:
        path = str(row.get("image_path") or "").replace("\\", "/").rstrip("/")
        if path:
            have.add(path.rsplit("/", 1)[-1])
    nxt = max(used or {-1}) + 1
    added = 0
    for name in names:
        if name in have:
            continue
        blob = _retr(_logical(f"{folder}/media/{name}"))
        note = ""
        try:
            from pucaibot.services.rag.media import _describe

            note = _describe(blob)
        except Exception:
            note = ""
        text = "【插图】" + (("\n" + note) if note else "")
        stem = name.split(".", 1)[0]
        ordinal = int(stem) if stem.isdigit() else nxt
        if ordinal in used:
            ordinal = nxt
        used.add(ordinal)
        nxt = max(used) + 1
        image_path = _logical(f"{folder}/media/{name}")
        rel = _chunk_image_rel(folder, image_path)
        if rel:
            url = f"/api/knowledge/docs/{key}/site/{rel}"
            if url not in text:
                text = text + "\n图片：" + url
        _change(
            """
            INSERT INTO puc_aibot.chunks (doc_id, ordinal, section, text, image_path)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (key, ordinal, "插图", text, image_path),
        )
        added += 1
    if added:
        total = _rows("SELECT COUNT(*) AS n FROM puc_aibot.chunks WHERE doc_id = %s", (key,))
        _change(
            """
            UPDATE puc_aibot.docs
            SET meta_json = COALESCE(meta_json, '{}'::jsonb) || jsonb_build_object('chunk_count', %s::int)
            WHERE id = %s
            """,
            (int(total[0].get("n") or 0), key),
        )
    return added


def _media_names(folder: str) -> list[str]:
    from ftplib import FTP, error_perm

    rel = _logical(folder) + "/media"
    settings = load_settings()
    names: list[str] = []
    for pasv in (settings.ftp_passive, not settings.ftp_passive):
        ftp = FTP()
        try:
            ftp.connect(settings.ftp_host, settings.ftp_port, timeout=20)
            ftp.login(settings.ftp_user, settings.ftp_password)
            ftp.set_pasv(pasv)
            try:
                listed = ftp.nlst("/" + rel)
            except error_perm:
                return []
            for item in listed or []:
                name = str(item).replace("\\", "/").rsplit("/", 1)[-1]
                if name.lower().endswith((".jpg", ".jpeg", ".png", ".webp", ".gif")):
                    names.append(name)
            names.sort()
            return names
        except Exception:
            names = []
        finally:
            try:
                ftp.close()
            except Exception:
                pass
    return names


def _chunk_blobs(item: dict) -> list[bytes]:
    # author:AI_orion 一段里可以连续有多张图。空位保留，避免后面的图顶到前面的编号上
    found = item.get("images")
    if isinstance(found, list) and found:
        blobs: list[bytes] = []
        for blob in found:
            if isinstance(blob, (bytes, bytearray)) and blob:
                blobs.append(bytes(blob))
            else:
                blobs.append(b"")
        if any(blobs):
            return blobs
        return []
    blob = item.get("image")
    if isinstance(blob, (bytes, bytearray)) and blob:
        return [bytes(blob)]
    return []


def _fill_figure_tokens(text: str, blobs: list[bytes], url_of) -> str:
    # author:AI_orion 按图在段落里的编号换成地址，没有图的空位不占用别的图
    filled = text
    for index, blob in enumerate(blobs):
        token = f"[[FIG:{index}]]"
        if not blob:
            filled = filled.replace(token, "")
            continue
        url = url_of(index, blob)
        if url and token in filled:
            filled = filled.replace(token, "图片：" + url)
        elif url and url not in filled:
            filled = filled + "\n图片：" + url
    return filled


def replace_chunks(doc_id: str, chunks: list[dict], *, preserve_saved_images: bool = True) -> int:
    # author:AI_orion 切块正文落在现网 chunks，表格和插图的裁图写到文档目录
    key = _check_doc(doc_id)
    found = _rows(
        "SELECT COALESCE(meta_json->>'ftp_dir', '') AS ftp_dir FROM puc_aibot.docs WHERE id = %s",
        (key,),
    )
    if not found:
        raise LegacyKnowledgeError("文档不存在", 404)
    folder = str(found[0].get("ftp_dir") or "")
    settings = load_settings()
    import psycopg

    prepared = []
    label_url = {}
    saved_images = _saved_image_rows(key) if preserve_saved_images else []
    for item in chunks or []:
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        blobs = _chunk_blobs(item)
        if any(blobs) and not folder:
            raise LegacyKnowledgeError("文档目录不存在，无法保存切块图片")
        ordinal = int(item.get("ordinal") or 0)
        present = [blob for blob in blobs if blob]
        urls: dict[int, str] = {}
        paths: dict[int, str] = {}
        for index, blob in enumerate(blobs):
            if not blob:
                continue
            name = f"{ordinal:04d}.jpg" if len(present) == 1 else f"{ordinal:04d}_{index}.jpg"
            path = _logical(f"{folder}/{_store_media(folder, name, blob)}")
            rel = _chunk_image_rel(folder, path)
            url = f"/api/knowledge/docs/{key}/site/{rel}" if rel else ""
            urls[index] = url
            paths[index] = path
            if len(paths) == 1:
                item["image_path"] = path
                label = str(item.get("label") or "")
                if label and url:
                    label_url[label] = url
        text = _fill_figure_tokens(text, blobs, lambda index, _blob: urls.get(index, ""))
        image_path = ""
        for index, _blob in enumerate(blobs):
            if paths.get(index):
                image_path = paths[index]
                break
        prepared.append((item, text, image_path))
    rows = []
    for item, text, image_path in prepared:
        for label in item.get("figure_labels") or []:
            link = label_url.get(str(label)) or ""
            if link and link not in text:
                text = text + f"\n图{label}：" + link
        rows.append((
            key,
            int(item.get("ordinal") or 0),
            str(item.get("section") or "")[:512],
            text,
            image_path or None,
        ))
    rows = _merge_saved_images(rows, saved_images)
    try:
        with psycopg.connect(
            host=settings.host,
            port=settings.port,
            dbname=settings.database,
            user=settings.user,
            password=settings.password,
            sslmode=settings.sslmode,
            connect_timeout=8,
        ) as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM puc_aibot.chunks WHERE doc_id = %s", (key,))
                cur.executemany(
                    """
                    INSERT INTO puc_aibot.chunks (doc_id, ordinal, section, text, image_path)
                    VALUES (%s, %s, %s, %s, %s)
                    """,
                    rows,
                )
            conn.commit()
    except LegacyKnowledgeError:
        raise
    except Exception as exc:
        raise LegacyKnowledgeError(f"写入切块失败: {exc.__class__.__name__}") from exc
    return len(rows)


def _chunk_image_rel(folder: str, image_path: str) -> str:
    # author:AI_orion 库里存的是文档目录下的完整路径，预览只用 media 相对段
    path = str(image_path or "").replace("\\", "/").lstrip("/")
    root = _logical(folder)
    if root and path.startswith(root + "/"):
        path = path[len(root) + 1:]
    if path.startswith("media/"):
        return path
    return ""


def list_chunks(doc_id: str) -> list[dict]:
    key = _check_doc(doc_id)
    found = _rows(
        "SELECT COALESCE(meta_json->>'ftp_dir', '') AS ftp_dir FROM puc_aibot.docs WHERE id = %s",
        (key,),
    )
    if not found:
        raise LegacyKnowledgeError("文档不存在", 404)
    folder = str(found[0].get("ftp_dir") or "")
    rows = _rows(
        """
        SELECT ordinal, COALESCE(section, '') AS section, text, COALESCE(image_path, '') AS image_path
        FROM puc_aibot.chunks
        WHERE doc_id = %s
        ORDER BY ordinal
        """,
        (key,),
    )
    items = []
    for row in rows:
        rel = _chunk_image_rel(folder, str(row.get("image_path") or ""))
        image = f"/api/knowledge/docs/{key}/site/{rel}" if rel else ""
        items.append({
            "ordinal": int(row.get("ordinal") or 0),
            "section": row.get("section") or "",
            "text": row.get("text") or "",
            "image": image,
        })
    return items


def _search_kind(kind: str) -> str:
    text = str(kind or "").strip().lower()
    if text in {"", "all"}:
        return ""
    if text in {"doc", "docs", "document"}:
        return "document"
    if text in {"tool", "tools", "tool_package", "package", "zip"}:
        return "tool_package"
    return ""


def _doc_kind(raw: str) -> str:
    text = str(raw or "").strip().lower()
    if text in {"tool", "tools", "tool_package", "package", "zip"}:
        return "tool_package"
    return "document"


def _alias_list(raw) -> list[str]:
    if isinstance(raw, list):
        return [str(item).strip() for item in raw if str(item).strip()]
    if isinstance(raw, str) and raw.strip():
        try:
            import json

            parsed = json.loads(raw)
        except json.JSONDecodeError:
            return []
        if isinstance(parsed, list):
            return [str(item).strip() for item in parsed if str(item).strip()]
    return []


def _public_image_path(folder: str, image_path: str) -> str:
    path = str(image_path or "").replace("\\", "/").strip()
    if not path:
        return ""
    if path.startswith("media/") and folder:
        return _logical(f"{folder}/{path}")
    return path.lstrip("/")


def search_chunks(query: str, top_k: int = 8, kind: str = "") -> dict:
    # author:AI_orion 检索走现网 chunks 的全文和字面匹配，并带回图片路径供对话再次渲染
    from urllib.parse import quote

    q = str(query or "").strip()
    if not q:
        raise LegacyKnowledgeError("查询不能为空", 400)
    limit = int(top_k or 8)
    if limit < 1:
        limit = 8
    if limit > 30:
        limit = 30
    kind_f = _search_kind(kind)
    fetch = max(limit * 3, 24)
    lexical = _search_lexical_rows(q, fetch, kind_f)
    vector_rows = _current_vector_rows(_search_vector_rows(q, fetch), kind_f)
    rows = _fuse_hits(vector_rows, lexical, limit)
    items = []
    docs = []
    seen: set[str] = set()
    for row in rows:
        doc_id = str(row.get("doc_id") or "")
        image = _public_image_path(str(row.get("ftp_dir") or ""), str(row.get("image_path") or ""))
        doc_kind = _doc_kind(str(row.get("kind") or ""))
        aliases = _alias_list(row.get("aliases"))
        items.append({
            "doc_id": doc_id,
            "filename": row.get("filename") or "",
            "section": row.get("section") or "",
            "text": row.get("text") or "",
            "image_path": image,
            "image_key": image,
            "media_url": ("/api/knowledge/media?path=" + quote(image, safe="")) if image else "",
            "download_url": f"/api/knowledge/docs/{doc_id}/download",
            "kind": doc_kind,
            "score": float(row.get("rank") or 0),
            "ordinal": int(row.get("ordinal") or 0),
            "source": row.get("source") or "lexical",
            "pk": f"{doc_id}:{int(row.get('ordinal') or 0)}",
            "has_image": bool(image),
            "aliases": aliases,
        })
        if doc_id and doc_id not in seen:
            seen.add(doc_id)
            docs.append({
                "doc_id": doc_id,
                "filename": row.get("filename") or "",
                "download_url": f"/api/knowledge/docs/{doc_id}/download",
                "kind": doc_kind,
                "aliases": aliases,
            })
    return {"query": q, "kind": kind or "all", "count": len(items), "items": items, "docs": docs}


def context_chunks(hits: list[dict]) -> list[dict]:
    # author:AI_orion 使用同一文档的相邻正文补充命中片段的上下文。
    anchors = [hit for hit in hits if hit.get("ordinal", 0) > 0][:4]
    if not anchors:
        return []
    seen = {(hit["doc_id"], hit["ordinal"]) for hit in hits}
    rows = _rows(
        """
        SELECT c.doc_id, d.filename, COALESCE(c.section, '') AS section, c.text, c.ordinal
        FROM unnest(%s::text[], %s::int[]) WITH ORDINALITY AS a(doc_id, ordinal, position)
        JOIN puc_aibot.docs d ON d.id = a.doc_id AND d.status = 'ready'
        JOIN puc_aibot.chunks c ON c.doc_id = a.doc_id
            AND c.ordinal BETWEEN greatest(1, a.ordinal - 2) AND a.ordinal + 2
        WHERE c.ordinal <> a.ordinal
        ORDER BY min(a.position) OVER (PARTITION BY a.doc_id),
                 a.position, abs(c.ordinal - a.ordinal), c.ordinal
        """,
        ([hit["doc_id"] for hit in anchors], [hit["ordinal"] for hit in anchors]),
    )
    result = []
    for row in rows:
        key = (row["doc_id"], row["ordinal"])
        if key not in seen:
            result.append(dict(row, source="context"))
            seen.add(key)
    return result[:8]


def _kind_sql(kind: str) -> str:
    if kind == "document":
        return "AND lower(coalesce(d.meta_json->>'kind', 'document')) NOT IN ('tool_package', 'tool', 'package', 'zip')"
    if kind == "tool_package":
        return "AND lower(coalesce(d.meta_json->>'kind', '')) IN ('tool_package', 'tool', 'package', 'zip')"
    return ""


_SEARCH_COLUMNS = """
    c.doc_id, d.filename, COALESCE(c.section, '') AS section, c.text,
    COALESCE(c.image_path, '') AS image_path, c.ordinal,
    COALESCE(d.meta_json->>'kind', 'document') AS kind,
    COALESCE(d.meta_json->>'ftp_dir', '') AS ftp_dir,
    COALESCE(d.meta_json->'aliases', '[]'::jsonb) AS aliases
"""


def _search_lexical_rows(query: str, limit: int, kind: str) -> list[dict]:
    sql = f"""
        WITH query AS (
            SELECT lower(input) AS phrase, plainto_tsquery('simple', input) AS fts
            FROM (VALUES (%s::text)) AS original(input)
        ), matches AS (
            SELECT {_SEARCH_COLUMNS},
                c.fts @@ q.fts AS full_text,
                COALESCE(ts_rank(c.fts, q.fts), 0) AS fts_rank,
                strpos(lower(concat_ws(' ', c.section, c.text)), q.phrase) > 0 AS body_phrase,
                strpos(lower(concat_ws(' ', d.filename, d.meta_json->'aliases')), q.phrase) > 0 AS title_phrase
            FROM puc_aibot.chunks c
            JOIN puc_aibot.docs d ON d.id = c.doc_id
            CROSS JOIN query q
            WHERE d.status = 'ready' {_kind_sql(kind)}
        )
        SELECT *, fts_rank + body_phrase::int + title_phrase::int AS rank
        FROM matches
        WHERE full_text OR body_phrase OR title_phrase
        ORDER BY rank DESC, doc_id, ordinal
        LIMIT %s
    """
    return _rows(sql, (query, limit))


def _current_vector_rows(rows: list[dict], kind: str) -> list[dict]:
    if not rows:
        return []
    sql = f"""
        SELECT {_SEARCH_COLUMNS}
        FROM puc_aibot.chunks c
        JOIN puc_aibot.docs d ON d.id = c.doc_id
        JOIN unnest(%s::text[], %s::int[]) AS hit(doc_id, ordinal)
          ON c.doc_id = hit.doc_id AND c.ordinal = hit.ordinal
        WHERE d.status = 'ready' {_kind_sql(kind)}
    """
    current = {(row["doc_id"], row["ordinal"]): row for row in _rows(sql, (
        [row["doc_id"] for row in rows], [row["ordinal"] for row in rows],
    ))}
    verified = {}
    for old in rows:
        key = (old["doc_id"], old["ordinal"])
        row = current.get(key)
        if not row:
            continue
        digest = old.get("text_digest")
        same_text = (
            digest == _chunk_digest(row["text"], row["section"]) if digest
            else " ".join(row["text"].split()) == " ".join(old["text"].split())
        )
        if same_text:
            verified.setdefault(key, dict(row, source="vector", rank=old["rank"]))
    return list(verified.values())


def _fuse_hits(vector: list[dict], lexical: list[dict], limit: int) -> list[dict]:
    candidates: dict[tuple[str, int], dict] = {}
    scores: dict[tuple[str, int], float] = {}
    best_lexical = max((float(row.get("rank") or 0) for row in lexical), default=0) or 1
    for source, rows in (("lexical", lexical), ("vector", vector)):
        for position, row in enumerate(rows, 1):
            key = (row["doc_id"], row["ordinal"])
            if key in candidates:
                candidates[key]["source"] = "hybrid"
            else:
                candidates[key] = dict(row, source=source)
            if source == "lexical":
                score = 0.7 * float(row.get("rank") or 0) / best_lexical + 0.1 / position
            else:
                score = 0.3 / (1 + (position - 1) / 4)
            scores[key] = scores.get(key, 0) + score
    ranked = sorted(candidates, key=scores.__getitem__, reverse=True)
    selected = []
    per_doc: dict[str, int] = {}
    seen: set[tuple[str, str]] = set()
    for key in ranked:
        row = candidates[key]
        doc_id = key[0]
        body = re.split(r"【插图】|\[\[KB(?:IMG|TABLE):", row["text"], maxsplit=1)[0]
        signature = (doc_id, " ".join(body.split()) or row["text"])
        if signature in seen or per_doc.get(doc_id, 0) >= max(3, (limit * 2) // 3):
            continue
        seen.add(signature)
        per_doc[doc_id] = per_doc.get(doc_id, 0) + 1
        selected.append(dict(row, rank=scores[key]))
        if len(selected) >= limit:
            break
    return selected


def _config_data() -> dict:
    import os
    import tomllib

    path = config_path()
    if not os.path.isfile(path):
        return {}
    with open(path, "rb") as handle:
        return tomllib.load(handle)


def _vector_settings(data: dict) -> dict | None:
    # author:AI_orion 只读旧站已经写好的向量库，检索不写入
    knowledge = data.get("knowledge") if isinstance(data.get("knowledge"), dict) else {}
    milvus = knowledge.get("milvus") if isinstance(knowledge.get("milvus"), dict) else {}
    llm = data.get("llm") if isinstance(data.get("llm"), dict) else {}
    uri = str(milvus.get("uri") or "").strip().rstrip("/")
    token = str(milvus.get("token") or "").strip()
    if not token and str(milvus.get("user") or "").strip():
        token = str(milvus.get("user")).strip() + ":" + str(milvus.get("password") or "")
    endpoint = str(knowledge.get("embedding_endpoint") or llm.get("endpoint") or "").strip().rstrip("/")
    key = str(knowledge.get("embedding_api_key") or llm.get("api_key") or "").strip()
    model = str(knowledge.get("embedding_model") or "text-embedding-v4").strip() or "text-embedding-v4"
    try:
        dim = int(knowledge.get("embedding_dim") or 1024)
    except (TypeError, ValueError):
        dim = 1024
    if dim < 1:
        dim = 1024
    collection = str(milvus.get("collection") or "aibot_chunks").strip() or "aibot_chunks"
    database = str(milvus.get("database") or "default").strip() or "default"
    if not uri or not token or not endpoint or not key:
        return None
    return {
        "uri": uri,
        "token": token,
        "endpoint": endpoint,
        "key": key,
        "model": model,
        "dim": dim,
        "collection": collection,
        "database": database,
    }


def _post_json(url: str, payload: dict, headers: dict, timeout: int = 6) -> dict:
    import json
    from urllib.request import Request, urlopen

    req = Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    with urlopen(req, timeout=timeout) as resp:
        body = json.loads(resp.read().decode("utf-8"))
    return body if isinstance(body, dict) else {}


def _parse_vector_hits(payload: dict) -> list[dict]:
    data = payload.get("data") if isinstance(payload, dict) else None
    if isinstance(data, dict):
        data = data.get("results") or data.get("data") or []
    if isinstance(data, list) and data and isinstance(data[0], list):
        flat = []
        for batch in data:
            if isinstance(batch, list):
                flat.extend(batch)
        data = flat
    if not isinstance(data, list):
        return []
    hits = []
    for item in data:
        if not isinstance(item, dict):
            continue
        entity = item.get("entity") if isinstance(item.get("entity"), dict) else item
        try:
            distance = float(item.get("distance", entity.get("distance", 0)) or 0)
        except (TypeError, ValueError):
            distance = 0.0
        try:
            ordinal = int(entity.get("ordinal") or 0)
        except (TypeError, ValueError):
            ordinal = 0
        hits.append({
            "doc_id": str(entity.get("doc_id") or ""),
            "filename": str(entity.get("filename") or ""),
            "section": str(entity.get("section") or ""),
            "text": str(entity.get("text") or ""),
            "text_digest": str(entity.get("text_digest") or ""),
            "image_path": str(entity.get("image_path") or ""),
            "ordinal": ordinal,
            "kind": "document",
            "ftp_dir": "",
            "aliases": [],
            "rank": max(0.0, 1.0 - distance),
            "source": "vector",
        })
    return hits


def _embed_texts(settings: dict, chunks: list[str]) -> list[list[float]]:
    endpoint = str(settings.get("endpoint") or "").rstrip("/")
    url = endpoint if endpoint.endswith("/embeddings") else endpoint + "/embeddings"
    payload = _post_json(
        url,
        {
            "model": settings.get("model"),
            "input": [text[:2000] for text in chunks],
            "encoding_format": "float",
            "dimensions": int(settings.get("dim") or 1024),
        },
        {
            "Authorization": "Bearer " + str(settings.get("key") or ""),
            "Content-Type": "application/json",
        },
        timeout=24 if len(chunks) > 1 else 6,
    )
    rows = payload.get("data") or []
    if len(rows) != len(chunks):
        raise ValueError("向量条数不一致")
    vectors: dict[int, list[float]] = {}
    for fallback, row in enumerate(rows):
        index = int(row.get("index", fallback))
        vector = row.get("embedding")
        if not 0 <= index < len(chunks) or index in vectors or len(vector or []) != settings["dim"]:
            raise ValueError("向量格式不正确")
        vectors[index] = [float(item) for item in vector]
    return [vectors[i] for i in range(len(chunks))]


def _chunk_digest(text: str, section: str) -> str:
    return hashlib.sha256((section + "\n" + text).encode("utf-8")).hexdigest()


def index_current_chunks(doc_id: str, filename: str) -> int:
    from pucaibot.services.knowledge.milvus_client import replace_owned

    settings = _vector_settings(_config_data())
    if not settings:
        return 0
    chunks = list_chunks(doc_id)
    rows = []
    for start in range(0, len(chunks), 10):
        batch = chunks[start:start + 10]
        vectors = _embed_texts(settings, [
            "\n".join((filename, chunk["section"], chunk["text"])) for chunk in batch
        ])
        for chunk, embedding in zip(batch, vectors, strict=True):
            ordinal = chunk["ordinal"]
            rows.append({
                "id": f"{doc_id}:{ordinal}",
                "doc_id": doc_id,
                "ordinal": ordinal,
                "text_digest": _chunk_digest(chunk["text"], chunk["section"]),
                "embedding": embedding,
            })
    return replace_owned(settings, doc_id, rows)


def drop_current_vectors(doc_id: str) -> None:
    from pucaibot.services.knowledge.milvus_client import replace_owned

    settings = _vector_settings(_config_data())
    if settings:
        replace_owned(settings, _check_doc(doc_id), [])


def _search_vector_rows(query: str, limit: int) -> list[dict]:
    # author:AI_orion 向量失败就当没有，字面检索照常返回，不把密钥写进错误
    try:
        settings = _vector_settings(_config_data())
        if not settings:
            return []
        vector = _embed_texts(settings, [query])[0]
    except Exception as exc:
        logging.getLogger(__name__).warning("Knowledge embedding unavailable (%s)", type(exc).__name__)
        return []
    from itertools import zip_longest
    from pucaibot.services.knowledge.milvus_client import OWNED_COLLECTION, search, search_owned

    results = []
    searches = [search_owned] if settings["collection"] == OWNED_COLLECTION else [search_owned, search]
    for lookup in searches:
        try:
            results.append(_parse_vector_hits({"data": lookup(settings, vector, limit)}))
        except Exception as exc:
            logging.getLogger(__name__).warning("Knowledge vector retrieval unavailable (%s)", type(exc).__name__)
    return [row for pair in zip_longest(*results) for row in pair if row]


def media_bytes(path: str) -> tuple[bytes, str]:
    # author:AI_orion 只读知识库和工具包目录下的 media，供检索结果把图再画出来
    rel = _logical(path)
    if "/media/" not in f"/{rel}" and not rel.startswith("media/"):
        raise LegacyKnowledgeError("资源不存在", 404)
    if not (rel.startswith("knowledge/") or rel.startswith("tools/")):
        raise LegacyKnowledgeError("资源路径无效", 400)
    return _retr(rel), media_type(rel)


def delete_chunks(doc_id: str) -> None:
    key = _check_doc(doc_id)
    settings = load_settings()
    import psycopg

    try:
        with psycopg.connect(
            host=settings.host,
            port=settings.port,
            dbname=settings.database,
            user=settings.user,
            password=settings.password,
            sslmode=settings.sslmode,
            connect_timeout=8,
        ) as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM puc_aibot.chunks WHERE doc_id = %s", (key,))
            conn.commit()
    except Exception as exc:
        raise LegacyKnowledgeError(f"删除切块失败: {exc.__class__.__name__}") from exc


def finish_ingest(doc_id: str, status: str, error: str, chunk_count: int) -> int:
    # author:AI_orion 切块结果只改列表状态、错误和块数，不重写标签
    key = _check_doc(doc_id)
    state = status if status in {"ready", "failed", "processing"} else "failed"
    return _change(
        """
        UPDATE puc_aibot.docs
        SET status = %s,
            meta_json = COALESCE(meta_json, '{}'::jsonb)
                || jsonb_build_object('error', %s::text, 'chunk_count', %s::int)
        WHERE id = %s
        """,
        (state, str(error or "")[:300], int(chunk_count), key),
    )


def delete_document(user: dict, doc_id: str) -> dict:
    # author:AI_orion 列表来自现网 docs，删除也删这张表；分块和标签随外键一起去掉
    key = _check_doc(doc_id)
    rows = _rows(
        """
        SELECT id,
               COALESCE(meta_json->>'ftp_dir', '') AS ftp_dir,
               COALESCE(file_path, '') AS file_path,
               COALESCE(meta_json->>'audited', '') AS audited,
               COALESCE(meta_json->>'uploaded_by_id', '') AS uploaded_by_id
        FROM puc_aibot.docs
        WHERE id = %s
        """,
        (key,),
    )
    if not rows:
        raise LegacyKnowledgeError("文档不存在", 404)
    row = rows[0]
    owner = bool(row.get("uploaded_by_id")) and str(row.get("uploaded_by_id")) == str(user.get("id") or "")
    audited = str(row.get("audited") or "").lower() in {"true", "1", "t"}
    if not (owner and not audited) and not catalog.has_permission(user, catalog.KNOWLEDGE_DOCUMENTS_DELETE):
        raise LegacyKnowledgeError("不能删除", 403)
    _drop_index(key)
    found = _change("DELETE FROM puc_aibot.docs WHERE id = %s", (key,))
    if found != 1:
        raise LegacyKnowledgeError("文档不存在", 404)
    _drop_remote(str(row.get("ftp_dir") or ""), str(row.get("file_path") or ""))
    return {"ok": True, "id": key}


def _drop_index(doc_id: str) -> None:
    # author:AI_orion 先删向量和索引记录。索引服务暂时不可用时仍允许删业务文档
    try:
        from pucaibot.common.rpc import channel, dumps
        from pucaibot.pb.rag.v1 import rag_pb2, rag_pb2_grpc

        rag_pb2_grpc.RagStub(channel("rag-server")).Delete(
            rag_pb2.Json(payload=dumps({"collection": "pucaibot_chunks", "doc_id": doc_id})),
            timeout=1,
        )
    except Exception:
        return


def _drop_remote(folder: str, file_path: str) -> None:
    # author:AI_orion 文件清掉是附带动作，失败不影响列表里已经删掉的记录
    try:
        settings = load_settings()
    except LegacyKnowledgeError:
        return
    targets = []
    for raw in (folder, file_path):
        try:
            rel = _logical(raw)
        except LegacyKnowledgeError:
            continue
        if rel and rel not in targets:
            targets.append(rel)
    if not targets:
        return
    for pasv in (settings.ftp_passive, not settings.ftp_passive):
        ftp = FTP()
        try:
            ftp.connect(settings.ftp_host, settings.ftp_port, timeout=8)
            ftp.login(settings.ftp_user, settings.ftp_password)
            ftp.encoding = "utf-8"
            try:
                ftp.sendcmd("OPTS UTF8 ON")
            except Exception:
                pass
            ftp.set_pasv(pasv)
            for rel in targets:
                _wipe(ftp, "/" + rel, 0)
            return
        except Exception:
            continue
        finally:
            try:
                ftp.close()
            except Exception:
                pass


def _wipe(ftp: FTP, path: str, depth: int) -> None:
    if depth > 6:
        return
    current = ""
    try:
        current = ftp.pwd()
    except Exception:
        current = ""
    is_dir = False
    try:
        ftp.cwd(path)
        is_dir = True
        if current:
            ftp.cwd(current)
    except Exception:
        if current:
            try:
                ftp.cwd(current)
            except Exception:
                pass
    if not is_dir:
        try:
            ftp.delete(path)
        except Exception:
            pass
        return
    names: list[str] = []
    try:
        names = ftp.nlst(path)
    except Exception:
        names = []
    for name in names:
        child = str(name or "").replace("\\", "/").strip()
        if not child or child.endswith("/.") or child.endswith("/..") or child in {".", ".."}:
            continue
        if not child.startswith("/"):
            child = path.rstrip("/") + "/" + child
        if child.rstrip("/") == path.rstrip("/"):
            continue
        _wipe(ftp, child, depth + 1)
    try:
        ftp.rmd(path)
    except Exception:
        pass


def _read(queries: list[tuple[str, tuple | None]]) -> list[list[dict]]:
    # author:AI_orion 一次连接跑完列表需要的几条查询，避免翻页时反复建连
    settings = load_settings()
    found: list[list[dict]] = []
    try:
        with _connect(settings) as conn:
            with conn.cursor() as cur:
                try:
                    cur.execute("SET default_transaction_read_only = on")
                except Exception:
                    conn.rollback()
                for sql, param in queries:
                    if param is None:
                        cur.execute(sql)
                    else:
                        cur.execute(sql, param)
                    if cur.description:
                        found.append(list(cur.fetchall()))
                    else:
                        found.append([])
    except LegacyKnowledgeError:
        raise
    except Exception as exc:
        raise LegacyKnowledgeError(f"读取现网知识库失败: {exc.__class__.__name__}") from exc
    return found


def _rows(sql: str, param) -> list[dict]:
    return _read([(sql, param)])[0]


def _catalog_bundle(count_sql, count_param, page_sql, page_param, page: int, size: int):
    # author:AI_orion 条数、当前页和标签共用一条连接
    tag_sql = """
        SELECT dt.doc_id, t.id, t.name
        FROM puc_aibot.kb_doc_tags dt
        JOIN puc_aibot.kb_tags t ON t.id = dt.tag_id
        WHERE dt.doc_id = ANY(%s)
        ORDER BY t.id
    """
    settings = load_settings()
    try:
        with _connect(settings) as conn:
            with conn.cursor() as cur:
                try:
                    cur.execute("SET default_transaction_read_only = on")
                except Exception:
                    conn.rollback()
                if count_param is None:
                    cur.execute(count_sql)
                else:
                    cur.execute(count_sql, count_param)
                counted = list(cur.fetchall())
                matched = int((counted or [{"cnt": 0}])[0]["cnt"])
                pages = max(1, (matched + size - 1) // size) if matched else 1
                if page > pages:
                    page = pages
                offset = (page - 1) * size
                cur.execute(page_sql, tuple(page_param) + (size, offset))
                rows = list(cur.fetchall())
                doc_ids = [str(row["id"]) for row in rows]
                tag_rows: list[dict] = []
                if doc_ids:
                    try:
                        cur.execute(tag_sql, (doc_ids,))
                        tag_rows = list(cur.fetchall())
                    except Exception:
                        conn.rollback()
                        tag_rows = []
    except LegacyKnowledgeError:
        raise
    except Exception as exc:
        raise LegacyKnowledgeError(f"读取现网知识库失败: {exc.__class__.__name__}") from exc
    return matched, pages, page, rows, _group_tags(doc_ids, tag_rows)


def _is_html(row: dict) -> bool:
    flag = str(row.get("has_html") or "").lower()
    if flag in {"true", "1", "t"}:
        return True
    fmt = str(row.get("format") or "").lower()
    name = str(row.get("filename") or "").lower()
    return fmt in {"html", "htm"} or name.endswith((".html", ".htm"))


def _link(row: dict) -> dict:
    preview = f"/api/knowledge/docs/{row['id']}/preview" if _is_html(row) else None
    return {
        "id": row["id"],
        "filename": row["filename"],
        "format": row.get("format") or "",
        "is_html": bool(preview),
        "preview_url": preview,
        "download_url": f"/api/knowledge/docs/{row['id']}/download",
    }


_ALL_SQL = """
SELECT id, filename, format, status,
       COALESCE(meta_json->>'ftp_dir', '') AS ftp_dir,
       COALESCE(meta_json->>'has_html_preview', '') AS has_html,
       COALESCE(file_path, '') AS file_path,
       COALESCE(meta_json->'sim_tool_ids', '[]'::jsonb) AS sim_tool_ids
FROM puc_aibot.docs
WHERE status = 'ready'
  AND jsonb_typeof(COALESCE(meta_json->'sim_tool_ids', '[]'::jsonb)) = 'array'
  AND jsonb_array_length(COALESCE(meta_json->'sim_tool_ids', '[]'::jsonb)) > 0
ORDER BY uploaded_at DESC
"""

# author:AI_orion 预览和手册图片缓存在进程里，切换工具时不再每次重连 FTP
_BYTE_CACHE: dict[str, tuple[float, bytes]] = {}
_BYTE_TTL = 600.0
_CACHE_LOCK = threading.Lock()
_LOAD_LOCK = threading.Lock()


def _cache_get(key: str) -> bytes | None:
    now = time.time()
    with _CACHE_LOCK:
        hit = _BYTE_CACHE.get(key)
        if hit and now - hit[0] < _BYTE_TTL:
            return hit[1]
    return None


def _cache_put(key: str, data: bytes) -> bytes:
    with _CACHE_LOCK:
        if len(_BYTE_CACHE) > 200:
            _BYTE_CACHE.clear()
        _BYTE_CACHE[key] = (time.time(), data)
    return data


def _cached(key: str, loader) -> bytes:
    hit = _cache_get(key)
    if hit is not None:
        return hit
    with _LOAD_LOCK:
        hit = _cache_get(key)
        if hit is not None:
            return hit
        return _cache_put(key, loader())


def docs_by_tool() -> dict[str, list[dict]]:
    # author:AI_orion 一次查出全部模拟工具的关联文档，页面切换时不用再查库
    grouped: dict[str, list[dict]] = {}
    seen: dict[str, set[str]] = {}
    for row in _rows(_ALL_SQL, None):
        raw_ids = row.get("sim_tool_ids") or []
        if isinstance(raw_ids, str):
            import json

            raw_ids = json.loads(raw_ids)
        if not isinstance(raw_ids, list):
            continue
        link = _link(row)
        for tool_id in raw_ids:
            if not isinstance(tool_id, str) or not _TOOL_RE.fullmatch(tool_id):
                continue
            owned = seen.setdefault(tool_id, set())
            if link["id"] in owned:
                continue
            owned.add(link["id"])
            grouped.setdefault(tool_id, []).append(link)
    return grouped


def warm_previews(doc_ids: list[str]) -> None:
    # author:AI_orion 页面打开后在后台把手册预览读进缓存
    for doc_id in doc_ids:
        try:
            preview_bytes(doc_id)
        except LegacyKnowledgeError:
            continue


def _as_list(value) -> list:
    if isinstance(value, list):
        return value
    if isinstance(value, str) and value.strip():
        import json

        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return []
        return parsed if isinstance(parsed, list) else []
    return []


def _group_tags(doc_ids: list[str], rows: list[dict]) -> dict[str, list[dict]]:
    grouped = {doc_id: [] for doc_id in doc_ids}
    for row in rows:
        doc_id = str(row.get("doc_id") or "")
        grouped.setdefault(doc_id, []).append({"id": row.get("id"), "name": row.get("name") or ""})
    return grouped


def _tags_by_doc(doc_ids: list[str]) -> dict[str, list[dict]]:
    # author:AI_orion 标签在 kb_doc_tags，不在文档 meta 里
    if not doc_ids:
        return {}
    try:
        rows = _rows(
            """
            SELECT dt.doc_id, t.id, t.name
            FROM puc_aibot.kb_doc_tags dt
            JOIN puc_aibot.kb_tags t ON t.id = dt.tag_id
            WHERE dt.doc_id = ANY(%s)
            ORDER BY t.id
            """,
            (doc_ids,),
        )
    except LegacyKnowledgeError:
        return {doc_id: [] for doc_id in doc_ids}
    return _group_tags(doc_ids, rows)


def _catalog_view(
    row: dict, user: dict, tags: list[dict] | None = None, permissions: set[str] | None = None,
) -> dict:
    uploaded = row.get("uploaded_at")
    if hasattr(uploaded, "isoformat"):
        uploaded = uploaded.isoformat()
    uploaded_by_id = str(row.get("uploaded_by_id") or "")
    if permissions is None:
        permissions = catalog.display_permissions(user)
    owner = bool(uploaded_by_id) and uploaded_by_id == str(user.get("id") or "")
    can_edit = owner or catalog.KNOWLEDGE_DOCUMENTS_EDIT in permissions
    audited = str(row.get("audited") or "").lower() in {"true", "1", "t"}
    ftp_dir = str(row.get("ftp_dir") or "")
    return {
        "id": row["id"],
        "filename": row.get("filename") or "",
        "kind": row.get("kind") or "document",
        "format": row.get("format") or "",
        "status": row.get("status") or "",
        "error": row.get("error") or "",
        "chunk_count": int(row.get("chunk_count") or 0),
        "purpose_prompt": row.get("purpose_prompt") or "",
        "aliases": [str(item) for item in _as_list(row.get("aliases")) if str(item).strip()],
        "sim_tool_ids": [str(item) for item in _as_list(row.get("sim_tool_ids"))],
        "uploaded_at": uploaded or "",
        "audited": audited,
        "has_html_preview": _is_html(row),
        "ftp_dir": ftp_dir,
        "storage": "ftp" if ftp_dir else "local",
        "tags": list(tags or []),
        "uploaded_by_username": row.get("uploaded_by_username") or "",
        "uploaded_by_display_name": row.get("uploaded_by_display_name") or "",
        "uploaded_by": {
            "id": uploaded_by_id,
            "username": row.get("uploaded_by_username") or "",
            "display_name": row.get("uploaded_by_display_name") or row.get("uploaded_by_username") or "",
        },
        "download_url": f"/api/knowledge/docs/{row['id']}/download",
        "can_download": True,
        "can_edit": can_edit,
        "can_edit_tags": can_edit,
        "can_audit": catalog.KNOWLEDGE_DOCUMENTS_AUDIT in permissions,
        "can_delete": (owner and not audited) or catalog.KNOWLEDGE_DOCUMENTS_DELETE in permissions,
    }


def list_catalog(query: dict) -> dict:
    # author:AI_orion 工具包和文档列表读现网 puc_aibot.docs，不读本服务内存
    page = max(1, int(query.get("page") or 1))
    size = min(max(1, int(query.get("page_size") or 10)), 100)
    kind = str(query.get("kind") or "").strip().lower()
    filename = str(query.get("filename") or "").strip().lower()
    uploader = str(query.get("uploader") or "").strip().lower()
    where: list[str] = []
    params: list = []
    if filename:
        where.append("position(%s in lower(filename)) > 0")
        params.append(filename)
    if uploader:
        where.append(
            "("
            "position(%s in lower(coalesce(meta_json->>'uploaded_by_display_name', ''))) > 0"
            " OR position(%s in lower(coalesce(meta_json->>'uploaded_by_username', ''))) > 0"
            " OR position(%s in lower(coalesce(meta_json->>'uploaded_by', ''))) > 0"
            ")"
        )
        params.extend([uploader, uploader, uploader])
    if kind and kind != "all":
        if kind == "document":
            where.append("(coalesce(nullif(lower(meta_json->>'kind'), ''), 'document') = 'document')")
        else:
            where.append("lower(coalesce(meta_json->>'kind', '')) = %s")
            params.append(kind)
    where_sql = (" WHERE " + " AND ".join(where)) if where else ""
    count_sql = f"SELECT COUNT(*)::int AS cnt FROM puc_aibot.docs{where_sql}"
    page_sql = f"""
        SELECT id, filename, format, status, uploaded_at,
               COALESCE(meta_json->>'kind', 'document') AS kind,
               COALESCE(meta_json->>'purpose_prompt', '') AS purpose_prompt,
               COALESCE(meta_json->'aliases', '[]'::jsonb) AS aliases,
               COALESCE(meta_json->>'ftp_dir', '') AS ftp_dir,
               COALESCE(meta_json->>'error', '') AS error,
               COALESCE(meta_json->>'audited', '') AS audited,
               COALESCE(meta_json->>'uploaded_by_id', '') AS uploaded_by_id,
               COALESCE(meta_json->>'uploaded_by_username', '') AS uploaded_by_username,
               COALESCE(NULLIF(meta_json->>'uploaded_by_display_name', ''), meta_json->>'uploaded_by', '') AS uploaded_by_display_name,
               COALESCE(meta_json->'sim_tool_ids', '[]'::jsonb) AS sim_tool_ids,
               COALESCE(meta_json->>'has_html_preview', '') AS has_html,
               CASE
                 WHEN (meta_json->>'chunk_count') ~ '^[0-9]+$'
                 THEN (meta_json->>'chunk_count')::int
                 ELSE 0
               END AS chunk_count
        FROM puc_aibot.docs
        {where_sql}
        ORDER BY uploaded_at DESC
        LIMIT %s OFFSET %s
    """
    matched, pages, page, rows, tags = _catalog_bundle(
        count_sql,
        tuple(params) if params else None,
        page_sql,
        tuple(params),
        page,
        size,
    )
    user = query.get("_user") or {}
    permissions = catalog.display_permissions(user)
    items = [_catalog_view(row, user, tags.get(str(row["id"])) or [], permissions) for row in rows]
    return {
        "items": items,
        "page": page,
        "page_size": size,
        "pages": pages,
        "count": len(items),
        "total": matched,
        "storage": "ftp",
        "ftp_configured": True,
    }


def list_tool_docs(tool_id: str) -> list[dict]:
    import json

    key = _check_tool(tool_id)
    return [_link(row) for row in _rows(_LIST_SQL, (json.dumps([key]),))]


def _doc(doc_id: str) -> dict:
    key = _check_doc(doc_id)
    rows = _rows(_ONE_SQL, (key,))
    if not rows:
        raise LegacyKnowledgeError("文档不存在", 404)
    return rows[0]


def _store_media(folder: str, name: str, blob: bytes) -> str:
    # author:AI_orion 裁图放到文档目录的 media 下，预览走已有的 site 路由
    from ftplib import error_perm

    rel = _logical(f"{folder}/media/{name}")
    prefix = _logical(folder) + "/media/"
    if not rel.startswith(prefix):
        raise LegacyKnowledgeError("资源路径无效", 400)
    settings = load_settings()
    remote = "/" + rel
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
            built = ""
            for part in rel.split("/")[:-1]:
                built += "/" + part
                try:
                    ftp.mkd(built)
                except error_perm:
                    pass
            tmp = remote + ".uploading"
            ftp.storbinary("STOR " + tmp, io.BytesIO(blob), blocksize=256 * 1024)
            try:
                ftp.delete(remote)
            except error_perm:
                pass
            ftp.rename(tmp, remote)
            return "media/" + name
        except Exception as exc:
            last = exc
        finally:
            try:
                ftp.close()
            except Exception:
                pass
    raise LegacyKnowledgeError("切块图片写入失败") from last


def _retr(logical: str) -> bytes:
    settings = load_settings()
    rel = _logical(logical)
    if not rel:
        raise LegacyKnowledgeError("预览不存在", 404)
    abs_path = f"/{rel}"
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
            ftp.retrbinary(f"RETR {abs_path}", bio.write)
            return bio.getvalue()
        except Exception as exc:
            last = exc
        finally:
            try:
                ftp.close()
            except Exception:
                pass
    raise LegacyKnowledgeError(f"预览文件读取失败: {rel}") from last


def _first_file(keys: list[str]) -> bytes:
    last: LegacyKnowledgeError | None = None
    seen: set[str] = set()
    for key in keys:
        rel = _logical(key) if key else ""
        if not rel or rel in seen:
            continue
        seen.add(rel)
        try:
            return _retr(rel)
        except LegacyKnowledgeError as exc:
            last = exc
    raise last or LegacyKnowledgeError("预览不存在", 404)


def preview_bytes(doc_id: str) -> bytes:
    key = _check_doc(doc_id)

    def load() -> bytes:
        row = _doc(key)
        if not _is_html(row):
            raise LegacyKnowledgeError("预览不存在", 404)
        folder = str(row.get("ftp_dir") or "")
        filename = Path(str(row.get("filename") or "")).name
        data = _first_file([
            f"{folder}/preview.html" if folder else "",
            str(row.get("file_path") or ""),
            f"{folder}/{filename}" if folder and filename else "",
        ])
        return with_preview_base(data, row["id"])

    return _cached("preview:" + key, load)


def source_file(doc_id: str) -> tuple[bytes, str, str]:
    # author:AI_orion 用途重生成读原文，并带上文档类型以拦住工具包
    key = _check_doc(doc_id)
    rows = _rows(
        """
        SELECT filename, COALESCE(meta_json->>'kind', 'document') AS kind
        FROM puc_aibot.docs
        WHERE id = %s
        """,
        (key,),
    )
    if not rows:
        raise LegacyKnowledgeError("文档不存在", 404)
    data, filename = download_bytes(key)
    return data, filename or str(rows[0].get("filename") or ""), str(rows[0].get("kind") or "document")


def publish_html_bundle(doc_id: str) -> dict:
    # author:AI_orion ZIP 原文仍保留，单独发布包内 HTML 与相对资源，供模拟工具关联后预览。
    from pucaibot.services.knowledge.html_bundle import load_html_bundle_zip

    key = _check_doc(doc_id)
    row = _doc(key)
    data, filename = download_bytes(key)
    if not filename.lower().endswith(".zip"):
        return {"ok": True, "id": key, "has_html_preview": _is_html(row)}
    folder = _logical(str(row.get("ftp_dir") or ""))
    if not folder:
        raise LegacyKnowledgeError("HTML 资源包缺少存储目录", 400)
    bundle = load_html_bundle_zip(data)
    for rel, blob in bundle.assets.items():
        safe = safe_site_rel(rel)
        asset_path = f"{folder}/{safe}" if safe.startswith("media/") else f"{folder}/assets/{safe}"
        _store_bundle_object(asset_path, blob)
    _store_bundle_object(f"{folder}/preview.html", with_preview_base(bundle.html_bytes, key))
    _change(
        """
        UPDATE puc_aibot.docs
        SET meta_json = COALESCE(meta_json, '{}'::jsonb)
            || jsonb_build_object('has_html_preview', true, 'html_bundle', true, 'html_entry', %s::text)
        WHERE id = %s
        """,
        (bundle.html_name, key),
    )
    with _CACHE_LOCK:
        for cache_key in list(_BYTE_CACHE):
            if cache_key == "preview:" + key or cache_key.startswith("site:" + key + ":"):
                _BYTE_CACHE.pop(cache_key, None)
    return {"ok": True, "id": key, "has_html_preview": True, "asset_count": len(bundle.assets)}


def _store_bundle_object(path: str, blob: bytes) -> None:
    # author:AI_orion 较大资源走流式接口，避免合法图片超过 gRPC 默认单条消息上限。
    import tempfile
    import uuid

    from pucaibot.services.frs import client as frs

    if len(blob) < 3 * 1024 * 1024:
        frs.put_object(path, blob)
        return
    with tempfile.TemporaryDirectory(prefix="pucaibot-html-asset-") as temp:
        local = Path(temp) / Path(path).name
        local.write_bytes(blob)
        frs.stage_file("knowledge-server", uuid.uuid4().hex, local.name, path, local)


def download_bytes(doc_id: str) -> tuple[bytes, str]:
    row = _doc(doc_id)
    filename = Path(str(row.get("filename") or "document.bin")).name or "document.bin"
    folder = str(row.get("ftp_dir") or "")
    data = _first_file([
        str(row.get("file_path") or ""),
        f"{folder}/{filename}" if folder else "",
    ])
    return data, filename


def _source_is_html(row: dict) -> bool:
    # author:AI_orion 只按原文类型判断，避免把转过预览的 doc/docx 打成 zip
    fmt = str(row.get("format") or "").lower()
    name = str(row.get("filename") or "").lower()
    return fmt in {"html", "htm"} or name.endswith((".html", ".htm"))


def _collect_files(ftp: FTP, path: str, root: str, found: list[str], depth: int) -> None:
    if depth > 8:
        raise LegacyKnowledgeError("手册资源目录超过 8 层，无法完整打包")
    current = ""
    try:
        current = ftp.pwd()
    except Exception:
        current = ""
    try:
        ftp.cwd("/" + path)
        is_dir = True
        if current:
            ftp.cwd(current)
    except Exception:
        is_dir = False
        if current:
            try:
                ftp.cwd(current)
            except Exception:
                pass
    if not is_dir:
        prefix = root.rstrip("/") + "/"
        if path.startswith(prefix):
            rel = path[len(prefix):]
            if rel and ".." not in rel.split("/"):
                found.append(rel)
        return
    try:
        names = ftp.nlst("/" + path)
    except Exception as exc:
        raise LegacyKnowledgeError("手册资源目录读取失败") from exc
    for name in names:
        child = str(name or "").replace("\\", "/").strip()
        if not child or child.endswith("/.") or child.endswith("/..") or child in {".", ".."}:
            continue
        # author:AI_orion NLST 可返回绝对路径、无前导斜线的完整路径，或仅返回名称。
        if child.startswith(path.rstrip("/") + "/"):
            child = "/" + child
        elif not child.startswith("/"):
            child = "/" + path.rstrip("/") + "/" + child
        rel = child.lstrip("/")
        if rel.rstrip("/") == path.rstrip("/"):
            continue
        if not rel.startswith(root.rstrip("/") + "/") or ".." in rel.split("/"):
            raise LegacyKnowledgeError("手册资源目录返回了无效路径", 400)
        _collect_files(ftp, rel, root, found, depth + 1)


def _asset_files(folder: str) -> list[tuple[str, bytes]]:
    # author:AI_orion HTML 同级资源在 ftp_dir/assets 下，相对路径与手册里的 ./images、./resource 一致
    return _directory_files(folder, "assets")


def _directory_files(folder: str, directory: str) -> list[tuple[str, bytes]]:
    root = _logical(folder)
    if not root:
        return []
    base = root + "/" + _logical(directory)
    settings = load_settings()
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
            rels: list[str] = []
            _collect_files(ftp, base, base, rels, 0)
            out: list[tuple[str, bytes]] = []
            for rel in sorted(set(rels)):
                bio = io.BytesIO()
                ftp.retrbinary("RETR /" + base + "/" + rel, bio.write)
                out.append((rel, bio.getvalue()))
            return out
        except Exception as exc:
            last = exc
        finally:
            try:
                ftp.close()
            except Exception:
                pass
    raise LegacyKnowledgeError("手册附件读取失败") from last


def _zip_write(archive: zipfile.ZipFile, name: str, blob: bytes) -> None:
    info = zipfile.ZipInfo(name.replace("\\", "/"))
    info.flag_bits |= 0x800
    info.compress_type = zipfile.ZIP_DEFLATED
    archive.writestr(info, blob)


def _pack_html(filename: str, html: bytes, assets: list[tuple[str, bytes]]) -> tuple[bytes, str]:
    # author:AI_orion 解压后 HTML 与 images/、resource/ 同层，本地打开才能看到图和脚本
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        _zip_write(archive, Path(filename).name or "index.html", html)
        for rel, blob in assets:
            safe = _logical(rel)
            if safe:
                _zip_write(archive, safe, blob)
    stem = Path(filename).stem or "document"
    return buf.getvalue(), stem + ".zip"


def download_package(doc_id: str) -> tuple[bytes, str]:
    # author:AI_orion 带相对资源的 HTML 手册下载成 zip；普通文件仍是原文
    data, filename = download_bytes(doc_id)
    row = _doc(doc_id)
    if not _source_is_html(row):
        return data, filename
    folder = _logical(str(row.get("ftp_dir") or ""))
    if not folder:
        file_path = _logical(str(row.get("file_path") or ""))
        folder = file_path.rsplit("/", 1)[0] if "/" in file_path else ""
    assets = _asset_files(folder) if folder else []
    # author:AI_orion 预览生成的 media 也能被 HTML 相对引用，下载时维持相同目录结构。
    if folder and b"media/" in data:
        assets.extend(("media/" + rel, blob) for rel, blob in _directory_files(folder, "media"))
    if not assets:
        return data, filename
    return _pack_html(filename, data, assets)


def site_bytes(doc_id: str, rel: str) -> tuple[bytes, str]:
    safe = safe_site_rel(rel)
    key = _check_doc(doc_id)

    def load() -> bytes:
        row = _doc(key)
        folder = _logical(str(row.get("ftp_dir") or ""))
        if not folder:
            raise LegacyKnowledgeError("资源不存在", 404)
        if safe.startswith("media/"):
            path = _logical(f"{folder}/{safe}")
            prefix = folder + "/media/"
        else:
            path = _logical(f"{folder}/assets/{safe}")
            prefix = folder + "/assets/"
        if not path.startswith(prefix):
            raise LegacyKnowledgeError("资源路径无效", 400)
        return _retr(path)

    return _cached("site:" + key + ":" + safe, load), media_type(safe)
