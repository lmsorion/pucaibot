import json
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pucaibot.services.has import config_checks as checks
from pucaibot.services.has.compat import configuration as api

@pytest.fixture
def settings_client(monkeypatch):
    async def admin(request):return {'id':'admin','role':'admin','username':'operator'}
    monkeypatch.setattr(api,'_user',admin)
    app=FastAPI();app.include_router(api.router)
    return TestClient(app)

def test_nonadmin_cannot_read_save_or_probe(settings_client,monkeypatch):
    async def user(request):return {'role':'user'}
    monkeypatch.setattr(api,'_user',user)
    for method,url in [('get','/api/config'),('post','/api/config'),('post','/api/test/llm')]:
        assert getattr(settings_client,method)(url).status_code==403

def test_probe_uses_masked_existing_secret_without_saving(settings_client,monkeypatch):
    monkeypatch.setattr(api.config_store,'merge_config',lambda body:{'llm':{'api_key':'retained'}})
    monkeypatch.setattr(api.config_store,'effective_config',lambda raw:raw)
    monkeypatch.setattr(api.config_store,'save_config',lambda *args:pytest.fail('Probe must never save'))
    seen=[]
    monkeypatch.setattr(checks,'check',lambda name,raw:seen.append((name,raw)) or {'ok':True,'message':'ok'})
    assert settings_client.post('/api/test/llm',json={'llm':{'api_key':'********'}}).json()['ok']
    assert seen[0][1]['llm']['api_key']=='retained'
    assert settings_client.post('/api/test/unknown',json={}).status_code==404

def test_save_returns_complete_masked_config(settings_client,monkeypatch):
    monkeypatch.setenv('CONFIG_WRITABLE','1')
    seen=[]
    monkeypatch.setattr(api.config_store,'read_config',lambda:{})
    monkeypatch.setattr(api.config_store,'save_config',lambda body:seen.append(body))
    monkeypatch.setattr(api.config_store,'public_config',lambda:{'config_path':'dedicated/config.toml','llm':{'api_key_set':True},'status':{'llm_ok':True},'read_only':False})
    response=settings_client.post('/api/config',json={'llm':{'temperature':0}})
    assert response.status_code==200
    assert response.json()['config']['can_edit_config']
    assert response.json()['config']['llm']['api_key_set']
    assert seen==[{'llm':{'temperature':0}}]
    assert response.headers['cache-control']=='no-store'

def test_actual_llm_payload_preserves_zero_temperature(monkeypatch):
    seen=[]
    monkeypatch.setattr(checks,'_post',lambda *args:seen.append(args) or {'choices':[{'message':{'content':'OK'}}]})
    result=checks.check('llm',{'llm':{'endpoint':'https://example.test/compatible-mode','api_key':'private','model':'test','temperature':0}})
    assert result['ok']
    assert seen[0][0]=='https://example.test/compatible-mode/v1/chat/completions'
    assert seen[0][1]['temperature']==0
    assert 'private' not in json.dumps(result)

def test_llm_empty_answer_is_not_success(monkeypatch):
    monkeypatch.setattr(checks,'_post',lambda *args:{'choices':[]})
    assert not checks.check('llm',{'llm':{'endpoint':'https://a.test/v1','api_key':'private','model':'test'}})['ok']

def test_error_never_returns_library_secret(monkeypatch):
    def broken(raw):raise RuntimeError('password=PRIVATE and https://key@server')
    monkeypatch.setitem(checks.CHECKS,'ftp',broken)
    result=checks.check('ftp',{})
    assert not result['ok']
    assert 'PRIVATE' not in result['message'] and 'key@' not in result['message']

def test_ftp_only_readonly_commands(monkeypatch):
    calls=[]
    class FTP:
        def __init__(self,**kwargs):pass
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def connect(self,*args):calls.append('connect')
        def login(self,*args):calls.append('login')
        def set_pasv(self,*args):calls.append('passive')
        def voidcmd(self,cmd):calls.append(cmd)
        def pwd(self):calls.append('PWD')
    monkeypatch.setattr(checks.ftplib,'FTP',FTP)
    assert checks.check('ftp',{'ftp':{'enabled':True,'host':'host','user':'u'}})['ok']
    assert calls==['connect','login','passive','NOOP','PWD']

def test_embedding_dimension_failure_prevents_milvus_request(monkeypatch):
    from pucaibot.services.knowledge import live
    monkeypatch.setattr(live,'_vector_settings',lambda raw:{'endpoint':'https://e.test/v1','key':'key','model':'embed','dim':3,'uri':'https://m.test','token':'t','database':'db','collection':'c'})
    seen=[]
    monkeypatch.setattr(checks,'_post',lambda *args:seen.append(args) or {'data':[{'embedding':[1,2]}]})
    assert not checks.check('knowledge',{})['ok']
    assert len(seen)==1

def test_disabled_connector_reports_failure():
    for name in ('redis','ftp','jenkins'):
        assert not checks.check(name,{})['ok']


def test_malformed_json_returns_400(settings_client):
    for url in ("/api/config", "/api/test/llm"):
        assert settings_client.post(url,content="{",headers={"Content-Type":"application/json"}).status_code==400

def test_milvus_sdk_denial_is_labeled_without_secret(monkeypatch):
    from pucaibot.services.knowledge import live, milvus_client
    monkeypatch.setattr(live,"_vector_settings",lambda raw:{"endpoint":"https://e.test/v1","key":"private-key","model":"embed","dim":2,"uri":"https://m.test","token":"private-token","database":"db","collection":"c"})
    monkeypatch.setattr(checks,"_post",lambda *args:{"data":[{"embedding":[1,2]}]})
    def factory(**kwargs):raise RuntimeError('private-token')
    monkeypatch.setattr(milvus_client,"_client_factory",factory)
    result=checks.check("knowledge",{})
    assert not result["ok"] and "Milvus" in result["message"]
    assert "private" not in result["message"]
