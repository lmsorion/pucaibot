import grpc
from pucaibot.common.errors import invalid
from pucaibot.common.rpc import guard
from pucaibot.pb.common.v1 import common_pb2
from pucaibot.pb.sim_worker.v1 import sim_worker_pb2_grpc

class SimWorkerServicer(sim_worker_pb2_grpc.SimWorkerServicer):
    def Spawn(self, request, context):
        def run():
            if not 19200 <= request.port <= 19299:
                raise invalid("端口不在池内")
            from pucaibot.services.sim_worker.process import spawn

            access_key = dict(context.invocation_metadata()).get("x-sim-tool-access", "")
            if request.tool_id == "mrpsproxy" and not access_key:
                raise invalid("mrpsproxy 会话缺少访问凭据")
            spawn(request.session_id, request.tool_id, request.port, request.public_host or "10.161.42.169", access_key)
            return common_pb2.Empty()

        return guard(context, run)

    def Stop(self, request, context):
        def run():
            from pucaibot.services.sim_worker.process import stop

            stop(request.session_id)
            return common_pb2.Empty()

        return guard(context, run)

def register(server: grpc.Server) -> None:
    sim_worker_pb2_grpc.add_SimWorkerServicer_to_server(SimWorkerServicer(), server)
