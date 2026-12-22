from __future__ import annotations

import json

import grpc

from pucaibot.common.rpc import guard, read_client_stream, user_from_context
from pucaibot.pb.common.v1 import common_pb2
from pucaibot.pb.knowledge.v1 import knowledge_pb2, knowledge_pb2_grpc
from pucaibot.services.knowledge import service


def _json(obj) -> knowledge_pb2.Json:
    return knowledge_pb2.Json(payload=json.dumps(obj, ensure_ascii=False, default=str))


def _changed(user: dict, payload: dict) -> None:
    # author:AI_orion 标签、审核、关联改完后推给当前用户打开的页面
    from pucaibot.common.dc import publish

    publish(str((user or {}).get("id") or ""), "knowledge.doc.changed", payload)


class KnowledgeServicer(knowledge_pb2_grpc.KnowledgeServicer):
    def ListDocuments(self, request, context):
        user = user_from_context(context)

        def run():
            # author:AI_orion 有现网配置时，文档和工具包列表都读 puc_aibot.docs
            from pucaibot.services.knowledge import live

            if live.available() and request.kind == "sim_links":
                grouped = live.docs_by_tool()
                html_ids = [doc["id"] for docs in grouped.values() for doc in docs if doc.get("is_html")]
                if html_ids:
                    import threading

                    threading.Thread(target=live.warm_previews, args=(html_ids,), daemon=True).start()
                return _json({"by_tool": grouped})
            if live.available() and request.kind == "sim_tool":
                return _json({"docs": live.list_tool_docs(request.sim_tool_id)})
            query = {
                "filename": request.filename,
                "uploader": request.uploader,
                "kind": request.kind,
                "page": request.page,
                "page_size": request.page_size,
                "sim_tool_id": request.sim_tool_id,
                "_user": user,
            }
            if live.available():
                return _json(live.list_catalog(query))
            return _json(service.list_documents(query))

        return guard(context, run)

    def PrepareDownload(self, request, context):
        user = user_from_context(context)

        def run():
            from pucaibot.services.knowledge import uploads

            return _json(uploads.prepare_download(user, json.loads(request.payload or "{}")))

        return guard(context, run)

    def PrepareUpload(self, request, context):
        user = user_from_context(context)

        def run():
            from pucaibot.services.knowledge import uploads

            return _json(uploads.prepare_upload(user, json.loads(request.payload or "{}")))

        return guard(context, run)

    def UploadStatus(self, request, context):
        user = user_from_context(context)

        def run():
            from pucaibot.services.knowledge import uploads

            body = json.loads(request.payload or "{}")
            return _json(uploads.upload_status(user, str(body.get("guid") or "")))

        return guard(context, run)

    def CommitUpload(self, request, context):
        def run():
            from pucaibot.services.knowledge import uploads

            body = json.loads(request.payload or "{}")
            return _json(uploads.commit_upload(
                str(body.get("guid") or ""),
                failed=bool(body.get("failed")),
                message=str(body.get("message") or ""),
            ))

        return guard(context, run)

    def GetDocument(self, request, context):
        user = user_from_context(context)
        return guard(context, lambda: _json(service.get_document(request.id, user)))

    def CreateDocument(self, request_iterator, context):
        user = user_from_context(context)

        def run():
            meta, blob = read_client_stream(request_iterator)
            body = {
                "filename": meta.filename,
                "kind": meta.kind or "document",
                "purpose_prompt": meta.purpose_prompt,
                "tag_ids": list(meta.tag_ids),
                "on_duplicate": meta.on_duplicate or "replace",
                "aliases": list(meta.aliases),
            }
            return _json(service.create_document(user, body, blob))

        return guard(context, run)

    def GeneratePurpose(self, request_iterator, context):
        def run():
            # author:AI_orion 用途预览改由 agent 调用预处理，知识服务不再调模型
            from pucaibot.common.errors import unimplemented

            raise unimplemented("用途预览请走 agent")

        return guard(context, run)

    def RegeneratePurpose(self, request, context):
        def run():
            from pucaibot.common.errors import unimplemented

            raise unimplemented("用途预览请走 agent")

        return guard(context, run)

    def UpdateDocument(self, request, context):
        user = user_from_context(context)

        def run():
            # author:AI_orion 有现网配置时，用途和称呼写回 puc_aibot.docs
            body = json.loads(request.payload or "{}")
            from pucaibot.services.knowledge import live

            doc_id = str(body.get("id") or "")
            use_live = live.available()
            if use_live and any(key in body for key in ("tool_ids", "tag_ids", "purpose_prompt")):
                live.require_document_edit(user, doc_id)
            if use_live and "tool_ids" in body:
                out = live.set_sim_tools(doc_id, body.get("tool_ids"))
                _changed(user, out)
                return _json(out)
            if use_live and "tag_ids" in body:
                out = live.set_doc_tags(doc_id, body.get("tag_ids"))
                _changed(user, out)
                return _json(out)
            if use_live and "purpose_prompt" in body:
                aliases = body.get("aliases") if "aliases" in body else None
                out = live.update_purpose(doc_id, body.get("purpose_prompt"), aliases)
                _changed(user, out)
                return _json(out)
            if "tool_ids" in body:
                body.update(sim_tool_ids=body["tool_ids"], sim_tool_ids_set=True)
            if "tag_ids" in body:
                body["tag_ids_set"] = True
            if "aliases" in body:
                body["aliases_set"] = True
            out = service.update_document(user, body["id"], body)
            _changed(user, {"id": body["id"], "reload": True})
            return _json(out)

        return guard(context, run)

    def SetAudit(self, request, context):
        user = user_from_context(context)

        def run():
            body = json.loads(request.payload or "{}")
            from pucaibot.services.knowledge import live

            if live.available():
                out = live.set_audit(str(body.get("id") or ""), bool(body.get("audited")), user)
                _changed(user, out)
                return _json(out)
            out = service.set_audit(user, body["id"], bool(body.get("audited")))
            _changed(user, {"id": body["id"], "audited": bool(body.get("audited")), "reload": True})
            return _json(out)

        return guard(context, run)

    def DeleteDocument(self, request, context):
        user = user_from_context(context)

        def run():
            # author:AI_orion 现网文档不在新库里，删除要打到 puc_aibot.docs
            from pucaibot.services.knowledge import live

            if live.available():
                out = live.delete_document(user, request.id)
            else:
                out = service.delete_document(user, request.id)
            _changed(user, {"id": request.id, "deleted": True, "reload": True})
            return _json(out)

        return guard(context, run)

    def GetFile(self, request, context):
        from pucaibot.common.errors import AppError
        from pucaibot.common.rpc import abort, iter_chunks
        from pucaibot.services.knowledge import live

        if live.available():
            try:
                blob, filename = live.download_package(request.id)
            except AppError as err:
                if err.status != 404:
                    abort(context, err)
                    return
            else:
                yield from iter_chunks(blob, filename=filename)
                return

        def run():
            blob, filename = service.file_of(request.id)
            return iter_chunks(blob, filename=filename)

        try:
            yield from run()
        except Exception as exc:
            if isinstance(exc, AppError):
                guard(context, lambda: (_ for _ in ()).throw(exc))

    def GetPreview(self, request, context):
        from pucaibot.common.errors import AppError
        from pucaibot.common.rpc import abort, iter_chunks
        from pucaibot.services.knowledge import live

        if live.available():
            try:
                blob = live.preview_bytes(request.id)
            except AppError as err:
                if err.status != 404:
                    abort(context, err)
                    return
            else:
                yield from iter_chunks(blob, content_type="text/html; charset=utf-8")
                return
        yield from self.GetFile(request, context)

    def GetSiteFile(self, request, context):
        from pucaibot.common.errors import AppError, invalid
        from pucaibot.common.rpc import abort, iter_chunks
        from pucaibot.services.knowledge import live

        if ".." in request.path:
            abort(context, invalid("路径非法"))
            return
        if live.available():
            try:
                blob, kind = live.site_bytes(request.id, request.path)
            except AppError as err:
                if err.status != 404:
                    abort(context, err)
                    return
            else:
                yield from iter_chunks(blob, content_type=kind)
                return
        yield from self.GetFile(common_pb2.IdRequest(id=request.id), context)

    def GetMedia(self, request, context):
        if ".." in request.path:
            from pucaibot.common.errors import invalid
            from pucaibot.common.rpc import abort

            abort(context, invalid("路径非法"))
        return

    def ListTags(self, request, context):
        def run():
            from pucaibot.services.knowledge import live

            if live.available():
                return _json(live.list_tags())
            return _json(service.list_tags())

        return guard(context, run)

    def CreateTag(self, request, context):
        user = user_from_context(context)

        def run():
            from pucaibot.services.knowledge import live

            if live.available():
                return _json(live.create_tag(user, request.name))
            return _json(service.create_tag(user, request.name))

        return guard(context, run)

    def DeleteTag(self, request, context):
        user = user_from_context(context)

        def run():
            from pucaibot.services.knowledge import live

            if live.available():
                return _json(live.delete_tag(user, request.id))
            return _json(service.delete_tag(user, request.id))

        return guard(context, run)

    def Search(self, request, context):
        return guard(context, lambda: _json(service.search(request.query, request.top_k, request.kind)))


def register(server: grpc.Server) -> None:
    knowledge_pb2_grpc.add_KnowledgeServicer_to_server(KnowledgeServicer(), server)
