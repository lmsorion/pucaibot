"""作者：连茂森（AI）。按所属包ID删除且清理失败可重试。"""
from pathlib import Path
import pytest
from pucaibot.common.errors import AppError,unavailable
from pucaibot.services.log_packages import repo,service

@pytest.fixture
def packages(tmp_path,monkeypatch):
    monkeypatch.setenv('LEGACY_AIBOT_CONFIG',str(tmp_path/'missing.toml'))
    monkeypatch.setenv('LOG_PACKAGE_DB',str(tmp_path/'metadata.sqlite'))
    service._ACTIVE.clear()
    def create(identifier,status='ready'):
        return repo.create({'id':identifier,'owner_id':'owner','filename':'同名监控.zip','status':status,'ftp_key':'pucaibot/monitor-packages/'+identifier+'/original.bin','files':[]})
    yield create
    service._ACTIVE.clear()


def test_delete_by_id_keeps_same_named_other_record(packages,monkeypatch):
    a=packages('a'*32);b=packages('b'*32);calls=[]
    monkeypatch.setattr(service.files,'delete_monitor_package',lambda identifier:calls.append(identifier))
    result=service.delete_package(a['id'],'owner',a['filename'],lambda:False)
    assert result['ok'] and calls==[a['id']]
    with pytest.raises(AppError):repo.get(a['id'],'owner')
    assert repo.get(b['id'],'owner')['filename']==a['filename']


@pytest.mark.parametrize('status',['processing','uploading','storing','queued'])
def test_processing_delete_rejected_before_ftp(packages,monkeypatch,status):
    row=packages('a'*32,status)
    def fail(*a):raise AssertionError('Must not delete active files')
    monkeypatch.setattr(service.files,'delete_monitor_package',fail)
    with pytest.raises(AppError) as exc:service.delete_package(row['id'],'owner',row['filename'],lambda:False)
    assert exc.value.name=='conflict'


def test_active_analysis_or_wrong_confirmation_or_owner_cannot_delete(packages,monkeypatch):
    row=packages('a'*32)
    monkeypatch.setattr(service.files,'delete_monitor_package',lambda *a:(_ for _ in ()).throw(AssertionError('No FTP')))
    with pytest.raises(AppError):service.delete_package(row['id'],'owner',row['filename'],lambda:True)
    with pytest.raises(AppError):service.delete_package(row['id'],'owner','wrong.zip',lambda:False)
    with pytest.raises(AppError):service.delete_package(row['id'],'other',row['filename'],lambda:False)


def test_ftp_failure_retains_metadata_and_can_retry(packages,monkeypatch):
    row=packages('a'*32);calls=[]
    def ftp(identifier):
        calls.append(identifier)
        if len(calls)==1:raise unavailable('FTP temporarily unavailable')
    monkeypatch.setattr(service.files,'delete_monitor_package',ftp)
    with pytest.raises(AppError):service.delete_package(row['id'],'owner',row['filename'],lambda:False)
    failed=repo.get(row['id'],'owner');assert failed['status']=='delete_failed'
    assert service.delete_package(row['id'],'owner',row['filename'],lambda:False)['ok']
    with pytest.raises(AppError):repo.get(row['id'],'owner')


def test_delete_http_contract_and_active_analysis_check(client,monkeypatch,packages):
    from pucaibot.services.has.compat import monitor_packages as api,versions
    assert client.post('/api/auth/login',json={'username':'orion','password':'orion'}).status_code==200
    async def user(request):return {'id':'owner'}
    monkeypatch.setattr(api,'_user',user)
    row=packages('a'*32);calls=[]
    monkeypatch.setattr(service.files,'delete_monitor_package',lambda identifier:calls.append(identifier))
    monkeypatch.setattr(versions,'_analysis_sync',lambda *a:{'busy':True})
    response=client.request('DELETE','/api/monitor-packages/'+row['id'],json={'confirm_filename':row['filename']})
    assert response.status_code==409 and not calls
    monkeypatch.setattr(versions,'_analysis_sync',lambda *a:{'busy':False})
    response=client.request('DELETE','/api/monitor-packages/'+row['id'],json={'confirm_filename':row['filename']})
    assert response.status_code==200 and response.json()['ok']
    assert calls==[row['id']]


def test_agent_busy_check_scans_all_package_tasks_not_only_last(tmp_path,monkeypatch):
    from pucaibot.services.agent import log_analysis as analysis
    import time
    monkeypatch.setenv('LOG_ANALYSIS_ROOT',str(tmp_path));analysis.ACTIVE.clear()
    for task,status,owner,ip in [('a'*32,'running','owner','upload:pkg'),('b'*32,'completed','owner','upload:pkg'),('c'*32,'running','other','upload:other')]:
        path=analysis.path_for(task);path.mkdir(parents=True)
        analysis.save(path,{'id':task,'owner':owner,'ip':ip,'status':status,'updated_at':time.time()})
    assert analysis.package_in_use({'ip':'upload:pkg'},'owner')['busy']
    assert not analysis.package_in_use({'ip':'upload:pkg'},'other')['busy']
    assert not analysis.package_in_use({'ip':'upload:absent'},'owner')['busy']
