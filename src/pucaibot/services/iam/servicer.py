from __future__ import annotations

import grpc

from pucaibot.common.rpc import guard, user_from_context
from pucaibot.pb.common.v1 import common_pb2
from pucaibot.pb.iam.v1 import iam_pb2, iam_pb2_grpc
from pucaibot.services.iam import service


def _user(row: dict) -> common_pb2.User:
    return common_pb2.User(
        id=row["id"], username=row["username"], display_name=row["display_name"], role=row["role"]
    )


class IamServicer(iam_pb2_grpc.IamServicer):
    def Login(self, request, context):
        def run():
            result = service.login(request.username, request.password)
            return iam_pb2.LoginResponse(
                token=result["token"],
                user=_user(result["user"]),
                auth_source=result["auth_source"],
                heartbeat_seconds=result["heartbeat_seconds"],
                ws_path=result["ws_path"],
            )

        return guard(context, run)

    def Logout(self, request, context):
        return guard(context, lambda: (service.logout(request.token), common_pb2.Empty())[1])

    def Introspect(self, request, context):
        return guard(context, lambda: _user(service.introspect(request.token)))

    def Heartbeat(self, request, context):
        return guard(context, lambda: iam_pb2.HeartbeatResponse(**service.heartbeat(request.token)))

    def GetMe(self, request, context):
        def run():
            result = service.get_me(user_from_context(context))
            return iam_pb2.MeResponse(user=_user(result["user"]), ws_connected=result["ws_connected"])

        return guard(context, run)

    def ChangePassword(self, request, context):
        def run():
            service.change_password(
                user_from_context(context), request.old_password, request.new_password, request.new_password_confirm
            )
            return common_pb2.Empty()

        return guard(context, run)

    def BindConnection(self, request, context):
        return guard(context, lambda: _user(service.bind_connection(request.token, request.conn_id)))

    def ReportLink(self, request, context):
        return guard(context, lambda: (service.report_link(request.conn_id, request.alive), common_pb2.Empty())[1])


def register(server: grpc.Server) -> None:
    iam_pb2_grpc.add_IamServicer_to_server(IamServicer(), server)
