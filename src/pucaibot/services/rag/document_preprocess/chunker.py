"""author:AI_orion 有标题时按标题成块；没有标题时短段拼到上限，超长再按行、句拆。"""
from __future__ import annotations

import re

_LIMIT = 1800
_HEADING_PARA = re.compile(r"\[\[KBH:\d+\|([^\]]*)\]\]")
_MEDIA_LINE = re.compile(r"\[\[KB(?:IMG|TABLE):\d+(?:\|[^\]]*)?\]\]")
# author:AI_orion 句末标点留在前一段，拼回去时不再插入分隔符
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？；…])|(?<=[.!?])(?=\s+|$)")
_CLAUSE_SPLIT_RE = re.compile(r"(?<=[，、；,;：:])")


def split(text: str, limit: int = _LIMIT) -> list[str]:
    return _semantic_split_text(text, limit)


def _pack(units: list[str], max_chars: int, *, joiner: str) -> list[str]:
    # author:AI_orion 小段贪心拼到不超过上限，尽量不拆开一个语义单元
    parts: list[str] = []
    buf = ""
    for unit in units:
        unit = unit.strip()
        if not unit:
            continue
        if len(unit) > max_chars:
            if buf:
                parts.append(buf)
                buf = ""
            parts.extend(_force_chars(unit, max_chars))
            continue
        candidate = f"{buf}{joiner}{unit}" if buf else unit
        if len(candidate) <= max_chars:
            buf = candidate
        else:
            if buf:
                parts.append(buf)
            buf = unit
    if buf:
        parts.append(buf)
    return parts


def _force_chars(text: str, max_chars: int) -> list[str]:
    if len(text) <= max_chars:
        return [text] if text else []
    return [text[i : i + max_chars] for i in range(0, len(text), max_chars)]


def _keep(text: str, pattern: re.Pattern[str]) -> list[str]:
    pieces = [part for part in pattern.split(text) if part and part.strip()]
    return pieces if pieces else [text]


def _is_markup(text: str) -> bool:
    # author:AI_orion 协议和 XML 里的分号、冒号不是句子边界
    return text.count("<") >= 3 and text.count(">") >= 3


def _split_markup(text: str, max_chars: int) -> list[str]:
    # author:AI_orion 只在标签结束处切开，避免一个协议定义被拆散
    lines = [line.strip() for line in text.split("\n") if line.strip()]
    if len(lines) > 1:
        refined: list[str] = []
        for part in _pack(lines, max_chars, joiner="\n"):
            if len(part) <= max_chars:
                refined.append(part)
            else:
                refined.extend(_split_markup(part, max_chars))
        return refined
    tokens = [part for part in re.split(r"(?<=>)", text) if part and part.strip()]
    if len(tokens) > 1:
        return _pack(tokens, max_chars, joiner="")
    return _force_chars(text, max_chars)


def _split_paragraph(text: str, max_chars: int) -> list[str]:
    # author:AI_orion 超长段落：行 → 句 → 分句 → 按字。协议标签不走分句
    text = (text or "").strip()
    if not text:
        return []
    if len(text) <= max_chars:
        return [text]
    if _is_markup(text):
        return _split_markup(text, max_chars)
    lines = [line.strip() for line in text.split("\n") if line.strip()]
    if len(lines) > 1:
        refined: list[str] = []
        for part in _pack(lines, max_chars, joiner="\n"):
            if len(part) <= max_chars:
                refined.append(part)
            else:
                refined.extend(_split_paragraph(part, max_chars))
        return refined
    sentences = _keep(text, _SENTENCE_SPLIT_RE)
    if len(sentences) > 1:
        out: list[str] = []
        for part in _pack(sentences, max_chars, joiner=""):
            if len(part) <= max_chars:
                out.append(part)
            else:
                out.extend(_split_sentence(part, max_chars))
        return out
    return _split_sentence(text, max_chars)


def _split_sentence(text: str, max_chars: int) -> list[str]:
    if len(text) <= max_chars:
        return [text] if text else []
    clauses = _keep(text, _CLAUSE_SPLIT_RE)
    if len(clauses) > 1:
        out: list[str] = []
        for part in _pack(clauses, max_chars, joiner=""):
            if len(part) <= max_chars:
                out.append(part)
            else:
                out.extend(_force_chars(part, max_chars))
        return out
    return _force_chars(text, max_chars)


def _heading_title(para: str) -> str | None:
    match = _HEADING_PARA.fullmatch(para.strip())
    if not match:
        return None
    return match.group(1).strip()


def _is_media_only(para: str) -> bool:
    # author:AI_orion 只有图或表的空段跟着上面的说明走，不单独撑开一块
    lines = [line.strip() for line in para.split("\n") if line.strip()]
    return bool(lines) and all(_MEDIA_LINE.fullmatch(line) for line in lines)


def _glue_media(paras: list[str]) -> list[str]:
    units: list[str] = []
    for para in paras:
        if units and _is_media_only(para):
            units[-1] = units[-1] + "\n\n" + para
        else:
            units.append(para)
    return units


def _split_by_headings(text: str, max_chars: int) -> list[str]:
    # author:AI_orion 每个标题单独起一块，标题下的正文和插图留在这块里；块内超过上限再拆
    paras = [para.strip() for para in re.split(r"\n{2,}", text) if para.strip()]
    groups: list[list[str]] = []
    current: list[str] = []
    for para in paras:
        if _heading_title(para) is not None:
            if current:
                groups.append(current)
            current = [para]
        else:
            current.append(para)
    if current:
        groups.append(current)
    parts: list[str] = []
    for group in groups:
        titles: list[str] = []
        body: list[str] = []
        for para in group:
            title = _heading_title(para)
            if title is not None and not body:
                titles.append(title)
            else:
                body.append(para)
        title_text = "\n\n".join(titles).strip()
        body = _glue_media(body)
        whole = "\n\n".join(part for part in [title_text, *body] if part).strip()
        if not whole:
            continue
        if len(whole) <= max_chars:
            parts.append(whole)
            continue
        title_fits = bool(title_text) and len(title_text) + 2 <= max_chars // 2
        budget = max_chars - len(title_text) - 2 if title_fits else max_chars
        refined = [piece for para in body for piece in _split_paragraph(para, budget)]
        if not title_fits or not refined:
            parts.extend(_split_paragraph(title_text, max_chars))
        for piece in _pack(refined, budget, joiner="\n\n"):
            parts.append(f"{title_text}\n\n{piece}" if title_fits else piece)
    return [part for part in parts if part.strip()]


def _semantic_split_text(text: str, max_chars: int) -> list[str]:
    # author:AI_orion 先按标题切开。没有标题时按空行分自然段，短段拼到上限内
    text = (text or "").strip()
    if not text:
        return []
    if "[[KBH:" in text:
        return _split_by_headings(text, max_chars)
    if len(text) <= max_chars:
        return [text]
    parts: list[str] = []
    buf = ""
    for para in re.split(r"\n{2,}", text):
        para = para.strip()
        if not para:
            continue
        if len(para) > max_chars:
            if buf:
                parts.append(buf)
                buf = ""
            parts.extend(_split_paragraph(para, max_chars))
            continue
        candidate = f"{buf}\n\n{para}" if buf else para
        if len(candidate) <= max_chars:
            buf = candidate
        else:
            if buf:
                parts.append(buf)
            buf = para
    if buf:
        parts.append(buf)
    return parts
