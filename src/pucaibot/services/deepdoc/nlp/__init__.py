"""author:AI_orion 文本解析器合并段落用。按字符数估算，不依赖 RAGFlow 的分词器。"""
from __future__ import annotations

from enum import Enum


class MergeStrategy(Enum):
    UNDER_CAP = "under_cap"
    OVER_CAP = "over_cap"


def num_tokens_from_string(text: str) -> int:
    return len(text or "")


def _merge_paragraph_groups(paragraphs, token_size, strategy, size, overlapped_percent=0):
    cap = token_size
    threshold = token_size * (100 - overlapped_percent) / 100.0
    groups = []
    if strategy == MergeStrategy.UNDER_CAP:
        cur = []
        cur_tokens = 0
        for i, paragraph in enumerate(paragraphs):
            if not cur:
                cur = [i]
                cur_tokens = size(paragraph)
                if cur_tokens > cap:
                    groups.append(cur)
                    cur = []
                    cur_tokens = 0
                continue
            if cur_tokens + size(paragraph) <= cap:
                cur.append(i)
                cur_tokens += size(paragraph)
            else:
                groups.append(cur)
                cur = [i]
                cur_tokens = size(paragraph)
                if cur_tokens > cap:
                    groups.append(cur)
                    cur = []
                    cur_tokens = 0
        if cur:
            groups.append(cur)
        return groups
    cur, cur_t = [], 0
    for i, paragraph in enumerate(paragraphs):
        pt = size(paragraph)
        if pt > cap:
            if cur:
                groups.append(cur)
            groups.append([i])
            cur, cur_t = [], 0
            continue
        if not cur:
            cur, cur_t = [i], pt
            continue
        if cur_t > threshold:
            groups.append(cur)
            cur, cur_t = [i], pt
        else:
            cur.append(i)
            cur_t += pt
    if cur:
        groups.append(cur)
    return groups


def merge_paragraphs(paragraphs, token_size, strategy=MergeStrategy.OVER_CAP, size=None, overlapped_percent=0):
    if size is None:
        size = num_tokens_from_string
    groups = _merge_paragraph_groups(paragraphs, token_size, strategy, size, overlapped_percent)
    return [[paragraphs[i] for i in group] for group in groups]
