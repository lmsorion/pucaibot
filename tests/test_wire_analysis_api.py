"""作者：连茂森（AI）。完整时间范围分析的异步/分块接口契约。"""
import json
import pytest


def setup_route(client, monkeypatch):
    import pucaibot.services.has.compat.versions as api
    assert client.post('/api/auth/login', json={'username':'orion','password':'orion'}).status_code == 200
    async def servers(request):return {'items':[{'ip':'10.8.8.8'}]}
    monkeypatch.setattr(api,'list_servers',servers)
    monkeypatch.setattr(api,'_ssh',lambda: {})
    monkeypatch.setattr(api.wire_catalog_service,'match_files',lambda *args:[{'name':'top.log'},{'name':'vmstat.log'}])
    return api


def test_analysis_returns_collection_task_without_loading_logs(client,monkeypatch):
    api=setup_route(client,monkeypatch);captured={};submitted=[]
    async def rpc(body,user):captured.update(body);return {'id':'a'*32,'status':'collecting'}
    class Pool:
        def submit(self,*args):submitted.append(args)
    monkeypatch.setattr(api,'_analysis_rpc',rpc);monkeypatch.setattr(api,'_ANALYSIS_COLLECTION_POOL',Pool())
    r=client.post('/api/puc-version/wire/analysis',json={'ip':'10.8.8.8','start_time':'2026-10-28T11:05:00','end_time':'2026-10-28T11:15:00','focus':['CPU','内存']})
    assert r.status_code==200,r.text
    assert r.json()['status']=='collecting'
    assert captured['operation']=='prepare' and 'snapshots' not in captured
    assert captured['time_range']['timezone']=='Asia/Shanghai'
    assert captured['selected_files']==['top.log','vmstat.log']
    assert submitted[0][-2:]==('2026-10-28 11:05:00','2026-10-28 11:15:00')


@pytest.mark.parametrize('changes',[
    {'start_time':'2026-10-28T12:00:00'}, {'end_time':'2026-10-30T11:15:00'},
    {'start_time':''}, {'focus':['unknown']},
])
def test_invalid_range_or_selection_rejected_before_collection(client,monkeypatch,changes):
    api=setup_route(client,monkeypatch)
    async def forbidden(*a,**k):raise AssertionError('must validate before prepare')
    monkeypatch.setattr(api,'_analysis_rpc',forbidden)
    data={'ip':'10.8.8.8','files':['top.log'],'start_time':'2026-10-28T11:05:00','end_time':'2026-10-28T11:15:00'};data.update(changes)
    assert client.post('/api/puc-version/wire/analysis',json=data).status_code==400


def test_worker_streams_all_selected_files_before_launch(monkeypatch):
    from pucaibot.services.has.compat import versions as api
    from pucaibot.services.has import clients
    from pucaibot.services.puc_version import wire_stream
    sent=[];operations=[];times=[]
    def events(ip,cfg,name,start,end):
        times.append((start,end))
        yield {'kind':'chunk','lines':['sample',''],'line_numbers':[10,25]}
        yield {'kind':'done','lines':2,'bytes':8,'truncated':False}
    class Stub:
        def UploadAnalysisLog(self,frames,**kw):sent.append([json.loads(x.payload) for x in frames])
    monkeypatch.setattr(clients,'agent',lambda:Stub());monkeypatch.setattr(wire_stream,'iter_wire_range',events)
    monkeypatch.setattr(api,'_analysis_sync',lambda body,user:operations.append(body))
    api._collect_analysis('a'*32,{'id':'owner'},'10.8.8.8',['top.log','vmstat.log'],{},'2026-10-28 11:05:00','2026-10-28 11:15:00')
    assert len(sent)==2 and len(set(times))==1
    assert [x[0]['name'] for x in sent]==['top.log','vmstat.log']
    assert all(x[-1]['done']['truncated'] is False for x in sent)
    assert operations[-1]['operation']=='launch'


