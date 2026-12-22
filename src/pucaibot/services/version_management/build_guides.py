"""author:AI_orion 持久化服务端分支和打包工程信息。"""
from __future__ import annotations

import json
import re
from uuid import uuid4

from pucaibot.common.errors import conflict, invalid, missing
from pucaibot.services.version_management import jenkins_catalog, repo
from pucaibot.services.version_management.build_guide_defaults import SPREADSHEET_BRANCH_GUIDES
from pucaibot.services.version_management.build_jenkins import build_targets

_MAJOR = re.compile(r"V[0-9]{1,3}\.[0-9]{1,3}\Z")
_FIELDS = ("major", "name", "description", "dp_branch", "db_branch", "build_job", "package_version", "notes")
_BRANCH_TAGS = (("dp_branch", "DP分支"), ("db_branch", "DB分支"))
_JSON_COLUMNS = ("build_targets_json", "dp_tags_json", "db_tags_json")
_COLUMNS = ", ".join(("id", *_FIELDS, "updated_at", *_JSON_COLUMNS))
_DDL = (
    """CREATE TABLE IF NOT EXISTS {prefix}release_branch_build_records (
        id TEXT PRIMARY KEY, major TEXT NOT NULL, name TEXT NOT NULL,
        description TEXT NOT NULL, build_job TEXT NOT NULL, dp_branch TEXT NOT NULL,
        db_branch TEXT NOT NULL, package_version TEXT NOT NULL, notes TEXT NOT NULL,
        name_key TEXT NOT NULL, search_key TEXT NOT NULL, updated_by TEXT NOT NULL,
        updated_at TEXT NOT NULL, source_row INTEGER, build_targets_json TEXT,
        dp_tags_json TEXT, db_tags_json TEXT
    )""",
    """CREATE UNIQUE INDEX IF NOT EXISTS release_branch_build_records_name_idx
        ON {prefix}release_branch_build_records (major, name_key) WHERE name_key <> ''""",
    """CREATE TABLE IF NOT EXISTS {prefix}release_branch_build_imports (
        id TEXT PRIMARY KEY
    )""",
)


def _field(value: object, label: str, limit: int, *, required: bool = False, multiline: bool = False) -> str:
    value = repo._text(value, label, limit, required=required)
    if any((ord(char) < 32 and (not multiline or char not in "\r\n\t")) or ord(char) == 127 for char in value):
        raise invalid(f"{label}含无效字符")
    return value


def _major(value: object) -> str:
    major = _field(value, "大版本", 12).upper()
    if major and not _MAJOR.fullmatch(major):
        raise invalid("大版本格式应为 V4.3")
    return major


def _values(payload: dict, actor_id: str, now: str, *, targets=(), branch_text=None) -> tuple:
    fields = (
        _major(payload.get("major", "")),
        _field(payload.get("name", ""), "分支名", 180),
        _field(payload.get("description", ""), "描述说明", 4000, multiline=True),
        *(branch_text if branch_text is not None else (
            _field(payload.get(field, ""), label, 600, multiline=True) for field, label in _BRANCH_TAGS
        )),
        _field(payload.get("build_job", ""), "构建工程", 4000, multiline=True),
        _field(payload.get("package_version", ""), "对应包的版本", 600, multiline=True),
        _field(payload.get("notes", ""), "备注", 8000, multiline=True),
    )
    if not any(fields[1:]):
        raise invalid("请至少填写一项记录内容")
    aliases = [group["alias"] for group in targets if group.get("alias")]
    return (*fields, repo._name_key(fields[1]), repo._name_key(" ".join((*fields, *aliases))), actor_id, now)


