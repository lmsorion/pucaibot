"""MCP HTTP management: persisted configuration, live status, and explicit calls."""
import json,math
import grpc
from fastapi import APIRouter,HTTPException,Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool
from pucaibot.common.config import addr
from pucaibot.common.rpc import channel,metadata_of
from pucaibot.pb.common.v1 import common_pb2
from pucaibot.pb.mcp.v1 import mcp_pb2,mcp_pb2_grpc
from pucaibot.services.authorization import catalog
from pucaibot.services.has.clients import _user,_http
from pucaibot.services.has.compat.configuration import _admin

router=APIRouter()

def rpc(method,user,body=None,timeout=8):
    request=common_pb2.Empty() if body is None else mcp_pb2.Json(payload=json.dumps(body,ensure_ascii=False))
    try:
        if method=='Call':
            # A tool may change external state: do not replay calls after connection errors.
            with grpc.insecure_channel(addr('mcp-server'),options=[('grpc.enable_retries',0)]) as connection:
                result=getattr(mcp_pb2_grpc.McpStub(connection),method)(request,metadata=metadata_of(user),timeout=timeout)
        else:
            result=getattr(mcp_pb2_grpc.McpStub(channel('mcp-server')),method)(request,metadata=metadata_of(user),timeout=timeout)
        return json.loads(result.payload or '{}')
    except grpc.RpcError as exc:_http(exc)

async def status(request):
    user=await _user(request)
    return await run_in_threadpool(rpc,'ListServers',user)

@router.get('/api/mcp/status')
async def get_status(request:Request):return await status(request)

@router.get('/api/mcp/tools')
async def get_tools(request:Request):
    user=await _user(request)
    result=await run_in_threadpool(rpc,'ListTools',user)
    result.setdefault('tools',result.get('items') or [])
    return result

@router.post('/api/mcp/reconnect')
async def reconnect(request:Request):
    user=await _user(request)
    _admin(user, catalog.MCP_OPERATIONS_MANAGE)
    try:body=await request.json()
    except ValueError:raise HTTPException(400,'MCP 请求不是有效 JSON') from None
    if not isinstance(body,dict):raise HTTPException(400,'MCP 请求必须是对象')
    name=body.get('server_name') or body.get('name') or ''
    if not isinstance(name,str):raise HTTPException(400,'MCP Server 名称无效')
    return await run_in_threadpool(rpc,'PutServers',user,{'action':'reconnect','server_name':name},15)

@router.post('/api/mcp/call')
async def call(request:Request):
    user=await _user(request)
    _admin(user, catalog.MCP_OPERATIONS_MANAGE)
    try:body=await request.json()
    except ValueError:raise HTTPException(400,'MCP 请求不是有效 JSON') from None
    if not isinstance(body,dict):raise HTTPException(400,'MCP 请求必须是对象')
    try:
        timeout=float(body.get('timeout_seconds') or body.get('timeout') or 30)
        if not math.isfinite(timeout) or not 1<=timeout<=120:raise ValueError()
    except (ValueError,TypeError):raise HTTPException(400,'MCP 超时参数无效') from None
    body['timeout_seconds']=timeout
    return await run_in_threadpool(rpc,'Call',user,body,timeout+5)

@router.post('/api/mcp/servers')
async def save_servers(request:Request):
    from pucaibot.services.has.compat.configuration import persist
    user=await _user(request)
    _admin(user, catalog.MCP_CREDENTIALS_MANAGE)
    try:body=await request.json()
    except ValueError:raise HTTPException(400,'MCP 请求不是有效 JSON') from None
    return await persist(user,{'mcp':body})


def _stored_secret(server_name,field,key):
    from pucaibot.services.has import config_store
    try:
        raw=config_store.read_config()
    except config_store.ConfigError as exc:
        raise HTTPException(exc.status_code,str(exc)) from None
    servers=(raw.get('mcp') or {}).get('servers') or []
    matching=[item for item in servers if isinstance(item,dict) and item.get('name')==server_name]
    if not matching:
        raise HTTPException(404,'未找到已保存的 MCP Server')
    if len(matching)!=1:
        raise HTTPException(400,'已保存的 MCP Server 名称不唯一，请先修正配置')
    server=matching[0]
    values=(server.get('headers') or server.get('header') or {}) if field=='headers' else (server.get('env') or {})
    if not isinstance(values,dict):
        raise HTTPException(404,'未找到已保存的字段')
    matching_keys=[stored for stored in values if isinstance(stored,str) and (stored.lower()==key.lower() if field=='headers' else stored==key)]
    if not matching_keys:
        raise HTTPException(404,'未找到已保存的字段')
    if len(matching_keys)!=1:
        raise HTTPException(400,'已保存的 Header 名称不唯一，请先修正配置')
    value=values[matching_keys[0]]
    if not isinstance(value,str):
        raise HTTPException(400,'已保存的字段不是文本，无法显示')
    return value


@router.post('/api/mcp/secret/reveal')
async def reveal_secret(request:Request):
    # Reveal one explicitly selected persisted value; regular config stays masked.
    user=await _user(request)
    _admin(user, catalog.MCP_CREDENTIALS_MANAGE)
    try:
        body=await request.json()
    except ValueError:
        raise HTTPException(400,'MCP 请求不是有效 JSON') from None
    if not isinstance(body,dict) or set(body)!={'server_name','field','key'}:
        raise HTTPException(400,'请指定 MCP Server、字段分组和字段名')
    server_name,field,key=body['server_name'],body['field'],body['key']
    if field not in ('headers','env'):
        raise HTTPException(400,'仅支持显示 MCP Headers 或环境变量')
    if any(not isinstance(value,str) or not value.strip() or len(value)>128 or any(ord(char)<32 or ord(char)==127 for char in value) for value in (server_name,key)):
        raise HTTPException(400,'MCP Server 或字段名称无效')
    value=await run_in_threadpool(_stored_secret,server_name,field,key)
    return JSONResponse({'ok':True,'value':value},headers={'Cache-Control':'no-store, private','Pragma':'no-cache'})
