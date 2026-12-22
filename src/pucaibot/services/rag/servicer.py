from __future__ import annotations

import json
import logging

import grpc

from pucaibot.common.dc import exec_op
from pucaibot.common.errors import bad_gateway, invalid, unavailable
from pucaibot.common.rpc import channel, guard
from pucaibot.pb.data_center.v1 import data_center_pb2, data_center_pb2_grpc
from pucaibot.pb.rag.v1 import rag_pb2, rag_pb2_grpc

_log = logging.getLogger(__name__)


def _dc():
    return data_center_pb2_grpc.DataCenterStub(channel("data-center"))


def index(payload: dict) -> dict:
    action = str(payload.get("action") or "")
    if action:
        # author:AI_orion 建索引、投递切块、标记失败都走原有 Index，避免再加一套 RPC
        from pucaibot.services.rag.orchestrator import dispatch

        return dispatch(payload)
    collection = payload.get("collection") or "pucaibot_chunks"
    items = []
    for chunk in payload.get("chunks", []):
        items.append(
            data_center_pb2.VectorItem(
                pk=chunk.get("pk") or f"{payload.get('doc_id','')}:{chunk.get('ordinal', 0)}" or chunk.get("filename", ""),
                doc_id=payload.get("doc_id", ""),
                ordinal=int(chunk.get("ordinal") or 0),
                filename=chunk.get("filename") or payload.get("filename", ""),
                kind=chunk.get("kind") or payload.get("kind", ""),
                section=chunk.get("section", ""),
                text=(chunk.get("section", "") + "\n" + chunk.get("text", ""))[:16384],
                image_key=chunk.get("image_key", ""),
                project=chunk.get("project", ""),
                site_version=chunk.get("site_version", ""),
                guid=chunk.get("guid", ""),
            )
        )
    if payload.get("text") and not items:
        items.append(
            data_center_pb2.VectorItem(
                pk=payload.get("filename") or payload.get("doc_id"),
                filename=payload.get("filename", ""),
                text=payload["text"],
                project=payload.get("project", ""),
                site_version=payload.get("site_version", ""),
                guid=payload.get("guid", ""),
            )
        )
    # author:AI_orion 单条 gRPC 默认只有 4MB，长文档要拆开写，否则整次入库失败
    batches = list(_batches(items))
    doc_id = payload.get("doc_id", "")
    filename = payload.get("filename", "")
    if len(batches) <= 1:
        count = _replace(collection, doc_id, filename, batches[0] if batches else [])
    else:
        if doc_id:
            _dc().DeleteVectors(
                data_center_pb2.DeleteVectorsRequest(collection=collection, doc_id=doc_id, filename="")
            )
        count = 0
        for batch in batches:
            count += _replace(collection, "", "", batch)
    if items and count != len(items):
        raise bad_gateway("向量条数不一致")
    return {"count": count}


def _batches(items: list, limit: int = 1_500_000):
    batch = []
    size = 0
    for item in items:
        weight = item.ByteSize()
        if batch and size + weight > limit:
            yield batch
            batch = []
            size = 0
        batch.append(item)
        size += weight
    if batch:
        yield batch


def _replace(collection: str, doc_id: str, filename: str, items: list) -> int:
    return _dc().ReplaceVectors(
        data_center_pb2.ReplaceVectorsRequest(
            collection=collection,
            doc_id=doc_id,
            filename=filename,
            items=items,
        )
    ).count


def drop_vectors(doc_id: str) -> None:
    from pucaibot.services.knowledge import live

    if live.available():
        try:
            live.drop_current_vectors(doc_id)
        except Exception as exc:
            _log.warning("Document vector removal unavailable doc=%s (%s)", doc_id, type(exc).__name__)
        return
    _dc().DeleteVectors(
        data_center_pb2.DeleteVectorsRequest(collection="pucaibot_chunks", doc_id=doc_id, filename="")
    )


def search(payload: dict) -> dict:
    collection = payload["collection"]
    query = payload.get("query", "")
    top_k = int(payload.get("top_k") or 8)
    if collection == "pucaibot_chunks":
        from pucaibot.services.knowledge.live import LegacyKnowledgeError, available, context_chunks, search_chunks

        if available():
            try:
                found = search_chunks(query, top_k, str(payload.get("kind") or ""))
                if payload.get("include_context"):
                    found["context_items"] = context_chunks(found["items"])
                return found
            except LegacyKnowledgeError as exc:
                if exc.status == 400:
                    raise invalid(str(exc)) from exc
                raise unavailable("知识库正文检索暂时不可用") from exc
    top_k = int(payload.get("top_k") or 4)
    hits = _dc().SearchVectors(
        data_center_pb2.VectorQuery(collection=collection, query_text=query, top_k=top_k, kind=payload.get("kind", ""))
    )
    items = [
        {
            "doc_id": item.doc_id,
            "filename": item.filename,
            "section": item.section,
            "text": item.text,
            "image_key": item.image_key,
            "kind": item.kind,
            "score": 1,
            "source": "vector",
            "pk": item.pk,
        }
        for item in hits.items
    ]
    if collection == "pucaibot_chunks" and not items and query:
        lexical = _dc().SearchChunkText(data_center_pb2.ChunkQuery(query=query, top_k=top_k, kind=payload.get("kind", "")))
        items = [
            {
                "doc_id": hit.document_id,
                "filename": hit.filename,
                "section": hit.section,
                "text": hit.text,
                "kind": hit.kind,
                "score": 0,
                "source": "lexical",
            }
            for hit in lexical.items
        ]
    return {"query": query, "kind": payload.get("kind", ""), "count": len(items), "items": items, "docs": []}


class RagServicer(rag_pb2_grpc.RagServicer):
    def Index(self, request, context):
        return guard(context, lambda: rag_pb2.Json(payload=json.dumps(index(json.loads(request.payload)), ensure_ascii=False)))

    def UpsertVector(self, request, context):
        return self.Index(request, context)

    def Delete(self, request, context):
        def run():
            body = json.loads(request.payload)
            if body["collection"] == "pucaibot_chunks" and body.get("doc_id"):
                drop_vectors(body["doc_id"])
            else:
                _dc().DeleteVectors(
                    data_center_pb2.DeleteVectorsRequest(
                        collection=body["collection"], doc_id=body.get("doc_id", ""), filename=body.get("filename", "")
                    )
                )
            from pucaibot.services.rag.meta import drop

            drop(str(body.get("doc_id") or ""))
            return rag_pb2.Json(payload="{}")

        return guard(context, run)

    def Search(self, request, context):
        return guard(context, lambda: rag_pb2.Json(payload=json.dumps(search(json.loads(request.payload)), ensure_ascii=False)))


def register(server: grpc.Server) -> None:
    rag_pb2_grpc.add_RagServicer_to_server(RagServicer(), server)
    _start_http()


def _start_http() -> None:
    import os

    from pucaibot.services.rag.httpapi import serve_http

    port = int(os.environ.get("RAG_HTTP_PORT") or "8083")
    if port <= 0 or getattr(_start_http, "started", False):
        return
    serve_http(port)
    _start_http.started = True
