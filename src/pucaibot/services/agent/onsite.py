"""author:AI_orion 外场对话：先规划，再执行定位检索或条件枚举，最后只根据资料作答。"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from urllib.parse import quote

from pucaibot.pb.agent.v1 import agent_pb2

_log = logging.getLogger("pucaibot.agent.onsite")

_ABSENCE = "当前资料中未查询到相关内容"
_KEEP = 8
_PAGE = 10
_LOCATE_PAGE = 20
_VERSION_RE = re.compile(r"\d+(?:\.\d+){1,}")
_FILE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]{2,}(?:\.tar\.gz|\.tgz|\.zip|\.tar|\.iso|\.pg)", re.I)
_LIST_SPLIT = re.compile(r"[,，、;；|]+")
_FIELD_KEYS = ("项目", "现场版本", "操作时间", "描述", "补充", "操作人")
_MAX_VOCAB = 40


@dataclass
class Plan:
    intent: str = "locate"
    queries: list[str] = field(default_factory=list)
    project: str = ""
    site_version: str = ""
    operator: str = ""
    date_from: str = ""
    date_to: str = ""
    tags: dict = field(default_factory=dict)
    page: int = 1

    def describe(self) -> str:
        bits = []
        if self.project:
            bits.append("项目=" + self.project)
        if self.site_version:
            bits.append("现场版本=" + self.site_version)
        if self.operator:
            bits.append("操作人=" + self.operator)
        if self.date_from or self.date_to:
            bits.append(f"操作时间={self.date_from or '…'}~{self.date_to or '…'}")
        if self.tags:
            bits.append("标签=" + json.dumps(self.tags, ensure_ascii=False))
        return "，".join(bits)


def _uniq(items: list[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in items:
        text = str(raw or "").strip()
        key = text.lower()
        if not text or key in seen:
            continue
        seen.add(key)
        out.append(text)
    return out


def heuristic_plan(text: str) -> Plan:
    # author:AI_orion 没有模型时只做定位，保留原话、版本号和文件名，不用问法词去切项目名
    raw = str(text or "").strip()
    versions = _VERSION_RE.findall(raw)
    names = _FILE_RE.findall(raw)
    return Plan(
        intent="locate",
        queries=_uniq([raw, *versions, *names])[:4],
        site_version=versions[0] if len(versions) == 1 else "",
        page=1,
    )


def _split_values(raw: str) -> list[str]:
    return [part.strip() for part in _LIST_SPLIT.split(str(raw or "")) if part.strip()]


def parse_plan_text(raw: str, fallback: Plan) -> Plan:
    # author:AI_orion 只认固定行。检索式始终保留用户原话，再收模型给出的短词
    original = fallback.queries[0] if fallback.queries else ""
    plan = Plan(
        intent=fallback.intent,
        queries=list(fallback.queries),
        project=fallback.project,
        site_version=fallback.site_version,
        operator=fallback.operator,
        date_from=fallback.date_from,
        date_to=fallback.date_to,
        tags=dict(fallback.tags),
        page=fallback.page,
    )
    extras: list[str] = []
    saw_queries = False
    for line in str(raw or "").splitlines():
        if ":" not in line and "：" not in line:
            continue
        key, val = re.split(r"[:：]", line, maxsplit=1)
        key = key.strip().lower()
        val = val.strip()
        if key == "intent" and val.lower() in {"locate", "enumerate"}:
            plan.intent = val.lower()
        elif key == "project":
            plan.project = val
        elif key in {"version", "site_version"}:
            plan.site_version = val
        elif key == "operator":
            plan.operator = val
        elif key == "date_from":
            plan.date_from = val
        elif key == "date_to":
            plan.date_to = val
        elif key == "tags" and val:
            tags: dict[str, list[str]] = {}
            for chunk in re.split(r"[;；]+", val):
                if "=" not in chunk and "＝" not in chunk:
                    continue
                kind, values = re.split(r"[=＝]", chunk, maxsplit=1)
                picked = _split_values(values)
                if kind.strip() and picked:
                    tags[kind.strip()] = picked
            if tags:
                plan.tags = tags
        elif key in {"queries", "keywords"} and val:
            saw_queries = saw_queries or key == "queries"
            extras.extend(_split_values(val))
    if saw_queries or extras:
        plan.queries = _uniq([original, *extras])[:4]
    return plan


def _vocab_values(raw) -> list[str]:
    items = raw if isinstance(raw, (list, tuple)) else [raw]
    return _uniq([str(item or "").strip() for item in items])[:_MAX_VOCAB]


def _pick_vocab(value: str, pool: list[str]) -> str:
    # author:AI_orion 取值必须落在目录词表里；只有一个包含关系时才收，避免自己造项目名
    text = str(value or "").strip()
    if not text or not pool:
        return ""
    low = text.lower()
    for cand in pool:
        if cand.lower() == low:
            return cand
    near = [cand for cand in pool if low in cand.lower() or cand.lower() in low]
    return near[0] if len(near) == 1 else ""


def fill_slots_from_question(plan: Plan, options: dict | None, text: str) -> Plan:
    # author:AI_orion 模型没填槽位时，只用问句里唯一包含的目录取值，不切问法词
    opts = options or {}
    raw = str(text or "")
    if not plan.project:
        plan.project = _contained_value(raw, _vocab_values(opts.get("项目")))
    if not plan.site_version:
        plan.site_version = _contained_value(raw, _vocab_values(opts.get("现场版本")))
    return plan


def _contained_value(text: str, pool: list[str]) -> str:
    hits = [item for item in pool if item and item in text]
    if not hits:
        return ""
    hits.sort(key=len, reverse=True)
    best = hits[0]
    if any(item not in best for item in hits):
        return ""
    return best


def apply_vocabulary(plan: Plan, options: dict | None) -> Plan:
    opts = options or {}
    if not opts:
        return plan
    projects = _vocab_values(opts.get("项目"))
    if projects:
        plan.project = _pick_vocab(plan.project, projects)
    versions = _vocab_values(opts.get("现场版本"))
    if versions:
        plan.site_version = _pick_vocab(plan.site_version, versions)
    tags = opts.get("tags") if isinstance(opts.get("tags"), dict) else {}
    people = _vocab_values(tags.get("操作人"))
    if people:
        plan.operator = _pick_vocab(plan.operator, people)
    return plan


def vocabulary_block(options: dict | None) -> str:
    opts = options or {}
    lines: list[str] = []
    for name in ("项目", "现场版本"):
        vals = _vocab_values(opts.get(name))
        if vals:
            lines.append(f"- {name}：" + "、".join(vals))
    tags = opts.get("tags") if isinstance(opts.get("tags"), dict) else {}
    for kind, raw in tags.items():
        vals = _vocab_values(raw)
        if not vals:
            continue
        label = "操作人" if str(kind) == "操作人" else f"标签/{kind}"
        lines.append(f"- {label}：" + "、".join(vals))
    if not lines:
        return "（无）"
    return "以下是索引里真实存在的取值，只能从中挑，挑不到就把该项留空：\n" + "\n".join(lines)


def _download_url(name: str) -> str:
    filename = str(name or "").strip()
    if not filename:
        return ""
    return "/api/onsite/images/dl/" + quote(filename, safe="")


def _fields(note: dict) -> dict[str, str]:
    fields: dict[str, str] = {}
    for key in _FIELD_KEYS:
        text = str(note.get(key) or "").strip()
        if text:
            fields[key] = text
    guid = str(note.get("guid") or "").strip()
    if guid:
        fields["guid"] = guid
    tags = note.get("标签") if isinstance(note.get("标签"), dict) else {}
    for kind, vals in tags.items():
        raw = vals if isinstance(vals, list) else [vals]
        text = "、".join(str(item).strip() for item in raw if str(item).strip())
        if text:
            fields[f"标签/{kind}"] = text
    return fields


def group_rows(rows: list[dict]) -> list[dict]:
    # author:AI_orion 同一 guid 合成一个条目，文件清单给卡片下载
    from pucaibot.services.onsite.live import _group_key

    groups: dict[str, list[dict]] = {}
    order: list[str] = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        key = _group_key(row)
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(row)
    entries: list[dict] = []
    for key in order:
        members = groups[key]
        note = members[0].get("note") if isinstance(members[0].get("note"), dict) else {}
        fields = _fields(note)
        files = []
        seen: set[str] = set()
        for member in members:
            name = str(member.get("filename") or "").strip()
            low = name.lower()
            if not name or low in seen:
                continue
            seen.add(low)
            url = str(member.get("download_url") or "").strip() or _download_url(name)
            files.append({"filename": name, "available": True, "download_url": url})
        lines = [f"{name}：{value}" for name, value in fields.items()]
        lines.append(f"镜像清单（共 {len(files)} 个）")
        lines.extend(item["filename"] for item in files[:12])
        entries.append(
            {
                "entry_guid": str(fields.get("guid") or "").strip().lower(),
                "filename": files[0]["filename"] if files else "",
                "kind": "image_note",
                "section": "镜像说明",
                "fields": fields,
                "files": files,
                "images": files,
                "text": "\n".join(lines),
                "score": 0.0,
                "group": key,
            }
        )
    return entries


def _score_entry(entry: dict, terms: list[str]) -> float:
    blob = (entry.get("text") or "").lower()
    names = " ".join(item.get("filename") or "" for item in entry.get("files") or []).lower()
    score = float(entry.get("score") or 0)
    for term in terms:
        low = term.lower()
        if not low:
            continue
        if low in names:
            score += 3
        if low in blob:
            score += 1
    return score


def _payload(entries: list[dict], total: int, *, page: int = 1, pages: int = 1) -> dict:
    returned = len(entries)
    matched = max(int(total or 0), returned)
    nxt = str(page + 1) if pages and page < pages else ""
    return {
        "unit": "entry",
        "count": returned,
        "returned": returned,
        "total_matched": matched,
        "truncated": matched > returned,
        "next_cursor": nxt,
        "page": page,
        "pages": pages,
        "items": entries,
        "entries": entries,
        "docs": [],
    }


def _empty() -> dict:
    return _payload([], 0)


def locate(plan: Plan, fetch) -> dict:
    # author:AI_orion 字面路使用规划给出的检索式，项目和版本按目录取值再查一次
    terms: list[str] = []
    for item in list(plan.queries) + [plan.project, plan.site_version]:
        text = str(item or "").strip()
        if text and text not in terms:
            terms.append(text)
    merged: dict[str, dict] = {}
    totals: list[int] = []

    def take(page: dict) -> None:
        totals.append(int(page.get("total") or 0))
        for row in page.get("images") or page.get("items") or []:
            name = str(row.get("filename") or "").strip().lower()
            if name and name not in merged:
                merged[name] = row

    for term in terms[:4]:
        take(fetch({"q": term, "page": 1, "page_size": _LOCATE_PAGE}) or {})
    fields = {
        "project": plan.project,
        "site_version": plan.site_version,
        "operator": plan.operator,
    }
    if any(fields.values()):
        take(fetch({**fields, "page": 1, "page_size": _LOCATE_PAGE}) or {})
    entries = group_rows(list(merged.values()))
    for entry in entries:
        entry["score"] = _score_entry(entry, terms)
    entries.sort(key=lambda item: item["score"], reverse=True)
    kept = [item for item in entries if item["score"] > 0] or entries
    kept = kept[:_KEEP]
    total = max(totals) if totals else len(entries)
    if len(entries) > total:
        total = len(entries)
    return _payload(kept, total)


def enumerate_entries(plan: Plan, fetch) -> dict:
    # author:AI_orion 条件过滤后按操作时间分页，total 是条目总数
    query: dict = {
        "project": plan.project,
        "site_version": plan.site_version,
        "operator": plan.operator,
        "date_from": plan.date_from,
        "date_to": plan.date_to,
        "page": plan.page or 1,
        "page_size": _PAGE,
    }
    if plan.tags:
        query["tags"] = json.dumps(plan.tags, ensure_ascii=False)
    # author:AI_orion 已经有项目、版本或时间时不再把整句问题当成必须命中的字面词
    if not plan.describe():
        query["q"] = plan.queries[0] if plan.queries else ""
    page = fetch(query) or {}
    # author:AI_orion 现场版本常常写在说明或文件名里，和选项不是逐字相同
    if int(page.get("total") or 0) <= 0 and plan.site_version:
        page = fetch({"q": plan.site_version, "page": plan.page or 1, "page_size": _PAGE}) or {}
    rows = page.get("images") or page.get("items") or []
    return _payload(
        group_rows(rows),
        int(page.get("total") or 0),
        page=int(page.get("page") or 1),
        pages=int(page.get("pages") or 0),
    )


def execute_plan(plan: Plan, fetch) -> tuple[str, dict]:
    if plan.intent == "enumerate":
        payload = enumerate_entries(plan, fetch)
        if int(payload.get("total_matched") or 0) > 0:
            return "list_onsite_entries", payload
    payload = locate(plan, fetch)
    return "search_onsite", payload


def boost_with_vectors(payload: dict, hits: list[dict], terms: list[str]) -> dict:
    # author:AI_orion 向量命中只加分和补漏，不替换目录里的说明
    if not hits:
        return payload
    items = list(payload.get("items") or [])
    names = {str(item.get("filename") or "").lower() for item in items}
    for item in items:
        for one in item.get("files") or []:
            names.add(str(one.get("filename") or "").lower())
    extra_rows = []
    for hit in hits:
        name = str(hit.get("filename") or "").strip()
        low = name.lower()
        if low and low in names:
            for item in items:
                owned = {str(one.get("filename") or "").lower() for one in item.get("files") or []}
                if low in owned or low == str(item.get("filename") or "").lower():
                    item["score"] = float(item.get("score") or 0) + float(hit.get("score") or 1)
            continue
        if not name and not hit.get("text"):
            continue
        extra_rows.append(
            {
                "filename": name,
                "download_url": _download_url(name),
                "note": {"描述": str(hit.get("text") or "")[:500], "guid": hit.get("guid") or ""},
            }
        )
    if extra_rows:
        items.extend(group_rows(extra_rows))
    for item in items:
        item["score"] = _score_entry(item, terms)
    items.sort(key=lambda item: float(item.get("score") or 0), reverse=True)
    kept = items[:_KEEP]
    total = max(int(payload.get("total_matched") or 0), len(items))
    return _payload(kept, total)


def summary_of(name: str, payload: dict, where: str) -> str:
    count = int(payload.get("returned") or 0)
    total = int(payload.get("total_matched") or 0)
    if count <= 0:
        text = "未找到匹配的外场条目"
    elif total > count:
        text = f"匹配 {total} 个条目，本次给出 {count} 个"
    else:
        text = f"找到 {count} 个条目"
    if where and count:
        text += f"（{where}）"
    label = "条件枚举" if name == "list_onsite_entries" else "相关度检索"
    return label + " " + text


def context_of(payload: dict) -> str:
    items = payload.get("items") or []
    if not items:
        return "（无）"
    blocks = []
    total = int(payload.get("total_matched") or len(items))
    if total > len(items):
        blocks.append(f"【覆盖度】共匹配 {total} 个条目，这里给出 {len(items)} 个")
    for item in items:
        blocks.append(str(item.get("text") or ""))
    return "\n\n".join(blocks)[:8000]


def fallback_answer(payload: dict) -> str:
    items = payload.get("items") or []
    if not items:
        return _ABSENCE
    total = int(payload.get("total_matched") or len(items))
    count = len(items)
    if total > count:
        lines = [f"共匹配 {total} 个条目，这里给出 {count} 个。"]
    else:
        lines = [f"找到 {count} 个条目。"]
    for item in items:
        fields = item.get("fields") or {}
        bits = [str(fields.get("guid") or item.get("entry_guid") or "").strip(), str(item.get("filename") or "").strip()]
        proj = str(fields.get("项目") or "").strip()
        ver = str(fields.get("现场版本") or "").strip()
        if proj:
            bits.append(proj)
        if ver:
            bits.append(ver)
        line = " ".join(bit for bit in bits if bit)
        if line:
            lines.append("- " + line)
    return "\n".join(lines)


def cites_hits(answer: str, payload: dict) -> bool:
    # author:AI_orion 正文没点名任何命中条目时，不用模型自己的「没有资料」说法
    low = str(answer or "").lower()
    for item in payload.get("items") or []:
        fields = item.get("fields") or {}
        guid = str(fields.get("guid") or item.get("entry_guid") or "").strip().lower()
        if guid and guid in low:
            return True
        names = [item.get("filename")]
        names.extend(one.get("filename") for one in item.get("files") or [])
        for name in names:
            text = str(name or "").strip().lower()
            if text and text in low:
                return True
    return False


def settle_answer(answer: str, payload: dict) -> str:
    text = str(answer or "").strip()
    if not payload.get("items"):
        return _ABSENCE
    if not text or text.startswith(_ABSENCE) or not cites_hits(text, payload):
        return fallback_answer(payload)
    return text


def _event(kind: str, payload: dict) -> agent_pb2.AgentEvent:
    return agent_pb2.AgentEvent(kind=kind, json=json.dumps(payload, ensure_ascii=False))


def events(body: dict, *, fetch=None, complete=None, vectors=None):
    # author:AI_orion 外场一轮：规划 → 一个检索方法 → 把资料交给作答
    text = str(body.get("text") or body.get("message") or "").strip()
    yield _event("thinking", {"text": "分析问题…"})
    # author:AI_orion 检索计划用规则，避免模型把「有哪些」答成请用户贴说明
    plan = heuristic_plan(text)
    reader = fetch or fetch_page
    options = _catalog_options(reader)
    if complete is not None:
        try:
            drafted = complete(_plan_messages(text, vocabulary_block(options)))
        except Exception:
            _log.warning("onsite plan failed", exc_info=True)
            drafted = ""
    else:
        # author:AI_orion 规划模型超时就按目录继续，避免整轮停在这里
        drafted = _complete(_plan_messages(text, vocabulary_block(options)), timeout=12)
    if drafted:
        plan = parse_plan_text(drafted, plan)
    plan = apply_vocabulary(plan, options)
    plan = fill_slots_from_question(plan, options, text)
    where = plan.describe()
    _log.info("onsite plan intent=%s where=%s queries=%s", plan.intent, where, " | ".join(plan.queries))
    step = "按条件枚举…" if plan.intent == "enumerate" else "多路检索…"
    if where:
        step = step + " " + where
    yield _event("thinking", {"text": step})
    try:
        name, payload = execute_plan(plan, reader)
    except Exception:
        _log.warning("onsite retrieve failed", exc_info=True)
        name, payload = "search_onsite", _empty()
    if name == "search_onsite" and not payload.get("items"):
        found = vectors if vectors is not None else _vector_hits(text)
        payload = boost_with_vectors(payload, found, plan.queries)
    yield _event(
        "tool",
        {
            "ok": True,
            "name": name,
            "summary": summary_of(name, payload, where),
            "data": payload,
        },
    )
    yield _event("thinking", {"text": "正在作答…"})
    answer = ""
    if payload.get("items"):
        if complete is not None:
            try:
                answer = complete(_answer_messages(text, context_of(payload), str(body.get("memory") or "")))
            except Exception:
                _log.warning("onsite answer failed", exc_info=True)
                answer = ""
        else:
            answer = _answer_with_llm(text, context_of(payload), str(body.get("memory") or ""))
    answer = settle_answer(answer, payload)
    yield _event("message", {"answer": answer})
    yield _event("done", {"status": "completed", "message": ""})


def _plan_messages(text: str, vocabulary: str) -> list[dict]:
    # author:AI_orion 规划规则与旧站点 route 一致：按要一批还是要一个答案来定意图，取值从词表挑
    return [
        {
            "role": "system",
            "text": (
                "你只为一次资料检索做查询规划，不要回答用户。"
                "每行一项，用不到的行省略：\n"
                "INTENT: locate 或 enumerate\n"
                "PROJECT: 项目\n"
                "VERSION: 现场版本\n"
                "OPERATOR: 操作人\n"
                "TAGS: 类型=取值; 类型=取值\n"
                "DATE_FROM: YYYY-MM-DD\n"
                "DATE_TO: YYYY-MM-DD\n"
                "KEYWORDS: 关键词 | 关键词\n"
                "QUERIES: 检索查询 | 检索查询\n"
                "enumerate：用户要把满足某个条件的资料穷尽或清点。"
                "即使句里没有「全部」「多少」，只要是把符合条件的都看一遍，也是 enumerate。\n"
                "locate：用户拿一个具体问题要少量最相关的资料。"
                "句里出现「有哪些办法」仍是 locate。提到项目名不等于 enumerate。\n"
                "PROJECT、VERSION、OPERATOR、TAGS 的取值必须从词表里原样挑，挑不到就省略，不要造词。\n"
                "多个条件同时满足，不确定就别写。\n"
                "KEYWORDS 只写文件名、故障现象。不要写「镜像、条目、全部、所有、列表」。"
                "已经放进 PROJECT 或 VERSION 的值不要再写进 KEYWORDS。\n"
                "QUERIES 第一条写用户原问题，其余写更短的关键词，专有名词和版本号原样保留，最多 3 条。"
                "enumerate 且已有 PROJECT 或 VERSION 时，QUERIES 只写原问题。\n"
                "词表：\n"
                + (vocabulary or "（无）")
            ),
        },
        {"role": "user", "text": text},
    ]


def _answer_messages(text: str, context: str, memory: str) -> list[dict]:
    system = _system_prompt(memory)
    user = f"【参考资料】\n{context}\n\n问题：{text}"
    return [{"role": "system", "text": system}, {"role": "user", "text": user}]


def _system_prompt(memory: str) -> str:
    try:
        from pucaibot.common.rpc import channel, dumps, loads
        from pucaibot.pb.prompt.v1 import prompt_pb2, prompt_pb2_grpc

        rendered = loads(
            prompt_pb2_grpc.PromptStub(channel("prompt-server"))
            .Render(
                prompt_pb2.Json(
                    payload=dumps({"agent": "onsite", "now_iso": "", "memory": memory, "tools": "", "filter_text": ""})
                )
            )
            .payload
            or ""
        )
        system = str(rendered.get("system") or "").strip()
        if system:
            return system
    except Exception:
        _log.info("onsite prompt unavailable")
    return (
        "你是 PUC 外场助手。只根据【参考资料】回答，不要编造镜像名、项目、版本或人员。"
        "资料非空时必须作答，并写出 guid 或完整镜像文件名。"
        "出现【覆盖度】时要说明共匹配多少、这里给出多少。"
        "资料为（无）时只回复：" + _ABSENCE
    )


def _plan_with_llm(text: str, fallback: Plan) -> Plan:
    drafted = _complete(_plan_messages(text, "（无）"))
    if not drafted:
        return fallback
    return parse_plan_text(drafted, fallback)


def _answer_with_llm(text: str, context: str, memory: str) -> str:
    return _complete(_answer_messages(text, context, memory))


def _complete(messages: list[dict], timeout: float = 45) -> str:
    try:
        from pucaibot.common.rpc import channel, dumps
        from pucaibot.pb.llm.v1 import llm_pb2, llm_pb2_grpc

        parts: list[str] = []
        for event in llm_pb2_grpc.LlmStub(channel("llm-gateway")).Complete(
            llm_pb2.Json(payload=dumps({"task": "onsite", "messages": messages})),
            timeout=timeout,
        ):
            if event.kind == "delta" and event.text:
                parts.append(event.text)
        return "".join(parts).strip()
    except Exception:
        _log.info("onsite llm unavailable")
        return ""


def _catalog_options(fetch) -> dict:
    try:
        page = fetch({"page": 1, "page_size": 1}) or {}
    except Exception:
        _log.info("onsite vocabulary unavailable", exc_info=True)
        return {}
    options = page.get("options") if isinstance(page, dict) else None
    return options if isinstance(options, dict) else {}


def fetch_page(query: dict) -> dict:
    # author:AI_orion 本机有现网配置就直接读目录；否则问 onsite-server 的列表
    try:
        from pucaibot.services.onsite import live

        if live.available():
            return live.list_page(query)
    except Exception:
        _log.info("onsite local catalog unavailable", exc_info=True)
    try:
        from pucaibot.common.rpc import channel, dumps, loads
        from pucaibot.pb.onsite.v1 import onsite_pb2, onsite_pb2_grpc

        raw = onsite_pb2_grpc.OnsiteStub(channel("onsite-server")).ListImages(
            onsite_pb2.Json(payload=dumps(query))
        )
        data = loads(raw.payload or "")
        return data if isinstance(data, dict) else {}
    except Exception:
        _log.warning("onsite list failed", exc_info=True)
        return {"images": [], "items": [], "total": 0, "page": 1, "pages": 0}


def _vector_hits(text: str) -> list[dict]:
    try:
        from pucaibot.common.rpc import channel, dumps, loads
        from pucaibot.pb.rag.v1 import rag_pb2, rag_pb2_grpc

        found = loads(
            rag_pb2_grpc.RagStub(channel("rag-server"))
            .Search(
                rag_pb2.Json(
                    payload=dumps({"collection": "pucaibot_onsite_images", "query": text, "top_k": 12})
                )
            )
            .payload
            or ""
        )
        items = found.get("items") if isinstance(found, dict) else []
        return items if isinstance(items, list) else []
    except Exception:
        _log.info("onsite vector search unavailable")
        return []