def ensure_schema(db: repo._Connection) -> None:
    for statement in _DDL:
        db.query(statement)
    if db.live:
        for column in _JSON_COLUMNS:
            db.query(f"ALTER TABLE {{prefix}}release_branch_build_records ADD COLUMN IF NOT EXISTS {column} TEXT")
    else:
        existing = {column["name"] for column in db.query("PRAGMA table_info(release_branch_build_records)")}
        for column in _JSON_COLUMNS:
            if column not in existing:
                db.query(f"ALTER TABLE release_branch_build_records ADD COLUMN {column} TEXT")
    # author:AI_orion 初始化记录与数据同事务提交，发布重启后保留手工修改和删除。
    inserted = db.query(
        """INSERT INTO {prefix}release_branch_build_imports (id) VALUES (%s)
           ON CONFLICT (id) DO NOTHING RETURNING id""",
        ("puc-image-workbook-branch-sheet",),
    )
    if not inserted:
        return
    now = repo._now()
    records = [(item["id"], *_values(item, "system", now), row_no)
               for row_no, item in enumerate(SPREADSHEET_BRANCH_GUIDES, 2)]
    placeholders = ", ".join(["(" + ", ".join(["%s"] * len(records[0])) + ")"] * len(records))
    db.query(
        f"""INSERT INTO {{prefix}}release_branch_build_records (id, {", ".join(_FIELDS)},
            name_key, search_key, updated_by, updated_at, source_row) VALUES {placeholders}""",
        tuple(value for row in records for value in row),
    )
    db.query("DROP TABLE IF EXISTS {prefix}release_build_guides")
    db.query("DROP TABLE IF EXISTS {prefix}release_build_guide_migrations")


def _public(row: dict) -> dict:
    result = dict(row)
    configured = result.pop("build_targets_json")
    result["build_targets"] = json.loads(configured) if configured is not None else build_targets(row["build_job"])
    for field, _ in _BRANCH_TAGS:
        tag_field = field.replace("_branch", "_tags")
        configured = result.pop(tag_field + "_json")
        result[tag_field] = json.loads(configured) if configured is not None else (
            [{"key": "历史分支", "value": row[field]}] if row[field] else []
        )
    return result


def _branch_config(payload: dict, current: dict | None = None) -> tuple[list[str], list[str | None]]:
    texts = []
    columns = []
    for field, label in _BRANCH_TAGS:
        tag_field = field.replace("_branch", "_tags")
        if tag_field not in payload:
            if current is not None and payload.get(field, current[field]) == current[field]:
                texts.append(current[field])
                columns.append(current[tag_field + "_json"])
            else:
                texts.append(_field(payload.get(field, ""), label, 600, multiline=True))
                columns.append(None)
            continue
        raw = payload[tag_field]
        if not isinstance(raw, list) or len(raw) > 30:
            raise invalid(f"{label}最多可填写 30 组键值对")
        tags = []
        seen = set()
        for item in raw:
            if not isinstance(item, dict) or item.keys() != {"key", "value"}:
                raise invalid(f"{label}键值对格式无效")
            key = _field(item["key"], f"{label}的键", 100, required=True)
            value = _field(item["value"], f"{label}的值", 600, required=True, multiline=True)
            normalized = repo._name_key(key)
            if normalized in seen:
                raise invalid(f"{label}存在重复的键：{key}")
            seen.add(normalized)
            tags.append({"key": key, "value": value})
        texts.append("\n".join(f"{tag['key']} {tag['value']}" for tag in tags))
        columns.append(json.dumps(tags, ensure_ascii=False))
    return texts, columns


def _target_config(payload: dict, current: dict | None = None) -> tuple[str | None, list[dict]]:
    previous = _public(current)["build_targets"] if current is not None else []
    if "build_targets" not in payload:
        return None, previous
    groups = jenkins_catalog.selected_targets(payload["build_targets"])
    jenkins_catalog.verify_targets(groups, previous)
    aliases = {group["project"]: group["alias"] for group in previous if "alias" in group}
    for group in groups:
        if group["project"] in aliases:
            group.setdefault("alias", aliases[group["project"]])
    current_links = [{key: value for key, value in group.items() if key != "alias"} for group in previous]
    selected_links = [{key: value for key, value in group.items() if key != "alias"} for group in groups]
    payload["build_job"] = current["build_job"] if current is not None and groups and current_links == selected_links else (
        "，".join(group["project"] for group in groups)
    )
    return json.dumps(groups, ensure_ascii=False), groups


def saved_branch_names() -> list[str]:
    with repo._database() as db:
        rows = db.query("SELECT DISTINCT name FROM {prefix}release_branch_build_records WHERE name <> ''")
    return sorted((row["name"] for row in rows), key=lambda name: (name.casefold(), name))


