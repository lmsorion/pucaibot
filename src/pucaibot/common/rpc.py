from __future__ import annotations

import json
import logging
import sys
from collections.abc import Callable
from typing import Any
from urllib.parse import quote, unquote

import grpc

from pucaibot.common.config import addr
from pucaibot.common.errors import AppError

_log = logging.getLogger("pucaibot.rpc")
_CHANNELS: dict[str, grpc.Channel] = {}
# author:AI_orion 连接中断时状态是 UNAVAILABLE，最多再试两次
_RETRY = json.dumps(
    {
        "methodConfig": [
            {
                "name": [{}],
                "retryPolicy": {
                    "maxAttempts": 3,
                    "initialBackoff": "0.5s",
                    "maxBackoff": "1s",
                    "backoffMultiplier": 2,
                    "retryableStatusCodes": ["UNAVAILABLE"],
                },
            }
        ]
    }
)


def channel(service: str, max_message: int = 0) -> grpc.Channel:
    target = addr(service)
    key = f"{target}|{max_message}"
    cached = _CHANNELS.get(key)
    if cached is None:
        options: list[tuple[str, int | str]] = [("grpc.enable_retries", 1), ("grpc.service_config", _RETRY)]
        if max_message > 0:
            options.append(("grpc.max_send_message_length", max_message))
            options.append(("grpc.max_receive_message_length", max_message))
        cached = grpc.insecure_channel(target, options=options)
        _CHANNELS[key] = cached
    return cached


def _meta_value(value: object) -> str:
    # author:AI_orion gRPC 头只能是可打印 ASCII；中文显示名先百分号编码
    text = "" if value is None else str(value)
    if text.isascii() and all(32 <= ord(ch) <= 126 for ch in text):
        return text
    return quote(text, safe="")


def _meta_text(value: str) -> str:
    if "%" not in value:
        return value
    return unquote(value)


def metadata_of(user: dict | None) -> list[tuple[str, str]]:
    if not user:
        return []
    return [
        ("x-user-id", _meta_value(user.get("id", ""))),
        ("x-user-role", _meta_value(user.get("role", ""))),
        ("x-username", _meta_value(user.get("username", ""))),
        ("x-user-display", _meta_value(user.get("display_name", ""))),
    ]


def user_from_context(context) -> dict:
    md = {k: v for k, v in context.invocation_metadata()}
    username = _meta_text(md.get("x-username", ""))
    return {
        "id": _meta_text(md.get("x-user-id", "")),
        "role": _meta_text(md.get("x-user-role", "")),
        "username": username,
        "display_name": _meta_text(md.get("x-user-display", "")) or username,
    }


def setup_logging() -> None:
    # author:AI_orion 只打到 stderr。容器运行时收进 kubectl logs，进程里不另写文件
    log = logging.getLogger("pucaibot")
    if log.handlers:
        return
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    log.addHandler(handler)
    log.setLevel(logging.INFO)
    log.propagate = False


def log_rpc_error(exc: grpc.RpcError, *, service: str = "", method: str = "") -> None:
    # author:AI_orion 记下状态码和对端地址，连接被拆时 debug 里有 recvmsg 的原文
    setup_logging()
    code = exc.code()
    debug = ""
    debug_fn = getattr(exc, "debug_error_string", None)
    if callable(debug_fn):
        debug = str(debug_fn())
    _log.warning(
        "grpc failed service=%s method=%s code=%s details=%s debug=%s",
        service,
        method,
        code.name if code is not None else "",
        exc.details() or "",
        debug[:500],
    )


def abort(context, err: AppError) -> None:
    context.abort(err.grpc_code, f"{err.name}|{err.message}")


def guard(context, fn: Callable[[], Any]) -> Any:
    try:
        return fn()
    except AppError as err:
        abort(context, err)
    except Exception:
        setup_logging()
        _log.exception("grpc handler failed")
        raise


def loads(payload: str) -> dict:
    if not payload:
        return {}
    data = json.loads(payload)
    return data if isinstance(data, dict) else {"value": data}


def dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str)


def split_status(details: str) -> tuple[str, str]:
    if "|" in details:
        name, message = details.split("|", 1)
        return name, message
    return "bad_gateway", details or "下游错误"


def iter_chunks(blob: bytes, content_type: str = "application/octet-stream", filename: str = "", status_code: int = 200):
    from pucaibot.pb.common.v1 import common_pb2

    first = True
    offset = 0
    step = 1024 * 1024
    if not blob:
        yield common_pb2.ByteChunk(content_type=content_type, filename=filename, total=0, status_code=status_code)
        return
    while offset < len(blob):
        piece = blob[offset : offset + step]
        yield common_pb2.ByteChunk(
            data=piece,
            offset=offset,
            content_type=content_type if first else "",
            filename=filename if first else "",
            total=len(blob) if first else 0,
            status_code=status_code if first else 0,
        )
        first = False
        offset += step


def read_client_stream(iterator) -> tuple[Any, bytes]:
    meta = None
    buf = bytearray()
    for msg in iterator:
        part = msg.WhichOneof("part")
        if part == "meta" or part == "note":
            meta = getattr(msg, part)
        elif part == "chunk":
            data = msg.chunk.data
            if len(data) > 1024 * 1024:
                from pucaibot.common.errors import invalid

                raise invalid("分片超过 1MB")
            buf.extend(data)
    return meta, bytes(buf)
