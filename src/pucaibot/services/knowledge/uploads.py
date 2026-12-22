"""author:AI_orion 知识文档和工具包先申请票据，文件字节由 frs 写入 FTP，完成后再入库。"""
from __future__ import annotations

import hashlib
import json
import re
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path

from pucaibot.common.dc import publish
from pucaibot.common.errors import conflict, invalid, missing
from pucaibot.common.tickets import get, put
from pucaibot.services.frs import client as frs
from pucaibot.services.knowledge import live

_TTL = 1800
_BAD = re.compile(r'[<>:"|?*\\/\x00-\x1f]')
_MULTI = re.compile(r"_+")


def _guid(body: dict) -> str:
    guid = str(body.get("guid") or "").strip()
    if not guid or len(guid) > 80 or any(ch in guid for ch in "/\\"):
        raise invalid("缺少消息编号")
    return guid


def _filename(value: str) -> str:
    name = Path(str(value or "").replace("\\", "/")).name.strip()
    if not name or name in {".", ".."} or ".." in name:
        raise invalid("文件名不合法")
    return name


def _folder(filename: str, purpose: str, doc_id: str) -> str:
    stem = Path(filename).stem.strip()
    label = _BAD.sub("_", stem).replace(" ", "_").strip(" ._")
    label = _MULTI.sub("_", label)
    if len(label) > 60:
        label = label[:60].rstrip(" ._")
    if not label:
        label = "doc"
    short = re.sub(r"[^0-9a-fA-F]", "", doc_id)[:8].lower() or "00000000"
    return f"{label}__{short}"


def _kind(value: str) -> str:
    kind = str(value or "document").strip()
    if kind not in {"document", "tool_package"}:
        raise invalid("类型不正确")
    return kind


def _aliases(value) -> list[str]:
    if isinstance(value, str):
        parts = [part.strip() for part in value.replace("，", ",").split(",")]
    elif isinstance(value, list):
        parts = [str(part).strip() for part in value]
    else:
        parts = []
    return [part for part in parts if part]


def _find(filename: str, kind: str) -> dict | None:
    if not live.available():
        return None
    rows = live._rows(
        """
        SELECT id,
               COALESCE(meta_json->>'ftp_dir', '') AS ftp_dir,
               COALESCE(meta_json->'sim_tool_ids', '[]'::jsonb) AS sim_tool_ids,
               COALESCE(meta_json->>'uploaded_by_id', '') AS uploaded_by_id,
               COALESCE(meta_json->>'audited', '') AS audited
        FROM puc_aibot.docs
        WHERE lower(filename) = lower(%s)
          AND lower(coalesce(nullif(meta_json->>'kind', ''), 'document')) = %s
        ORDER BY uploaded_at DESC
        LIMIT 1
        """,
        (filename, kind),
    )
    return rows[0] if rows else None


def _sim_ids(existing: dict | None) -> list:
    raw = (existing or {}).get("sim_tool_ids") or []
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError:
            return []
    return [str(item) for item in raw] if isinstance(raw, list) else []


def _doc_row(doc_id: str) -> dict:
    key = str(doc_id or "").strip()
    if not key or len(key) > 80 or any(ch in key for ch in "/\\"):
        raise invalid("文档编号不合法")
    if live.available():
        return live._doc(key)
    from pucaibot.common.dc import exec_op

    row = exec_op("knowledge.documents.get", {"id": key})
    if not row:
        raise missing("文件不存在")
    return row


def _ftp_key(row: dict) -> tuple[str, str]:
    filename = Path(str(row.get("filename") or "")).name
    if not filename or filename in {".", ".."}:
        raise invalid("文件名不合法")
    file_path = str(row.get("file_path") or "").replace("\\", "/").strip().lstrip("/")
    folder = str(row.get("ftp_dir") or "").replace("\\", "/").strip().strip("/")
    key = file_path or (f"{folder}/{filename}" if folder else "")
    parts = [part for part in key.split("/") if part and part not in {".", ".."}]
    if not parts:
        raise missing("文件不在共享存储")
    return "/".join(parts), filename


