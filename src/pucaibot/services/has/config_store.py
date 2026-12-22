"""Masked settings and atomic writes to the dedicated pucaibot configuration."""
from __future__ import annotations

import copy
import datetime as dt
import json
import math
import os
import tempfile
import threading
import tomllib
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit


class ConfigError(ValueError):
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


_LOCK = threading.RLock()
_MASK = "********"
_DEFAULTS = {
    "llm": {"endpoint": "", "model": "", "api_key": "", "temperature": 0.2},
    "postgres": {"host": "", "port": 5432, "database": "", "user": "", "password": "", "schema": "puc_aibot"},
    "redis": {"enabled": False, "addresses": [], "password": "", "db": 0},
    "knowledge": {"enabled": False, "backend": "milvus", "data_dir": "data/knowledge", "ftp_prefix": "knowledge", "tools_ftp_prefix": "tools", "embedding_endpoint": "", "embedding_api_key": "", "embedding_model": "text-embedding-v4", "embedding_dim": 1024, "top_k": 4, "milvus": {"uri": "", "collection": "aibot_chunks", "token": "", "database": "default"}},
    "ftp": {"enabled": False, "host": "", "port": 21, "user": "", "password": "", "base_path": "/puc-aibot", "passive": True, "cache_dir": "data/ftp_cache"},
    "jenkins": {"enabled": False, "url": "", "folder": "PUC_MICRO", "timeout_seconds": 20, "admin_users": []},
    "mcp": {"enabled": False, "default_target_host": "", "servers": []},
}
_SECRET_FIELDS = {"llm.api_key", "postgres.password", "redis.password", "knowledge.embedding_api_key", "knowledge.milvus.token", "ftp.password"}
_LLM_ENV = {"LLM_BASE_URL": "llm.endpoint", "LLM_API_KEY": "llm.api_key", "LLM_CHAT_MODEL": "llm.model", "LLM_TEMPERATURE": "llm.temperature"}
_RUNTIME_ENV = {"REDIS_ADDRS": "redis.addresses", "REDIS_PASSWORD": "redis.password", "JENKINS_ENABLED": "jenkins.enabled", "JENKINS_URL": "jenkins.url", "JENKINS_FOLDER": "jenkins.folder", "JENKINS_TIMEOUT_SECONDS": "jenkins.timeout_seconds", "IAM_JENKINS_ADMINS": "jenkins.admin_users"}
# Immutable controls are legacy-only or read exclusively from deployment env.
_UNSUPPORTED = {
    "postgres.schema",
    "knowledge.enabled", "knowledge.backend", "knowledge.data_dir", "knowledge.ftp_prefix", "knowledge.tools_ftp_prefix", "knowledge.top_k", "ftp.base_path", "ftp.cache_dir",
    *(f"redis.{key}" for key in _DEFAULTS["redis"]),
    *(f"jenkins.{key}" for key in _DEFAULTS["jenkins"]),
}


def config_path() -> str:
    return os.environ.get("LEGACY_AIBOT_CONFIG") or "/etc/legacy-aibot/config.toml"


def read_config() -> dict:
    try:
        with open(config_path(), "rb") as handle:
            return tomllib.load(handle)
    except FileNotFoundError as exc:
        raise ConfigError("配置文件不存在，请检查服务的配置目录挂载", 503) from exc
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError("无法读取配置文件，请检查文件权限及 TOML 格式", 503) from exc


def _table(raw: dict, name: str) -> dict:
    if name == "postgres":
        storage = raw.get("storage") or {}
        value = storage.get("postgres") if isinstance(storage, dict) else None
    else:
        value = raw.get(name)
    return value if isinstance(value, dict) else {}


def _put(raw: dict, field: str, value) -> None:
    section, *parts = field.split(".")
    dest = raw.setdefault("storage", {}).setdefault("postgres", {}) if section == "postgres" else raw.setdefault(section, {})
    for key in parts[:-1]:
        dest = dest.setdefault(key, {})
    dest[parts[-1]] = value


