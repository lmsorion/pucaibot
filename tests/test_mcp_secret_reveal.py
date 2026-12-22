"""Administrator-only, single-field plaintext reveal of stored MCP credentials."""
import copy
import json

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from pucaibot.services.has import config_store
from pucaibot.services.has.compat import configuration, mcp as api


@pytest.fixture
def setup(monkeypatch, caplog):
    raw={'llm':{'api_key':'unrelated-model-private'},'mcp':{'enabled':True,'servers':[
        {'name':'deployment','transport':'http','url':'https://server.invalid/mcp','headers':{'Authorization':'Bearer persisted-private','X-Other':'other-header-private'},'env':{'API_KEY':'env-private','api_key':'lower-env-private'}},
        {'name':'legacy','transport':'http','url':'https://server.invalid/mcp','header':{'Authorization':'Bearer legacy-private'}},
        {'name':'other','headers':{'Authorization':'Bearer other-server-private'}}]}}
    original=copy.deepcopy(raw)
    async def admin(request):return {'id':'admin','role':'admin','username':'operator'}
    monkeypatch.setattr(api,'_user',admin)
    monkeypatch.setattr(configuration,'_user',admin)
    monkeypatch.setattr(config_store,'read_config',lambda:raw)
    def forbidden(*args,**kwargs):raise AssertionError('Reveal must neither save config nor call a remote MCP')
    monkeypatch.setattr(config_store,'save_config',forbidden)
    monkeypatch.setattr(api,'rpc',forbidden)
    app=FastAPI();app.include_router(api.router);app.include_router(configuration.router)
    with TestClient(app) as client:
        yield client,raw,original
    assert raw==original
    assert not any(secret in caplog.text for secret in ('persisted-private','env-private','legacy-private','other-header-private'))


def request(client,server='deployment',field='headers',key='Authorization'):
    return client.post('/api/mcp/secret/reveal',json={'server_name':server,'field':field,'key':key})


def test_reveal_returns_only_selected_persisted_value_and_does_not_cache(setup):
    client,raw,_=setup
    response=request(client)
    assert response.status_code==200
    assert response.json()=={'ok':True,'value':'Bearer persisted-private'}
    assert response.headers['cache-control']=='no-store, private'
    assert response.headers['pragma']=='no-cache'
    assert 'other-header-private' not in response.text
    assert 'other-server-private' not in response.text
    assert 'unrelated-model-private' not in response.text


@pytest.mark.parametrize('key',['Authorization','authorization','AUTHORIZATION'])
def test_header_lookup_is_case_insensitive(setup,key):
    client,*_=setup
    assert request(client,key=key).json()['value']=='Bearer persisted-private'


def test_legacy_header_alias_and_environment_exact_case(setup):
    client,*_=setup
    assert request(client,server='legacy').json()['value']=='Bearer legacy-private'
    assert request(client,field='env',key='API_KEY').json()['value']=='env-private'
    assert request(client,field='env',key='api_key').json()['value']=='lower-env-private'
    assert request(client,field='env',key='Api_Key').status_code==404


def test_regular_get_config_stays_masked_even_after_reveal(setup):
    client,*_=setup
    assert request(client).status_code==200
    response=client.get('/api/config')
    assert response.status_code==200
    view=response.json()
    assert view['mcp']['servers'][0]['headers']['Authorization']=='********'
    assert 'persisted-private' not in response.text and 'unrelated-model-private' not in response.text


@pytest.mark.parametrize('role',['user','viewer','',None])
def test_non_administrators_are_denied_before_reading_config(setup,monkeypatch,role):
    client,*_=setup
    async def user(request):return {'id':'ordinary','role':role}
    monkeypatch.setattr(api,'_user',user)
    monkeypatch.setattr(config_store,'read_config',lambda:pytest.fail('Must authorize before reading secrets'))
    response=request(client)
    assert response.status_code==403
    assert 'persisted-private' not in response.text


def test_unauthenticated_is_401_before_reading_config(setup,monkeypatch):
    client,*_=setup
    async def anonymous(request):raise HTTPException(401,'Please sign in')
    monkeypatch.setattr(api,'_user',anonymous)
    monkeypatch.setattr(config_store,'read_config',lambda:pytest.fail('Must authenticate before reading secrets'))
    assert request(client).status_code==401


@pytest.mark.parametrize('body',[
    {},[],None,{'server_name':'deployment','field':'headers'},
    {'server_name':'deployment','field':'llm','key':'api_key'},
    {'server_name':'deployment','field':'headers','key':'Authorization','value':'should-not-be-submitted'},
    {'server_name':'','field':'headers','key':'Authorization'},
    {'server_name':1,'field':'headers','key':'Authorization'},
    {'server_name':'deployment','field':'headers','key':None},
    {'server_name':'deployment','field':'headers','key':'A\r\nB'},
    {'server_name':'deployment','field':'headers','key':'x'*129},
    {'server_name':'deployment','field':['headers'],'key':'Authorization'},
])
def test_invalid_or_missing_selection_is_400(setup,body):
    client,*_=setup
    response=client.post('/api/mcp/secret/reveal',json=body)
    assert response.status_code==400
    assert 'persisted-private' not in response.text


def test_malformed_json_is_400_and_get_cannot_reveal(setup):
    client,*_=setup
    assert client.post('/api/mcp/secret/reveal',content='{',headers={'Content-Type':'application/json'}).status_code==400
    assert client.get('/api/mcp/secret/reveal').status_code==405


@pytest.mark.parametrize('server,key',[('missing','Authorization'),('Deployment','Authorization'),('deployment','missing')])
def test_unknown_server_or_key_is_404_without_secret_echo(setup,server,key):
    client,*_=setup
    response=request(client,server=server,key=key)
    assert response.status_code==404
    assert not any(value in response.text for value in ('persisted-private','other-server-private'))


def test_non_string_stored_value_is_not_coerced_to_secret_dump(setup,monkeypatch):
    client,*_=setup
    monkeypatch.setattr(config_store,'read_config',lambda:{'mcp':{'servers':[{'name':'deployment','headers':{'Authorization':{'token':'private'}}}]}})
    response=request(client)
    assert response.status_code==400
    assert 'private' not in response.text


def test_config_read_failure_is_sanitized(setup,monkeypatch):
    client,*_=setup
    def unavailable():raise config_store.ConfigError('Synthetic config unavailable',503)
    monkeypatch.setattr(config_store,'read_config',unavailable)
    response=request(client)
    assert response.status_code==503
    assert 'persisted-private' not in response.text
