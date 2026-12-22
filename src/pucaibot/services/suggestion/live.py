"""建议收集读写现网 puc_aibot.suggestions，和旧站点同一张表。"""
from __future__ import annotations

from datetime import datetime

from pucaibot.common.live_pg import LiveError as LegacyKnowledgeError
from pucaibot.common.live_pg import load_settings
from pucaibot.services.authorization import catalog

_LIST_SQL = """
SELECT s.id, s.user_id, s.content, s.status, s.created_at, s.updated_at,
       u.username, u.display_name
FROM puc_aibot.suggestions s
JOIN puc_aibot.app_users u ON u.id = s.user_id
ORDER BY CASE WHEN s.status = 'pending' THEN 0 ELSE 1 END, s.updated_at DESC
"""

_ONE_SQL = """
SELECT s.id, s.user_id, s.content, s.status, s.created_at, s.updated_at,
       u.username, u.display_name
FROM puc_aibot.suggestions s
JOIN puc_aibot.app_users u ON u.id = s.user_id
WHERE s.id = %s
"""


def available() -> bool:
    from pucaibot.common.live_pg import config_path
    import os

    return os.path.isfile(config_path())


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


def _when(value) -> str | None:
    if isinstance(value, datetime):
        return value.isoformat()
    if value in (None, ""):
        return None
    return str(value)


def _owner(user: dict, row: dict) -> bool:
    name = str(row.get("username") or "")
    return name == str(user.get("username") or "") or name == str(user.get("id") or "")


def _status(raw) -> str:
    text = str(raw or "").strip().lower()
    if text in ("done", "completed", "closed", "已完成"):
        return "done"
    if text in ("pending", "open", "todo", "待处理", ""):
        return "pending"
    raise LegacyKnowledgeError("状态仅支持 pending(待处理) 或 done(已完成)", 400)


def _item(user: dict, row: dict, *, can_manage: bool | None = None) -> dict:
    status = _status(row.get("status"))
    mine = _owner(user, row)
    if can_manage is None:
        can_manage = catalog.SUGGESTIONS_MANAGE in catalog.display_permissions(user)
    return {
        "id": row["id"],
        "user_id": row["user_id"],
        "username": row.get("username") or "",
        "display_name": row.get("display_name") or row.get("username") or "",
        "content": row.get("content") or "",
        "status": status,
        "created_at": _when(row.get("created_at")),
        "updated_at": _when(row.get("updated_at")),
        "can_edit": (can_manage or mine) and status != "done",
        "can_set_status": can_manage,
        "can_delete": can_manage,
    }


def _query(sql: str, param=None) -> list[dict]:
    try:
        with _connect() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, param or ())
                return list(cur.fetchall())
    except LegacyKnowledgeError:
        raise
    except Exception as exc:
        raise LegacyKnowledgeError(f"读取建议失败: {exc.__class__.__name__}") from exc


def list_items(user: dict) -> list[dict]:
    can_manage = catalog.SUGGESTIONS_MANAGE in catalog.display_permissions(user)
    return [_item(user, row, can_manage=can_manage) for row in _query(_LIST_SQL)]


def _user_key(user: dict) -> int:
    name = str(user.get("username") or user.get("id") or "").strip()
    rows = _query("SELECT id FROM puc_aibot.app_users WHERE lower(username) = lower(%s)", (name,))
    if not rows:
        raise LegacyKnowledgeError("旧站点没有这个账号，无法写入建议", 400)
    return int(rows[0]["id"])


def _sid(suggestion_id: str) -> int:
    text = str(suggestion_id or "").strip()
    if not text.isdigit():
        raise LegacyKnowledgeError("建议不存在", 404)
    return int(text)


def create_item(user: dict, content: str) -> dict:
    text = str(content or "").strip()
    if not text or len(text) > 4000:
        raise LegacyKnowledgeError("正文需要 1 到 4000 字", 400)
    user_key = _user_key(user)
    try:
        with _connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO puc_aibot.suggestions (user_id, content, status)
                    VALUES (%s, %s, 'pending')
                    RETURNING id
                    """,
                    (user_key, text),
                )
                new_id = cur.fetchone()["id"]
            conn.commit()
    except LegacyKnowledgeError:
        raise
    except Exception as exc:
        raise LegacyKnowledgeError(f"写入建议失败: {exc.__class__.__name__}") from exc
    rows = _query(_ONE_SQL, (new_id,))
    if not rows:
        raise LegacyKnowledgeError("建议不存在", 404)
    can_manage = catalog.SUGGESTIONS_MANAGE in catalog.display_permissions(user)
    return _item(user, rows[0], can_manage=can_manage)


def update_item(user: dict, suggestion_id: str, content, status) -> dict:
    sid = _sid(suggestion_id)
    rows = _query(_ONE_SQL, (sid,))
    if not rows:
        raise LegacyKnowledgeError("建议不存在", 404)
    can_manage = (catalog.has_permission(user, catalog.SUGGESTIONS_MANAGE)
                  if status is not None or not _owner(user, rows[0])
                  else catalog.SUGGESTIONS_MANAGE in catalog.display_permissions(user))
    current = _item(user, rows[0], can_manage=can_manage)
    sets: list[str] = []
    params: list = []
    if content is not None:
        if not current["can_edit"]:
            raise LegacyKnowledgeError("不能修改正文", 403)
        text = str(content).strip()
        if not text or len(text) > 4000:
            raise LegacyKnowledgeError("正文需要 1 到 4000 字", 400)
        sets.append("content = %s")
        params.append(text)
    if status is not None:
        if not current["can_set_status"]:
            raise LegacyKnowledgeError("没有修改建议状态的权限", 403)
        sets.append("status = %s")
        params.append(_status(status))
    if not sets:
        raise LegacyKnowledgeError("至少修改正文或状态", 400)
    params.append(sid)
    try:
        with _connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"UPDATE puc_aibot.suggestions SET {', '.join(sets)}, updated_at = now() WHERE id = %s",
                    params,
                )
            conn.commit()
    except LegacyKnowledgeError:
        raise
    except Exception as exc:
        raise LegacyKnowledgeError(f"更新建议失败: {exc.__class__.__name__}") from exc
    updated = _query(_ONE_SQL, (sid,))
    return _item(user, updated[0], can_manage=can_manage)


def delete_item(user: dict, suggestion_id: str) -> None:
    catalog.require_permission(user, catalog.SUGGESTIONS_MANAGE)
    sid = _sid(suggestion_id)
    try:
        with _connect() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM puc_aibot.suggestions WHERE id = %s", (sid,))
                if cur.rowcount == 0:
                    raise LegacyKnowledgeError("建议不存在", 404)
            conn.commit()
    except LegacyKnowledgeError:
        raise
    except Exception as exc:
        raise LegacyKnowledgeError(f"删除建议失败: {exc.__class__.__name__}") from exc
