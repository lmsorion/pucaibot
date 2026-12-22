"""作者：连茂森（AI）。文件名快速定位、20份真分页及自动候选回归。"""
from datetime import datetime,timedelta
from types import SimpleNamespace
import pytest
from pucaibot.services.puc_version import wire_catalog_service as service


def log(kind,stamp,*,sampling=False,compressed=False,mtime=0,**extra):
    name=kind+'_'+stamp+'.log'+('.zst' if compressed else '')
    return {'name':name,'sampling':sampling,'compressed':compressed,'size':100,
            'mtime':mtime,'identity':name,'fingerprint':name,'range_status':'pending',**extra}


def names(items):return {item['name'] for item in items}


@pytest.fixture
def isolated(monkeypatch):
    for value in (service._HOSTS,service._CACHE,service._JOBS,service._ACTIVE_STARTS):value.clear()
    jobs=[]
    monkeypatch.setattr(service,'_POOL',SimpleNamespace(submit=lambda *args:jobs.append(args)))
    yield jobs
    for value in (service._HOSTS,service._CACHE,service._JOBS,service._ACTIVE_STARTS):value.clear()


def test_candidate_overlapping_archives_plus_long_running_sampling():
    active=log('iostat','20261028_000000',sampling=True)
    day1=log('iostat','20261101_080000',compressed=True)
    day2=log('iostat','20261102_080000',compressed=True)
    day3=log('iostat','20261103_080000',compressed=True)
    top=log('top40Process','20261102_090000')
    chosen=service.select_candidates([day3,day1,active,top,day2],'2026-11-02 10:00:00','2026-11-02 11:00:00')
    assert names(chosen)==names([active,day2,top])
    assert active['name'] in names(chosen)


def test_candidates_include_all_rotations_in_window_and_boundary_tolerance():
    before=log('cggroup','20261102_090000',compressed=True)
    overlap=log('cggroup','20261102_103000',compressed=True)
    near_end=log('cggroup','20261102_110015')
    after=log('cggroup','20261102_120000')
    chosen=service.select_candidates([before,overlap,near_end,after],'2026-11-02 10:00:00','2026-11-02 11:00:00')
    assert names(chosen)==names([before,overlap,near_end])


def test_duplicate_raw_and_archive_prefers_active_else_archive():
    raw=log('top','20261102_090000')
    archived=log('top','20261102_090000',compressed=True)
    assert names(service.select_candidates([raw,archived],'2026-11-02 10:00:00','2026-11-02 11:00:00'))=={archived['name']}
    raw['sampling']=True
    assert names(service.select_candidates([raw,archived],'2026-11-02 10:00:00','2026-11-02 11:00:00'))=={raw['name']}


def test_known_content_end_prunes_approximate_candidate_without_faking_times():
    archived=log('top','20261102_090000',compressed=True,start_time='2026-11-02 09:00:01',end_time='2026-11-02 09:15:00')
    assert service.select_candidates([archived],'2026-11-02 10:00:00','2026-11-02 11:00:00')==[]
    item=service.select_candidates([archived],'2026-11-02 09:00:00','2026-11-02 09:10:00')[0]
    assert item['filename_start_time']=='2026-11-02 09:00:00'
    assert item['start_time']=='2026-11-02 09:00:01' and item['end_time']=='2026-11-02 09:15:00'


def test_unknown_or_invalid_filename_does_not_use_modification_time():
    unknown={'name':'metadata_20261102_report.log','mtime':1793584800}
    invalid={'name':'vmstat_20261344_250000.log','mtime':1793584800}
    no_prefix={'name':'20261102_100000.log','mtime':1793584800}
    chosen=service.select_candidates([unknown,invalid,no_prefix],'2026-11-02 10:00:00','2026-11-02 11:00:00')
    assert not chosen
    fallback={'name':'custom.log','range_status':'ready','start_time':'2026-11-02 09:00:00','end_time':'2026-11-02 12:00:00'}
    assert service.select_candidates([fallback],'2026-11-02 10:00:00','2026-11-02 11:00:00')[0]['name']=='custom.log'


