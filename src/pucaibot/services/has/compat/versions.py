"""author:AI_orion 现网页面的版本巡检。"""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from pucaibot.pb.common.v1 import common_pb2
from pucaibot.services.has.clients import _body, _call, _user, versions
from pucaibot.services.has.v1.versions import add_server, list_servers, start_scan
from pucaibot.services.puc_version.servicer import _ssh
from pucaibot.services.puc_version.ssh_scan import read_wire_series
from pucaibot.services.puc_version import wire_catalog_service

router = APIRouter()


@router.get("/api/puc-version/servers")
async def legacy_servers(request: Request):
    data = await list_servers(request)
    return {"servers": data.get("items") or []}


@router.post("/api/puc-version/servers")
async def legacy_add_server(request: Request):
    data = await add_server(request)
    servers = (await list_servers(request)).get("items") or []
    return {
        "ok": True,
        "created": bool(data.get("created")),
        "scanning": bool(data.get("scanning")),
        "item": data.get("item"),
        "result": data.get("result"),
        "servers": servers,
    }


@router.get("/api/puc-version/scan")
async def legacy_scan(request: Request):
    user = await _user(request)
    try:
        data = _body(_call(versions().GetScan, common_pb2.IdRequest(id="latest"), user))
    except Exception:
        data = {}
    running = data.get("status") == "running"
    results = data.get("results") or []
    message = data.get("message") or ""
    # author:AI_orion 失败但仍有已扫到的行时，不要用错误文案盖住表格
    failed = data.get("status") == "failed"
    return {
        "running": running,
        "results": results,
        "error": message if failed and not results else "",
        "message": message if failed else "",
        "last_finished": data.get("finished_at") or "",
        "last_started": data.get("started_at") or "",
    }


@router.post("/api/puc-version/scan")
async def legacy_start_scan(request: Request):
    await start_scan(request)
    return {"ok": True, "running": False}


@router.get("/api/puc-version/wire")
async def legacy_wire(request: Request):
    # author:AI_orion 只读清单里的机器，把 /home/wire 监控结果交给右侧面板
    data = await list_servers(request)
    ip = str(request.query_params.get("ip") or "").strip()
    known = {str(item.get("ip") or "") for item in data.get("items") or []}
    if ip not in known:
        return JSONResponse({"detail": "未知服务器"}, status_code=404)
    return await asyncio.to_thread(wire_catalog_service.load, ip, _ssh())


@router.get("/api/puc-version/wire/files")
async def wire_file_ranges(request: Request):
    data = await list_servers(request)
    ip = str(request.query_params.get("ip") or "").strip()
    if ip not in {str(x.get("ip") or "") for x in data.get("items") or []}:
        return JSONResponse({"detail": "未知服务器"}, status_code=404)
    from pucaibot.services.puc_version.wire_range import validate_time_range
    query = request.query_params
    try:
        page = int(query['page']) if 'page' in query else None
        if page is not None and page < 1:
            raise ValueError('页码必须大于0')
        start_time = end_time = None
        if query.get('start_time') or query.get('end_time'):
            start_time, end_time = validate_time_range(query.get('start_time'), query.get('end_time'))
    except (TypeError, ValueError) as exc:
        return JSONResponse({"detail": str(exc)}, status_code=400)
    return await asyncio.to_thread(wire_catalog_service.status, ip, _ssh(), page, start_time, end_time, query.get('locate') == '1')



# 作者：连茂森（AI）。每个入口进程最多三路下载，防止大文件占满SSH连接。
import threading
_DOWNLOAD_SLOTS = threading.BoundedSemaphore(3)


