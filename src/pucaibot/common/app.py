from __future__ import annotations

import logging
from concurrent import futures

import grpc
from grpc_health.v1 import health, health_pb2, health_pb2_grpc

from pucaibot.common.rpc import setup_logging

_log = logging.getLogger("pucaibot.rpc")


def _options(max_message: int) -> list[tuple[str, int]]:
    if max_message <= 0:
        return []
    return [
        ("grpc.max_send_message_length", max_message),
        ("grpc.max_receive_message_length", max_message),
    ]


def serve(register, port: int, max_message: int = 0) -> None:
    from pucaibot.common.healthd import start

    # author:AI_orion 探活进程先起来，和 gRPC 工作线程分开
    start()
    setup_logging()
    _log.info("grpc listening port=%s", port)
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=16), options=_options(max_message))
    register(server)
    health_servicer = health.HealthServicer()
    health_servicer.set("", health_pb2.HealthCheckResponse.SERVING)
    health_pb2_grpc.add_HealthServicer_to_server(health_servicer, server)
    server.add_insecure_port(f"0.0.0.0:{port}")
    server.start()
    server.wait_for_termination()


def serve_background(register, port: int) -> grpc.Server:
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=16))
    register(server)
    health_servicer = health.HealthServicer()
    health_servicer.set("", health_pb2.HealthCheckResponse.SERVING)
    health_pb2_grpc.add_HealthServicer_to_server(health_servicer, server)
    server.add_insecure_port(f"127.0.0.1:{port}")
    server.start()
    return server
