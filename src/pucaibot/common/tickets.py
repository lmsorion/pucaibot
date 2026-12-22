"""author:AI_orion 文件票据。配置了 REDIS_ADDRS 时写入集群，否则留在本进程。"""
from __future__ import annotations

import json
import os
import threading
import time

_TTL = 1800
_LOCK = threading.Lock()
_MEMORY: dict[str, tuple[float, str]] = {}
_REDIS = None
_REDIS_TRIED = False


def _redis():
    global _REDIS, _REDIS_TRIED
    if _REDIS_TRIED:
        return _REDIS
    _REDIS_TRIED = True
    raw = os.environ.get("REDIS_ADDRS", "").strip()
    if not raw:
        return None
    from redis.cluster import RedisCluster

    host, port = raw.split(",")[0].rsplit(":", 1)
    _REDIS = RedisCluster(
        host=host,
        port=int(port),
        password=os.environ.get("REDIS_PASSWORD") or None,
        decode_responses=True,
    )
    return _REDIS


def put(key: str, payload: dict, ttl: int = _TTL) -> None:
    text = json.dumps(payload, ensure_ascii=False)
    client = _redis()
    if client is not None:
        client.set(key, text, ex=ttl)
        return
    with _LOCK:
        _MEMORY[key] = (time.monotonic() + ttl, text)


def get(key: str) -> dict | None:
    client = _redis()
    if client is not None:
        text = client.get(key)
        if not text:
            return None
        data = json.loads(text)
        return data if isinstance(data, dict) else None
    now = time.monotonic()
    with _LOCK:
        row = _MEMORY.get(key)
        if row is None or row[0] <= now:
            _MEMORY.pop(key, None)
            return None
        data = json.loads(row[1])
    return data if isinstance(data, dict) else None


def touch(key: str, ttl: int = _TTL) -> None:
    current = get(key)
    if current is None:
        return
    put(key, current, ttl)


def delete(key: str) -> None:
    client = _redis()
    if client is not None:
        client.delete(key)
        return
    with _LOCK:
        _MEMORY.pop(key, None)
