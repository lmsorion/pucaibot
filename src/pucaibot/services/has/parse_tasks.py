"""author:AI_orion 文档解析任务。提交后立刻返回，进度写在票据里供页面轮询。"""
from __future__ import annotations

import json
import threading
import time
import uuid

import grpc

from pucaibot.common.rpc import dumps, split_status
from pucaibot.common.tickets import get, put
from pucaibot.pb.agent.v1 import agent_pb2

_TTL = 7200
_LIMIT = 30
_RESUME_LIMIT = 3
_LOCK = threading.RLock()
_RUNNING: set[str] = set()


def _task_key(task_id: str) -> str:
    return "kb-parse:" + task_id


def _index_key(user_id: str) -> str:
    return "kb-parse-index:" + user_id


def _active_key() -> str:
    return "kb-parse-active"


def _now() -> int:
    return int(time.time())


def _elapsed(created_at) -> int:
    # author:AI_orion 用服务端时钟算耗时，避免浏览器时钟落后时页面一直显示 00:00
    created = int(created_at or 0)
    if created <= 0:
        return 0
    return max(0, _now() - created)


def _public(row: dict) -> dict:
    view = {
        "id": row.get("id") or "",
        "filename": row.get("filename") or "",
        "kind": row.get("kind") or "purpose",
        "status": row.get("status") or "",
        "stage": row.get("stage") or "",
        "message": row.get("message") or "",
        "purpose": row.get("purpose") or "",
        "truncated": bool(row.get("truncated")),
        "created_at": row.get("created_at") or 0,
        "updated_at": row.get("updated_at") or 0,
        "elapsed_seconds": _elapsed(row.get("created_at")),
        "phase": "",
        "page": 0,
        "pages": 0,
        "started_at": 0,
        "step": row.get("step") or "",
        "steps": _steps(row),
        "failed_step": row.get("failed_step") or "",
        "tag_ids": [str(item) for item in (row.get("tag_ids") or [])],
        "guid": row.get("guid") or "",
        "on_duplicate": row.get("on_duplicate") or "replace",
    }
    return _overlay(view)


def _steps(row: dict) -> dict:
    raw = row.get("steps") if isinstance(row.get("steps"), dict) else {}
    steps = {"parse": "pending", "purpose": "pending", "tags": "pending", "ingest": "pending"}
    for key in steps:
        value = str(raw.get(key) or "")
        if value in steps or value in ("pending", "running", "done", "failed"):
            steps[key] = value if value in ("pending", "running", "done", "failed") else "pending"
    return steps


def _overlay(view: dict) -> dict:
    # author:AI_orion 页进度在另一条票据里，解析和入库切块时合并进来
    if view.get("status") not in ("queued", "running"):
        return view
    step = str(view.get("step") or "")
    key = ""
    if step in ("", "parse"):
        key = str(view.get("id") or "")
    elif step == "ingest":
        key = str(view.get("guid") or "")
    if not key:
        return view
    from pucaibot.common.parse_progress import read

    live = read(key)
    if not live:
        return view
    view["phase"] = str(live.get("phase") or "")
    view["page"] = int(live.get("page") or 0)
    view["pages"] = int(live.get("pages") or 0)
    view["started_at"] = int(live.get("started_at") or 0)
    return view


def _save(row: dict) -> None:
    task_id = str(row.get("id") or "")
    put(_task_key(task_id), row, _TTL)
    status = str(row.get("status") or "")
    if status in ("queued", "running"):
        _mark_active(task_id)
    elif status in ("waiting", "failed", "done"):
        _mark_idle(task_id)


def _load(task_id: str) -> dict | None:
    row = get(_task_key(task_id))
    return row if isinstance(row, dict) else None


def update(task_id: str, **fields) -> None:
    with _LOCK:
        row = _load(task_id)
        if row is None:
            return
        row.update(fields)
        row["updated_at"] = _now()
        _save(row)


def _remember(user_id: str, task_id: str) -> None:
    key = _index_key(user_id)
    with _LOCK:
        current = get(key) or {}
        ids = [str(item) for item in (current.get("ids") or []) if str(item) != task_id]
        ids.insert(0, task_id)
        put(key, {"ids": ids[:_LIMIT]}, _TTL)