@pytest.mark.parametrize('last',[{'kind':'error','error':'exceeds 64MiB'},None])
def test_worker_never_launches_after_error_or_incomplete_stream(monkeypatch,last):
    from pucaibot.services.has.compat import versions as api
    from pucaibot.services.has import clients
    from pucaibot.services.puc_version import wire_stream
    ops=[]
    def events(*a):
        yield {'kind':'chunk','lines':['partial'],'line_numbers':[1]}
        if last:yield last
    class Stub:
        def UploadAnalysisLog(self,frames,**kw):
            for frame in frames:
                data=json.loads(frame.payload)
                if 'error' in data:raise RuntimeError(data['error'])
    monkeypatch.setattr(clients,'agent',lambda:Stub());monkeypatch.setattr(wire_stream,'iter_wire_range',events)
    monkeypatch.setattr(api,'_analysis_sync',lambda body,user:ops.append(body))
    api._collect_analysis('a'*32,{'id':'owner'},'10.8.8.8',['top.log'],{},'2026-10-28 11:05:00','2026-10-28 11:15:00')
    assert [x['operation'] for x in ops]==['collection_failed']


def test_non_contiguous_time_evidence_maps_original_lines():
    from pucaibot.services.agent.log_analysis import validate_report
    state={'steps':[{'action':'python','result':{'exit_code':0}}],'manifest':[{'file':'log_0.log','name':'top.log','start':10,'line_numbers':[10,25],'lines':2}]}
    assert validate_report('metric log_0.log:2',state)[0]['source_line']==25


def test_analysis_ignores_manual_files_and_uses_server_time_matches(client,monkeypatch):
    api=setup_route(client,monkeypatch);captured={};submitted=[]
    async def rpc(body,user):captured.update(body);return {'id':'b'*32,'status':'collecting'}
    class Pool:
        def submit(self,*args):submitted.append(args)
    monkeypatch.setattr(api,'_analysis_rpc',rpc);monkeypatch.setattr(api,'_ANALYSIS_COLLECTION_POOL',Pool())
    monkeypatch.setattr(api.wire_catalog_service,'match_files',lambda *a:[{'name':'archive_20261028_110000.log.zst'},{'name':'active_20261027_080000.log'}])
    r=client.post('/api/puc-version/wire/analysis',json={'ip':'10.8.8.8','files':['../secret.log'],'start_time':'2026-10-28T11:05:00','end_time':'2026-10-28T11:15:00'})
    assert r.status_code==200,r.text
    assert captured['selected_files']==['archive_20261028_110000.log.zst','active_20261027_080000.log']
    assert submitted[0][4]==captured['selected_files']


@pytest.mark.parametrize('count',[0,33])
def test_no_or_too_many_auto_matches_does_not_create_task(client,monkeypatch,count):
    api=setup_route(client,monkeypatch)
    monkeypatch.setattr(api.wire_catalog_service,'match_files',lambda *a:[{'name':'log_%d.log'%i} for i in range(count)])
    async def forbidden(*a,**k):raise AssertionError('must validate automatic candidates first')
    monkeypatch.setattr(api,'_analysis_rpc',forbidden)
    r=client.post('/api/puc-version/wire/analysis',json={'ip':'10.8.8.8','start_time':'2026-10-28T11:05:00','end_time':'2026-10-28T11:15:00'})
    assert r.status_code==400

def test_server_report_resume_rejects_uploaded_package_task(client,monkeypatch):
    api=setup_route(client,monkeypatch)
    seen=[]
    async def rpc(body,user):seen.append(body);return {'ip':'upload:package-id','status':'partial'}
    monkeypatch.setattr(api,'_analysis_rpc',rpc)
    response=client.post('/api/puc-version/wire/analysis/'+'a'*32+'/resume')
    assert response.status_code==400
    assert [x['operation'] for x in seen]==['get']
