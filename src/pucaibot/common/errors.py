from __future__ import annotations

import grpc


class AppError(Exception):
    def __init__(self, name: str, message: str, grpc_code: grpc.StatusCode):
        super().__init__(message)
        self.name = name
        self.message = message
        self.grpc_code = grpc_code


def invalid(message: str) -> AppError:
    return AppError("invalid_argument", message, grpc.StatusCode.INVALID_ARGUMENT)


def unauthorized(message: str = "未登录") -> AppError:
    return AppError("unauthenticated", message, grpc.StatusCode.UNAUTHENTICATED)


def forbidden(message: str = "无权限") -> AppError:
    return AppError("permission_denied", message, grpc.StatusCode.PERMISSION_DENIED)


def missing(message: str = "不存在") -> AppError:
    return AppError("not_found", message, grpc.StatusCode.NOT_FOUND)


def conflict(message: str) -> AppError:
    return AppError("conflict", message, grpc.StatusCode.FAILED_PRECONDITION)


def too_large(message: str) -> AppError:
    return AppError("too_large", message, grpc.StatusCode.RESOURCE_EXHAUSTED)


def unavailable(message: str) -> AppError:
    return AppError("unavailable", message, grpc.StatusCode.UNAVAILABLE)


def bad_gateway(message: str) -> AppError:
    return AppError("bad_gateway", message, grpc.StatusCode.INTERNAL)


def unimplemented(message: str) -> AppError:
    return AppError("unimplemented", message, grpc.StatusCode.UNIMPLEMENTED)


HTTP_STATUS = {
    "unauthenticated": 401,
    "permission_denied": 403,
    "invalid_argument": 400,
    "not_found": 404,
    "conflict": 409,
    "too_large": 413,
    "unimplemented": 501,
    "unavailable": 503,
    "bad_gateway": 502,
}
