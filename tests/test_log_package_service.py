"""作者：连茂森（AI）。日志包FTP/数据库持久化、上传API与分析集成。"""
from pathlib import Path
from types import SimpleNamespace
import io,json,shutil,zipfile
import pytest
from pucaibot.services.log_packages import repo,service


def log_text():
    return '2026-11-02 19:00:00\nMemTotal: 100000 kB\nMemAvailable: 40000 kB\n2026-11-02 19:10:00\nMemAvailable: 39000 kB\n'


def archive_bytes():
    output=io.BytesIO()
    with zipfile.ZipFile(output,'w',compression=zipfile.ZIP_DEFLATED) as pack:
        pack.writestr('外场A/procMeminfo_20261102_190000.log',log_text())
    return output.getvalue()


@pytest.fixture
def storage(tmp_path,monkeypatch):
    monkeypatch.setenv('LEGACY_AIBOT_CONFIG',str(tmp_path/'missing.toml'))
    monkeypatch.setenv('LOG_PACKAGE_DB',str(tmp_path/'metadata.sqlite'))
    objects=tmp_path/'ftp';objects.mkdir()
    def stage(owner,guid,name,key,path):
        dest=objects/key;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(path,dest)
        return {'file_id':'temporary','guid':guid,'filename':name}
    def pull(key,path):
        path=Path(path);path.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(objects/key,path)
    monkeypatch.setattr(service.files,'stage_file',stage)
    monkeypatch.setattr(service.files,'pull_to',pull)
    monkeypatch.setattr(service,'_POOL',SimpleNamespace(submit=lambda fn,*a:fn(*a)))
    service._ACTIVE.clear()
    yield tmp_path,objects
    service._ACTIVE.clear()


def stored(storage,owner='owner'):
    root,objects=storage;path=root/'input.zip';path.write_bytes(archive_bytes())
    result=service.accept_upload(path,owner,'巡检日志.zip','外场故障监控','10.9.9.9')
    return repo.get(result['id'],owner)


def test_ftp_and_database_store_original_members_and_search(storage):
    root,objects=storage;row=stored(storage)
    assert row['status']=='ready',row['error']
    assert (objects/row['ftp_key']).read_bytes()==archive_bytes()
    member=row['files'][0]
    assert (objects/member['ftp_key']).read_text(encoding='utf-8')==log_text()
    assert member['start_time']=='2026-11-02 19:00:00'
    assert member['end_time']=='2026-11-02 19:10:00'
    assert repo.list_packages('owner','procMeminfo')['total']==1
    assert repo.list_packages('owner','10.9.9.9')['total']==1
    assert repo.list_packages('other')['total']==0
    assert service.select_members(row,'2026-11-02T19:02:00','2026-11-02T19:03:00')==[member]


def test_processing_recovers_from_original_ftp_after_restart(storage):
    row=stored(storage)
    repo.update(row['id'],'owner',{'status':'processing','files':[]})
    service._ACTIVE.clear()
    service.get_package(row['id'],'owner')
    recovered=repo.get(row['id'],'owner')
    assert recovered['status']=='ready'
    assert recovered['files'][0]['id']=='0001'


def test_invalid_archive_is_failed_but_original_remains_persistent(storage):
    root,objects=storage;path=root/'invalid.zip';path.write_bytes(b'not a zip')
    row=service.accept_upload(path,'owner','invalid.zip')
    state=repo.get(row['id'],'owner')
    assert state['status']=='failed'
    assert (objects/state['ftp_key']).read_bytes()==b'not a zip'
    assert not state['files']


def test_package_api_upload_search_download_and_owner_isolation(client,monkeypatch,storage):
    from pucaibot.services.has.compat import monitor_packages as api
    from pucaibot.services.frs import client as frs
    assert client.post('/api/auth/login',json={'username':'orion','password':'orion'}).status_code==200
    response=client.post('/api/monitor-packages',files={'file':('现场监控.zip',archive_bytes(),'application/zip')},data={'description':'可搜索现场','source_host':'external-01'})
    assert response.status_code==202,response.text
    identifier=response.json()['id']
    detail=client.get('/api/monitor-packages/'+identifier).json()
    assert detail['status']=='ready' and 'owner_id' not in detail and 'ftp_key' not in detail
    assert 'ftp_key' not in detail['files'][0]
    assert detail['archive_stored'] is True
    listed=client.get('/api/monitor-packages',params={'q':'procMeminfo'}).json()
    assert identifier in {x['id'] for x in listed['items']}
    calls=[]
    def ticket(*args):calls.append(args);return {'file_id':'file1','guid':'ticket1'}
    monkeypatch.setattr(frs,'prepare_download',ticket)
    response=client.get('/api/monitor-packages/'+identifier+'/download',follow_redirects=False)
    assert response.status_code==303 and response.headers['location']=='/frs/files/file1/ticket1'
    response=client.get('/api/monitor-packages/'+identifier+'/files/0001/download',follow_redirects=False)
    assert response.status_code==303 and calls[-1][3].endswith('.log')
    async def other(request):return {'id':'other'}
    monkeypatch.setattr(api,'_user',other)
    assert client.get('/api/monitor-packages/'+identifier).status_code==404
    assert client.get('/api/monitor-packages/'+identifier+'/download',follow_redirects=False).status_code==404


