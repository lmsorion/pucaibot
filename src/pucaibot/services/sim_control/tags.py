"""author:AI_orion 模拟工具标签由微服务和现网页面共享。"""
from __future__ import annotations

import re

from pucaibot.common.live_pg import LiveError as LegacyKnowledgeError
from pucaibot.common.live_pg import load_settings

_TOOL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")

_TAGS_SQL = """
CREATE TABLE IF NOT EXISTS puc_aibot.sim_tags (
    id BIGSERIAL PRIMARY KEY,
    name TEXT NOT NULL,
    sort_order INT NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
)
"""
_NAME_SQL = """
CREATE UNIQUE INDEX IF NOT EXISTS sim_tags_name_lower_uidx
ON puc_aibot.sim_tags (lower(name))
"""
_LINKS_SQL = """
CREATE TABLE IF NOT EXISTS puc_aibot.sim_tool_tags (
    tool_id TEXT NOT NULL,
    tag_id BIGINT NOT NULL REFERENCES puc_aibot.sim_tags(id) ON DELETE CASCADE,
    PRIMARY KEY (tool_id, tag_id)
)
"""


def available() -> bool:
    from pucaibot.common.live_pg import config_path
    import os

    return os.path.isfile(config_path())


def normalize_name(raw) -> str:
    text = " ".join(str(raw or "").split())
    if not text or len(text) > 32:
        raise LegacyKnowledgeError("标签需要 1 到 32 个字", 400)
    if any(ch in text for ch in ",，/\\"):
        raise LegacyKnowledgeError("标签名不要包含逗号或斜杠", 400)
    return text


def assemble(tag_rows: list[dict], link_rows: list[dict]) -> dict:
    # author:AI_orion 标签顺序跟 sort_order，工具上的标签名按这个顺序排
    tags = []
    by_id = {}
    for row in tag_rows:
        item = {"id": int(row["id"]), "name": row["name"], "tool_ids": []}
        tags.append(item)
        by_id[item["id"]] = item
    for link in link_rows:
        item = by_id.get(int(link["tag_id"]))
        if not item:
            continue
        tool_id = str(link["tool_id"])
        if tool_id not in item["tool_ids"]:
            item["tool_ids"].append(tool_id)
    by_tool: dict[str, list[str]] = {}
    for item in tags:
        for tool_id in item["tool_ids"]:
            names = by_tool.setdefault(tool_id, [])
            if item["name"] not in names:
                names.append(item["name"])
    return {"tags": tags, "by_tool": by_tool}


def _connect():
    import psycopg
    from psycopg.rows import dict_row

    settings = load_settings()
    return psycopg.connect(
        host=settings.host,
        port=settings.port,
        dbname=settings.database,
        user=settings.user,
        password=settings.password,
        sslmode=settings.sslmode,
        connect_timeout=8,
        row_factory=dict_row,
    )


def _ensure(conn) -> None:
    with conn.cursor() as cur:
        cur.execute(_TAGS_SQL)
        cur.execute(_NAME_SQL)
        cur.execute(_LINKS_SQL)


def _load(conn) -> dict:
    with conn.cursor() as cur:
        cur.execute("SELECT id, name, sort_order FROM puc_aibot.sim_tags ORDER BY sort_order, id")
        tags = list(cur.fetchall())
        cur.execute("SELECT tool_id, tag_id FROM puc_aibot.sim_tool_tags")
        links = list(cur.fetchall())
    return assemble(tags, links)


def catalog() -> dict:
    try:
        with _connect() as conn:
            _ensure(conn)
            found = _load(conn)
            conn.commit()
            return found
    except LegacyKnowledgeError:
        raise
    except Exception as exc:
        raise LegacyKnowledgeError(f"读取标签失败: {exc.__class__.__name__}") from exc


