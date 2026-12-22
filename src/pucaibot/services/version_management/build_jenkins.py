"""author:AI_orion 将构建工程和表中的 Jenkins 地址转换为打包入口。"""
import re
from urllib.parse import quote, unquote, urlsplit

_ROOT = "http://192.168.59.247:8080/job/PUC_MICRO/"
_URL = re.compile(r"""https?://[^\s<>"'，。；、（）【】]+""", re.I)
_SEPARATORS = re.compile(r"[,，、;；\r\n]+")
_STANDARD_PROJECTS = frozenset({
    "BJYJ_R4.1_EN", "BMJC_R4.1_EN", "FJ_R4.1_EN", "PMC270_R4.1_EN",
    "PMC280_R4.1_310", "PMC280_R4.1_EN", "PMC280_custom_R4.1_EN",
    "PMC320_R4.1_TKM", "PMC_EN", "PMC_R4.2_For3k", "PMC_R4.2_Trunk",
    "PMC_R4.3_Baseon023", "PMC_R4.3_Custom", "PMC_R4.3_Custom_QZ",
    "PMC_R4.3_Trunk_DEV", "PMC_R4.3_Trunk_arm64", "PMC_SC_R4.1_EN",
    "PMC_YSP3.7", "PMC_custom_R4.2", "trunk_EN",
})
_TRUNK = "PMC_R4.3_Trunk"


def _job_url(*path: str) -> str:
    return _ROOT + "".join("job/" + quote(segment, safe="") + "/" for segment in path)


def _project_targets(project: str) -> dict[str, str]:
    if project == _TRUNK:
        server, gateway = "PUCServer_new", "PUCfbgateway_Develop"
    elif project in _STANDARD_PROJECTS:
        server, gateway = "PUCServer", "PUCfbgateway"
    else:
        return {}
    return {
        "server": _job_url(project, server, "build"),
        "gateway": _job_url(project, gateway, "build"),
        "config": _job_url(project, "AllStart_versionjson-CFG", "0.0build"),
    }


def _explicit_path(value: str) -> list[str]:
    try:
        url = urlsplit(value)
        root = urlsplit(_ROOT)
        if url.scheme not in {"http", "https"} or url.netloc != root.netloc or not url.path.startswith(root.path):
            return []
    except ValueError:
        return []
    parts = url.path[len(root.path):].rstrip("/").split("/")
    if len(parts) not in {2, 4, 6} or any(part != "job" for part in parts[::2]):
        return []
    names = [unquote(part) for part in parts[1::2]]
    return names if all(re.fullmatch(r"[A-Za-z0-9_.-]+", name) and name not in {".", ".."} for name in names) else []


def build_targets(value: str) -> list[dict[str, str]]:
    targets: dict[str, dict[str, str]] = {}
    for name in _SEPARATORS.split(value):
        project = name.strip()
        roles = _project_targets(project)
        if roles:
            targets[project] = {"project": project, **roles}

    for address in _URL.findall(value):
        path = _explicit_path(address.rstrip("),;.!"))
        if not path:
            continue
        project = path[0]
        if len(path) == 1:
            roles = _project_targets(project)
            if roles:
                targets.setdefault(project, {"project": project}).update(roles)
            continue
        job = path[1]
        if job in {"PUCServer", "PUCServer_new", "PUCServer_Develop"}:
            role, leaf = "server", "build"
        elif job in {"PUCfbgateway", "PUCfbgateway_Develop"}:
            role, leaf = "gateway", "build"
        elif re.fullmatch(r"AllStart_versionjson-CFG(?:_[A-Za-z0-9.]+)?", job):
            role, leaf = "config", "0.0build"
        else:
            continue
        verified = _project_targets(project)
        if len(path) == 2 or (role in {"server", "gateway"} and path[2] == "package"):
            expected = verified.get(role)
            if expected == _job_url(project, job, leaf):
                path = [project, job, leaf]
        targets.setdefault(project, {"project": project, **verified})[role] = _job_url(*path)
    return list(targets.values())