def test_package_analysis_uses_ftp_member_time_range_and_records_task(client,monkeypatch,storage):
    from pucaibot.services.has.compat import monitor_packages as api,versions
    assert client.post('/api/auth/login',json={'username':'orion','password':'orion'}).status_code==200
    async def user(request):return {'id':'owner'}
    monkeypatch.setattr(api,'_user',user)
    row=stored(storage);captured={};submitted=[]
    async def rpc(body,owner):captured.update(body);return {'id':'a'*32,'status':'collecting','ip':'upload:'+row['id']}
    monkeypatch.setattr(versions,'_analysis_rpc',rpc)
    monkeypatch.setattr(versions,'_analysis_sync',lambda body,owner:(captured.update(body) or {'id':'a'*32,'status':'collecting','ip':'upload:'+row['id']}))
    monkeypatch.setattr(api,'_ANALYSIS_POOL',SimpleNamespace(submit=lambda *a:submitted.append(a)))
    response=client.post('/api/monitor-packages/'+row['id']+'/analysis',json={'start_time':'2026-11-02T19:00:00','end_time':'2026-11-02T19:03:00','focus':['内存']})
    assert response.status_code==200,response.text
    assert captured['selected_files']==['uploaded_0001.log']
    assert captured['source_names']['uploaded_0001.log'].startswith('外场A/')
    assert captured['ip']=='upload:'+row['id']
    assert repo.get(row['id'],'owner')['last_analysis_id']=='a'*32
    events=[]
    def collect(task,user,ip,names,cfg,start,end,source):events.extend(source(ip,cfg,names[0],start,end))
    monkeypatch.setattr(versions,'_collect_analysis',collect)
    fn,*args=submitted[0];fn(*args)
    assert events[-1]['kind']=='done' and not events[-1]['truncated']
    assert events[-1]['lines']>0


def test_upload_limits_and_no_file_error(client,monkeypatch,storage):
    from pucaibot.services.has.compat import monitor_packages as api
    assert client.post('/api/auth/login',json={'username':'orion','password':'orion'}).status_code==200
    monkeypatch.setattr(service,'MAX_UPLOAD',20)
    assert client.post('/api/monitor-packages',files={'file':('x.zip',b'a'*21)}).status_code==413
    assert client.post('/api/monitor-packages',data={}).status_code==400


def test_package_member_display_name_is_preserved_in_agent_metadata(tmp_path,monkeypatch):
    from pucaibot.services.agent import log_upload,log_analysis
    monkeypatch.setenv('LOG_ANALYSIS_ROOT',str(tmp_path));log_analysis.ACTIVE.clear()
    state=log_upload.prepare({'selected_files':['uploaded_0001.log'],'source_names':{'uploaded_0001.log':'外场A/memory.log'},'time_range':{'start':'2026-11-02 19:00:00','end':'2026-11-02 19:10:00'}},'owner')
    result=log_upload.receive([{'task_id':state['id'],'name':'uploaded_0001.log'},{'lines':['record'],'line_numbers':[4]},{'done':{'total':4,'lines':1,'bytes':7,'truncated':False}}],'owner')
    assert result['manifest'][0]['name']=='外场A/memory.log'
    assert result['processed_files']==['uploaded_0001.log']
    log_analysis.ACTIVE.clear()

def test_failed_persisted_package_can_retry_without_reupload(storage):
    row=stored(storage)
    repo.update(row['id'],'owner',{'status':'failed','error':'日志包识别失败：old decoder limit','files':[]})
    response=service.retry_package(row['id'],'owner')
    assert response['status']=='processing'
    result=repo.get(row['id'],'owner')
    assert result['status']=='ready' and len(result['files'])==1


def test_retry_rejects_other_owner_and_unstored_original(storage):
    row=stored(storage)
    from pucaibot.common.errors import AppError
    with pytest.raises(AppError):service.retry_package(row['id'],'other')
    repo.update(row['id'],'owner',{'status':'failed','error':'原包保存失败：FTP offline'})
    with pytest.raises(AppError):service.retry_package(row['id'],'owner')
    assert repo.get(row['id'],'owner')['status']=='failed'


def test_retry_api_uses_current_user_and_does_not_accept_replacement_file(client,monkeypatch,storage):
    from pucaibot.services.has.compat import monitor_packages as api
    assert client.post('/api/auth/login',json={'username':'orion','password':'orion'}).status_code==200
    async def user(request):return {'id':'owner'}
    monkeypatch.setattr(api,'_user',user)
    row=stored(storage)
    repo.update(row['id'],'owner',{'status':'failed','error':'日志包识别失败：old decoder limit','files':[]})
    response=client.post('/api/monitor-packages/'+row['id']+'/retry')
    assert response.status_code==202,response.text
    assert repo.get(row['id'],'owner')['status']=='ready'
    assert response.json()['id']==row['id']

def test_package_report_resume_preserves_owner_and_package_binding(client,monkeypatch,storage):
    from pucaibot.services.has.compat import monitor_packages as api,versions
    assert client.post('/api/auth/login',json={'username':'orion','password':'orion'}).status_code==200
    async def user(request):return {'id':'owner'}
    monkeypatch.setattr(api,'_user',user)
    row=stored(storage);calls=[]
    def rpc(body,user):
        calls.append(body)
        if body['operation']=='get':return {'id':'t'*32,'ip':'upload:'+row['id'],'status':'partial'}
        return {'id':'t'*32,'ip':'upload:'+row['id'],'status':'queued'}
    monkeypatch.setattr(versions,'_analysis_sync',rpc)
    result=client.post('/api/monitor-packages/'+row['id']+'/analysis/'+'t'*32+'/resume')
    assert result.status_code==200,result.text
    assert [x['operation'] for x in calls]==['get','resume']
    assert repo.get(row['id'],'owner')['last_analysis_id']=='t'*32
    monkeypatch.setattr(versions,'_analysis_sync',lambda *a:{'ip':'upload:another-package'})
    assert client.post('/api/monitor-packages/'+row['id']+'/analysis/'+'t'*32+'/resume').status_code==404
