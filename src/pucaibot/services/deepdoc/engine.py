"""author:AI_orion 解析在本服务内部。这里只把异常改成业务错误。"""
from __future__ import annotations

from pucaibot.common.errors import invalid
from pucaibot.services.deepdoc.api import parse


def parse_document(filename: str, blob: bytes) -> str:
    try:
        text = parse(filename, blob)
    except ValueError as exc:
        raise invalid(str(exc)) from exc
    text = (text or "").strip()
    if not text:
        raise invalid("未能从文档中提取到可用文本")
    return text
