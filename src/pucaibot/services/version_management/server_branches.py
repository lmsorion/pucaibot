"""author:AI_orion 从编译平台读取 PUC_Server 的分支目录。"""
from threading import Lock
from time import monotonic

import httpx

from pucaibot.common.errors import AppError, invalid, unavailable
from pucaibot.services.version_management import build_guides

_ENDPOINT = "http://192.168.59.163:18080/api/compile-git-branches"
_REPOSITORY = "PUC_Server"
_LOCK = Lock()
_cache: tuple[float, tuple[str, ...]] = (0, ())


def _fetch() -> tuple[str, ...]:
    try:
        with httpx.Client(timeout=httpx.Timeout(5, connect=2), trust_env=False) as client:
            response = client.get(_ENDPOINT, params={"repository": _REPOSITORY})
            response.raise_for_status()
            data = response.json()["data"]
        branches = data["branches"]
        if data["repository"] != _REPOSITORY or not isinstance(branches, list):
            raise ValueError("invalid branch directory")
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        raise unavailable("暂时无法读取 PUC_Server 分支") from exc
    names = {name for name in branches if isinstance(name, str) and 0 < len(name) <= 180
             and not any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in name)}
    if not names:
        raise unavailable("暂时无法读取 PUC_Server 分支")
    return tuple(sorted(names, key=lambda name: (name.casefold(), name)))


def options(*, refresh: bool = False) -> dict:
    global _cache
    with _LOCK:
        expires, names = _cache
        if not refresh and monotonic() < expires:
            return {"items": list(names), "source": "live"}
        try:
            names = _fetch()
        except AppError as exc:
            if exc.name != "unavailable":
                raise
            _cache = (0, ())
        else:
            _cache = (monotonic() + 30, names)
            return {"items": list(names), "source": "live"}
    return {"items": build_guides.saved_branch_names(), "source": "saved"}


def require_branch(name: object, *, existing: str | None = None) -> None:
    if existing is not None and name == existing:
        return
    if not isinstance(name, str) or not name:
        raise invalid("请选择 PUC_Server 分支")
    if name not in options()["items"]:
        raise invalid("请选择分支列表中的 PUC_Server 分支")
