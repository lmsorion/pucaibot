"""自主上传监控日志包入口；FTP持久化，包元数据入库。作者：连茂森（AI）。"""
from __future__ import annotations
import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import tempfile
import threading
import uuid
from fastapi import APIRouter,HTTPException,Request
from fastapi.responses import JSONResponse,RedirectResponse
from pucaibot.common.errors import AppError,HTTP_STATUS
from pucaibot.services.has.clients import _user
from pucaibot.services.log_packages import repo,service

router=APIRouter()
_UPLOAD_SLOTS=threading.BoundedSemaphore(2)
_ANALYSIS_POOL=ThreadPoolExecutor(max_workers=2,thread_name_prefix='uploaded-log-analysis')


def public(row):
    return {key:value for key,value in row.items() if key not in ('owner_id','ftp_key')} | {'archive_stored':row.get('status') in ('processing','ready') or str(row.get('error') or '').startswith('日志包识别失败：'),'files':[{key:value for key,value in item.items() if key!='ftp_key'} for item in row.get('files',[])]}


def _http(exc):
    if isinstance(exc,AppError):return HTTPException(HTTP_STATUS.get(exc.name,502),exc.message)
    if isinstance(exc,(TypeError,ValueError)):return HTTPException(400,str(exc)[:600])
    import grpc
    if isinstance(exc,grpc.RpcError):
        from pucaibot.common.rpc import split_status
        name,message=split_status(exc.details() or '')
        return HTTPException(HTTP_STATUS.get(name,502),message or '分析服务调用失败')
    return HTTPException(502,'日志包服务暂不可用，请稍后重试')


@router.post('/api/monitor-packages')
async def upload_package(request:Request):
    from starlette.formparsers import MultiPartException
    user=await _user(request)
    if not _UPLOAD_SLOTS.acquire(blocking=False):return JSONResponse({'detail':'已有两个日志包上传，请稍后重试'},status_code=429)
    form=None
    try:
        maximum=service.MAX_UPLOAD+1024*1024
        try:length=int(request.headers.get('content-length') or 0)
        except ValueError:raise HTTPException(400,'上传大小无效')
        if length>maximum:raise HTTPException(413,'日志包超过512MiB上限')
        received=0;overflow=False
        async def receive():
            nonlocal received,overflow
            message=await request.receive()
            if message['type']=='http.request':
                received+=len(message.get('body',b''))
                if received>maximum:
                    overflow=True
                    raise MultiPartException('上传超过512MiB上限')
            return message
        limited=Request(request.scope,receive=receive)
        try:form=await limited.form(max_files=1,max_fields=4)
        except Exception:
            if overflow:raise HTTPException(413,'日志包超过512MiB上限')
            raise HTTPException(400,'上传表单无效')
        file=form.get('file')
        if file is None or not getattr(file,'filename',''):raise HTTPException(400,'请选择监控日志压缩包')
        name=service.filename(file.filename)
        with tempfile.TemporaryDirectory(prefix='pucaibot-monitor-upload-') as folder:
            path=Path(folder)/'upload.bin';size=0
            with path.open('wb') as output:
                while True:
                    chunk=await file.read(1024*1024)
                    if not chunk:break
                    size+=len(chunk)
                    if size>service.MAX_UPLOAD:raise HTTPException(413,'日志包超过512MiB上限')
                    await asyncio.to_thread(output.write,chunk)
            if not size:raise HTTPException(400,'日志包为空')
            row=await asyncio.to_thread(service.accept_upload,path,user['id'],name,str(form.get('description') or '')[:1000],str(form.get('source_host') or '')[:200])
        return JSONResponse(public(row),status_code=202)
    except HTTPException:raise
    except Exception as exc:raise _http(exc) from exc
    finally:
        if form is not None:await form.close()
        _UPLOAD_SLOTS.release()


@router.get('/api/monitor-packages')
async def list_packages(request:Request):
    user=await _user(request)
    try:
        page=int(request.query_params.get('page') or 1)
        found=await asyncio.to_thread(service.list_packages,user['id'],str(request.query_params.get('q') or '')[:200],page)
        return {**found,'items':[public(row) for row in found['items']]}
    except Exception as exc:raise _http(exc) from exc


@router.post('/api/monitor-packages/{package_id}/retry')
async def retry_package(package_id:str,request:Request):
    user=await _user(request)
    try:
        row=await asyncio.to_thread(service.retry_package,package_id,user['id'])
        return JSONResponse(public(row),status_code=202)
    except Exception as exc:raise _http(exc) from exc


@router.delete('/api/monitor-packages/{package_id}')
async def delete_package(package_id:str,request:Request):
    from pucaibot.services.has.compat.versions import _analysis_sync
    user=await _user(request)
    try:
        body=await request.json()
        if not isinstance(body,dict) or not isinstance(body.get('confirm_filename'),str):
            raise ValueError('请先确认要删除的日志包名称')
        def busy():
            return bool(_analysis_sync({'agent_type':'monitor.analysis','operation':'package_in_use','ip':'upload:'+package_id},user).get('busy',True))
        return await asyncio.to_thread(service.delete_package,package_id,user['id'],body['confirm_filename'],busy)
    except Exception as exc:raise _http(exc) from exc


@router.get('/api/monitor-packages/{package_id}')
async def package_detail(package_id:str,request:Request):
    user=await _user(request)
    try:return public(await asyncio.to_thread(service.get_package,package_id,user['id']))
    except Exception as exc:raise _http(exc) from exc


