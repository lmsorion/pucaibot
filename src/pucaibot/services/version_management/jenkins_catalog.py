"""author:AI_orion 只读浏览 PUC_MICRO Jenkins 目录并校验选中的构建任务。"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import re
from urllib.parse import quote, unquote, urlsplit

import httpx

from pucaibot.common.errors import AppError, invalid, missing, unavailable

_ORIGIN = "http://192.168.59.247:8080"
_ROOT_PATH = "/job/PUC_MICRO/"
_ROOT_URL = _ORIGIN + _ROOT_PATH
_JOB_COMPONENT = re.compile(r"[\w][\w .()+-]{0,159}\Z")
_TARGET_FIELDS = ("server", "gateway", "config")
_TIMEOUT = httpx.Timeout(5.0, connect=2.0)
_MAX_DEPTH = 8
_MAX_PATH_LENGTH = 800
_MAX_GROUPS = 12


def _valid_component(value: object) -> bool:
    return isinstance(value, str) and bool(_JOB_COMPONENT.fullmatch(value)) and value == value.strip()


def _path_parts(path: str) -> tuple[str, ...]:
    if not isinstance(path, str) or len(path) > _MAX_PATH_LENGTH:
        raise invalid("Jenkins 任务路径无效")
    parts = tuple(path.split("/")) if path else ()
    if len(parts) > _MAX_DEPTH or any(not _valid_component(part) for part in parts):
        raise invalid("Jenkins 任务路径无效")
    return parts


def _job_url(parts: tuple[str, ...]) -> str:
    return _ROOT_URL + "".join(f"job/{quote(part, safe='')}/" for part in parts)


def list_jobs(path: str = "") -> dict:
    parts = _path_parts(path)
    try:
        with httpx.Client(timeout=_TIMEOUT, trust_env=False, follow_redirects=False) as client:
            response = client.get(_job_url(parts) + "api/json", params={"tree": "name,jobs[name,jobs[name]]"})
            if response.status_code == 404:
                raise missing("Jenkins 目录不存在")
            response.raise_for_status()
            data = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise unavailable("暂时无法读取 Jenkins 目录，请稍后重试") from exc

    if not isinstance(data, dict):
        raise unavailable("Jenkins 返回了无效的目录数据")
    if "jobs" not in data:
        raise missing("Jenkins 目录不存在")
    if not isinstance(data["jobs"], list):
        raise unavailable("Jenkins 返回了无效的目录数据")

    items = []
    for row in data["jobs"]:
        if not isinstance(row, dict) or not _valid_component(row.get("name")):
            continue
        name = row["name"]
        child_path = "/".join((*parts, name))
        if len(parts) >= _MAX_DEPTH or len(child_path) > _MAX_PATH_LENGTH:
            continue
        folder = "jobs" in row
        item = {"name": name, "path": child_path, "folder": folder}
        if not folder:
            item["url"] = _job_url((*parts, name))
        items.append(item)
    items.sort(key=lambda item: (not item["folder"], item["name"].casefold(), item["name"]))
    return {"path": path, "items": items}


def _target_parts(value: str, project: str) -> tuple[str, ...]:
    if (
        not isinstance(value, str) or len(value) > _MAX_PATH_LENGTH * 3
        or any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in value)
        or "?" in value or "#" in value
    ):
        raise invalid("Jenkins 构建任务链接无效")
    try:
        parsed = urlsplit(value)
    except ValueError as exc:
        raise invalid("Jenkins 构建任务链接无效") from exc
    if parsed.scheme != "http" or parsed.netloc != "192.168.59.247:8080" or not parsed.path.startswith(_ROOT_PATH):
        raise invalid("Jenkins 任务须位于 PUC_MICRO 的所选项目中")
    raw = parsed.path[len(_ROOT_PATH):].removesuffix("/").split("/")
    if len(raw) % 2 or any(part != "job" for part in raw[::2]):
        raise invalid("Jenkins 构建任务路径无效")
    try:
        parts = _path_parts("/".join(unquote(part, errors="strict") for part in raw[1::2]))
    except UnicodeDecodeError as exc:
        raise invalid("Jenkins 构建任务路径无效") from exc
    if len(parts) < 2 or len(parts) != len(raw) // 2 or parts[0] != project:
        raise invalid("Jenkins 任务须位于 PUC_MICRO 的所选项目中")
    return parts


def selected_targets(value: object) -> list[dict]:
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > _MAX_GROUPS:
        raise invalid("Jenkins 构建目标列表无效")
    result = []
    seen = set()
    for group in value:
        if not isinstance(group, dict) or group.keys() - {"project", "alias", *_TARGET_FIELDS}:
            raise invalid("Jenkins 构建目标无效")
        project = group.get("project")
        if not _valid_component(project) or project in seen:
            raise invalid("Jenkins 项目名称无效或重复")
        seen.add(project)
        item = {"project": project}
        for field in _TARGET_FIELDS:
            target = group.get(field)
            if target in (None, ""):
                continue
            item[field] = _job_url(_target_parts(target, project))
        if len(item) == 1:
            raise invalid("每个构建工程至少选择一个任务")
        if "alias" in group:
            alias = group["alias"]
            if not isinstance(alias, str) or len(alias.strip()) > 100 or any(ord(char) < 32 or ord(char) == 127 for char in alias):
                raise invalid("构建工程别名无效或超过 100 字")
            item["alias"] = alias.strip()
        result.append(item)
    return result


def verify_targets(groups: list[dict], previous=()) -> None:
    previous_targets = {
        (group["project"], field, group[field])
        for group in previous for field in _TARGET_FIELDS if group.get(field)
    }
    parents: dict[str, set[str]] = {}
    for group in groups:
        project = group["project"]
        for field in _TARGET_FIELDS:
            target = group.get(field)
            if not target or (project, field, target) in previous_targets:
                continue
            parts = _target_parts(target, project)
            parents.setdefault("/".join(parts[:-1]), set()).add(target)
    if not parents:
        return

    def verify_parent(parent: str) -> None:
        try:
            rows = list_jobs(parent)["items"]
        except AppError as exc:
            if exc.name == "not_found":
                raise invalid("所选 Jenkins 任务不存在，请重新选择") from exc
            raise
        leaves = {item["url"] for item in rows if not item["folder"]}
        if not parents[parent] <= leaves:
            raise invalid("所选 Jenkins 任务不存在，请重新选择")

    # author:AI_orion 同一父目录只读取一次，多个目录限并发校验。
    with ThreadPoolExecutor(max_workers=min(4, len(parents))) as workers:
        list(workers.map(verify_parent, parents))