def create_tag(name: str) -> dict:
    text = normalize_name(name)
    try:
        with _connect() as conn:
            _ensure(conn)
            with conn.cursor() as cur:
                cur.execute("SELECT id FROM puc_aibot.sim_tags WHERE lower(name) = lower(%s)", (text,))
                if cur.fetchone():
                    raise LegacyKnowledgeError("已经有这个标签", 400)
                cur.execute("SELECT COALESCE(MAX(sort_order), -1) + 1 AS next_order FROM puc_aibot.sim_tags")
                nxt = int(cur.fetchone()["next_order"])
                cur.execute(
                    "INSERT INTO puc_aibot.sim_tags (name, sort_order) VALUES (%s, %s) RETURNING id",
                    (text, nxt),
                )
                new_id = int(cur.fetchone()["id"])
            conn.commit()
    except LegacyKnowledgeError:
        raise
    except Exception as exc:
        raise LegacyKnowledgeError(f"新建标签失败: {exc.__class__.__name__}") from exc
    return {"id": new_id, "name": text, "tool_ids": []}


def rename_tag(tag_id: str, name: str) -> dict:
    text = normalize_name(name)
    sid = _tag_id(tag_id)
    try:
        with _connect() as conn:
            _ensure(conn)
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT id FROM puc_aibot.sim_tags WHERE lower(name) = lower(%s) AND id <> %s",
                    (text, sid),
                )
                if cur.fetchone():
                    raise LegacyKnowledgeError("已经有这个标签", 400)
                cur.execute(
                    "UPDATE puc_aibot.sim_tags SET name = %s, updated_at = now() WHERE id = %s",
                    (text, sid),
                )
                if cur.rowcount == 0:
                    raise LegacyKnowledgeError("标签不存在", 404)
            conn.commit()
    except LegacyKnowledgeError:
        raise
    except Exception as exc:
        raise LegacyKnowledgeError(f"修改标签失败: {exc.__class__.__name__}") from exc
    return {"id": sid, "name": text}


def delete_tag(tag_id: str) -> None:
    sid = _tag_id(tag_id)
    try:
        with _connect() as conn:
            _ensure(conn)
            with conn.cursor() as cur:
                cur.execute("DELETE FROM puc_aibot.sim_tags WHERE id = %s", (sid,))
                if cur.rowcount == 0:
                    raise LegacyKnowledgeError("标签不存在", 404)
            conn.commit()
    except LegacyKnowledgeError:
        raise
    except Exception as exc:
        raise LegacyKnowledgeError(f"删除标签失败: {exc.__class__.__name__}") from exc


def set_tool_tags(tool_id: str, tag_ids: list) -> None:
    if not _TOOL_RE.match(str(tool_id or "")):
        raise LegacyKnowledgeError("工具不存在", 404)
    wanted = []
    for item in tag_ids or []:
        sid = _tag_id(item)
        if sid not in wanted:
            wanted.append(sid)
    try:
        with _connect() as conn:
            _ensure(conn)
            with conn.cursor() as cur:
                if wanted:
                    cur.execute("SELECT id FROM puc_aibot.sim_tags WHERE id = ANY(%s)", (wanted,))
                    found = {int(row["id"]) for row in cur.fetchall()}
                    missing = [str(item) for item in wanted if item not in found]
                    if missing:
                        raise LegacyKnowledgeError("标签不存在", 404)
                cur.execute("DELETE FROM puc_aibot.sim_tool_tags WHERE tool_id = %s", (tool_id,))
                for sid in wanted:
                    cur.execute(
                        "INSERT INTO puc_aibot.sim_tool_tags (tool_id, tag_id) VALUES (%s, %s)",
                        (tool_id, sid),
                    )
            conn.commit()
    except LegacyKnowledgeError:
        raise
    except Exception as exc:
        raise LegacyKnowledgeError(f"保存标签失败: {exc.__class__.__name__}") from exc


def _tag_id(raw) -> int:
    text = str(raw if raw is not None else "").strip()
    if not text.isdigit():
        raise LegacyKnowledgeError("标签不存在", 404)
    return int(text)