@router.get("/api/puc-version/wire/download")
async def download_wire_file(request: Request):
    from fastapi import HTTPException
    from fastapi.responses import StreamingResponse
    from starlette.background import BackgroundTask
    from urllib.parse import quote
    from pucaibot.services.puc_version.wire_range import validate_filename
    from pucaibot.services.puc_version.wire_download import open_wire_download
    await _user(request)
    ip = str(request.query_params.get('ip') or '').strip()
    known = {str(x.get('ip') or '') for x in (await list_servers(request)).get('items') or []}
    if ip not in known:
        raise HTTPException(404, '未知服务器')
    try:
        filename = validate_filename(request.query_params.get('file') or '')
    except (TypeError, ValueError) as exc:
        raise HTTPException(400, str(exc))
    if not _DOWNLOAD_SLOTS.acquire(blocking=False):
        return JSONResponse({'detail':'当前下载较多，请稍后重试'}, status_code=429, headers={'Retry-After':'30'})
    download = None
    close_lock = threading.Lock()
    closed = False
    def close():
        nonlocal closed
        with close_lock:
            if closed:
                return
            closed = True
        try:
            if download is not None:
                download.close()
        finally:
            _DOWNLOAD_SLOTS.release()
    opening = asyncio.create_task(asyncio.to_thread(open_wire_download, ip, _ssh(), filename))
    try:
        download = await asyncio.shield(opening)
    except asyncio.CancelledError:
        # 连接握手在线程中仍可能完成；完成后必须关闭它并释放并发槽。
        loop = asyncio.get_running_loop()
        def cleanup_open(task):
            nonlocal download
            try:
                download = task.result()
            except BaseException:
                pass
            finally:
                close()
        opening.add_done_callback(lambda task: loop.run_in_executor(None, cleanup_open, task))
        raise
    except FileNotFoundError:
        close()
        raise HTTPException(404, '日志文件不存在或已经轮转，请刷新列表')
    except ValueError as exc:
        close()
        raise HTTPException(400, str(exc))
    except Exception:
        close()
        raise HTTPException(502, '日志下载连接失败，请稍后重试')
    async def content():
        iterator = iter(download.iter_bytes())
        try:
            while True:
                chunk = await asyncio.to_thread(next, iterator, None)
                if chunk is None:
                    break
                yield chunk
        finally:
            await asyncio.shield(asyncio.to_thread(close))
    return StreamingResponse(content(), media_type='application/octet-stream',
        headers={'Content-Disposition': 'attachment; filename="'+filename+'"; filename*=UTF-8\'\''+quote(filename),
                 'Content-Length':str(download.size),'Cache-Control':'no-store',
                 'X-Content-Type-Options':'nosniff','X-Accel-Buffering':'no','Accept-Ranges':'none'},
        background=BackgroundTask(close))


@router.get("/api/puc-version/wire/series")
async def legacy_wire_series(request: Request):
    # author:AI_orion 性能曲线只返回抽样点
    data = await list_servers(request)
    ip = str(request.query_params.get("ip") or "").strip()
    known = {str(item.get("ip") or "") for item in data.get("items") or []}
    if ip not in known:
        return JSONResponse({"detail": "未知服务器"}, status_code=404)
    return await asyncio.to_thread(read_wire_series, ip, _ssh())

# 作者：连茂森（AI）。流式采集后台执行，HTTP 立即返回可查询任务。
from concurrent.futures import ThreadPoolExecutor
_ANALYSIS_COLLECTION_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix='log-collection')


def _analysis_sync(body, user):
    import json
    from pucaibot.services.has.clients import agent, _md
    from pucaibot.pb.agent.v1 import agent_pb2
    for event in agent().Run(agent_pb2.Json(payload=json.dumps(body, ensure_ascii=False)), metadata=_md(user), timeout=30):
        if event.kind == 'done':
            return json.loads(event.json)
    raise RuntimeError('Agent did not return task state')


async def _analysis_rpc(body, user):
    return await asyncio.to_thread(_analysis_sync, body, user)


def _collect_analysis(task_id, user, ip, names, config, start_time, end_time, source=None):
    import json
    from pucaibot.pb.agent.v1 import agent_pb2
    from pucaibot.services.has.clients import agent, _md
    from pucaibot.services.puc_version.wire_stream import iter_wire_range
    source = source or iter_wire_range
    try:
        for name in names:
            def chunks():
                yield agent_pb2.Json(payload=json.dumps({'task_id': task_id, 'name': name}, ensure_ascii=False))
                complete = False
                try:
                    for event in source(ip, config, name, start_time, end_time):
                        if event.get('kind') == 'error':
                            yield agent_pb2.Json(payload=json.dumps({'error': name + '：' + event.get('error', '日志采集失败')}, ensure_ascii=False))
                            return
                        if event.get('kind') == 'chunk':
                            yield agent_pb2.Json(payload=json.dumps({'lines': event['lines'], 'line_numbers': event['line_numbers']}, ensure_ascii=False))
                        elif event.get('kind') == 'done':
                            complete = True
                            yield agent_pb2.Json(payload=json.dumps({'done': event}, ensure_ascii=False))
                    if not complete:
                        yield agent_pb2.Json(payload=json.dumps({'error': name + '：未收到完整采集标记'}, ensure_ascii=False))
                except Exception as exc:
                    yield agent_pb2.Json(payload=json.dumps({'error': name + '：' + str(exc)[:800]}, ensure_ascii=False))
            agent().UploadAnalysisLog(chunks(), metadata=_md(user), timeout=240)
        _analysis_sync({'agent_type': 'monitor.analysis', 'operation': 'launch', 'task_id': task_id}, user)
    except Exception as exc:
        try:
            _analysis_sync({'agent_type': 'monitor.analysis', 'operation': 'collection_failed', 'task_id': task_id, 'error': str(exc)[:1200]}, user)
        except Exception:
            import logging
            logging.getLogger(__name__).exception('Cannot mark failed log collection task %s', task_id)