def _get(raw: dict, field: str):
    section, *parts = field.split(".")
    dest = _table(raw, section)
    for key in parts:
        if not isinstance(dest, dict):
            return None
        dest = dest.get(key)
    return dest


def _split_list(value) -> list[str]:
    if isinstance(value, str):
        return [part.strip() for part in value.replace("，", ",").split(",") if part.strip()]
    if isinstance(value, list) and all(isinstance(part, str) for part in value):
        return [part.strip() for part in value if part.strip()]
    raise ConfigError("地址和账号列表必须是字符串列表或逗号分隔的文本")


def _coerce(field: str, value):
    if field.endswith((".addresses", ".admin_users")):
        return _split_list(value)
    section, *parts = field.split(".")
    default = _DEFAULTS.get(section, {})
    try:
        for part in parts:
            default = default[part]
    except (KeyError, TypeError) as exc:
        raise ConfigError(f"不支持的配置项：{field}") from exc
    if isinstance(default, bool):
        if not isinstance(value, bool):
            raise ConfigError(f"{field} 必须为布尔值")
        return value
    if isinstance(default, (int, float)):
        try:
            if isinstance(value, bool):
                raise ValueError()
            number = float(value)
            if not math.isfinite(number) or (isinstance(default, int) and not number.is_integer()):
                raise ValueError()
            number = int(number) if isinstance(default, int) else number
        except (TypeError, ValueError, OverflowError) as exc:
            raise ConfigError(f"{field} 数值无效") from exc
        lo, hi = (0, 2) if field == "llm.temperature" else (0, 15) if field == "redis.db" else (1, 65535) if field.endswith(".port") else (1, 300) if field == "jenkins.timeout_seconds" else (1, 65536)
        if not lo <= number <= hi:
            raise ConfigError(f"{field} 必须在 {lo} 到 {hi} 之间")
        return number
    if not isinstance(value, str):
        raise ConfigError(f"{field} 必须为文本")
    return value if field in _SECRET_FIELDS else value.strip()


def _environment() -> dict[str, str]:
    return {field: name for name, field in {**_LLM_ENV, **_RUNTIME_ENV}.items() if os.environ.get(name, "").strip()}


def effective_config(raw: dict | None = None) -> dict:
    result = copy.deepcopy(read_config() if raw is None else raw)
    for name, field in _LLM_ENV.items():
        if os.environ.get(name, "").strip():
            _put(result, field, _coerce(field, os.environ[name]))
    # These services do not use Redis/Jenkins legacy TOML settings.
    result["redis"] = {"enabled": bool(os.environ.get("REDIS_ADDRS", "").strip()), "addresses": _split_list(os.environ.get("REDIS_ADDRS", "")), "password": os.environ.get("REDIS_PASSWORD", ""), "db": 0, "mode": "cluster"}
    flag = os.environ.get("JENKINS_ENABLED", "").strip().lower()
    try:
        timeout = int(os.environ.get("JENKINS_TIMEOUT_SECONDS", "20") or "20")
    except ValueError:
        timeout = 20
    result["jenkins"] = {"enabled": flag in {"1", "true", "yes", "on"}, "url": os.environ.get("JENKINS_URL", "").strip().rstrip("/"), "folder": os.environ.get("JENKINS_FOLDER", "PUC_MICRO"), "timeout_seconds": timeout, "admin_users": _split_list(os.environ.get("IAM_JENKINS_ADMINS", ""))}
    return result


def _safe_url(value: str) -> str:
    try:
        url = urlsplit(value)
        netloc = url.netloc
        if "@" in netloc:
            netloc = _MASK + "@" + netloc.rsplit("@", 1)[1]
        return urlunsplit((url.scheme, netloc, url.path, _MASK if url.query else "", ""))
    except ValueError:
        return _MASK


def _public_mcp(raw: dict) -> dict:
    from pucaibot.services.has.mcp_config import public_mcp
    return public_mcp(raw)


def managed_fields() -> list[str]:
    return sorted(set(_UNSUPPORTED) | set(_environment()))


