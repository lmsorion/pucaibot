import asyncio
import copy
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace as NS
import httpx
import pytest
from pucaibot.services.mcp.runtime import Engine, safe_error, Runtime
from pucaibot.services.mcp.client import resolve_transport, child_environment

class Session:
    def __init__(self):self.calls=[];self.owner=None;self.closed=False;self.fail=False
    async def initialize(self):self.owner=asyncio.current_task()
    async def list_tools(self,**kwargs):
        assert asyncio.current_task()==self.owner
        return NS(tools=[NS(name='echo',description='Synthetic echo',inputSchema={'type':'object','properties':{'target_host':{'type':'string'},'value':{}},'required':['target_host']}),NS(name='plain',description='',inputSchema={'type':'object','properties':{}})],nextCursor=None)
    async def send_ping(self):assert asyncio.current_task()==self.owner
    async def call_tool(self,name,arguments,**kwargs):
        assert asyncio.current_task()==self.owner
        self.calls.append((name,copy.deepcopy(arguments)))
        if self.fail:raise TimeoutError('secret must never appear')
        return NS(content=[NS(model_dump=lambda **kw:{'type':'text','text':'OK'},text='OK')],isError=False)

async def wait_connected(engine,name='one'):
    for _ in range(100):
        if engine.states.get(name) and engine.states[name].status=='connected':return
        await asyncio.sleep(.01)
    raise AssertionError(engine._snapshot())

def fixture_engine(config=None,**kwargs):
    config=config or {'enabled':True,'default_target_host':'10.0.0.8','servers':[{'name':'one','transport':'http','url':'http://example.invalid/mcp'}]}
    sessions=[]
    @asynccontextmanager
    async def connector(config):
        session=Session();sessions.append(session)
        try:yield session
        finally:
            assert asyncio.current_task()==session.owner
            session.closed=True
    return Engine(loader=lambda:copy.deepcopy(config),connector=connector,poll_interval=3600,heartbeat=3600,retry_initial=10,**kwargs),config,sessions

@pytest.mark.parametrize('mode,expected',[('http','http'),('streamable-http','http'),('sse','http')])
def test_transport_mcp_compat(mode,expected):assert resolve_transport({'transport':mode,'url':'http://host/mcp'})==expected

def test_http_sse_url_compat():assert resolve_transport({'transport':'http','url':'http://host/sse'})=='sse'

def test_private_transport_override():assert resolve_transport({'transport':'sse','url':'http://host/mcp','_transport_override':'sse'})=='sse'

def test_child_environment_does_not_inherit_service_secrets(monkeypatch):
    monkeypatch.setenv('LLM_API_KEY','private-key');monkeypatch.setenv('REDIS_PASSWORD','private-password')
    result=child_environment({'EXPLICIT':'allowed'})
    assert result['EXPLICIT']=='allowed' and 'LLM_API_KEY' not in result and 'REDIS_PASSWORD' not in result

def test_discovery_call_target_host_and_same_owner_cleanup():
    async def run():
        engine,config,sessions=fixture_engine();await engine.start()
        try:
            await wait_connected(engine)
            assert (await engine.status())['servers'][0]['tool_count']==2
            assert len((await engine.tools())['items'])==2
            assert (await engine.call({'server':'one','name':'echo','arguments':{'value':'hi'}}))['ok']
            assert sessions[0].calls[-1][1]['target_host']=='10.0.0.8'
            await engine.call({'server':'one','name':'echo','arguments':{'target_host':'10.0.0.9'}})
            assert sessions[0].calls[-1][1]['target_host']=='10.0.0.9'
            await engine.call({'server':'one','name':'plain','arguments':{}})
            assert 'target_host' not in sessions[0].calls[-1][1]
        finally:await engine.close()
        assert all(s.closed for s in sessions)
    asyncio.run(run())

def test_disable_and_credentials_change_reconcile():
    async def run():
        engine,config,sessions=fixture_engine();await engine.start()
        try:
            await wait_connected(engine)
            config['servers'][0]['headers']={'Authorization':'new-secret'}
            await engine.reconcile();await wait_connected(engine)
            assert len(sessions)==2 and sessions[0].closed
            assert 'new-secret' not in json.dumps(await engine.status())
            config['enabled']=False;await engine.reconcile()
            state=(await engine.status())['servers'][0]
            assert state['status']=='disabled' and not state['connected'] and not (await engine.tools())['items']
            assert all(s.closed for s in sessions)
        finally:await engine.close()
    asyncio.run(run())

def test_invalid_file_stops_connections_and_reports_real_error():
    async def run():
        engine,config,sessions=fixture_engine();await engine.start()
        try:
            await wait_connected(engine);config['servers']=[{'name':'one'},{'name':'one'}]
            result=await engine.status()
            assert not result['ok'] and result['config_error'] and not result['servers']
            assert sessions[0].closed
        finally:await engine.close()
    asyncio.run(run())

