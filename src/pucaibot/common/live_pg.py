"""现网库连接参数。业务服务自己读，不经过 has。"""
from __future__ import annotations

import os
from dataclasses import dataclass

import grpc

from pucaibot.common.errors import AppError

_SCHEMA = "puc_aibot"


class LiveError(AppError):
    def __init__(self, message: str, status: int = 503) -> None:
        names = {400: "invalid_argument", 403: "permission_denied", 404: "not_found"}
        codes = {
            400: grpc.StatusCode.INVALID_ARGUMENT,
            403: grpc.StatusCode.PERMISSION_DENIED,
            404: grpc.StatusCode.NOT_FOUND,
        }
        super().__init__(names.get(status, "unavailable"), message, codes.get(status, grpc.StatusCode.UNAVAILABLE))
        self.status = status


@dataclass(frozen=True)
class Settings:
    host: str
    port: int
    database: str
    user: str
    password: str
    sslmode: str
    ftp_host: str
    ftp_port: int
    ftp_user: str
    ftp_password: str
    ftp_passive: bool


def config_path() -> str:
    return os.environ.get("LEGACY_AIBOT_CONFIG") or "/etc/legacy-aibot/config.toml"


def load_settings(path: str | None = None) -> Settings:
    # author:AI_orion 连接参数只来自现网配置文件，不从请求里取
    raw_path = path or config_path()
    if not os.path.isfile(raw_path):
        raise LiveError("没有现网知识库配置")
    import tomllib

    with open(raw_path, "rb") as handle:
        data = tomllib.load(handle)
    pg = (data.get("storage") or {}).get("postgres") or {}
    ftp = data.get("ftp") or {}
    schema = str(pg.get("schema") or "").strip()
    if schema != _SCHEMA:
        raise LiveError("现网配置的 schema 不是知识库 puc_aibot")
    if not pg.get("host") or not pg.get("user") or not pg.get("database"):
        raise LiveError("现网 PostgreSQL 未配置完整")
    if not ftp.get("enabled"):
        raise LiveError("现网 FTP 未启用，预览文件读不到")
    if not ftp.get("host") or not ftp.get("user"):
        raise LiveError("现网 FTP 未配置完整")
    return Settings(
        host=str(pg.get("host")),
        port=int(pg.get("port") or 5432),
        database=str(pg.get("database")),
        user=str(pg.get("user")),
        password=str(pg.get("password") or ""),
        sslmode=str(pg.get("sslmode") or "disable"),
        ftp_host=str(ftp.get("host")),
        ftp_port=int(ftp.get("port") or 21),
        ftp_user=str(ftp.get("user")),
        ftp_password=str(ftp.get("password") or ""),
        ftp_passive=bool(ftp.get("passive", True)),
    )