def public_config(raw: dict | None = None) -> dict:
    effective = effective_config(raw)
    result = {}
    for name, defaults in _DEFAULTS.items():
        if name == "mcp":
            result[name] = _public_mcp(effective)
            continue
        source = _table(effective, name)
        section = {}
        for key, default in defaults.items():
            value = source.get(key, copy.deepcopy(default))
            if f"{name}.{key}" in _SECRET_FIELDS:
                section[key + "_set"] = bool(str(value or "").strip())
            elif isinstance(default, dict):
                table = value if isinstance(value, dict) else {}
                section[key] = {}
                for nested_key, nested_default in default.items():
                    nested_value = table.get(nested_key, nested_default)
                    if f"{name}.{key}.{nested_key}" in _SECRET_FIELDS:
                        section[key][nested_key + "_set"] = bool(str(nested_value or "").strip())
                    else:
                        section[key][nested_key] = copy.deepcopy(nested_value)
            else:
                section[key] = copy.deepcopy(value)
        result[name] = section
    llm, pg, redis, rag, ftp, jenkins = (result[key] for key in ("llm", "postgres", "redis", "knowledge", "ftp", "jenkins"))
    llm_ok = bool(llm["endpoint"] and llm["model"] and llm["api_key_set"])
    pg_ok = bool(pg["host"] and pg["database"] and pg["user"] and _table(effective, "postgres").get("schema") == "puc_aibot")
    vector = _table(effective, "knowledge").get("milvus") or {}
    vector_ok = bool(rag["milvus"]["uri"] and (vector.get("token") or vector.get("user")) and (rag["embedding_api_key_set"] or llm["api_key_set"]) and (rag["embedding_endpoint"] or llm["endpoint"]))
    result["status"] = {"llm_ok": llm_ok, "postgres_ok": pg_ok, "redis_ok": bool(redis["enabled"] and redis["addresses"]), "knowledge_ok": bool(pg_ok or vector_ok), "ftp_ok": bool(ftp["enabled"] and ftp["host"] and ftp["user"]), "jenkins_ok": bool(jenkins["enabled"] and jenkins["url"]), "mcp_ok": bool(result["mcp"]["enabled"] and any(s.get("enabled",True) for s in result["mcp"]["servers"]))}
    result["config_path"] = config_path()
    try:
        result["config_saved_at"] = dt.datetime.fromtimestamp(Path(config_path()).stat().st_mtime, dt.timezone.utc).isoformat(timespec="milliseconds")
    except OSError:
        result["config_saved_at"] = None
    result["read_only"] = os.environ.get("CONFIG_WRITABLE") != "1"
    result["managed_fields"] = managed_fields()
    result["env_managed"] = _environment()
    result["field_notes"] = {field: ("Managed by runtime environment" if field.startswith(("redis.", "jenkins.")) or field in _environment() else "This field is not editable in the current microservice runtime") for field in managed_fields()}
    result["runtime_notes"] = ["状态仅表示配置完整性，连接测试会单独访问实际服务。", "Redis、Jenkins 由部署环境管理；MCP 保存后自动更新连接状态。", "已禁用的旧版知识库开关、后端、目录、top_k 及 FTP 目录字段未被当前运行时使用。"]
    return result