def list_guides(q: str = "", *, branch: str = "") -> list[dict]:
    conditions = []
    params = []
    for column, value, label in (("search_key", q, "搜索内容"), ("name_key", branch, "分支名")):
        keyword = repo._name_key(_field(value, label, 200))
        if keyword:
            conditions.append(f"{column} LIKE %s ESCAPE '!'")
            literal = keyword.replace("!", "!!").replace("%", "!%").replace("_", "!_")
            params.append(f"%{literal}%")
    where = " WHERE " + " AND ".join(conditions) if conditions else ""
    with repo._database() as db:
        rows = db.query(
            f"""SELECT {_COLUMNS} FROM {{prefix}}release_branch_build_records{where}
                ORDER BY source_row IS NULL, source_row, updated_at DESC, id""",
            tuple(params),
        )
    return [_public(row) for row in rows]


def create_guide(payload: dict, actor_id: str) -> dict:
    from pucaibot.services.version_management import server_branches

    payload = dict(payload)
    server_branches.require_branch(payload.get("name"))
    targets_json, targets = _target_config(payload)
    branch_text, branch_json = _branch_config(payload)
    values = _values(payload, actor_id, repo._now(), targets=targets, branch_text=branch_text)
    with repo._database() as db:
        rows = db.query(
            f"""INSERT INTO {{prefix}}release_branch_build_records (id, {", ".join(_FIELDS)},
                name_key, search_key, updated_by, updated_at, {", ".join(_JSON_COLUMNS)})
                VALUES ({", ".join(["%s"] * (len(values) + 1 + len(_JSON_COLUMNS)))})
                ON CONFLICT (major, name_key) WHERE name_key <> '' DO NOTHING RETURNING {_COLUMNS}""",
            (uuid4().hex, *values, targets_json, *branch_json),
        )
        if not rows:
            raise conflict("已有同名分支")
        return _public(rows[0])


def update_guide(guide_id: str, payload: dict, actor_id: str) -> dict:
    from pucaibot.services.version_management import server_branches

    guide_id = _field(guide_id, "记录编号", 160, required=True)
    payload = dict(payload)
    with repo._database() as db:
        existing = db.query(
            f"SELECT {_COLUMNS} FROM {{prefix}}release_branch_build_records WHERE id = %s", (guide_id,),
        )
    if not existing:
        raise missing("分支与打包记录不存在")
    current = existing[0]
    for field in ("name", "major", "description", "build_job", "package_version", "notes"):
        payload.setdefault(field, current[field])
    server_branches.require_branch(payload["name"], existing=current["name"])
    targets_json, targets = _target_config(payload, current)
    branch_text, branch_json = _branch_config(payload, current)
    values = _values(payload, actor_id, repo._now(), targets=targets, branch_text=branch_text)
    assignments = ", ".join(field + " = %s" for field in (*_FIELDS, "name_key", "search_key", "updated_by", "updated_at"))
    try:
        with repo._database() as db:
            rows = db.query(
                f"""UPDATE {{prefix}}release_branch_build_records SET {assignments},
                    build_targets_json = COALESCE(%s, build_targets_json), dp_tags_json = %s, db_tags_json = %s
                    WHERE id = %s AND updated_at = %s RETURNING {_COLUMNS}""",
                (*values, targets_json, *branch_json, guide_id, current["updated_at"]),
            )
            if not rows:
                if not db.query("SELECT id FROM {prefix}release_branch_build_records WHERE id = %s", (guide_id,)):
                    raise missing("分支与打包记录不存在")
                raise conflict("打包指南已被更新，请重新打开后再编辑")
            return _public(rows[0])
    except repo.sqlite3.IntegrityError as exc:
        if exc.sqlite_errorcode != repo.sqlite3.SQLITE_CONSTRAINT_UNIQUE:
            raise
        raise conflict("已有同名分支") from exc
    except Exception as exc:
        if getattr(exc, "sqlstate", None) == "23505":
            raise conflict("已有同名分支") from exc
        raise


def delete_guide(guide_id: str) -> None:
    guide_id = _field(guide_id, "记录编号", 160, required=True)
    with repo._database() as db:
        removed = db.query("DELETE FROM {prefix}release_branch_build_records WHERE id = %s RETURNING id", (guide_id,))
        if not removed:
            raise missing("分支与打包记录不存在")