def list_tasks(user_id: str) -> list[dict]:
    current = get(_index_key(user_id)) or {}
    items = []
    for task_id in current.get("ids") or []:
        key = str(task_id)
        row = _load(key)
        if row and row.get("status") == "done" and not row.get("cache_released"):
            _release_cache(key)
            row = _load(key) or row
        if row and row.get("user_id") == user_id:
            items.append(_public(row))
    return items


def get_task(user_id: str, task_id: str) -> dict | None:
    row = _load(task_id)
    if row is None or row.get("user_id") != user_id:
        return None
    return _public(row)


def _blank_steps() -> dict:
    return {"parse": "pending", "purpose": "pending", "tags": "pending", "ingest": "pending"}


def _owned(user_id: str, task_id: str) -> dict | None:
    row = _load(task_id)
    if row is None or row.get("user_id") != user_id:
        return None
    return row


def start_parse(user: dict, filename: str, blob: bytes) -> dict:
    # author:AI_orion 拖入文件只启动解析。用途、标签、入库等解析完成后再做
    task_id = uuid.uuid4().hex
    session_id = uuid.uuid4().hex
    user_id = str(user.get("id") or "")
    now = _now()
    steps = _blank_steps()
    steps["parse"] = "running"
    row = {
        "id": task_id,
        "user_id": user_id,
        "filename": filename,
        "kind": "doc",
        "status": "queued",
        "stage": "解析文档",
        "step": "parse",
        "steps": steps,
        "failed_step": "",
        "message": "",
        "purpose": "",
        "truncated": False,
        "sample": "",
        "tag_ids": [],
        "guid": "",
        "on_duplicate": "replace",
        "session_id": session_id,
        "created_at": now,
        "updated_at": now,
    }
    from pucaibot.common.parse_hold import put_source

    put_source(task_id, user_id, filename, blob)
    _save(row)
    _remember(user_id, task_id)
    _admit_cache(user_id, task_id)
    _spawn(task_id, _run_parse, (task_id, user, session_id, filename))
    return _public(row)


def delete_task(user_id: str, task_id: str) -> bool:
    from pucaibot.common.tickets import delete

    row = _owned(user_id, task_id)
    if row is None:
        return False
    from pucaibot.common.parse_cache import drop_doc

    drop_doc(task_id)
    _mark_idle(task_id)
    delete(_task_key(task_id))
    delete("kb-parse-text:" + task_id)
    delete("kb-parse-live:" + task_id)
    session_id = str(row.get("session_id") or "")
    if session_id:
        delete("agent:file:" + session_id)
    key = _index_key(user_id)
    with _LOCK:
        current = get(key) or {}
        ids = [str(item) for item in (current.get("ids") or []) if str(item) != task_id]
        put(key, {"ids": ids}, _TTL)
    return True


def save_tags(user_id: str, task_id: str, tag_ids: list) -> dict:
    row = _require_waiting(user_id, task_id)
    _same_failure(row, "tags")
    if _steps(row).get("parse") != "done":
        raise RuntimeError("文档还没解析完")
    ids = []
    for item in tag_ids or []:
        text = str(item).strip()
        if text and text not in ids:
            ids.append(text)
    steps = _steps(row)
    steps["tags"] = "done"
    _reopen_later(steps, "tags")
    update(task_id, tag_ids=ids, steps=steps, status="waiting", step="tags", failed_step="", message="", stage="标签已保存")
    found = get_task(user_id, task_id)
    if found is None:
        raise RuntimeError("任务不存在")
    return found


def start_purpose_step(user: dict, task_id: str) -> dict:
    row = _require_waiting(str(user.get("id") or ""), task_id)
    _same_failure(row, "purpose")
    if _steps(row).get("parse") != "done":
        raise RuntimeError("文档还没解析完")
    if not str(row.get("sample") or "").strip():
        raise RuntimeError("没有可用正文，请继续解析")
    steps = _steps(row)
    steps["purpose"] = "running"
    _reopen_later(steps, "purpose")
    update(task_id, status="running", step="purpose", steps=steps, failed_step="", message="", stage="AI解析用途")
    _spawn(task_id, _run_purpose, (task_id, user, row))
    found = get_task(str(user.get("id") or ""), task_id)
    return found or _public(row)


