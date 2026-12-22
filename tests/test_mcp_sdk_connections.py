"""Real official-SDK handshake/tool calls against synthetic local servers."""
import asyncio
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace as NS
import pytest
from pucaibot.services.mcp.client import connect
from pucaibot.services.mcp.runtime import Engine

SERVER='''from mcp.server.fastmcp import FastMCP
import sys
server=FastMCP("synthetic",host="127.0.0.1",port=int(sys.argv[2]) if len(sys.argv)>2 else 8000,stateless_http=True,json_response=True,log_level="ERROR")
@server.tool()
def echo(value:str,target_host:str="") -> str:
    return value+"@"+target_host
server.run(transport=sys.argv[1])
'''

def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0));return sock.getsockname()[1]

@pytest.mark.parametrize('transport',['streamable-http','sse','stdio'])
def test_sdk_real_initialize_discover_call_and_close(tmp_path,transport):
    pytest.importorskip('mcp')
    path=tmp_path/'synthetic_mcp.py';path.write_text(SERVER,encoding='utf-8')
    process=None
    try:
        if transport=='stdio':config={'name':'synthetic','transport':'stdio','command':sys.executable,'args':[str(path),'stdio']}
        else:
            port=free_port()
            process=subprocess.Popen([sys.executable,str(path),transport,str(port)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            for _ in range(160):
                try:
                    with socket.create_connection(('127.0.0.1',port),timeout=.1):break
                except OSError:
                    if process.poll() is not None:raise AssertionError('Synthetic MCP server exited')
                    time.sleep(.025)
            else:raise AssertionError('Synthetic MCP server did not bind')
            config={'name':'synthetic','transport':'http' if transport=='streamable-http' else 'sse','url':f'http://127.0.0.1:{port}/'+('mcp' if transport=='streamable-http' else 'sse')}
        async def run():
            engine=Engine(loader=lambda:{'enabled':True,'default_target_host':'10.0.0.8','servers':[config]},poll_interval=3600)
            await engine.start()
            try:
                for _ in range(400):
                    if engine.states['synthetic'].status=='connected':break
                    if engine.states['synthetic'].status=='error':raise AssertionError(engine._snapshot())
                    await asyncio.sleep(.025)
                else:raise AssertionError(engine._snapshot())
                tools=await engine.tools()
                assert tools['items'][0]['name']=='echo'
                result=await engine.call({'server':'synthetic','name':'echo','arguments':{'value':'hello'}})
                assert result['ok'] and result['text']=='hello@10.0.0.8'
            finally:await engine.close()
            assert not engine.states
        asyncio.run(run())
    finally:
        if process:
            process.terminate()
            try:process.wait(timeout=5)
            except subprocess.TimeoutExpired:process.kill();process.wait(timeout=5)


def test_rpc_requires_login_and_administrator_for_mutations():
    import grpc
    from pucaibot.common.rpc import metadata_of
    from pucaibot.common.errors import AppError
    from pucaibot.services.authorization.catalog import MCP_OPERATIONS_MANAGE
    from pucaibot.services.mcp.main import _identity
    class Context:
        def __init__(self,user):self.user=user
        def invocation_metadata(self):return metadata_of(self.user)
    with pytest.raises(AppError):_identity(Context({}))
    assert _identity(Context({'id':'u','role':'user'}))['id']=='u'
    with pytest.raises(AppError):_identity(Context({'id':'u','role':'user'}),MCP_OPERATIONS_MANAGE)
    assert _identity(Context({'id':'a','role':'admin'}),MCP_OPERATIONS_MANAGE)['id']=='a'


def test_agent_session_proxy_preserves_identity_and_never_claims_memory_save(monkeypatch):
    from pucaibot.common.rpc import metadata_of
    from pucaibot.services.agent_session.servicer import AgentSessionServicer
    from pucaibot.pb.agent_session.v1 import agent_session_pb2
    from pucaibot.pb.common.v1 import common_pb2
    from pucaibot.pb.mcp.v1 import mcp_pb2_grpc
    calls=[]
    class Stub:
        def __init__(self,*args):pass
        def ListServers(self,request,**kwargs):calls.append(('list',request,kwargs));return NS(payload='{"servers":[]}')
        def PutServers(self,request,**kwargs):calls.append(('put',request,kwargs));return NS(payload='{"ok":true}')
        def ListTools(self,request,**kwargs):calls.append(('tools',request,kwargs));return NS(payload='{"items":[]}')
    monkeypatch.setattr(mcp_pb2_grpc,'McpStub',Stub)
    class Context:
        def invocation_metadata(self):return metadata_of({'id':'u','role':'admin','username':'tester'})
    service=AgentSessionServicer();context=Context()
    service.ListMcpServers(common_pb2.Empty(),context)
    service.PutMcpServers(agent_session_pb2.Json(payload='{"action":"reload"}'),context)
    service.ListMcpTools(common_pb2.Empty(),context)
    assert [call[0] for call in calls]==['list','put','tools']
    assert all(dict(call[2]['metadata'])['x-user-id']=='u' and dict(call[2]['metadata'])['x-user-role']=='admin' for call in calls)
    assert json.loads(calls[1][1].payload)=={'action':'reload'}