def test_true_paging_and_auto_locate_by_filename_not_mtime(monkeypatch,isolated):
    base=datetime(2026,11,1)
    files=[log('vmstat',(base+timedelta(hours=i)).strftime('%Y%m%d_%H%M%S'),mtime=10000-i) for i in range(65)]
    monkeypatch.setattr(service.wire_catalog,'collect_wire_catalog',lambda *a:{'files':files})
    first=service.load('host',{})
    assert first['files'][0]['name']==files[-1]['name']
    assert len(first['files'])==20 and first['total_pages']==4 and len(isolated)==20
    found=service.status('host',{},start_time='2026-11-01 10:05:00',end_time='2026-11-01 10:15:00',locate=True)
    target=files[10]['name']
    assert found['current_page']==3 and target in names(found['files'])
    assert found['auto_files']==[target] and found['candidate_count']==1 and found['filename_estimate']
    assert next(x for x in found['files'] if x['name']==target)['auto_match']
    assert len(isolated)==40
    assert len(service.status('host',{},page=4)['files'])==5
    # One user's locate/page requests do not mutate another user's view.
    again=service.status('host',{},page=1)
    assert again['current_page']==1 and names(again['files'])==names(first['files'])


def test_locate_prefers_segment_start_in_requested_range_over_ancient_active(monkeypatch,isolated):
    files=[log('top',(datetime(2026,11,1)+timedelta(hours=i)).strftime('%Y%m%d_%H%M%S')) for i in range(50)]
    active=log('vmstat','20261001_000000',sampling=True)
    files.append(active)
    monkeypatch.setattr(service.wire_catalog,'collect_wire_catalog',lambda *a:{'files':files})
    result=service.load('host',{},'2026-11-01 10:15:00','2026-11-01 11:15:00')
    assert result['current_page']==2
    assert active['name'] in result['auto_files']
    assert files[11]['name'] in names(result['files'])


def test_match_files_refreshes_quick_catalog_without_scheduling_scans(monkeypatch,isolated):
    calls=[]
    file=log('vmstat','20261102_090000')
    def collect(*a):calls.append(1);return {'files':[file]}
    monkeypatch.setattr(service.wire_catalog,'collect_wire_catalog',collect)
    result=service.match_files('host',{},'2026-11-02 10:00:00','2026-11-02 11:00:00')
    assert result[0]['name']==file['name'] and not isolated and len(calls)==1
    service.match_files('host',{},'2026-11-02 10:00:00','2026-11-02 11:00:00')
    assert len(calls)==1 and not isolated
    service._HOSTS['host']['at']-=service._CATALOG_TTL+1
    service.match_files('host',{},'2026-11-02 10:00:00','2026-11-02 11:00:00')
    assert len(calls)==2 and not isolated


def test_page_bounds_and_empty_directory(monkeypatch,isolated):
    monkeypatch.setattr(service.wire_catalog,'collect_wire_catalog',lambda *a:{'files':[]})
    result=service.status('host',{},page=999)
    assert result['current_page']==1 and result['total_pages']==1 and result['files']==[] and result['complete']
    with pytest.raises(ValueError):service.status('host',{},page='invalid')


def test_directory_failure_is_not_reported_as_no_candidates(monkeypatch,isolated):
    monkeypatch.setattr(service.wire_catalog,'collect_wire_catalog',lambda *a:{'files':[],'error':'SSH timeout'})
    with pytest.raises(RuntimeError,match='SSH timeout'):
        service.match_files('host',{},'2026-11-02 10:00:00','2026-11-02 11:00:00')


def test_cached_inspection_with_new_fingerprint_does_not_schedule_again(monkeypatch,isolated):
    item=log('vmstat','20261102_090000',sampling=True)
    monkeypatch.setattr(service.wire_catalog,'collect_wire_catalog',lambda *a:{'files':[item]})
    monkeypatch.setattr(service.wire_catalog,'inspect_wire_file',lambda *a:{**item,'fingerprint':'grew-during-inspection','start_time':'2026-11-02 09:00:00','end_time':'','range_status':'ready'})
    service.load('host',{})
    fn,*args=isolated.pop();fn(*args)
    result=service.status('host',{},page=1)
    assert result['complete'] and not isolated
