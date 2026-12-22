from __future__ import annotations

import json

import grpc

from pucaibot.common.rpc import guard, user_from_context
from pucaibot.pb.toolpackage.v1 import toolpackage_pb2, toolpackage_pb2_grpc
from pucaibot.services.toolpackage import ops


def _json(obj) -> toolpackage_pb2.Json:
    return toolpackage_pb2.Json(payload=json.dumps(obj, ensure_ascii=False, default=str))


class ToolpackageServicer(toolpackage_pb2_grpc.ToolpackageServicer):
    def ListPackages(self, request, context):
        user = user_from_context(context)

        def run():
            body = json.loads(request.payload or "{}")
            return _json(ops.list_packages(user, body))

        return guard(context, run)

    def PrepareUpload(self, request, context):
        user = user_from_context(context)

        def run():
            return _json(ops.prepare_upload(user, json.loads(request.payload or "{}")))

        return guard(context, run)

    def UploadStatus(self, request, context):
        user = user_from_context(context)

        def run():
            body = json.loads(request.payload or "{}")
            return _json(ops.upload_status(user, str(body.get("guid") or "")))

        return guard(context, run)

    def CommitUpload(self, request, context):
        def run():
            body = json.loads(request.payload or "{}")
            return _json(ops.commit_upload(str(body.get("guid") or "")))

        return guard(context, run)

    def PrepareDownload(self, request, context):
        user = user_from_context(context)

        def run():
            return _json(ops.prepare_download(user, json.loads(request.payload or "{}")))

        return guard(context, run)

    def UpdatePackage(self, request, context):
        user = user_from_context(context)

        def run():
            body = json.loads(request.payload or "{}")
            aliases = body.get("aliases") if "aliases" in body else None
            return _json(ops.update_package(user, str(body.get("id") or ""), body.get("purpose_prompt"), aliases))

        return guard(context, run)

    def DeletePackage(self, request, context):
        user = user_from_context(context)

        def run():
            return _json(ops.delete_package(user, request.id))

        return guard(context, run)


def register(server: grpc.Server) -> None:
    toolpackage_pb2_grpc.add_ToolpackageServicer_to_server(ToolpackageServicer(), server)
