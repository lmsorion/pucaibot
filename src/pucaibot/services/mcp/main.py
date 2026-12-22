"""MCP RPC boundary: authenticated discovery and administrator tool execution."""
import json
from pucaibot.common.app import serve
from pucaibot.common.errors import unauthorized,forbidden,invalid,unimplemented
from pucaibot.common.rpc import guard,user_from_context
from pucaibot.pb.mcp.v1 import mcp_pb2,mcp_pb2_grpc
from pucaibot.services.authorization import catalog
from pucaibot.services.mcp.runtime import get_runtime


def _identity(context, permission=None):
    user = user_from_context(context)
    if not user.get('id'):
        raise unauthorized()
    if permission and not catalog.has_permission(user, permission):
        raise forbidden('MCP 工具执行和重连仅限管理员')
    return user


def _body(request):
    try:
        body=json.loads(request.payload or '{}')
        if not isinstance(body,dict):raise ValueError()
        return body
    except ValueError:raise invalid('MCP 请求必须是有效的 JSON 对象') from None


def _json(value):return mcp_pb2.Json(payload=json.dumps(value,ensure_ascii=False,default=str))


class McpServicer(mcp_pb2_grpc.McpServicer):
    def __init__(self,runtime=None):self._runtime=runtime
    @property
    def runtime(self):return self._runtime or get_runtime()
    def ListServers(self,request,context):
        def run():
            _identity(context);return _json(self.runtime.status())
        return guard(context,run)
    def ListTools(self,request,context):
        def run():
            _identity(context);return _json(self.runtime.tools())
        return guard(context,run)
    def PutServers(self,request,context):
        def run():
            _identity(context, catalog.MCP_OPERATIONS_MANAGE)
            body = _body(request)
            if body.get('action') not in ('reload','reconnect'):
                raise unimplemented('MCP 配置由 HAS 持久化；此接口只接受 reload/reconnect')
            if body['action']=='reload':return _json(self.runtime.reload())
            return _json(self.runtime.reconnect(str(body.get('server_name') or body.get('name') or '')))
        return guard(context,run)
    def Call(self,request,context):
        def run():
            _identity(context, catalog.MCP_OPERATIONS_MANAGE)
            return _json(self.runtime.call(_body(request)))
        return guard(context,run)


def register_mcp(server):mcp_pb2_grpc.add_McpServicer_to_server(McpServicer(),server)

def main():
    runtime=get_runtime()
    try:serve(register_mcp,50051)
    finally:runtime.close()

if __name__=='__main__':main()
