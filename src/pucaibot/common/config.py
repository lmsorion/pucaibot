from __future__ import annotations

import os


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default)


def addr(service: str) -> str:
    key = "PUCAIBOT_" + service.upper().replace("-", "_") + "_ADDR"
    return os.environ.get(key, f"{service}:50051")


def data_dir() -> str:
    return env("PUCAIBOT_DATA_DIR", "")


def public_host() -> str:
    return env("PUBLIC_HOST", "10.161.42.169")


def rabbitmq_host() -> str:
    return env("RABBITMQ_HOST", "rabbitmq")


def rabbitmq_port() -> int:
    raw = env("RABBITMQ_PORT", "5672") or "5672"
    try:
        return int(raw)
    except ValueError:
        return 5672


def rabbitmq_url() -> str:
    # author:AI_orion 优先用配置里写好的地址，否则用主机、账号和虚拟主机拼出来
    explicit = env("RABBITMQ_URL").strip()
    if explicit:
        return explicit
    from urllib.parse import quote

    user = quote(env("RABBITMQ_USER", "pucaibot"), safe="")
    password = quote(env("RABBITMQ_PASSWORD", ""), safe="")
    vhost = quote(env("RABBITMQ_VHOST", "/"), safe="")
    return f"amqp://{user}:{password}@{rabbitmq_host()}:{rabbitmq_port()}/{vhost}"


def smoke_token() -> str:
    return env("IAM_SMOKE_TOKEN", "")


def orion_password() -> str:
    return env("IAM_ORION_PASSWORD", "")
