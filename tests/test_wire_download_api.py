"""作者：连茂森（AI）。原文件下载的鉴权、响应与连接释放测试。"""
import pytest


def setup(client,monkeypatch):
    from pucaibot.services.has.compat import versions as api
    from pucaibot.services.puc_version import wire_download
    assert client.post('/api/auth/login',json={'username':'orion','password':'orion'}).status_code==200
    async def listed(request):return {'items':[{'ip':'10.8.8.8'}]}
    monkeypatch.setattr(api,'list_servers',listed)
    monkeypatch.setattr(api,'_ssh',lambda:{})
    return api,wire_download


@pytest.mark.parametrize('name,data',[('current.log',b'log\nline\n'),('archive.log.zst',b'\x28\xb5\x2f\xfd\x00\xff\x01')])
def test_download_is_attachment_with_exact_original_bytes(client,monkeypatch,name,data):
    api,module=setup(client,monkeypatch)
    class Stream:
        filename=name;size=len(data);closed=False
        def iter_bytes(self):
            for i in range(0,len(data),3):yield data[i:i+3]
        def close(self):self.closed=True
    stream=Stream()
    monkeypatch.setattr(module,'open_wire_download',lambda *a:stream)
    response=client.get('/api/puc-version/wire/download',params={'ip':'10.8.8.8','file':name})
    assert response.status_code==200,response.text
    assert response.content==data
    assert response.headers['content-length']==str(len(data))
    assert name in response.headers['content-disposition'] and 'attachment' in response.headers['content-disposition']
    assert response.headers['x-accel-buffering']=='no'
    assert response.headers['cache-control']=='no-store'
    assert stream.closed


@pytest.mark.parametrize('name', ['../secret.log', 'bad.log\r\nX-Header: x', 'x.txt', '/etc/password.log'])
def test_invalid_filename_never_opens_remote_stream(client,monkeypatch,name):
    api,module=setup(client,monkeypatch)
    def forbidden(*a):raise AssertionError('No SSH for invalid path')
    monkeypatch.setattr(module,'open_wire_download',forbidden)
    response=client.get('/api/puc-version/wire/download',params={'ip':'10.8.8.8','file':name})
    assert response.status_code==400


def test_unknown_host_and_unauthenticated_download_rejected(client,monkeypatch):
    api,module=setup(client,monkeypatch)
    monkeypatch.setattr(module,'open_wire_download',lambda *a:(_ for _ in ()).throw(AssertionError('No SSH')))
    assert client.get('/api/puc-version/wire/download',params={'ip':'unknown','file':'top.log'}).status_code==404
    from fastapi import HTTPException
    async def no_user(request):raise HTTPException(401,'Not logged in')
    monkeypatch.setattr(api,'_user',no_user)
    assert client.get('/api/puc-version/wire/download',params={'ip':'10.8.8.8','file':'top.log'}).status_code==401


@pytest.mark.parametrize('exception,status',[(FileNotFoundError('rotated'),404),(ValueError('unsafe'),400),(RuntimeError('offline'),502)])
def test_open_failure_releases_download_slot(client,monkeypatch,exception,status):
    api,module=setup(client,monkeypatch)
    def fail(*a):raise exception
    monkeypatch.setattr(module,'open_wire_download',fail)
    for _ in range(5):
        assert client.get('/api/puc-version/wire/download',params={'ip':'10.8.8.8','file':'top.log'}).status_code==status


def test_download_concurrency_limit_rejects_without_ssh(client,monkeypatch):
    api,module=setup(client,monkeypatch)
    import threading
    slots=threading.BoundedSemaphore(1);slots.acquire()
    monkeypatch.setattr(api,'_DOWNLOAD_SLOTS',slots)
    monkeypatch.setattr(module,'open_wire_download',lambda *a:(_ for _ in ()).throw(AssertionError('No SSH')))
    response=client.get('/api/puc-version/wire/download',params={'ip':'10.8.8.8','file':'top.log'})
    assert response.status_code==429 and response.headers['retry-after']=='30'

def test_cancelled_handshake_closes_late_opened_stream(monkeypatch):
    import asyncio,threading
    from types import SimpleNamespace
    from pucaibot.services.has.compat import versions as api
    from pucaibot.services.puc_version import wire_download
    began=threading.Event();finish=threading.Event();closed=threading.Event()
    async def user(request):return {'id':'owner'}
    async def listed(request):return {'items':[{'ip':'10.8.8.8'}]}
    class Stream:
        def close(self):closed.set()
    def opening(*a):
        began.set();finish.wait(3);return Stream()
    slots=threading.BoundedSemaphore(1)
    monkeypatch.setattr(api,'_user',user);monkeypatch.setattr(api,'list_servers',listed)
    monkeypatch.setattr(api,'_ssh',lambda:{})
    monkeypatch.setattr(api,'_DOWNLOAD_SLOTS',slots)
    monkeypatch.setattr(wire_download,'open_wire_download',opening)
    async def scenario():
        task=asyncio.create_task(api.download_wire_file(SimpleNamespace(query_params={'ip':'10.8.8.8','file':'top.log'})))
        assert await asyncio.to_thread(began.wait,2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):await task
        finish.set()
        assert await asyncio.to_thread(closed.wait,2)
        assert slots.acquire(blocking=False)
        slots.release()
    asyncio.run(scenario())
