"""author:AI_orion 维护交付主分支、项目和方案可选的基础版本。"""
from __future__ import annotations

from pathlib import Path
import re
from uuid import uuid4

from pucaibot.common.errors import conflict, invalid, missing
from pucaibot.services.version_management import repo

_BRANCHES = ("V4.1", "V4.2", "V4.3")
_V43_PROJECTS = (
    "株洲市局", "重庆保安集团--GPS", "重庆", "浙江省厅", "浙江衢州", "漳州", "印尼项目", "亿联视频会议",
    "宜宾应急", "盐城", "新疆省厅", "新疆喀什", "新疆兵团", "新疆巴州", "西藏拉萨", "西安铁路天集源",
    "乌鲁木齐", "石狮", "深圳市局", "深圳人防", "上海展会", "上海瀚萨", "上海", "山东淄博", "山东省厅",
    "厦门", "沙特阿美", "三明", "日喀则", "泉州", "七台河", "莆田", "平潭智能执法", "宁德", "宁波",
    "南昌", "龙岩", "柳州", "林芝", "辽宁", "喀什", "江西抚州", "江苏无锡", "嘉兴", "吉林应急", "湖南应急",
    "湖南省GA厅研究院", "湖北武汉长江航运融合通信部署", "黑龙江应急", "河南商丘", "韩国", "海口项目", "哈密",
    "贵州贵阳", "广州市局", "广东消防", "福州", "福建省厅", "福建南平", "福建龙岩", "大同", "成都铁路",
    "成都大运会", "北京市局三永", "北京市局--警保联动P- PoC项目", "北京B-TRUNC", "巴西intelbras",
    "巴西", "阿根廷Mendoza", "tkm", "BTGA", "BJYJ",
)
_DDL = (
    """CREATE TABLE IF NOT EXISTS {prefix}release_branches (
        id TEXT PRIMARY KEY, name TEXT NOT NULL, name_key TEXT NOT NULL UNIQUE,
        created_by TEXT NOT NULL, created_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS {prefix}release_projects (
        id TEXT PRIMARY KEY, branch_id TEXT NOT NULL REFERENCES {prefix}release_branches(id),
        name TEXT NOT NULL, name_key TEXT NOT NULL, created_by TEXT NOT NULL, created_at TEXT NOT NULL,
        UNIQUE (branch_id, name_key)
    )""",
)


def ensure_schema(db) -> None:
    for statement in _DDL:
        db.query(statement)
    now = repo._now()
    slots = ", ".join(["(%s, %s, %s, %s, %s)"] * len(_BRANCHES))
    params = [value for name in _BRANCHES for value in (uuid4().hex, name, repo._name_key(name), "system", now)]
    db.query(
        """INSERT INTO {prefix}release_branches (id, name, name_key, created_by, created_at) VALUES """
        + slots + " ON CONFLICT (name_key) DO NOTHING", params,
    )
    branch_id = db.query("SELECT id FROM {prefix}release_branches WHERE name_key = %s", ("v4.3",))[0]["id"]
    slots = ", ".join(["(%s, %s, %s, %s, %s, %s)"] * len(_V43_PROJECTS))
    params = [value for name in _V43_PROJECTS
              for value in (uuid4().hex, branch_id, name, repo._name_key(name), "system", now)]
    db.query(
        """INSERT INTO {prefix}release_projects (id, branch_id, name, name_key, created_by, created_at) VALUES """
        + slots + " ON CONFLICT (branch_id, name_key) DO NOTHING", params,
    )


def attach_catalog(db) -> None:
    if db.live:
        return
    catalog = repo._sqlite_path().resolve()
    primary = Path(db.query("PRAGMA database_list")[0]["file"]).resolve()
    with repo._database():
        pass
    if catalog != primary:
        db.query("ATTACH DATABASE %s AS version_catalog", (str(catalog),))
        db.catalog_prefix = "version_catalog."


def _name(value, field, limit=160):
    name = repo._text(value, field, limit, required=True)
    if any(ord(char) < 32 or ord(char) == 127 for char in name):
        raise invalid(f"{field}含无效字符")
    return name


def _branch(db, branch_id: str) -> dict:
    rows = db.query("SELECT id, name FROM {prefix}release_branches WHERE id = %s", (branch_id,))
    if not rows:
        raise missing("主分支不存在")
    return rows[0]


def list_branches() -> list[dict]:
    with repo._database() as db:
        return db.query("SELECT id, name FROM {prefix}release_branches ORDER BY name_key, id")


def create_branch(name: str, actor_id: str) -> dict:
    name = _name(name, "主分支名称", 80)
    with repo._database() as db:
        rows = db.query(
            """INSERT INTO {prefix}release_branches (id, name, name_key, created_by, created_at)
               VALUES (%s, %s, %s, %s, %s) ON CONFLICT (name_key) DO NOTHING RETURNING id, name""",
            (uuid4().hex, name, repo._name_key(name), actor_id, repo._now()),
        )
        if not rows:
            raise conflict("主分支已存在")
        return rows[0]