@pytest.mark.parametrize('body',[{'server':'missing','name':'echo'},{'server':'one','name':'missing'},{'server':'one','name':'echo','arguments':[]},{'server':'one','name':'echo','timeout_seconds':0},{'server':'one','name':'echo','timeout_seconds':float('nan')}])
def test_invalid_calls_not_executed(body):
    async def run():
        engine,config,sessions=fixture_engine();await engine.start()
        try:
            await wait_connected(engine)
            assert not (await engine.call(body))['ok']
            assert not sessions[0].calls
        finally:await engine.close()
    asyncio.run(run())

def test_required_target_host_missing_is_not_executed():
    async def run():
        engine,config,sessions=fixture_engine();config['default_target_host']='';await engine.start()
        try:
            await wait_connected(engine)
            assert not (await engine.call({'server':'one','name':'echo'}))['ok']
            assert not sessions[0].calls
        finally:await engine.close()
    asyncio.run(run())

def test_failed_tool_not_retried_and_error_sanitized():
    async def run():
        engine,config,sessions=fixture_engine();await engine.start()
        try:
            await wait_connected(engine);sessions[0].fail=True
            result=await engine.call({'server':'one','name':'plain'})
            assert not result['ok'] and 'secret' not in json.dumps(result)
            assert len(sessions[0].calls)==1
        finally:await engine.close()
    asyncio.run(run())

def test_http_handshake_405_falls_back_to_sse_once():
    async def run():
        attempts=[]
        @asynccontextmanager
        async def connector(config):
            attempts.append(config.get('_transport_override','http'))
            if config.get('_transport_override')!='sse':
                raise httpx.HTTPStatusError('private-token',request=httpx.Request('POST','http://host/mcp'),response=httpx.Response(405))
            session=Session()
            yield session
        engine=Engine(loader=lambda:{'enabled':True,'servers':[{'name':'one','transport':'http','url':'http://host/mcp'}]},connector=connector,poll_interval=3600)
        await engine.start()
        try:
            await wait_connected(engine)
            assert attempts==['http','sse']
            assert (await engine.status())['servers'][0]['resolved_transport']=='sse'
        finally:await engine.close()
    asyncio.run(run())

@pytest.mark.parametrize('code',[401,403,404,405,500])
def test_http_errors_never_expose_endpoint_or_token(code):
    error=httpx.HTTPStatusError('private-token',request=httpx.Request('POST','http://private:secret@host/mcp?key=secret'),response=httpx.Response(code))
    text=safe_error(ExceptionGroup('secret',[error]))
    assert str(code) in text and 'secret' not in text and 'private-token' not in text

def test_memory_registration_uses_real_runtime():
    from pucaibot.services.memory.servicer import register_mcp,McpServicer
    from pucaibot.services.mcp.main import register_mcp as actual,McpServicer as real
    assert register_mcp is actual and McpServicer is real


def test_reload_preserves_unchanged_connections_and_target_update():
    async def run():
        engine,config,sessions=fixture_engine();await engine.start()
        try:
            await wait_connected(engine)
            task=engine.states['one'].task
            config['default_target_host']='10.0.0.20'
            result=await engine.reload()
            assert result['servers'][0]['connected']
            assert engine.states['one'].task is task and len(sessions)==1 and not sessions[0].closed
            await engine.call({'server':'one','name':'echo','arguments':{}})
            assert sessions[0].calls[-1][1]['target_host']=='10.0.0.20'
            config['servers'][0]['headers']={'Authorization':'changed-secret'}
            await engine.reload();await wait_connected(engine)
            assert engine.states['one'].task is not task and sessions[0].closed and len(sessions)==2
            previous=engine.states['one'].task
            await engine.reconnect('one');await wait_connected(engine)
            assert engine.states['one'].task is not previous and len(sessions)==3
        finally:await engine.close()
    asyncio.run(run())


def test_putservers_distinguishes_reload_from_forced_reconnect():
    from pucaibot.services.mcp.main import McpServicer
    from pucaibot.common.rpc import metadata_of
    from pucaibot.pb.mcp.v1 import mcp_pb2
    calls=[]
    class Fake:
        def reload(self):calls.append(('reload',));return {'ok':True}
        def reconnect(self,name):calls.append(('reconnect',name));return {'ok':True}
    class Context:
        def invocation_metadata(self):return metadata_of({'id':'admin','role':'admin'})
    service=McpServicer(runtime=Fake())
    service.PutServers(mcp_pb2.Json(payload=json.dumps({'action':'reload'})),Context())
    service.PutServers(mcp_pb2.Json(payload=json.dumps({'action':'reconnect','server_name':'one'})),Context())
    assert calls==[('reload',),('reconnect','one')]
