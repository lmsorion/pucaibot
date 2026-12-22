"""Authenticated configuration and read-only connection probes."""
from datetime import datetime,timezone
from fastapi import APIRouter,HTTPException,Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool
from pucaibot.services.authorization import catalog
from pucaibot.services.has.clients import _user
from pucaibot.services.has import config_checks,config_store

router=APIRouter()

def _admin(user, permission=catalog.SYSTEM_SETTINGS_MANAGE):
    if not catalog.has_permission(user, permission):
        raise HTTPException(403,'仅管理员可以访问和修改系统配置')

def _public(user):
    result=config_store.public_config()
    result['can_edit_config']=not result.get('read_only', True)
    result['agent_user']={'username':user.get('username',''),'display_name':user.get('display_name','')}
    return result

def _error(exc):
    raise HTTPException(getattr(exc,'status_code',400),str(exc)) from exc

@router.get('/api/config')
async def get_config(request:Request):
    user=await _user(request)
    _admin(user)
    try:
        result=await run_in_threadpool(_public,user)
        return JSONResponse(result,headers={'Cache-Control':'no-store'})
    except config_store.ConfigError as exc:
        _error(exc)

async def persist(user,body):
    _admin(user)
    if isinstance(body, dict) and 'mcp' in body:
        _admin(user, catalog.MCP_CREDENTIALS_MANAGE)
    try:
        previous=await run_in_threadpool(config_store.read_config)
        await run_in_threadpool(config_store.save_config,body)
        result=await run_in_threadpool(_public,user)
        message='配置已保存到 pucaibot 专用文件'
        saved_at=result.get('config_saved_at') or datetime.now(timezone.utc).isoformat(timespec='milliseconds')
        payload={'ok':True,'save_confirmed':True,'saved_at':saved_at,'config':result,'config_path':result['config_path'],'restart_required':False}
        if isinstance(body,dict) and 'mcp' in body:
            current=await run_in_threadpool(config_store.read_config)
            if previous.get('mcp')!=current.get('mcp'):
                from pucaibot.services.has.compat.mcp import rpc
                try:
                    payload['mcp_runtime']=await run_in_threadpool(rpc,'PutServers',user,{'action':'reload'},10)
                    if payload['mcp_runtime'].get('ok') is False:raise RuntimeError('MCP reload pending')
                    message+='；MCP 已重新加载，页面将更新真实连接状态'
                except Exception:
                    payload['mcp_reload_pending']=True
                    message+='；MCP 服务暂不可达，配置已保留，运行时恢复后将自动加载'
        payload['message']=message
        return JSONResponse(payload,headers={'Cache-Control':'no-store'})
    except config_store.ConfigError as exc:_error(exc)

@router.post('/api/config')
async def save_config(request:Request):
    user=await _user(request);_admin(user)
    try:body=await request.json()
    except ValueError:raise HTTPException(400,'配置内容不是有效 JSON') from None
    return await persist(user,body)


@router.post('/api/test/{section}')
async def test_config(section:str,request:Request):
    user=await _user(request)
    _admin(user)
    if section not in config_checks.CHECKS:
        raise HTTPException(404,'不支持该连接测试')
    try:
        try:
            body=await request.json()
        except ValueError as exc:
            raise HTTPException(400,'Invalid JSON body') from exc
        raw=await run_in_threadpool(config_store.merge_config,body)
        raw=config_store.effective_config(raw)
        return await run_in_threadpool(config_checks.check,section,raw)
    except config_store.ConfigError as exc:
        _error(exc)