async def _download(package_id,request,member_id=None):
    from pucaibot.services.frs import client
    user=await _user(request)
    try:
        row=await asyncio.to_thread(repo.get,package_id,user['id'])
        if row['status'] in ('deleting','delete_failed'):raise ValueError('该日志包正在删除或删除未完成，暂不可下载')
        item=service.member(row,member_id) if member_id is not None else row
        ticket=await asyncio.to_thread(client.prepare_download,user['id'],uuid.uuid4().hex,item['ftp_key'],item.get('name') or row['filename'])
        return RedirectResponse('/frs/files/'+ticket['file_id']+'/'+ticket['guid'],status_code=303)
    except Exception as exc:raise _http(exc) from exc


@router.get('/api/monitor-packages/{package_id}/download')
async def package_download(package_id:str,request:Request):return await _download(package_id,request)


@router.get('/api/monitor-packages/{package_id}/files/{member_id}/download')
async def member_download(package_id:str,member_id:str,request:Request):return await _download(package_id,request,member_id)


def _collect_package(task_id,user,row,members,start,end):
    from pucaibot.services.frs import client
    from pucaibot.services.has.compat.versions import _collect_analysis
    from pucaibot.services.puc_version.wire_stream import stream_time_range,bounded_stream_lines
    by_name={'uploaded_'+item['id']+'.log':item for item in members}
    def source(ip,config,name,start_at,end_at):
        item=by_name[name]
        with tempfile.TemporaryDirectory(prefix='pucaibot-monitor-analysis-') as folder:
            path=Path(folder)/'input.log'
            client.pull_to(item['ftp_key'],path)
            if path.stat().st_size!=item['size']:raise ValueError('FTP包内日志长度校验失败')
            if service._digest(path)!=item['sha256']:raise ValueError('FTP包内日志哈希校验失败')
            with path.open('rb') as content:
                yield from stream_time_range(bounded_stream_lines(content),start_at,end_at)
    _collect_analysis(task_id,user,'upload:'+row['id'],list(by_name),{},start,end,source)


@router.post('/api/monitor-packages/{package_id}/analysis')
async def analyze_package(package_id:str,request:Request):
    from pucaibot.services.has.compat.versions import _analysis_rpc
    from pucaibot.services.puc_version.wire_range import validate_time_range
    user=await _user(request)
    try:
        body=await request.json()
        if not isinstance(body,dict):raise ValueError('分析参数无效')
        start,end=validate_time_range(body.get('start_time'),body.get('end_time'))
        focus=body.get('focus') or ['CPU','内存','磁盘 / I/O']
        if not isinstance(focus,list) or not 1<=len(focus)<=3 or any(x not in ('CPU','内存','磁盘 / I/O') for x in focus):raise ValueError('分析指标无效')
        from pucaibot.services.has.compat.versions import _analysis_sync
        def launch_locked():
            with service.package_guard(package_id):
                row=service.get_package(package_id,user['id'])
                members=service.select_members(row,start,end)
                names=['uploaded_'+item['id']+'.log' for item in members]
                state=_analysis_sync({'agent_type':'monitor.analysis','operation':'prepare','ip':'upload:'+package_id,
                    'question':str(body.get('question') or '')[:1600],'focus':focus,
                    'time_range':{'start':start,'end':end,'timezone':'Asia/Shanghai'},'selected_files':names,
                    'source_names':{name:item['member_name'] for name,item in zip(names,members)}},user)
                try:
                    repo.update(package_id,user['id'],{'last_analysis_id':state['id']})
                    _ANALYSIS_POOL.submit(_collect_package,state['id'],user,row,members,start,end)
                except Exception as exc:
                    _analysis_sync({'agent_type':'monitor.analysis','operation':'collection_failed','task_id':state['id'],'error':str(exc)[:1000]},user)
                    raise
                return state
        return await asyncio.to_thread(launch_locked)
    except Exception as exc:raise _http(exc) from exc


@router.post('/api/monitor-packages/{package_id}/analysis/{task_id}/resume')
async def resume_package_analysis(package_id:str,task_id:str,request:Request):
    from pucaibot.services.has.compat.versions import _analysis_sync
    user=await _user(request)
    try:
        def resume_locked():
            with service.package_guard(package_id):
                row=repo.get(package_id,user['id'])
                if row['status'] in ('deleting','delete_failed'):
                    raise ValueError('日志包正在删除，不能恢复任务')
                state=_analysis_sync({'agent_type':'monitor.analysis','operation':'get','task_id':task_id},user)
                if state.get('ip')!='upload:'+package_id:
                    raise HTTPException(404,'分析任务不属于该日志包')
                resumed=_analysis_sync({'agent_type':'monitor.analysis','operation':'resume','task_id':task_id},user)
                repo.update(package_id,user['id'],{'last_analysis_id':task_id})
                return resumed
        return await asyncio.to_thread(resume_locked)
    except HTTPException:raise
    except Exception as exc:raise _http(exc) from exc


@router.get('/api/monitor-packages/{package_id}/analysis/{task_id}')
async def package_analysis(package_id:str,task_id:str,request:Request):
    from pucaibot.services.has.compat.versions import _analysis_rpc
    user=await _user(request)
    try:
        await asyncio.to_thread(repo.get,package_id,user['id'])
        state=await _analysis_rpc({'agent_type':'monitor.analysis','operation':'get','task_id':task_id},user)
        if state.get('ip')!='upload:'+package_id:raise HTTPException(404,'分析任务不属于该日志包')
        return state
    except HTTPException:raise
    except Exception as exc:raise _http(exc) from exc