def start_ingest(user: dict, task_id: str, token: str, on_duplicate: str = "replace", purpose: str = "") -> dict:
    user_id = str(user.get("id") or "")
    row = _require_waiting(user_id, task_id)
    _same_failure(row, "ingest")
    if _steps(row).get("parse") != "done":
        raise RuntimeError("文档还没解析完")
    typed = str(purpose or "").strip()
    if typed:
        update(task_id, purpose=typed[:300])
        row = _load(task_id) or row
    purpose = str(row.get("purpose") or "").strip()
    if not purpose or len(purpose) > 300:
        _fail(task_id, "ingest", "用途需要 1 到 300 字，请先生成或填写用途")
        found = get_task(user_id, task_id)
        if found is None:
            raise RuntimeError("任务不存在")
        return found
    policy = on_duplicate if on_duplicate in ("replace", "reject", "keep") else "replace"
    steps = _steps(row)
    steps["ingest"] = "running"
    update(
        task_id,
        status="running",
        step="ingest",
        steps=steps,
        failed_step="",
        message="",
        stage="切块入库",
        on_duplicate=policy,
    )
    _spawn(task_id, _run_ingest, (task_id, user, token, policy))
    found = get_task(user_id, task_id)
    return found or _public(row)


def continue_task(user: dict, task_id: str, token: str, purpose: str = "") -> dict:
    user_id = str(user.get("id") or "")
    row = _owned(user_id, task_id)
    if row is None:
        raise RuntimeError("任务不存在")
    if row.get("status") == "running":
        raise RuntimeError("这一步还在进行")
    failed = str(row.get("failed_step") or "")
    if row.get("status") != "failed" or failed not in ("parse", "purpose", "tags", "ingest"):
        raise RuntimeError("当前没有失败的步骤")
    if failed == "parse":
        steps = _steps(row)
        steps["parse"] = "running"
        update(task_id, status="running", step="parse", steps=steps, failed_step="", message="", stage="解析文档", resume_count=0)
        _admit_cache(user_id, task_id)
        _spawn(task_id, _run_parse, (task_id, user, str(row.get("session_id") or ""), str(row.get("filename") or "")))
    elif failed == "purpose":
        return start_purpose_step(user, task_id)
    elif failed == "tags":
        return save_tags(user_id, task_id, row.get("tag_ids") or [])
    else:
        return start_ingest(user, task_id, token, str(row.get("on_duplicate") or "replace"), purpose)
    found = get_task(user_id, task_id)
    if found is None:
        raise RuntimeError("任务不存在")
    return found


def _same_failure(row: dict, step: str) -> None:
    if row.get("status") != "failed":
        return
    failed = str(row.get("failed_step") or "")
    if failed in ("", step):
        return
    order = ("parse", "purpose", "tags", "ingest")
    # author:AI_orion 后面的步骤失败后，允许回到前面改用途或标签
    if failed in order and step in order and order.index(step) < order.index(failed):
        return
    raise RuntimeError("请先继续或删除失败的步骤")


def _reopen_later(steps: dict, step: str) -> None:
    # author:AI_orion 重新设置前面的步骤时，清掉后面的失败状态
    order = ("parse", "purpose", "tags", "ingest")
    if step not in order:
        return
    for name in order[order.index(step) + 1 :]:
        if steps.get(name) == "failed":
            steps[name] = "pending"


def _require_waiting(user_id: str, task_id: str) -> dict:
    row = _owned(user_id, task_id)
    if row is None:
        raise RuntimeError("任务不存在")
    if row.get("status") == "running":
        raise RuntimeError("上一步还在进行")
    if row.get("status") == "done":
        raise RuntimeError("任务已经完成")
    return row


def _admit_cache(user_id: str, task_id: str) -> None:
    from pucaibot.common.parse_cache import admit

    def still_running(item: str) -> bool:
        row = _load(item)
        return bool(row and row.get("status") == "running" and item != task_id)

    admit(user_id, task_id, still_running)


def _spawn(task_id: str, target, args: tuple) -> None:
    with _LOCK:
        if task_id in _RUNNING:
            return
        _RUNNING.add(task_id)

    def wrapped() -> None:
        try:
            target(*args)
        finally:
            with _LOCK:
                _RUNNING.discard(task_id)

    threading.Thread(target=wrapped, name="kb-parse-" + task_id[:8], daemon=True).start()


def _mark_active(task_id: str) -> None:
    if not task_id:
        return
    with _LOCK:
        current = get(_active_key()) or {}
        ids = [str(item) for item in (current.get("ids") or []) if str(item) != task_id]
        ids.insert(0, task_id)
        put(_active_key(), {"ids": ids[:100]}, _TTL)


