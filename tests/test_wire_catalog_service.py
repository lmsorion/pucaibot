"""作者：连茂森（AI）。元数据缓存与原文接口移除回归。"""
import time
from types import SimpleNamespace
import pytest
from pucaibot.services.puc_version import wire_catalog_service as service

@pytest.fixture
def fresh(monkeypatch):
    for value in (service._HOSTS,service._CACHE,service._JOBS,service._ACTIVE_STARTS):value.clear()
    jobs=[]
    monkeypatch.setattr(service,'_POOL',SimpleNamespace(submit=lambda *args:jobs.append(args)))
    yield jobs
    for value in (service._HOSTS,service._CACHE,service._JOBS,service._ACTIVE_STARTS):value.clear()


def entry(name='archive.log.zst',sampling=False,identity='1:2',fingerprint='one'):
    return {'name':name,'size':100,'mtime':1,'identity':identity,'fingerprint':fingerprint,'sampling':sampling,'compressed':name.endswith('.zst'),'range_status':'pending','start_time':'','end_time':''}


def test_polling_returns_pending_then_content_times_without_rescanning(monkeypatch,fresh):
    file=entry()
    monkeypatch.setattr(service.wire_catalog,'collect_wire_catalog',lambda *a:{'files':[file.copy()]})
    monkeypatch.setattr(service.wire_catalog,'inspect_wire_file',lambda *a:{**file,'start_time':'2026-11-01 10:00:00','end_time':'2026-11-01 11:00:00','range_status':'ready'})
    result=service.load('host',{})
    assert not result['complete'] and len(fresh)==1
    fn,*args=fresh.pop();fn(*args)
    result=service.status('host',{})
    assert result['complete'] and result['files'][0]['end_time']=='2026-11-01 11:00:00'
    result=service.load('host',{})
    assert result['complete'] and not fresh


def test_active_identity_reuses_start_and_never_returns_end(monkeypatch,fresh):
    file=entry('active.log',True)
    monkeypatch.setattr(service.wire_catalog,'collect_wire_catalog',lambda *a:{'files':[file.copy()]})
    monkeypatch.setattr(service.wire_catalog,'inspect_wire_file',lambda *a:{**file,'start_time':'2026-11-01 10:00:00','end_time':'','range_status':'ready'})
    service.load('host',{});fn,*args=fresh.pop();fn(*args)
    file['fingerprint']='two';file['size']=200
    result=service.load('host',{})
    assert result['complete'] and not fresh
    assert result['files'][0]['start_time']=='2026-11-01 10:00:00'
    assert result['files'][0]['end_time']==''


def test_catalog_endpoints_only_allow_registered_hosts_and_text_is_removed(client,monkeypatch):
    from pucaibot.services.has.compat import versions as api
    assert client.post('/api/auth/login',json={'username':'orion','password':'orion'}).status_code==200
    async def listed(request):return {'items':[{'ip':'10.8.8.8'}]}
    monkeypatch.setattr(api,'list_servers',listed);monkeypatch.setattr(api,'_ssh',lambda:{})
    metadata={'files':[entry()],'complete':False,'present':True,'running':False}
    monkeypatch.setattr(service,'load',lambda *a,**k:metadata)
    monkeypatch.setattr(service,'status',lambda *a,**k:metadata)
    assert client.get('/api/puc-version/wire?ip=10.8.8.8').json()['files'][0]['name']=='archive.log.zst'
    assert client.get('/api/puc-version/wire/files?ip=10.8.8.8').status_code==200
    assert client.get('/api/puc-version/wire/files?ip=other').status_code==404
    assert client.get('/api/puc-version/wire/text?ip=10.8.8.8').status_code==404


def test_only_requested_page_files_are_scanned(monkeypatch,fresh):
    files=[entry(name='archive_%d.log.zst' % i,fingerprint=str(i)) for i in range(100)]
    monkeypatch.setattr(service.wire_catalog,'collect_wire_catalog',lambda *a:{'files':files})
    first=service.load('host',{})
    assert len(first['files'])==20 and first['total_files']==100
    assert first['current_page']==1 and first['page_size']==20 and first['total_pages']==5
    assert len(fresh)==20
    second=service.status('host',{},page=2)
    assert len(second['files'])==20 and len(fresh)==40
    assert not set(x['name'] for x in first['files']) & set(x['name'] for x in second['files'])
    first_again=service.status('host',{},page=1)
    assert [x['name'] for x in first_again['files']]==[x['name'] for x in first['files']]
    assert len(fresh)==40
