"""author:AI_orion 工具包列表、上传、下载、编辑和删除。记录仍在 puc_aibot.docs，不经过知识库服务。"""
from __future__ import annotations

from pucaibot.common.errors import invalid, missing
from pucaibot.services.knowledge import live, uploads

_OWNER = "toolpackage-server"


def list_packages(user: dict, query: dict) -> dict:
    body = {
        "filename": query.get("filename") or "",
        "kind": "tool_package",
        "page": query.get("page") or 1,
        "page_size": query.get("page_size") or 10,
        "_user": user,
    }
    if live.available():
        return live.list_catalog(body)
    from pucaibot.services.knowledge import service

    return service.list_documents(body)


def prepare_upload(user: dict, body: dict) -> dict:
    return uploads.prepare_upload(user, body, owner=_OWNER)


def upload_status(user: dict, guid: str) -> dict:
    return uploads.upload_status(user, guid)


def commit_upload(guid: str) -> dict:
    return uploads.commit_upload(guid, owner=_OWNER)


def prepare_download(user: dict, body: dict) -> dict:
    return uploads.prepare_download(user, body, owner=_OWNER)


def update_package(user: dict, doc_id: str, purpose: str, aliases) -> dict:
    if not live.available():
        from pucaibot.services.knowledge import service

        return service.update_document(
            user,
            doc_id,
            {"purpose_prompt": purpose, "aliases": aliases, "aliases_set": aliases is not None},
        )
    rows = live._rows(
        "SELECT COALESCE(meta_json->>'kind', '') AS kind FROM puc_aibot.docs WHERE id = %s",
        (doc_id,),
    )
    if not rows or str(rows[0].get("kind") or "") != "tool_package":
        raise missing("工具包不存在")
    live.require_document_edit(user, doc_id)
    return live.update_purpose(doc_id, purpose, aliases)


def delete_package(user: dict, doc_id: str) -> dict:
    key = str(doc_id or "").strip()
    if not key:
        raise invalid("缺少工具包编号")
    if live.available():
        rows = live._rows(
            "SELECT id FROM puc_aibot.docs WHERE id = %s AND COALESCE(meta_json->>'kind', '') = 'tool_package'",
            (key,),
        )
        if not rows:
            raise missing("工具包不存在")
        return live.delete_document(user, key)
    from pucaibot.services.knowledge import service

    if service.get_document(key, user).get("kind") != "tool_package":
        raise missing("工具包不存在")
    return service.delete_document(user, key)