def _mark_idle(task_id: str) -> None:
    if not task_id:
        return
    with _LOCK:
        current = get(_active_key()) or {}
        ids = [str(item) for item in (current.get("ids") or []) if str(item) != task_id]
        put(_active_key(), {"ids": ids}, _TTL)


def _can_resume(message: str) -> bool:
    # author:AI_orion 解析进程被重启或连接断开时，已完成的页还在，可以接着做
    text = (message or "").lower()
    for item in ("socket closed", "connection reset", "stream removed", "unavailable", "timed out", "timeout", "断开"):
        if item in text:
            return True
    return False


def resume_interrupted() -> int:
    # author:AI_orion 本进程起来时，把重启前还在进行的任务拉起来。已入库的页不会重做
    import logging

    started = 0
    active = set(_listed_active())
    for task_id in _candidate_ids():
        row = _load(task_id)
        if not row or str(row.get("status") or "") not in ("queued", "running"):
            if task_id in active:
                _mark_idle(task_id)
            continue
        if _resume_row(row):
            started += 1
    if started:
        logging.getLogger("pucaibot.has").info("resumed parse tasks count=%s", started)
    return started


def _resume_row(row: dict) -> bool:
    task_id = str(row.get("id") or "")
    step = str(row.get("step") or "parse")
    user = {"id": str(row.get("user_id") or "")}
    if step in ("", "parse"):
        _spawn(task_id, _run_parse, (task_id, user, str(row.get("session_id") or ""), str(row.get("filename") or "")))
        return True
    if step == "purpose":
        _spawn(task_id, _run_purpose, (task_id, user, row))
        return True
    if step == "ingest" and str(row.get("guid") or ""):
        _spawn(task_id, _resume_ingest_wait, (task_id, user))
        return True
    if step == "ingest":
        _fail(task_id, "ingest", "入库被中断，点继续")
    return False


def _listed_active() -> list[str]:
    current = get(_active_key()) or {}
    return [str(item) for item in (current.get("ids") or []) if str(item)]


def _candidate_ids() -> list[str]:
    found: list[str] = []
    seen: set[str] = set()

    def add(task_id: str) -> None:
        if task_id and task_id not in seen:
            seen.add(task_id)
            found.append(task_id)

    for task_id in _listed_active():
        add(task_id)
    from pucaibot.common import tickets

    client = tickets._redis()
    if client is not None:
        try:
            for key in client.scan_iter(match="kb-parse:*", count=200):
                add(_id_from_task_key(str(key)))
        except Exception:
            return found
        return found
    with tickets._LOCK:
        keys = list(tickets._MEMORY)
    for key in keys:
        add(_id_from_task_key(key))
    return found


def _id_from_task_key(key: str) -> str:
    prefix = "kb-parse:"
    if not key.startswith(prefix):
        return ""
    task_id = key[len(prefix) :]
    if not task_id or ":" in task_id:
        return ""
    return task_id


def _fail(task_id: str, step: str, message: str) -> None:
    row = _load(task_id)
    if row is None:
        return
    steps = _steps(row)
    if step in steps:
        steps[step] = "failed"
    update(
        task_id,
        status="failed",
        step=step,
        steps=steps,
        failed_step=step,
        stage="失败",
        message=(message or "失败")[:300],
    )


def _run_parse(task_id: str, user: dict, session_id: str, filename: str) -> None:
    row = _load(task_id)
    if row is None:
        return
    steps = _steps(row)
    steps["parse"] = "running"
    update(task_id, status="running", step="parse", steps=steps, stage="解析文档", failed_step="", message="")
    while True:
        try:
            parsed = _parse_remote(session_id, filename, task_id)
            break
        except Exception as exc:
            message = str(exc) or "解析失败"
            used = int((_load(task_id) or {}).get("resume_count") or 0)
            if not _can_resume(message) or used >= _RESUME_LIMIT:
                _fail(task_id, "parse", message)
                return
            update(task_id, resume_count=used + 1, status="running", stage="解析中断，接着做", message="")
            time.sleep(2)
    sample = str(parsed.get("sample") or "").strip()
    if not sample:
        _fail(task_id, "parse", "未能从文档中提取到可用文本")
        return
    text = str(parsed.get("text") or sample)
    put("kb-parse-text:" + task_id, {"text": text}, _TTL)
    steps = _steps(_load(task_id) or {})
    steps["parse"] = "done"
    update(
        task_id,
        status="waiting",
        step="parse",
        steps=steps,
        failed_step="",
        stage="解析完成",
        message="",
        sample=sample,
        truncated=bool(parsed.get("truncated")),
        source_chars=int(parsed.get("source_chars") or 0),
        used_chars=int(parsed.get("used_chars") or 0),
        resume_count=0,
    )