def merge_config(payload: dict, raw: dict | None = None) -> dict:
    if not isinstance(payload, dict):
        raise ConfigError("配置内容必须是 JSON 对象")
    original = read_config() if raw is None else raw
    result = copy.deepcopy(original)
    public = public_config(original)
    effective = effective_config(original)
    managed = set(managed_fields())
    for name, values in payload.items():
        if name == "mcp":
            from pucaibot.services.has.mcp_config import merge_mcp
            try:
                result["mcp"] = merge_mcp(values, original)
            except ValueError as exc:
                raise ConfigError(str(exc)) from exc
            continue
        if name not in _DEFAULTS:
            raise ConfigError(f"不支持的配置分组：{name}")
        if not isinstance(values, dict):
            raise ConfigError(f"{name} 必须是对象")
        for key, value in values.items():
            if key not in _DEFAULTS[name]:
                raise ConfigError(f"不支持的配置项：{name}.{key}")
            nested = isinstance(_DEFAULTS[name][key], dict)
            if nested and not isinstance(value, dict):
                raise ConfigError(f"{name}.{key} 必须是对象")
            fields = {f"{name}.{key}.{sub}": v for sub, v in value.items()} if nested else {f"{name}.{key}": value}
            for field, incoming in fields.items():
                if field in _SECRET_FIELDS and (not incoming or isinstance(incoming, str) and set(incoming) <= {"*", "●", "•"}):
                    continue
                if field == "mcp.servers":
                    if incoming != public["mcp"]["servers"]:
                        raise ConfigError("mcp.servers 由部署管理，当前运行时不支持修改")
                    continue
                normalized = _coerce(field, incoming)
                if field in managed:
                    current = _get(effective, field)
                    if current is None:
                        _, *parts = field.split(".")
                        current = public[name]
                        for part in parts:
                            current = current[part]
                    if normalized != current:
                        raise ConfigError(f"{field} 由部署管理，不能在页面修改")
                    continue
                # A full form sends defaults for absent optional keys. Preserve
                # their absence when the submitted value equals the public view.
                if _get(original, field) is None and field not in _SECRET_FIELDS:
                    _, *parts = field.split(".")
                    default_view = public[name]
                    for part in parts:
                        default_view = default_view[part]
                    if normalized == default_view:
                        continue
                _put(result, field, normalized)
    return result


def _toml_value(value) -> str:
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (dt.datetime, dt.date, dt.time)):
        return value.isoformat()
    if isinstance(value, (int, float)):
        return str(value).lower()
    if isinstance(value, list):
        return "[" + ", ".join(_toml_value(item) for item in value) + "]"
    if isinstance(value, dict):
        return "{" + ", ".join(json.dumps(str(key), ensure_ascii=False) + " = " + _toml_value(item) for key, item in value.items()) + "}"
    raise ConfigError("配置包含无法写入 TOML 的数据类型")


def _same(first, second) -> bool:
    if isinstance(first, float) and isinstance(second, float) and math.isnan(first) and math.isnan(second):
        return True
    if isinstance(first, dict) and isinstance(second, dict):
        return first.keys() == second.keys() and all(_same(v, second[k]) for k, v in first.items())
    if isinstance(first, list) and isinstance(second, list):
        return len(first) == len(second) and all(_same(a, b) for a, b in zip(first, second))
    return first == second


def _dump_toml(raw: dict) -> str:
    lines = ["# pucaibot settings; credentials are preserved on masked or empty input."]
    def emit(table: dict, path: list[str]):
        if path:
            lines.extend(["", "[" + ".".join(json.dumps(key, ensure_ascii=False) for key in path) + "]"])
        for key, value in table.items():
            if not isinstance(value, dict):
                lines.append(json.dumps(str(key), ensure_ascii=False) + " = " + _toml_value(value))
        for key, value in table.items():
            if isinstance(value, dict):
                emit(value, [*path, str(key)])
    emit(raw, [])
    text = "\n".join(lines) + "\n"
    if not _same(tomllib.loads(text), raw):
        raise ConfigError("配置序列化校验失败，未写入文件")
    return text


def save_config(payload: dict) -> dict:
    if os.environ.get("CONFIG_WRITABLE") != "1":
        raise ConfigError("当前配置为只读挂载，请由管理员启用 pucaibot 专用配置目录", 409)
    target = Path(config_path()).resolve()
    if str(target).replace("\\", "/").lower() == "/opt/aibot/config.toml":
        raise ConfigError("禁止修改共享 aibot 配置，请使用 pucaibot 专用副本", 409)
    with _LOCK:
        content = _dump_toml(merge_config(payload))
        temp_path = None
        try:
            fd, temp_path = tempfile.mkstemp(prefix=".config-", suffix=".toml", dir=target.parent)
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
            os.chmod(temp_path, 0o600)
            os.replace(temp_path, target)
            temp_path = None
        except OSError as exc:
            raise ConfigError("配置保存失败，请检查专用配置目录的挂载和写权限", 503) from exc
        finally:
            if temp_path:
                try:
                    os.unlink(temp_path)
                except OSError:
                    pass
        return public_config()