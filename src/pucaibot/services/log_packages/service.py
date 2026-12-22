"""上传监控日志包的FTP持久化与后台索引。作者：连茂森（AI）。"""
from __future__ import annotations
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import hashlib
from pathlib import Path
import tempfile
import threading
import uuid
from pucaibot.common.errors import invalid,conflict
from pucaibot.services.frs import client as files
from pucaibot.services.log_packages import repo

MAX_UPLOAD=512*1024*1024
_POOL=ThreadPoolExecutor(max_workers=1,thread_name_prefix='log-package-index')
_LOCK=threading.Lock()
_ACTIVE=set()
_PACKAGE_LOCKS=tuple(threading.RLock() for _ in range(32))
_SUFFIXES=('.zip','.tar','.tar.gz','.tgz','.tar.zst','.log.gz','.log.zst','.zst')


@contextmanager
def package_guard(identifier):
    with _PACKAGE_LOCKS[hash(str(identifier)) % len(_PACKAGE_LOCKS)]:
        yield


def delete_package(identifier,owner,confirmed_filename,analysis_busy):
    """按ID与所有者删除，先标记可重试状态，FTP成功后才删元数据。"""
    with package_guard(identifier):
        row=repo.get(identifier,owner)
        if confirmed_filename!=row['filename']:
            raise invalid('请确认要删除的日志包名称')
        with _LOCK:
            if identifier in _ACTIVE or row['status'] in ('storing','uploading','processing','queued'):
                raise conflict('日志包正在保存或识别，请完成后再删除')
        if analysis_busy():raise conflict('日志包正在采集或分析，请任务结束后再删除')
        repo.update(identifier,owner,{'status':'deleting','error':''})
        try:
            # FRS只接受严格包ID，内部按本包前缀枚举；不会使用上传文件名作为删除路径。
            files.delete_monitor_package(identifier)
            repo.delete(identifier,owner)
        except Exception as exc:
            try:repo.update(identifier,owner,{'status':'delete_failed','error':'日志包删除未完成，可重试：'+str(exc)[:800]})
            except Exception:pass
            raise
        return {'ok':True,'id':identifier}


def filename(value):
    value=str(value or '').strip()
    if not value or len(value)>240 or '/' in value or '\\' in value or any(ord(x)<32 for x in value) or not value.lower().endswith(_SUFFIXES):
        raise invalid('请选择ZIP、TAR、GZ或ZST格式的监控日志包')
    return value


def _digest(path):
    result=hashlib.sha256()
    with path.open('rb') as handle:
        for chunk in iter(lambda:handle.read(1024*1024),b''):result.update(chunk)
    return result.hexdigest()


def _start(row):
    with _LOCK:
        if row['id'] in _ACTIVE:return
        if len(_ACTIVE)>=4:raise conflict('正在处理的日志包较多，请稍后刷新重试')
        _ACTIVE.add(row['id'])
    try:_POOL.submit(_index,row['id'],row['owner_id'])
    except Exception:
        with _LOCK:_ACTIVE.discard(row['id'])
        raise


def accept_upload(path,owner,name,description='',source_host=''):
    path=Path(path);name=filename(name);size=path.stat().st_size
    if not 0<size<=MAX_UPLOAD:raise invalid('日志包为空或超过512MiB上限')
    identifier=uuid.uuid4().hex
    key='pucaibot/monitor-packages/'+identifier+'/original.bin'
    row=repo.create({'id':identifier,'owner_id':owner,'filename':name,'description':str(description or '')[:1000],
        'source_host':str(source_host or '')[:200],'ftp_key':key,'size':size,'sha256':_digest(path),'status':'storing','files':[]})
    try:
        # 返回给浏览器前先完成FTP原包持久化，索引可在服务重启后从原包恢复。
        files.stage_file(owner,uuid.uuid4().hex,name,key,path)
        row=repo.update(identifier,owner,{'status':'processing','error':''})
        try:_start(row)
        except Exception:pass  # GET/列表会恢复尚未排入索引的已持久化包。
        return row
    except Exception as exc:
        repo.update(identifier,owner,{'status':'failed','error':'原包保存失败：'+str(exc)[:900]})
        raise


