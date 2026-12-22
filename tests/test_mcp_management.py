import copy,json
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pucaibot.services.has import config_store as store
from pucaibot.services.has.compat import mcp as api

@pytest.fixture
def raw():
 return {'mcp':{'enabled':True,'default_target_host':'10.2.3.4','servers':[{'name':'lab','transport':'http','url':'https://example.test/mcp?token=url-private','headers':{'Authorization':'Bearer header-private','Other':'other-private'},'env':{'API_KEY':'env-private'},'args':['--token','arg-private'],'enabled':True,'timeout':17}]}}

def test_masked_roundtrip_keeps_all_credentials_and_unknown_fields(raw):
 public=store.public_config(raw)['mcp']
 assert all(secret not in json.dumps(public) for secret in ('url-private','header-private','other-private','env-private','arg-private'))
 assert store.merge_config({'mcp':public},raw)==raw

def test_create_edit_toggle_remove_survive_serialization(raw):
 payload=store.public_config(raw)['mcp']
 payload['servers'].append({'name':'python','transport':'stdio','command':'python','args':['-m','test_server'],'env':{'KEY':'new-private'}})
 payload['servers'][0]['headers']['Authorization']='Bearer replacement-private'
 payload['servers'][0]['__remove_headers']=['Other']
 payload['servers'][0]['__remove_env']=['API_KEY']
 merged=store.merge_config({'mcp':payload},raw)
 first=merged['mcp']['servers'][0]
 assert first['headers']=={'Authorization':'Bearer replacement-private'}
 assert first['env']=={} and first['timeout']==17
 assert len(merged['mcp']['servers'])==2
 assert store._same(__import__('tomllib').loads(store._dump_toml(merged)),merged)
 payload={'enabled':False,'servers':[{'name':'python','transport':'stdio','command':'python','args':['-m','test_server']}]}
 merged=store.merge_config({'mcp':payload},merged)
 assert not merged['mcp']['enabled'] and len(merged['mcp']['servers'])==1

@pytest.mark.parametrize('server',[{'name':'new','transport':'http','url':'********'}, {'name':'new','transport':'http','url':'file:///etc/passwd'},{'name':'new','transport':'stdio','command':'python','args':'not-array'}, {'name':'new','transport':'http','url':'https://host','headers':{'Authorization':'********'}},{'name':'new','transport':'http','url':'https://host','headers':{'Authorization':'x\r\ny'}}])
def test_invalid_servers_are_rejected(raw,server):
 with pytest.raises(store.ConfigError):store.merge_config({'mcp':{'servers':[server]}},raw)

def test_duplicate_server_names_rejected(raw):
 with pytest.raises(store.ConfigError):store.merge_config({'mcp':{'servers':[{'name':'x','url':'https://a'},{'name':'x','url':'https://b'}]}},raw)

@pytest.fixture
def client(monkeypatch):
 async def admin(request):return {'id':'id','role':'admin','username':'tester'}
 monkeypatch.setattr(api,'_user',admin)
 app=FastAPI();app.include_router(api.router)
 return TestClient(app)

def test_status_and_tools_come_from_runtime(client,monkeypatch):
 seen=[]
 def rpc(method,user,body=None,timeout=8):
  seen.append(method)
  return {'ok':True,'servers':[{'name':'lab','connected':True,'tools_count':2}]} if method=='ListServers' else {'items':[{'name':'x','server':'lab'}]}
 monkeypatch.setattr(api,'rpc',rpc)
 assert client.get('/api/mcp/status').json()['servers'][0]['connected']
 assert client.get('/api/mcp/tools').json()['tools'][0]['name']=='x'
 assert seen==['ListServers','ListTools']

def test_reconnect_and_call_require_admin(client,monkeypatch):
 async def user(request):return {'id':'id','role':'user'}
 monkeypatch.setattr(api,'_user',user)
 for path in ('/api/mcp/reconnect','/api/mcp/call'):
  assert client.post(path,json={}).status_code==403

def test_explicit_call_not_replayed_and_target_passed(client,monkeypatch):
 calls=[]
 monkeypatch.setattr(api,'rpc',lambda *args:calls.append(args) or {'ok':True,'text':'ok'})
 response=client.post('/api/mcp/call',json={'server':'lab','tool':'read','arguments':{},'timeout_seconds':10})
 assert response.status_code==200 and response.json()['ok']
 assert len(calls)==1 and calls[0][0]=='Call' and calls[0][-1]==15

def test_config_saved_even_when_mcp_rpc_down(monkeypatch):
 from pucaibot.services.has.compat import configuration as cfg
 async def admin(request):return {'id':'id','role':'admin'}
 monkeypatch.setattr(cfg,'_user',admin)
 snapshots=iter([{'mcp':{'enabled':False}},{'mcp':{'enabled':True}}])
 monkeypatch.setattr(store,'read_config',lambda:next(snapshots))
 monkeypatch.setattr(store,'save_config',lambda body:None)
 monkeypatch.setattr(cfg,'_public',lambda user:{'llm':{},'status':{},'config_path':'dedicated'})
 def broken(*args):raise RuntimeError('private endpoint details')
 monkeypatch.setattr(api,'rpc',broken)
 app=FastAPI();app.include_router(cfg.router)
 response=TestClient(app).post('/api/config',json={'mcp':{'enabled':True}})
 assert response.status_code==200 and response.json()['ok'] and response.json()['mcp_reload_pending']
 assert 'private endpoint' not in response.text


@pytest.mark.parametrize("key", ["Authorization", "authorization"])
def test_user_mcp_token_gets_required_bearer_prefix(raw,key):
    server={"name":"new-deployment","transport":"http","url":"https://example.test/mcp","headers":{key:"pucut_synthetic-test-token"}}
    result=store.merge_config({"mcp":{"servers":[server]}},raw)
    assert result["mcp"]["servers"][0]["headers"][key]=="Bearer pucut_synthetic-test-token"
    assert "synthetic-test-token" not in json.dumps(store.public_config(result))

@pytest.mark.parametrize("value", ["Bearer pucut_synthetic-test-token", "Basic synthetic", "custom-token"])
def test_authorization_with_other_schemes_is_preserved(raw,value):
    server={"name":"new-deployment","transport":"http","url":"https://example.test/mcp","headers":{"Authorization":value}}
    result=store.merge_config({"mcp":{"servers":[server]}},raw)
    assert result["mcp"]["servers"][0]["headers"]["Authorization"]==value


def test_header_name_case_change_replaces_existing_authorization(raw):
    result=store.merge_config({"mcp":{"servers":[{"name":"lab","headers":{"authorization":"pucut_new-synthetic"}}]}},raw)
    headers=result["mcp"]["servers"][0]["headers"]
    assert len([key for key in headers if key.lower()=="authorization"])==1
    assert headers["authorization"]=="Bearer pucut_new-synthetic"

def test_header_names_duplicate_ignoring_case_are_rejected(raw):
    with pytest.raises(store.ConfigError):
        store.merge_config({"mcp":{"servers":[{"name":"lab","headers":{"Authorization":"Bearer a","authorization":"Bearer b"}}]}},raw)