def _row_kind(row: dict, doc_id: str) -> str:
    kind = str(row.get("kind") or "").strip().lower()
    if kind:
        return kind
    if live.available():
        rows = live._rows(
            "SELECT COALESCE(NULLIF(meta_json->>'kind', ''), 'document') AS kind FROM puc_aibot.docs WHERE id = %s",
            (doc_id,),
        )
        if rows:
            return str(rows[0].get("kind") or "document")
    return "document"


def prepare_download(user: dict, body: dict, *, owner: str = "knowledge-server") -> dict:
    # author:AI_orion HTML 资源包在知识服务生成，再交给 frs 发下载票据，文件字节不经过入口。
    guid = _guid(body)
    doc_id = str(body.get("doc_id") or body.get("id") or "")
    row = _doc_row(doc_id)
    kind = _row_kind(row, str(row.get("id") or doc_id))
    if owner == "toolpackage-server" and kind != "tool_package":
        raise invalid("这不是工具包")
    if owner == "knowledge-server" and kind == "tool_package":
        raise invalid("工具包请使用工具包服务")
    ftp_key, filename = _ftp_key(row)
    package = None
    if owner == "knowledge-server" and live.available() and live._source_is_html(row):
        blob, package_name = live.download_package(str(row.get("id") or doc_id))
        if package_name.lower().endswith(".zip"):
            package = blob
            filename = _filename(package_name)
    if package is None:
        ticket = frs.prepare_download(user.get("id") or "", guid, ftp_key, filename)
    else:
        # author:AI_orion 相同内容复用同一 FTP 路径，避免每次下载都留下一个随机资源包。
        digest = hashlib.sha256(package).hexdigest()
        folder = ftp_key.rsplit("/", 1)[0] + "/" if "/" in ftp_key else ""
        package_key = f"{folder}downloads/{digest}/{filename}"
        with tempfile.TemporaryDirectory(prefix="pucaibot-knowledge-download-") as temp:
            path = Path(temp) / filename
            path.write_bytes(package)
            ticket = frs.stage_file(user.get("id") or "", guid, filename, package_key, path)
    return {"ok": True, "file_id": ticket.get("file_id") or "", "filename": ticket.get("filename") or filename, "guid": guid}


def prepare_upload(user: dict, body: dict, *, owner: str = "knowledge-server") -> dict:
    guid = _guid(body)
    filename = _filename(body.get("filename"))
    kind = "tool_package" if owner == "toolpackage-server" else _kind(body.get("kind"))
    if owner == "knowledge-server" and kind == "tool_package":
        raise invalid("工具包请使用工具包服务")
    purpose = str(body.get("purpose_prompt") or "").strip()
    if not purpose or len(purpose) > 300:
        raise invalid("用途提示词需要 1 到 300 字")
    aliases = _aliases(body.get("aliases"))
    if kind == "tool_package" and not aliases:
        raise invalid("请填写常用称呼（至少一个）")
    policy = str(body.get("on_duplicate") or "replace")
    if policy not in {"replace", "reject", "keep"}:
        raise invalid("重名策略不正确")
    existing = _find(filename, kind)
    if existing and policy == "reject":
        raise conflict("已存在同名文件，请先删除或改为覆盖")
    replaced = bool(existing) and policy == "replace"
    if replaced and (
        not user.get("id") or existing.get("uploaded_by_id") != user["id"]
        or str(existing.get("audited") or "").lower() in {"true", "1", "t"}
    ):
        from pucaibot.services.authorization import catalog

        catalog.require_permission(user, catalog.KNOWLEDGE_DOCUMENTS_DELETE)
    doc_id = str(existing["id"]) if replaced else uuid.uuid4().hex
    prefix = "tools" if kind == "tool_package" else "knowledge"
    ftp_dir = str(existing.get("ftp_dir") or "").strip() if replaced else ""
    if not ftp_dir:
        ftp_dir = f"{prefix}/{_folder(filename, purpose, doc_id)}"
    ftp_key = f"{ftp_dir}/{filename}"
    payload = {
        "doc_id": doc_id,
        "filename": filename,
        "kind": kind,
        "format": Path(filename).suffix.lower().lstrip("."),
        "purpose_prompt": purpose,
        "aliases": aliases,
        "on_duplicate": policy,
        "replaced": replaced,
        "ftp_dir": ftp_dir,
        "sim_tool_ids": _sim_ids(existing) if replaced else [],
        "tag_ids": [str(item) for item in (body.get("tag_ids") or []) if str(item).strip()],
        "parsed_text": _parsed_text(body.get("parsed_text")),
        "task_id": str(body.get("task_id") or "").strip(),
        "uploaded_by_id": user.get("id") or "",
        "uploaded_by_username": user.get("username") or "",
        "uploaded_by_display_name": user.get("display_name") or user.get("username") or "",
    }
    if live.available() and kind == "document":
        # author:AI_orion 关系先入库：业务文档和标签，再让 AI 层记下索引。原文可以还没到 FTP
        _stage_document(payload, ftp_key)
    put(
        "frs:up:" + guid,
        {
            "user_id": user.get("id") or "",
            "service": owner,
            "filename": filename,
            "ftp_key": ftp_key,
            "payload": payload,
            "status": "pending",
        },
        _TTL,
    )
    frs.allow_upload(guid)
    return {"ok": True, "guid": guid, "filename": filename, "replaced": replaced}


