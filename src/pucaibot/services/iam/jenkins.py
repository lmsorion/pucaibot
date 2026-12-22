"""author:AI_orion Jenkins 工号直登：用登录者自己的账号访问 Folder API，通过即视为身份合法。"""
from __future__ import annotations

import base64
import json
import logging
from dataclasses import dataclass
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from pucaibot.common.config import env

_log = logging.getLogger(__name__)


class JenkinsAuthError(Exception):
    """author:AI_orion Jenkins 侧不可用（不是账号或口令错误）。"""


@dataclass(frozen=True)
class JenkinsIdentity:
    login: str
    full_name: str

    @property
    def display_name(self) -> str:
        return self.full_name or self.login


@dataclass(frozen=True)
class JenkinsSettings:
    enabled: bool
    url: str
    folder: str
    timeout_seconds: int
    admin_users: tuple[str, ...]

    @property
    def is_configured(self) -> bool:
        return self.enabled and bool(self.url.strip())

    def resolved_folder(self) -> str:
        return self.folder.strip().strip("/") or "PUC_MICRO"

    def is_admin_user(self, username: str) -> bool:
        name = str(username or "").strip().lower()
        return bool(name) and any(name == item.strip().lower() for item in self.admin_users)


def settings() -> JenkinsSettings:
    # author:AI_orion 与现网 aibot 的 [jenkins] 同一组地址，由部署配置注入
    flag = env("JENKINS_ENABLED", "").strip().lower()
    admins = tuple(part.strip() for part in env("IAM_JENKINS_ADMINS", "").split(",") if part.strip())
    try:
        timeout = int(env("JENKINS_TIMEOUT_SECONDS", "20") or "20")
    except ValueError:
        timeout = 20
    return JenkinsSettings(
        enabled=flag in {"1", "true", "yes", "on"},
        url=env("JENKINS_URL", "").strip().rstrip("/"),
        folder=env("JENKINS_FOLDER", "PUC_MICRO"),
        timeout_seconds=timeout,
        admin_users=admins,
    )


def _basic_auth(username: str, password: str) -> str:
    raw = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
    return f"Basic {raw}"


def verify_url(config: JenkinsSettings) -> str:
    folder = "/".join(
        f"job/{quote(part, safe='')}" for part in config.resolved_folder().split("/") if part
    )
    return f"{config.url}/{folder}/api/json?tree=name"


def verify_jenkins_credentials(config: JenkinsSettings, username: str, password: str) -> bool:
    """author:AI_orion 账号口令正确返回 True；401/403 返回 False；连不上抛 JenkinsAuthError。"""
    user = str(username or "").strip()
    secret = str(password or "")
    if not config.is_configured:
        raise JenkinsAuthError("未配置 Jenkins 地址")
    if not user or not secret:
        return False
    req = Request(verify_url(config), headers={"Authorization": _basic_auth(user, secret)})
    try:
        with urlopen(req, timeout=max(int(config.timeout_seconds or 20), 1)) as resp:
            resp.read(256)
    except HTTPError as exc:
        if exc.code in (401, 403):
            return False
        raise JenkinsAuthError(
            f"Jenkins 校验失败：HTTP {exc.code}（请确认 Folder={config.resolved_folder()} 可访问）"
        ) from exc
    except URLError as exc:
        raise JenkinsAuthError(f"无法连接 Jenkins：{exc.reason}") from exc
    except OSError as exc:
        raise JenkinsAuthError(f"无法连接 Jenkins：{exc}") from exc
    return True


def fetch_jenkins_profile(config: JenkinsSettings, username: str, password: str) -> JenkinsIdentity | None:
    """author:AI_orion 校验通过后取 fullName 作为显示名；失败不阻断登录。"""
    user = str(username or "").strip()
    secret = str(password or "")
    if not config.is_configured or not user or not secret:
        return None
    quoted = quote(user, safe="")
    req = Request(
        f"{config.url}/user/{quoted}/api/json?tree=id,fullName",
        headers={"Authorization": _basic_auth(user, secret)},
    )
    try:
        with urlopen(req, timeout=max(int(config.timeout_seconds or 20), 1)) as resp:
            raw = resp.read(4096)
    except Exception as exc:
        _log.debug("jenkins profile fetch skipped: %s", exc)
        return None
    try:
        data = json.loads(raw.decode("utf-8", errors="replace") or "{}")
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    login = str(data.get("id") or user).strip() or user
    full = " ".join(str(data.get("fullName") or "").split())
    return JenkinsIdentity(login=login, full_name=full)