def list_projects(branch_id: str, q: str = "", page: int = 1, page_size: int = 20) -> dict:
    branch_id = _name(branch_id, "主分支编号", 100)
    token = repo._name_key(repo._text(q, "搜索内容", 200))
    pattern = "%" + token.replace("!", "!!").replace("%", "!%").replace("_", "!_") + "%"
    where = "WHERE branch_id = %s AND name_key LIKE %s ESCAPE '!'"
    with repo._database() as db:
        _branch(db, branch_id)
        total = db.query("SELECT count(*) AS total FROM {prefix}release_projects " + where, (branch_id, pattern))[0]["total"]
        pages = max(1, (total + page_size - 1) // page_size)
        page = min(page, pages)
        items = db.query(
            "SELECT id, branch_id, name FROM {prefix}release_projects " + where + " ORDER BY name_key, id LIMIT %s OFFSET %s",
            (branch_id, pattern, page_size, (page - 1) * page_size),
        )
    return {"items": items, "page": page, "pages": pages, "total": total}


def create_project(branch_id: str, name: str, actor_id: str) -> dict:
    branch_id = _name(branch_id, "主分支编号", 100)
    name = _name(name, "项目名")
    with repo._database() as db:
        _branch(db, branch_id)
        rows = db.query(
            """INSERT INTO {prefix}release_projects (id, branch_id, name, name_key, created_by, created_at)
               VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (branch_id, name_key) DO NOTHING
               RETURNING id, branch_id, name""",
            (uuid4().hex, branch_id, name, repo._name_key(name), actor_id, repo._now()),
        )
        if not rows:
            raise conflict("此分支已有同名项目")
        return rows[0]


def _release_branch(release: dict, names: list[dict]) -> str | None:
    name = repo._name_key(release["name"])
    component = repo._decode_attributes(release["attributes"]).get("branch")
    fallback = None
    best = None
    longest = 0
    for branch in names:
        key = repo._name_key(branch["name"])
        if isinstance(component, str) and repo._name_key(component) == key:
            fallback = branch["id"]
        release_name = name
        if re.fullmatch(r"v?\d+\.\d+", key):
            key = key.removeprefix("v")
            release_name = release_name.removeprefix("v")
        if len(key) > longest and re.match(re.escape(key) + r"(?:$|[._ -])", release_name):
            longest = len(key)
            best = branch["id"]
    return best or fallback


def version_options(branch_id: str) -> list[dict]:
    branch_id = _name(branch_id, "主分支编号", 100)
    with repo._database() as db:
        names = db.query("SELECT id, name FROM {prefix}release_branches ORDER BY name_key, id")
        if not any(branch["id"] == branch_id for branch in names):
            raise missing("主分支不存在")
        rows = db.query("SELECT id, name, release_date, attributes FROM {prefix}release_versions ORDER BY release_date DESC, name")
    return [{key: row[key] for key in ("id", "name", "release_date")}
            for row in rows if _release_branch(row, names) == branch_id]


def resolve_labels(db, project_id: str, base_version_id: str, branch_id: str = "") -> dict:
    labels = dict.fromkeys(("project_id", "project_name", "branch_id", "branch_name", "base_version_id", "base_version_name"))
    if not (project_id or base_version_id or branch_id):
        return labels
    prefix = getattr(db, "catalog_prefix", db.prefix)
    names = db.query(f"SELECT id, name FROM {prefix}release_branches ORDER BY name_key, id")
    branches = {row["id"]: row["name"] for row in names}
    if branch_id and _name(branch_id, "主分支编号", 100) not in branches:
        raise missing("主分支不存在")
    if project_id:
        rows = db.query(f"SELECT id, name, branch_id FROM {prefix}release_projects WHERE id = %s",
                        (_name(project_id, "项目编号", 100),))
        if not rows:
            raise missing("项目不存在")
        project = rows[0]
        if branch_id and branch_id != project["branch_id"]:
            raise invalid("项目须属于所选主分支")
        branch_id = project["branch_id"]
        labels.update(project_id=project["id"], project_name=project["name"])
    if base_version_id:
        lock = " FOR SHARE" if db.live else ""
        rows = db.query(f"SELECT id, name, attributes FROM {prefix}release_versions WHERE id = %s" + lock,
                        (_name(base_version_id, "基础版本编号", 100),))
        if not rows:
            raise missing("基础版本不存在")
        version = rows[0]
        version_branch = _release_branch(version, names)
        if branch_id and version_branch != branch_id:
            raise invalid("基础版本须属于所选主分支")
        branch_id = version_branch or ""
        labels.update(base_version_id=version["id"], base_version_name=version["name"])
    labels.update(branch_id=branch_id or None, branch_name=branches.get(branch_id))
    return labels