def _index(identifier,owner):
    try:
        row=repo.get(identifier,owner)
        with tempfile.TemporaryDirectory(prefix='pucaibot-monitor-package-') as folder:
            root=Path(folder);original=root/'archive.bin'
            files.pull_to(row['ftp_key'],original)
            if original.stat().st_size!=row['size'] or _digest(original)!=row['sha256']:
                raise ValueError('FTP日志包校验失败，文件长度或哈希不匹配')
            from pucaibot.services.log_packages.archive import inspect_archive
            records=inspect_archive(original,row['filename'],root/'logs')
            if not records:raise ValueError('压缩包中没有找到监控日志采样文件')
            metadata=[]
            for index,record in enumerate(records,1):
                member_id='%04d'%index
                key='pucaibot/monitor-packages/'+identifier+'/files/'+member_id+'.log'
                local=Path(record['path'])
                files.stage_file(owner,uuid.uuid4().hex,record['name'],key,local)
                metadata.append({**{k:v for k,v in record.items() if k!='path'},'id':member_id,'ftp_key':key})
            repo.update(identifier,owner,{'status':'ready','error':'','files':metadata})
    except Exception as exc:
        try:repo.update(identifier,owner,{'status':'failed','error':'日志包识别失败：'+str(exc)[:900]})
        except Exception:
            import logging
            logging.getLogger(__name__).exception('Cannot persist failed monitor package %s',identifier)
    finally:
        with _LOCK:_ACTIVE.discard(identifier)


def retry_package(identifier,owner):
    with package_guard(identifier):
        return _retry_package(identifier,owner)


def _retry_package(identifier,owner):
    """从已保存原包重新识别，不要求浏览器重新上传。"""
    row=repo.get(identifier,owner)
    if row['status']=='processing':
        _start(row)
        return row
    if row['status']!='failed' or not str(row.get('error') or '').startswith('日志包识别失败：'):
        raise conflict('仅已保存原包的识别失败记录可以重试')
    with _LOCK:
        if identifier in _ACTIVE:raise conflict('该日志包正在处理中')
        if len(_ACTIVE)>=4:raise conflict('正在处理的日志包较多，请稍后重试')
        _ACTIVE.add(identifier)
    try:
        row=repo.update(identifier,owner,{'status':'processing','error':'','files':[]})
        _POOL.submit(_index,identifier,owner)
        return row
    except Exception:
        with _LOCK:_ACTIVE.discard(identifier)
        raise


def get_package(identifier,owner):
    row=repo.get(identifier,owner)
    if row['status']=='processing':
        try:_start(row)
        except Exception:pass
    return row


def list_packages(owner,query='',page=1):
    found=repo.list_packages(owner,query,page,20)
    for row in found['items']:
        if row['status']=='processing':
            try:_start(row)
            except Exception:pass
    return found


def member(row,identifier):
    from pucaibot.common.errors import missing
    found=next((item for item in row.get('files',[]) if item.get('id')==identifier),None)
    if found is None:raise missing('包内日志不存在')
    return found


def select_members(row,start_time,end_time):
    from pucaibot.services.puc_version.wire_range import validate_time_range
    start,end=validate_time_range(start_time,end_time)
    if row['status']!='ready':raise conflict('日志包尚未完成索引，请稍后再分析')
    selected=[item for item in row.get('files',[]) if item.get('range_status')=='ready' and item.get('start_time') and item.get('end_time') and item['start_time']<=end and item['end_time']>=start]
    if not selected:raise invalid('日志包内没有覆盖所选时间范围的可识别采样文件')
    if len(selected)>32:raise invalid('所选时间覆盖超过32份日志，请缩小分析时间范围')
    return selected
