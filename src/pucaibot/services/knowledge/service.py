from __future__ import annotations

import threading
import uuid
from datetime import datetime, timezone

from pucaibot.common.dc import exec_op, ftp_put, publish
from pucaibot.common.errors import conflict, invalid, missing, too_large
from pucaibot.common.rpc import channel, dumps, loads
from pucaibot.pb.rag.v1 import rag_pb2, rag_pb2_grpc
from pucaibot.services.authorization import catalog
from pucaibot.services.rag.document_preprocess import DOC_EXTS, ext_of, parse_bytes, split

MAX_MB = 100
_TASKS: dict[str, threading.Thread] = {}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def list_documents(query: dict) -> dict:
    page = int(query.get("page") or 1)
    size = min(int(query.get("page_size") or 10), 100)
    found = exec_op("knowledge.documents.list", query) or {"items": [], "total": 0}
    start = (page - 1) * size
    user = query.get("_user") or {}
    permissions = catalog.display_permissions(user)
    items = [_view(row, user, permissions) for row in found["items"][start : start + size]]
    total = found["total"]
    pages = max(1, (total + size - 1) // size)
    return {"items": items, "page": page, "page_size": size, "pages": pages, "count": len(items), "total": total}


def get_document(doc_id: str, user: dict) -> dict:
    row = exec_op("knowledge.documents.get", {"id": doc_id})
    if not row:
        raise missing("文档不存在")
    return _view(row, user)


def create_document(user: dict, meta: dict, blob: bytes) -> dict:
    filename = (meta.get("filename") or "").strip()
    purpose = (meta.get("purpose_prompt") or "").strip()
    kind = meta.get("kind") or "document"
    policy = meta.get("on_duplicate") or "replace"
    if kind not in ("document", "tool_package"):
        raise invalid("类型不正确")
    if not filename or not blob:
        raise invalid("文件不能为空")
    if len(blob) > MAX_MB * 1024 * 1024:
        raise too_large("文件过大")
    if not purpose or len(purpose) > 300:
        raise invalid("用途提示词需要 1 到 300 字")
    if kind == "document" and ext_of(filename) not in DOC_EXTS:
        raise invalid("不支持的后缀")
    if policy not in ("replace", "reject", "keep"):
        raise invalid("重名策略不正确")
    existing = exec_op("knowledge.documents.find_by_filename", {"filename": filename}) or []
    action = "created"
    sim_tool_ids: list = []
    tag_ids = list(meta.get("tag_ids") or [])
    if existing and policy == "reject":
        raise conflict("已存在同名文档，请先删除或在覆盖模式下重新上传")
    if existing and policy == "replace":
        if any(row.get("uploaded_by_id") != user.get("id") or row.get("audited") for row in existing):
            catalog.require_permission(user, catalog.KNOWLEDGE_DOCUMENTS_DELETE)
        existing.sort(key=lambda row: row["id"])
        doc_id = existing[0]["id"]
        sim_tool_ids = existing[0].get("sim_tool_ids") or []
        tag_ids = tag_ids or [str(i) for i in (exec_op("knowledge.document_tags.list", {"document_id": doc_id}) or {"items": []})["items"]]
        for row in existing:
            exec_op("knowledge.documents.delete", {"id": row["id"]})
        action = "replaced"
    else:
        doc_id = uuid.uuid4().hex
    row = {
        "id": doc_id,
        "filename": filename,
        "kind": kind,
        "format": ext_of(filename).lstrip("."),
        "status": "processing",
        "error": "",
        "chunk_count": 0,
        "purpose_prompt": purpose,
        "aliases": list(meta.get("aliases") or []),
        "sim_tool_ids": sim_tool_ids,
        "uploaded_by_id": user["id"],
        "uploaded_by_username": user["username"],
        "uploaded_by_display_name": user.get("display_name") or user["username"],
        "uploaded_at": _now(),
        "audited": False,
        "has_html_preview": False,
    }
    exec_op("knowledge.documents.upsert", row)
    if tag_ids:
        exec_op("knowledge.document_tags.replace", {"document_id": doc_id, "tag_ids": tag_ids})
    thread = threading.Thread(target=_ingest, args=(row, blob, action), daemon=True)
    _TASKS[doc_id] = thread
    thread.start()
    view = _view(row, user)
    view["action"] = action
    return {"action": action, "item": view}


def _ingest(row: dict, blob: bytes, action: str) -> None:
    # author:AI_orion 解析在 deepdoc。切块仍在 Document Preprocess，本服务只保存业务记录并写入结果
    doc_id = row["id"]
    try:
        if row["kind"] == "tool_package":
            body = ""
        else:
            body = parse_bytes(row["filename"], blob)
        chunks = _chunks(row, body)
        prefix = "tools" if row["kind"] == "tool_package" else "knowledge"
        ftp_dir = f"{prefix}/{row['filename']}_{row['purpose_prompt'][:24]}__{doc_id[:8]}"
        ftp_put(f"{ftp_dir}/source", blob)
        exec_op("knowledge.chunks.replace", {"document_id": doc_id, "chunks": chunks}, txn=True)
        _index(doc_id, row["filename"], row["kind"], chunks)
        exec_op(
            "knowledge.documents.update",
            {"id": doc_id, "fields": {"status": "ready", "chunk_count": len(chunks), "ftp_dir": ftp_dir}},
        )
        status, error, count = "ready", "", len(chunks)
    except Exception as exc:
        status, error, count = "failed", str(exc), 0
        exec_op("knowledge.documents.update", {"id": doc_id, "fields": {"status": "failed", "error": error}})
    publish(
        row["uploaded_by_id"],
        "knowledge.doc.status",
        {
            "doc_id": doc_id,
            "filename": row["filename"],
            "status": status,
            "chunk_count": count,
            "error": error,
            "action": action,
        },
    )


def _chunks(row: dict, body: str) -> list[dict]:
    if row["kind"] == "tool_package":
        aliases = "、".join(row.get("aliases") or [])
        text = f"【工具包】用途：{row['purpose_prompt']}\n常用称呼：{aliases}\n文件：{row['filename']}"
        section = "工具用途"
        parts = [text]
    else:
        section = "文档用途"
        parts = split(body)
        text = f"文档用途提示词：{row['purpose_prompt']}"
    chunks = [
        {
            "document_id": row["id"],
            "ordinal": 0,
            "filename": row["filename"],
            "kind": row["kind"],
            "section": section if row["kind"] == "tool_package" else "文档用途",
            "text": text if row["kind"] != "tool_package" else parts[0],
            "image_key": "",
        }
    ]
    if row["kind"] == "document":
        for index, part in enumerate(parts, start=1):
            chunks.append(
                {
                    "document_id": row["id"],
                    "ordinal": index,
                    "filename": row["filename"],
                    "kind": row["kind"],
                    "section": "",
                    "text": part,
                    "image_key": "",
                }
            )
    return chunks


def _rag():
    return rag_pb2_grpc.RagStub(channel("rag-server"))


def _index(doc_id: str, filename: str, kind: str, chunks: list[dict]) -> None:
    _rag().Index(rag_pb2.Json(payload=dumps({
        "collection": "pucaibot_chunks",
        "doc_id": doc_id,
        "filename": filename,
        "kind": kind,
        "chunks": chunks,
    })))


def update_document(user: dict, doc_id: str, fields: dict) -> dict:
    row = exec_op("knowledge.documents.get", {"id": doc_id})
    if not row:
        raise missing("文档不存在")
    if not user.get("id") or row.get("uploaded_by_id") != user["id"]:
        catalog.require_permission(user, catalog.KNOWLEDGE_DOCUMENTS_EDIT)
    patch = {}
    if "purpose_prompt" in fields and fields["purpose_prompt"] is not None:
        purpose = str(fields["purpose_prompt"]).strip()
        if not purpose or len(purpose) > 300:
            raise invalid("用途提示词需要 1 到 300 字")
        patch["purpose_prompt"] = purpose
    if fields.get("sim_tool_ids_set"):
        patch["sim_tool_ids"] = list(fields.get("sim_tool_ids") or [])
    if fields.get("aliases_set"):
        patch["aliases"] = list(fields.get("aliases") or [])
    if patch:
        row = exec_op("knowledge.documents.update", {"id": doc_id, "fields": patch})
    if fields.get("tag_ids_set"):
        exec_op("knowledge.document_tags.replace", {"document_id": doc_id, "tag_ids": fields.get("tag_ids") or []})
    return _view(row, user)


def set_audit(user: dict, doc_id: str, audited: bool) -> dict:
    catalog.require_permission(user, catalog.KNOWLEDGE_DOCUMENTS_AUDIT)
    row = exec_op("knowledge.documents.get", {"id": doc_id})
    if not row:
        raise missing("文档不存在")
    row = exec_op("knowledge.documents.update", {"id": doc_id, "fields": {"audited": audited, "audited_by_username": user["username"]}})
    return _view(row, user)


def delete_document(user: dict, doc_id: str) -> dict:
    row = exec_op("knowledge.documents.get", {"id": doc_id})
    if not row:
        raise missing("文档不存在")
    if not user.get("id") or row.get("uploaded_by_id") != user["id"] or row.get("audited"):
        catalog.require_permission(user, catalog.KNOWLEDGE_DOCUMENTS_DELETE)
    exec_op("knowledge.documents.delete", {"id": doc_id})
    return {"ok": True, "id": doc_id}


def list_tags() -> dict:
    return exec_op("knowledge.tags.list", {}) or {"items": []}


def create_tag(user: dict, name: str) -> dict:
    catalog.require_permission(user, catalog.KNOWLEDGE_TAGS_MANAGE)
    name = name.strip()
    if not name:
        raise invalid("标签名不能为空")
    return {"item": exec_op("knowledge.tags.create", {"name": name, "created_by": user["id"]})}


def delete_tag(user: dict, tag_id: str) -> dict:
    catalog.require_permission(user, catalog.KNOWLEDGE_TAGS_MANAGE)
    return exec_op("knowledge.tags.delete", {"id": tag_id})


def search(query: str, top_k: int, kind: str) -> dict:
    if not query.strip():
        raise invalid("查询不能为空")
    found = _rag().Search(rag_pb2.Json(payload=dumps({
        "collection": "pucaibot_chunks",
        "query": query,
        "top_k": top_k or 8,
        "kind": kind,
    })))
    return loads(found.payload or "")


def file_of(doc_id: str) -> tuple[bytes, str]:
    row = exec_op("knowledge.documents.get", {"id": doc_id})
    if not row:
        raise missing("文档不存在")
    from pucaibot.common.dc import ftp_get

    return ftp_get(f"{row['ftp_dir']}/source"), row["filename"]


def _view(row: dict, user: dict, permissions: set[str] | None = None) -> dict:
    if permissions is None:
        permissions = catalog.display_permissions(user)
    owner = bool(user.get("id")) and row.get("uploaded_by_id") == user["id"]
    can_edit = owner or catalog.KNOWLEDGE_DOCUMENTS_EDIT in permissions
    return {
        **{k: row.get(k) for k in (
            "id", "filename", "kind", "format", "status", "error", "chunk_count", "purpose_prompt",
            "aliases", "sim_tool_ids", "uploaded_at", "audited", "has_html_preview",
        )},
        "tags": (exec_op("knowledge.document_tags.list", {"document_id": row["id"]}) or {"items": []})["items"],
        "uploaded_by": {
            "id": row.get("uploaded_by_id"),
            "username": row.get("uploaded_by_username"),
            "display_name": row.get("uploaded_by_display_name"),
        },
        "download_url": f"/api/v1/knowledge/documents/{row['id']}/file",
        "can_download": True,
        "can_edit": can_edit,
        "can_edit_tags": can_edit,
        "can_audit": catalog.KNOWLEDGE_DOCUMENTS_AUDIT in permissions,
        "can_delete": (owner and not row.get("audited")) or catalog.KNOWLEDGE_DOCUMENTS_DELETE in permissions,
    }
