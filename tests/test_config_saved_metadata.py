"""Saved-file metadata must distinguish persistence from MCP connectivity."""
from datetime import datetime, timezone
import json
import os

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from pucaibot.services.has import config_store as store
from pucaibot.services.has.compat import configuration as api


@pytest.fixture
def configuration(tmp_path, monkeypatch):
    path=tmp_path/'config.toml'
    path.write_text('[llm]\nendpoint="https://model.invalid/v1"\nmodel="synthetic"\napi_key="private-test-key"\ntemperature=0.2\n[mcp]\nenabled=false\nservers=[]\n',encoding='utf-8')
    monkeypatch.setenv('LEGACY_AIBOT_CONFIG',str(path))
    monkeypatch.setenv('CONFIG_WRITABLE','1')
    for name in ('LLM_BASE_URL','LLM_API_KEY','LLM_CHAT_MODEL','LLM_TEMPERATURE'):
        monkeypatch.delenv(name,raising=False)
    async def admin(request):return {'id':'admin','role':'admin','username':'tester'}
    monkeypatch.setattr(api,'_user',admin)
    app=FastAPI();app.include_router(api.router)
    return path,TestClient(app)


def test_get_reports_real_file_modified_time_without_secret(configuration):
    path,client=configuration
    os.utime(path,(1800000123.456,1800000123.456))
    response=client.get('/api/config')
    assert response.status_code==200
    timestamp=response.json()['config_saved_at']
    observed=datetime.fromisoformat(timestamp)
    assert observed.utcoffset().total_seconds()==0
    assert abs(observed.timestamp()-path.stat().st_mtime)<0.002
    assert 'private-test-key' not in response.text
    assert response.json()['llm']['api_key_set'] is True


def test_successful_save_has_verified_timestamp_and_can_be_read_back(configuration):
    path,client=configuration
    response=client.post('/api/config',json={'llm':{'temperature':0}})
    assert response.status_code==200
    body=response.json()
    assert body['save_confirmed'] is True
    assert body['saved_at']==body['config']['config_saved_at']
    assert datetime.fromisoformat(body['saved_at']).utcoffset().total_seconds()==0
    current=client.get('/api/config').json()
    assert current['config_saved_at']==body['saved_at']
    assert current['llm']['temperature']==0
    assert store.read_config()['llm']['api_key']=='private-test-key'
    assert 'private-test-key' not in response.text


def test_write_failure_does_not_claim_save_confirmed(configuration,monkeypatch):
    path,client=configuration
    before=path.read_bytes()
    def fail(payload):raise store.ConfigError('Synthetic write failure',503)
    monkeypatch.setattr(store,'save_config',fail)
    response=client.post('/api/config',json={'llm':{'temperature':0}})
    assert response.status_code==503
    assert response.json().get('save_confirmed') is not True
    assert 'saved_at' not in response.json()
    assert path.read_bytes()==before


def test_raw_view_without_accessible_file_has_no_fabricated_saved_time(tmp_path,monkeypatch):
    monkeypatch.setenv('LEGACY_AIBOT_CONFIG',str(tmp_path/'missing.toml'))
    view=store.public_config(raw={'llm':{'api_key':'synthetic-private'}})
    assert view['config_saved_at'] is None
    assert 'synthetic-private' not in json.dumps(view)


def test_mcp_reload_failure_still_confirms_persistence_and_timestamp(configuration,monkeypatch):
    from pucaibot.services.has.compat import mcp
    path,client=configuration
    def unavailable(*args):raise RuntimeError('Synthetic RPC outage')
    monkeypatch.setattr(mcp,'rpc',unavailable)
    response=client.post('/api/config',json={'mcp':{'enabled':True}})
    assert response.status_code==200
    body=response.json()
    assert body['save_confirmed'] is True and body['mcp_reload_pending'] is True
    assert body['saved_at']==client.get('/api/config').json()['config_saved_at']
    assert '已重新加载' not in body['message']
    assert 'private-test-key' not in response.text


def test_compatibility_response_without_metadata_has_utc_timestamp(configuration,monkeypatch):
    path,client=configuration
    original=api._public
    def without_meta(user):
        view=original(user);view.pop('config_saved_at',None);return view
    monkeypatch.setattr(api,'_public',without_meta)
    response=client.post('/api/config',json={'llm':{'temperature':0}})
    assert response.status_code==200
    assert response.json()['save_confirmed'] is True
    assert datetime.fromisoformat(response.json()['saved_at']).tzinfo==timezone.utc
