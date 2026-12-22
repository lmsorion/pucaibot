"""author:AI_orion 用 OpenAI 兼容接口做一次非流式补全。"""
from __future__ import annotations

from email.utils import parsedate_to_datetime
import json
import logging
import math
import socket
import time
import urllib.error
import urllib.request

from pucaibot.common.errors import bad_gateway, unavailable
from pucaibot.services.llm_gateway.settings import LlmSettings

_log = logging.getLogger(__name__)
_MAX_ATTEMPTS = 3
_RETRY_HTTP_CODES = frozenset((429, 502, 503, 504))
_MAX_RETRY_AFTER = 5.0


def _text_of(content) -> str:
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, str) and block.strip():
                parts.append(block.strip())
            elif isinstance(block, dict):
                text = block.get("text")
                if isinstance(text, str) and text.strip():
                    parts.append(text.strip())
        return "\n".join(parts).strip()
    return str(content or "").strip()


# author:AI_orion 推理模型把思考算进这个上限；512 时思考占满，正文是空的
_MAX_TOKENS = 8192


def _content(item: dict):
    # author:AI_orion 带图时走视觉模型的 image_url，纯文本保持原来的字符串
    text = item.get("text") or ""
    image = str(item.get("image_b64") or "").strip()
    if not image:
        return text
    return [
        {"type": "text", "text": text},
        {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + image}},
    ]


def _retry_after(headers, fallback: float) -> float:
    """作者：连茂森（AI）。只接受有限退避，不能让服务端延长请求总预算。"""
    value = headers.get('Retry-After') if headers else None
    if value:
        try:
            delay = float(value)
        except (TypeError, ValueError):
            try:
                delay = parsedate_to_datetime(str(value)).timestamp() - time.time()
            except (TypeError, ValueError, OverflowError):
                delay = fallback
        if math.isfinite(delay) and delay >= 0:
            return min(delay, _MAX_RETRY_AFTER)
    return fallback


def _network_kind(error) -> str:
    reason = error.reason if isinstance(error, urllib.error.URLError) else error
    return 'timeout' if isinstance(reason, (TimeoutError, socket.timeout)) else 'connection'


def _transient_error(kind: str, attempts: int, status: int | None = None):
    """作者：连茂森（AI）。保持INTERNAL避免gRPC自动重试再次叠加HTTP重试。"""
    detail = '（已尝试 ' + str(attempts) + ' 次）'
    if kind == 'timeout':
        return bad_gateway('大模型网络请求超时' + detail)
    if kind == 'http':
        if status == 429:
            return bad_gateway('大模型服务限流（HTTP 429）' + detail)
        return bad_gateway('大模型服务暂时不可用（HTTP ' + str(status) + '）' + detail)
    return bad_gateway('大模型网络连接失败' + detail)


def post_chat(settings: LlmSettings, model: str, messages: list[dict]) -> str:
    # author:AI_orion 只提交 role 和正文，日志不记录密钥和提示词
    payload = {
        "model": model,
        "messages": [{"role": item.get("role") or "user", "content": _content(item)} for item in messages],
        "max_tokens": _MAX_TOKENS,
    }
    if settings.temperature is not None:
        payload["temperature"] = settings.temperature
    request = urllib.request.Request(
        settings.base_url + "/chat/completions",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "Authorization": "Bearer " + settings.api_key,
            "Content-Type": "application/json",
        },
        method="POST",
    )
    # 作者：连茂森（AI）。每次网络请求与退避共同消耗同一预算，不把超时变成三倍。
    budget = float(settings.timeout)
    if not math.isfinite(budget) or budget <= 0:
        raise bad_gateway('大模型请求超时配置无效')
    deadline = time.monotonic() + budget
    last_kind, last_status = 'timeout', None
    body = None
    for attempt in range(1, _MAX_ATTEMPTS + 1):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise _transient_error('timeout', attempt - 1)
        delay = float(2 ** (attempt - 1))
        try:
            with urllib.request.urlopen(request, timeout=remaining) as response:
                body = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            status = exc.code
            delay = _retry_after(exc.headers, delay)
            exc.close()
            if status in {401, 403}:
                raise unavailable('大模型鉴权失败（HTTP ' + str(status) + '）') from exc
            if status == 400:
                raise bad_gateway('大模型请求参数无效（HTTP 400）') from exc
            if status == 413:
                raise bad_gateway('大模型请求内容过大（HTTP 413）') from exc
            if status not in _RETRY_HTTP_CODES:
                raise bad_gateway('大模型调用失败（HTTP ' + str(status) + '）') from exc
            last_kind, last_status = 'http', status
            error_class = type(exc).__name__
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
            last_kind, last_status = _network_kind(exc), None
            error_class = type(exc).__name__
        except (UnicodeError, ValueError, TypeError) as exc:
            raise bad_gateway('大模型响应格式无效') from exc
        else:
            if time.monotonic() >= deadline:
                raise _transient_error('timeout', attempt)
            break
        # 仅记录安全的模型名、错误类型、状态与次数，不记录地址/异常正文/响应内容。
        _log.warning('llm request interrupted model=%s attempt=%d error=%s status=%s',
                     model, attempt, error_class, last_status)
        if attempt >= _MAX_ATTEMPTS:
            raise _transient_error(last_kind, attempt, last_status)
        remaining = deadline - time.monotonic()
        if remaining <= 0 or delay >= remaining:
            raise _transient_error('timeout' if remaining <= 0 else last_kind, attempt, last_status)
        time.sleep(delay)

    choices = body.get("choices") if isinstance(body, dict) else None
    if not choices:
        raise bad_gateway("大模型未返回内容")
    if not isinstance(choices, list) or not isinstance(choices[0], dict):
        raise bad_gateway('大模型响应格式无效')
    try:
        message = (choices[0] or {}).get("message") or {}
        text = _text_of(message.get("content"))
    except (TypeError, AttributeError, IndexError) as exc:
        raise bad_gateway('大模型响应格式无效') from exc
    if not text:
        raise bad_gateway('大模型未返回内容')
    return text
