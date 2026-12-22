from __future__ import annotations

import json

import grpc

from pucaibot.common.rpc import guard, user_from_context
from pucaibot.pb.suggestion.v1 import suggestion_pb2, suggestion_pb2_grpc
from pucaibot.services.suggestion import service


def _json(obj):
    return suggestion_pb2.Json(payload=json.dumps(obj, ensure_ascii=False, default=str))


def _live():
    from pucaibot.services.suggestion import live

    return live if live.available() else None


class SuggestionServicer(suggestion_pb2_grpc.SuggestionServicer):
    def List(self, request, context):
        user = user_from_context(context)

        def run():
            # author:AI_orion 现网配置在时读写旧表，否则仍用内存建议
            live = _live()
            if live is not None:
                items = live.list_items(user)
                return _json({"ok": True, "items": items, "count": len(items)})
            return _json(service.list_all(user))

        return guard(context, run)

    def Create(self, request, context):
        user = user_from_context(context)
        body = json.loads(request.payload or "{}")

        def run():
            live = _live()
            if live is not None:
                return _json({"ok": True, "item": live.create_item(user, body.get("content", ""))})
            return _json(service.create(user, body.get("content", "")))

        return guard(context, run)

    def Update(self, request, context):
        user = user_from_context(context)
        body = json.loads(request.payload or "{}")

        def run():
            live = _live()
            if live is not None:
                item = live.update_item(
                    user,
                    body["id"],
                    body.get("content") if "content" in body else None,
                    body.get("status") if "status" in body else None,
                )
                return _json({"ok": True, "item": item})
            return _json(service.update(user, body["id"], body.get("content", None) if "content" in body else None, body.get("status")))

        return guard(context, run)

    def Delete(self, request, context):
        user = user_from_context(context)

        def run():
            live = _live()
            if live is not None:
                live.delete_item(user, request.id)
                return _json({"ok": True, "id": request.id})
            return _json(service.delete(user, request.id))

        return guard(context, run)


def register(server: grpc.Server) -> None:
    suggestion_pb2_grpc.add_SuggestionServicer_to_server(SuggestionServicer(), server)