def upload_status(user: dict, guid: str) -> dict:
    row = get("frs:up:" + guid)
    if not row or row.get("user_id") != (user.get("id") or ""):
        raise missing("上传申请不存在或已过期")
    status = row.get("status") or ""
    body = {
        "ok": True,
        "guid": guid,
        "status": status,
        "filename": row.get("filename") or "",
        "message": row.get("message") or "",
        "phase": "",
        "page": 0,
        "pages": 0,
        "started_at": 0,
    }
    if status not in ("done", "failed"):
        from pucaibot.common.parse_progress import read

        live = read(guid)
        body["phase"] = str(live.get("phase") or "")
        body["page"] = int(live.get("page") or 0)
        body["pages"] = int(live.get("pages") or 0)
        body["started_at"] = int(live.get("started_at") or 0)
    return body


def _payload(row: dict) -> dict:
    payload = row.get("payload")
    return payload if isinstance(payload, dict) else {}


def _document_pipeline(row: dict) -> bool:
    return live.available() and str(_payload(row).get("kind") or "document") == "document"


def _ensure_tags(raw) -> None:
    ids = live.tag_ids_of(raw or [])
    if not ids:
        return
    found = live._rows("SELECT id FROM puc_aibot.kb_tags WHERE id = ANY(%s)", (ids,))
    if len(found) != len(ids):
        raise invalid("标签不存在")


def _write_live(payload: dict, file_path: str, status: str, row: dict | None = None) -> None:
    filename = str(payload.get("filename") or (row or {}).get("filename") or "")
    kind = payload.get("kind") or "document"
    meta = {
        "kind": kind,
        "purpose_prompt": payload.get("purpose_prompt") or "",
        "aliases": payload.get("aliases") or [],
        "ftp_dir": str(payload.get("ftp_dir") or ""),
        "uploaded_by_id": payload.get("uploaded_by_id") or (row or {}).get("user_id") or "",
        "uploaded_by_username": payload.get("uploaded_by_username") or "",
        "uploaded_by_display_name": payload.get("uploaded_by_display_name") or "",
        "sim_tool_ids": payload.get("sim_tool_ids") or [],
        "tag_ids": payload.get("tag_ids") or [],
        "chunk_count": 1 if kind == "tool_package" else 0,
        "audited": False,
        "has_html_preview": False,
        "error": "",
    }
    live.execute(
        """
        INSERT INTO puc_aibot.docs (id, filename, format, status, uploaded_at, file_path, meta_json)
        VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb)
        ON CONFLICT (id) DO UPDATE SET
          filename = EXCLUDED.filename,
          format = EXCLUDED.format,
          status = EXCLUDED.status,
          uploaded_at = EXCLUDED.uploaded_at,
          file_path = EXCLUDED.file_path,
          meta_json = EXCLUDED.meta_json
        """,
        (
            str(payload.get("doc_id") or ""),
            filename,
            str(payload.get("format") or ""),
            status,
            datetime.now(timezone.utc),
            file_path,
            json.dumps(meta, ensure_ascii=False),
        ),
    )
    # author:AI_orion 列表标签来自 kb_doc_tags。覆盖时按本次勾选重写，没勾选就清空
    live.set_doc_tags(str(payload.get("doc_id") or ""), payload.get("tag_ids") or [])