def _run_purpose(task_id: str, user: dict, row: dict) -> None:
    if _load(task_id) is None:
        return
    try:
        purpose, truncated = _drive(
            user,
            str(row.get("session_id") or ""),
            str(row.get("filename") or ""),
            task_id,
            str(row.get("sample") or ""),
            bool(row.get("truncated")),
        )
    except Exception as exc:
        _fail(task_id, "purpose", str(exc) or "生成用途失败")
        return
    if not purpose:
        _fail(task_id, "purpose", "没有生成用途")
        return
    current = _load(task_id) or {}
    steps = _steps(current)
    steps["purpose"] = "done"
    update(
        task_id,
        status="waiting",
        step="purpose",
        steps=steps,
        failed_step="",
        stage="用途已生成",
        message="",
        purpose=purpose,
        truncated=truncated,
    )


def _run_ingest(task_id: str, user: dict, token: str, policy: str) -> None:
    row = _load(task_id)
    if row is None:
        return
    try:
        guid = _ingest_remote(user, row, token, policy)
    except Exception as exc:
        _fail(task_id, "ingest", str(exc) or "入库失败")
        return
    update(task_id, guid=guid, stage="切块入库", message="")
    user_id = str(user.get("id") or "")
    try:
        final = _wait_ingest(user, guid)
    except Exception as exc:
        _fail(task_id, "ingest", str(exc) or "入库失败")
        return
    if _load(task_id) is None:
        return
    if final.get("status") == "failed":
        _fail(task_id, "ingest", str(final.get("message") or "入库失败"))
        return
    steps = _steps(_load(task_id) or {})
    steps["ingest"] = "done"
    update(task_id, status="done", step="ingest", steps=steps, failed_step="", stage="已入库", message="", guid=guid)
    _release_cache(task_id)
    get_task(user_id, task_id)


def _resume_ingest_wait(task_id: str, user: dict) -> None:
    row = _load(task_id)
    if row is None:
        return
    guid = str(row.get("guid") or "")
    try:
        final = _wait_ingest(user, guid)
    except Exception as exc:
        _fail(task_id, "ingest", str(exc) or "入库失败")
        return
    if _load(task_id) is None:
        return
    if final.get("status") == "failed":
        _fail(task_id, "ingest", str(final.get("message") or "入库失败"))
        return
    steps = _steps(_load(task_id) or {})
    steps["ingest"] = "done"
    update(task_id, status="done", step="ingest", steps=steps, failed_step="", stage="已入库", message="", guid=guid)
    _release_cache(task_id)


def _release_cache(task_id: str) -> None:
    # author:AI_orion 任务完成后只留任务记录，页缓存和原文从数据库、FTP 清掉
    import logging

    from pucaibot.common.parse_cache import drop_doc
    from pucaibot.common.tickets import delete

    try:
        drop_doc(task_id)
    except Exception:
        logging.getLogger("pucaibot.has").exception("drop parse cache failed task=%s", task_id)
        return
    delete("kb-parse-text:" + task_id)
    delete("kb-parse-live:" + task_id)
    update(task_id, cache_released=True)


def _parse_remote(session_id: str, filename: str, task_id: str) -> dict:
    import urllib.error
    import urllib.request

    from pucaibot.common.config import addr, env

    raw = addr("rag-server")
    host = raw.rsplit(":", 1)[0] if ":" in raw else raw
    port = env("RAG_HTTP_PORT", "8083") or "8083"
    data = json.dumps({
        "session_id": session_id,
        "filename": filename,
        "task_id": task_id,
    }, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        f"http://{host}:{port}/preprocess/sample",
        data=data,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=900) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw_body = exc.read().decode("utf-8", "replace")
        message = raw_body
        try:
            parsed = json.loads(raw_body)
            message = str(parsed.get("message") or raw_body)
        except json.JSONDecodeError:
            pass
        raise RuntimeError(message or "解析失败") from exc
    except Exception as exc:
        raise RuntimeError("解析失败: " + exc.__class__.__name__) from exc
    if not isinstance(payload, dict):
        raise RuntimeError("解析失败")
    return payload