@router.post('/api/puc-version/wire/analysis')
async def start_wire_analysis(request: Request):
    # 作者：连茂森（AI）。所有文件按同一北京时间窗口采集，不再接受原始行号。
    from fastapi import HTTPException
    from pucaibot.services.puc_version.wire_range import validate_time_range
    user = await _user(request)
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(400, '请求格式无效')
    ip = str(body.get('ip') or '')
    known = {str(i.get('ip')) for i in (await list_servers(request)).get('items', [])}
    if ip not in known:
        raise HTTPException(404, '未知服务器')
    try:
        start_time, end_time = validate_time_range(body.get('start_time'), body.get('end_time'))
    except (TypeError, ValueError) as exc:
        raise HTTPException(400, str(exc))
    focus = body.get('focus') or ['CPU', '内存', '磁盘 / I/O']
    allowed = {'CPU', '内存', '磁盘 / I/O'}
    if not isinstance(focus, list) or len(focus) > 3 or any(x not in allowed for x in focus if isinstance(x, str)) or any(not isinstance(x, str) for x in focus):
        raise HTTPException(400, '分析指标无效')
    config = _ssh()
    # 文件清单由服务器重新匹配，不受当前展示页或旧客户端files字段影响。
    try:
        matches = await asyncio.to_thread(wire_catalog_service.match_files, ip, config, start_time, end_time)
    except Exception as exc:
        raise HTTPException(502, '自动匹配日志失败：' + str(exc)[:300])
    names = [item['name'] for item in matches]
    if not names:
        raise HTTPException(400, '没有匹配该时间范围的日志，请检查时间或日志采集情况')
    if len(names) > 32:
        raise HTTPException(400, '自动匹配到超过32份日志，请缩小分析时间范围')
    try:
        state = await _analysis_rpc({
            'agent_type': 'monitor.analysis', 'operation': 'prepare', 'ip': ip,
            'question': str(body.get('question') or '')[:1600], 'focus': focus,
            'time_range': {'start': start_time, 'end': end_time, 'timezone': 'Asia/Shanghai'},
            'selected_files': names,
        }, user)
        _ANALYSIS_COLLECTION_POOL.submit(_collect_analysis, state['id'], user, ip, names, config, start_time, end_time)
        return state
    except Exception as exc:
        raise HTTPException(502, '创建分析失败：' + str(exc)[:300])

@router.get('/api/puc-version/wire/analysis/latest')
async def latest_wire_analysis(request: Request):
    from fastapi import HTTPException
    user = await _user(request)
    ip = str(request.query_params.get('ip') or '')
    if ip not in {str(x.get('ip')) for x in (await list_servers(request)).get('items', [])}:
        raise HTTPException(404, '未知服务器')
    return await _analysis_rpc({'agent_type': 'monitor.analysis', 'operation': 'latest', 'ip': ip}, user)


@router.post('/api/puc-version/wire/analysis/{task_id}/resume')
async def resume_wire_analysis(task_id: str, request: Request):
    from fastapi import HTTPException
    user = await _user(request)
    try:
        state = await _analysis_rpc({'agent_type':'monitor.analysis','operation':'get','task_id':task_id}, user)
        if str(state.get('ip') or '').startswith('upload:'):
            raise HTTPException(400, '请在上传日志包界面继续此任务')
        return await _analysis_rpc({'agent_type':'monitor.analysis','operation':'resume','task_id':task_id}, user)
    except HTTPException:raise
    except Exception as exc:
        from pucaibot.services.has.compat.monitor_packages import _http
        raise _http(exc) from exc


@router.get('/api/puc-version/wire/analysis/{task_id}')
async def get_wire_analysis(task_id: str,request: Request):
    from fastapi import HTTPException
    user=await _user(request)
    try:return await _analysis_rpc({'agent_type':'monitor.analysis','operation':'get','task_id':task_id},user)
    except Exception as exc:raise HTTPException(502,'读取分析失败：'+str(exc)[:300])