def _stage_document(payload: dict, file_path: str) -> None:
    _ensure_tags(payload.get("tag_ids") or [])
    _write_live(payload, file_path, "processing")
    try:
        _rag({
            "action": "open",
            "doc_id": payload.get("doc_id") or "",
            "filename": payload.get("filename") or "",
            "purpose": payload.get("purpose_prompt") or "",
        })
    except Exception as exc:
        try:
            live.finish_ingest(str(payload.get("doc_id") or ""), "failed", str(exc)[:300], 0)
        except Exception:
            pass
        _fail_index(str(payload.get("doc_id") or ""), str(exc)[:300])
        raise


def _rag(body: dict) -> dict:
    import grpc

    from pucaibot.common.errors import bad_gateway
    from pucaibot.common.rpc import channel, dumps, loads, split_status
    from pucaibot.pb.rag.v1 import rag_pb2, rag_pb2_grpc

    timeout = 120 if body.get("action") == "start" else 5
    try:
        raw = rag_pb2_grpc.RagStub(channel("rag-server")).Index(
            rag_pb2.Json(payload=dumps(body)),
            timeout=timeout,
        )
    except grpc.RpcError as exc:
        _name, message = split_status(exc.details() or "")
        raise bad_gateway(message or "索引服务不可用") from exc
    return loads(raw.payload or "")


def _fail_index(doc_id: str, message: str) -> None:
    if not doc_id:
        return
    try:
        _rag({"action": "fail", "doc_id": doc_id, "message": message})
    except Exception:
        return


def _parsed_text(value) -> str:
    # author:AI_orion 已经解析过的正文随票据带走，切块时不必再跑一遍 OCR
    text = str(value or "").strip()
    if len(text) > 400000:
        return ""
    return text


def _dispatch(guid: str, row: dict) -> None:
    payload = _payload(row)
    message = {
        "action": "start",
        "doc_id": payload.get("doc_id") or "",
        "filename": payload.get("filename") or row.get("filename") or "",
        "purpose": payload.get("purpose_prompt") or "",
        "guid": guid,
        "user_id": row.get("user_id") or "",
    }
    text = _parsed_text(payload.get("parsed_text"))
    if text:
        message["text"] = text
    task_id = str(payload.get("task_id") or "").strip()
    if task_id:
        message["task_id"] = task_id
    _rag(message)


def _save(row: dict) -> None:
    payload = _payload(row)
    doc_id = str(payload.get("doc_id") or "")
    filename = str(payload.get("filename") or row.get("filename") or "")
    ftp_dir = str(payload.get("ftp_dir") or "")
    file_path = str(row.get("ftp_key") or f"{ftp_dir}/{filename}")
    kind = payload.get("kind") or "document"
    if live.available():
        status = "processing" if kind == "document" else "ready"
        _write_live(payload, file_path, status, row)
        if kind == "document" and filename.lower().endswith(".zip"):
            # author:AI_orion 先发布 HTML 与资源，再开始切块；失败不把缺少预览的包标为就绪。
            live.publish_html_bundle(doc_id)
        return
    from pucaibot.common.dc import exec_op

    exec_op(
        "knowledge.documents.upsert",
        {
            "id": doc_id,
            "filename": filename,
            "kind": kind,
            "format": payload.get("format") or "",
            "status": "ready",
            "error": "",
            "chunk_count": 1 if kind == "tool_package" else 0,
            "purpose_prompt": payload.get("purpose_prompt") or "",
            "aliases": payload.get("aliases") or [],
            "sim_tool_ids": payload.get("sim_tool_ids") or [],
            "uploaded_by_id": payload.get("uploaded_by_id") or row.get("user_id") or "",
            "uploaded_by_username": payload.get("uploaded_by_username") or "",
            "uploaded_by_display_name": payload.get("uploaded_by_display_name") or "",
            "uploaded_at": datetime.now(timezone.utc).isoformat(),
            "audited": False,
            "has_html_preview": False,
            "ftp_dir": ftp_dir,
        },
    )