def _ingest_text(text: str) -> str:
    # author:AI_orion 正文超过 40 万字就不放进入库报文。报文上限 4MB，超长时改为用原文件切块
    if len(text) > 400000:
        return ""
    return text


def _ingest_remote(user: dict, row: dict, token: str, policy: str) -> str:
    import urllib.request

    from pucaibot.pb.knowledge.v1 import knowledge_pb2
    from pucaibot.services.has.clients import _call, knowledge

    from pucaibot.common.parse_hold import get_source

    loaded = get_source(str(row.get("id") or ""))
    if not loaded:
        raise RuntimeError("原始文件已过期，请重新拖入")
    _filename, blob = loaded
    text_row = get("kb-parse-text:" + str(row.get("id") or "")) or {}
    guid = uuid.uuid4().hex
    body = {
        "guid": guid,
        "filename": row.get("filename") or "",
        "kind": "document",
        "purpose_prompt": row.get("purpose") or "",
        "on_duplicate": policy,
        "tag_ids": row.get("tag_ids") or [],
        "parsed_text": _ingest_text(str(text_row.get("text") or "")),
        "task_id": str(row.get("id") or ""),
    }
    try:
        _call(knowledge().PrepareUpload, knowledge_pb2.Json(payload=json.dumps(body, ensure_ascii=False)), user)
    except Exception as exc:
        detail = getattr(exc, "detail", None)
        message = detail
        if isinstance(detail, dict):
            message = str((detail.get("error") or {}).get("message") or detail)
        raise RuntimeError(str(message or exc)) from exc
    if not token:
        raise RuntimeError("登录已失效，请刷新页面后继续")
    request = urllib.request.Request(
        "http://frs:8082/uploads",
        data=blob,
        method="PUT",
        headers={
            "Authorization": "Bearer " + token,
            "X-Pucaibot-Guid": guid,
            "Content-Type": "application/octet-stream",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=900) as response:
            response.read()
    except Exception as exc:
        raise RuntimeError("文件提交失败: " + exc.__class__.__name__) from exc
    return guid


def _wait_ingest(user: dict, guid: str) -> dict:
    from pucaibot.pb.knowledge.v1 import knowledge_pb2
    from pucaibot.services.has.clients import _call, knowledge

    for _ in range(450):
        time.sleep(2)
        raw = _call(knowledge().UploadStatus, knowledge_pb2.Json(payload=json.dumps({"guid": guid})), user)
        body = json.loads(raw.payload or "{}")
        status = str(body.get("status") or "")
        if status in ("done", "failed"):
            return body
    raise RuntimeError("入库等待超时")


def _drive(user: dict, session_id: str, filename: str, task_id: str, sample: str = "", truncated: bool = False) -> tuple[str, bool]:
    from pucaibot.services.has.clients import _md, agent

    stream = agent().Run(
        agent_pb2.Json(payload=dumps({
            "agent_type": "knowledge.purpose",
            "session_id": session_id,
            "filename": filename,
            "task_id": task_id,
            "sample": sample,
            "truncated": truncated,
        })),
        metadata=_md(user),
    )
    purpose = ""
    used_truncated = truncated
    try:
        for event in stream:
            if event.kind == "stage":
                body = json.loads(event.json or "{}")
                stage = str(body.get("stage") or "").strip()
                if stage:
                    update(task_id, status="running", stage=stage)
            elif event.kind == "delta":
                body = json.loads(event.json or "{}")
                if body.get("text"):
                    purpose = str(body.get("text") or "")
            elif event.kind == "done":
                body = json.loads(event.json or "{}")
                purpose = str(body.get("purpose_prompt") or purpose)
                used_truncated = bool(body.get("truncated"))
            elif event.kind == "error":
                body = json.loads(event.json or "{}")
                raise RuntimeError(str(body.get("message") or "解析失败"))
    except grpc.RpcError as exc:
        _name, message = split_status(exc.details() or "")
        raise RuntimeError(message or "解析失败") from exc
    return purpose, used_truncated