def commit_upload(guid: str, *, owner: str = "knowledge-server", failed: bool = False, message: str = "") -> dict:
    row = get("frs:up:" + guid)
    if not row:
        raise missing("上传申请不存在或已过期")
    if row.get("service") not in {None, "", owner}:
        raise invalid("这不是当前服务的上传")
    filename = str(row.get("filename") or "")
    if failed:
        return _mark_failed(guid, row, message or str(row.get("message") or "") or "上传失败", owner)
    if row.get("status") == "done":
        return {"ok": True, "guid": guid, "filename": filename}
    if row.get("status") != "stored":
        raise invalid("文件还没有写到 FTP")
    try:
        _save(row)
        if _document_pipeline(row):
            # author:AI_orion 原文路径先记下，再投递切块。票据要等结果消息才算完成
            row["status"] = "processing"
            put("frs:up:" + guid, row, _TTL)
            _dispatch(guid, row)
            return {"ok": True, "guid": guid, "filename": filename, "status": "processing"}
    except Exception as exc:
        _mark_failed(guid, row, str(exc)[:300], owner)
        raise
    return _finish_ready(guid, row, owner)


def finish_ticket(guid: str, ok: bool, message: str, chunk_count: int = 0, doc_id: str = "") -> None:
    row = get("frs:up:" + guid)
    if not row:
        return
    owner = str(row.get("service") or "knowledge-server")
    if ok:
        _finish_ready(guid, row, owner, doc_id=doc_id, chunk_count=chunk_count)
        return
    _mark_failed(guid, row, message or "切块失败", owner, doc_id=doc_id)


def _event(owner: str) -> str:
    return "toolpackage.upload" if owner == "toolpackage-server" else "knowledge.upload"


def _finish_ready(guid: str, row: dict, owner: str, doc_id: str = "", chunk_count: int = 0) -> dict:
    filename = str(row.get("filename") or "")
    if row.get("notified") and row.get("status") == "done":
        return {"ok": True, "guid": guid, "filename": filename}
    payload = _payload(row)
    doc_id = doc_id or str(payload.get("doc_id") or "")
    row["status"] = "done"
    row["message"] = ""
    row["notified"] = True
    put("frs:up:" + guid, row, _TTL)
    user_id = str(row.get("user_id") or "")
    publish(user_id, _event(owner) + ".done", {"guid": guid, "filename": filename, "replaced": bool(payload.get("replaced"))})
    if _document_pipeline(row):
        publish(user_id, "knowledge.doc.status", {
            "id": doc_id, "status": "ready", "guid": guid, "filename": filename, "chunk_count": chunk_count,
        })
    return {"ok": True, "guid": guid, "filename": filename}


def _mark_failed(guid: str, row: dict, message: str, owner: str, doc_id: str = "") -> dict:
    payload = _payload(row)
    text = (message or "上传失败")[:300]
    doc_id = doc_id or str(payload.get("doc_id") or "")
    filename = str(row.get("filename") or "")
    if doc_id and str(payload.get("kind") or "") == "document" and live.available():
        try:
            live.finish_ingest(doc_id, "failed", text, 0)
        except Exception:
            pass
        _fail_index(doc_id, text)
    already = bool(row.get("notified")) and row.get("status") == "failed"
    row["status"] = "failed"
    row["message"] = text
    row["notified"] = True
    put("frs:up:" + guid, row, _TTL)
    if not already:
        user_id = str(row.get("user_id") or "")
        publish(user_id, _event(owner) + ".failed", {"guid": guid, "filename": filename, "message": text, "id": doc_id})
        if str(payload.get("kind") or "") == "document" and live.available():
            publish(user_id, "knowledge.doc.status", {"id": doc_id, "status": "failed", "message": text, "guid": guid})
    return {"ok": False, "guid": guid, "filename": filename, "status": "failed"}
