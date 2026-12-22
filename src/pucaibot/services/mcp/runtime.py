"""Persistent MCP connections, one owner task per SDK context and RPC queue."""
from __future__ import annotations
import asyncio
import atexit
import copy
import hashlib
import json
import os
import threading
import time
import tomllib
from dataclasses import dataclass,field
from datetime import datetime,timezone,timedelta
from urllib.parse import urlsplit,urlunsplit
from pucaibot.services.mcp.client import connect,resolve_transport,TransportFailure


def load_config():
    with open(os.environ.get('LEGACY_AIBOT_CONFIG') or '/etc/legacy-aibot/config.toml','rb') as handle:
        return tomllib.load(handle).get('mcp') or {}


def _http_status(exc):
    status=getattr(getattr(exc,'response',None),'status_code',None)
    if status:return status
    for child in getattr(exc,'exceptions',None) or []:
        status=_http_status(child)
        if status:return status
    return None


def safe_error(exc):
    status=_http_status(exc)
    if status in (401,403):return f'HTTP {status}: MCP authentication failed; check HTTP Headers credentials'
    if status==404:return 'HTTP 404: MCP endpoint not found; check URL and transport'
    if status==405:return 'HTTP 405: MCP method mismatch; check HTTP/SSE transport'
    if status:return f'HTTP {int(status)}: MCP server rejected the request'
    children=getattr(exc,'exceptions',None)
    if children:
        return safe_error(children[0])
    if isinstance(exc,TransportFailure):
        if str(exc)=='stdio_dependency_download_failed':return 'stdio 依赖下载失败，请检查 Pod 网络和包源'
        return 'stdio 依赖包或入口不存在，请检查命令、参数及运行环境'
    if isinstance(exc,FileNotFoundError):return 'stdio 命令不存在，请在 MCP Pod 安装对应执行环境'
    if isinstance(exc,ImportError):return 'MCP SDK 未安装，请检查服务镜像依赖'
    status=getattr(getattr(exc,'response',None),'status_code',None)
    if status in (401,403):return f'HTTP {status}：MCP 鉴权失败，请检查 HTTP Headers 中的 Token'
    if status==404:return 'HTTP 404：MCP 接口不存在，请检查地址和传输类型'
    if status==405:return 'HTTP 405：MCP 请求方法不匹配，请检查 HTTP/SSE 传输类型'
    if status:return f'HTTP {int(status)}：MCP 服务拒绝请求'
    name=type(exc).__name__
    text=str(exc).lower()
    if isinstance(exc,TimeoutError) or 'timeout' in name.lower():return 'MCP 请求超时，请检查服务和网络；工具调用不会自动重试'
    if any(word in text.replace(' ','') for word in ('invalidagenttoken','无效的agenttoken','unauthorized','invalidtoken')):
        return 'MCP 鉴权失败，请检查 HTTP Headers 中的 Token'
    if any(word in name.lower() for word in ('connect','broken','closed','endofstream')):
        return 'MCP 连接已中断，请检查网络或远端进程'
    return f'{name}：MCP 握手或会话请求失败，请检查地址、协议和运行依赖'


def safe_url(value):
    try:
        parsed=urlsplit(str(value or ''))
        host=parsed.netloc.rsplit('@',1)[-1]
        return urlunsplit((parsed.scheme,host,parsed.path,'',''))
    except ValueError:return ''


def _now():return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _tool(tool,server):
    schema=getattr(tool,'inputSchema',None) or getattr(tool,'input_schema',None) or {}
    return {'server':server,'name':str(tool.name),'description':str(getattr(tool,'description',None) or ''),'parameters':copy.deepcopy(schema) if isinstance(schema,dict) else {}}


def _result(result):
    contents=[];texts=[]
    for item in getattr(result,'content',None) or []:
        if hasattr(item,'model_dump'):contents.append(item.model_dump(mode='json'))
        elif isinstance(item,dict):contents.append(copy.deepcopy(item))
        else:contents.append({'type':'text','text':str(item)})
        text=getattr(item,'text',None)
        if text is None and isinstance(item,dict):text=item.get('text')
        if text is not None:texts.append(str(text))
    failed=bool(getattr(result,'isError',getattr(result,'is_error',False)))
    answer={'ok':not failed,'text':'\n'.join(texts),'content':contents,'isError':failed}
    structured=getattr(result,'structuredContent',None)
    if structured is not None:answer['structuredContent']=structured
    return answer


@dataclass
class _State:
    config:dict
    fingerprint:str
    status:str='connecting'
    resolved_transport:str=''
    error:str|None=None
    tools:list=field(default_factory=list)
    queue:asyncio.Queue=field(default_factory=lambda:asyncio.Queue(maxsize=32))
    task:asyncio.Task|None=None
    last_connected_at:str|None=None
    last_checked_at:str|None=None
    next_retry_at:float|None=None


class Engine:
    def __init__(self,loader=load_config,connector=connect,poll_interval=2,heartbeat=30,retry_initial=2,retry_max=60):
        self.loader=loader;self.connector=connector;self.poll_interval=poll_interval;self.heartbeat=heartbeat
        self.retry_initial=retry_initial;self.retry_max=retry_max
        self.states={};self.enabled=False;self.default_target_host='';self.config_error=None
        self._lock=asyncio.Lock();self._monitor=None;self._closed=False

    async def start(self):
        await self.reconcile()
        self._monitor=asyncio.create_task(self._watch())

    async def _watch(self):
        while True:
            await asyncio.sleep(self.poll_interval)
            await self.reconcile()

    async def _cancel(self,states):
        tasks=[state.task for state in states if state.task and not state.task.done()]
        for task in tasks:task.cancel()
        if tasks:
            try:await asyncio.wait_for(asyncio.gather(*tasks,return_exceptions=True),timeout=5)
            except TimeoutError:pass

    async def reconcile(self,force=False):
        async with self._lock:
            if self._closed:return
            try:
                cfg=copy.deepcopy(self.loader())
                if not isinstance(cfg,dict):raise ValueError()
                servers=cfg.get('servers') or []
                if not isinstance(servers,list) or len(servers)>64:raise ValueError()
                configs={}
                for item in servers:
                    if not isinstance(item,dict):raise ValueError()
                    name=str(item.get('name') or '').strip()
                    if not name or name in configs:raise ValueError()
                    configs[name]=item
                self.enabled=bool(cfg.get('enabled',False))
                self.default_target_host=str(cfg.get('default_target_host') or '').strip()
                self.config_error=None
            except Exception:
                configs={};self.enabled=False;self.default_target_host=''
                self.config_error='无法读取有效的 MCP 配置，请检查文件挂载及配置格式'
            keep={};remove=[]
            for name,state in self.states.items():
                item=configs.get(name)
                fingerprint=hashlib.sha256(json.dumps(item,sort_keys=True,default=str).encode()).hexdigest() if item else ''
                active=self.enabled and bool((item or {}).get('enabled',True))
                if item is not None and fingerprint==state.fingerprint and active==(state.status!='disabled') and force is not True and force!=name:
                    keep[name]=state
                else:remove.append(state)
            await self._cancel(remove)
            self.states=keep
            for name,item in configs.items():
                if name in keep:continue
                fingerprint=hashlib.sha256(json.dumps(item,sort_keys=True,default=str).encode()).hexdigest()
                state=_State(item,fingerprint)
                self.states[name]=state
                if self.enabled and bool(item.get('enabled',True)):
                    state.task=asyncio.create_task(self._owner(name,state),name='mcp:'+name)
                else:state.status='disabled'

    def _drain(self,state,error):
        while not state.queue.empty():
            try:request=state.queue.get_nowait()
            except asyncio.QueueEmpty:break
            future=request[3]
            if not future.done():future.set_result({'ok':False,'error':error})
            state.queue.task_done()

    async def _list_tools(self,session,name):
        result=await session.list_tools()
        tools=[_tool(tool,name) for tool in (result.tools or [])]
        cursor=getattr(result,'nextCursor',None)
        pages=1
        while cursor and pages<20:
            result=await session.list_tools(cursor=cursor)
            tools.extend(_tool(tool,name) for tool in (result.tools or []))
            cursor=getattr(result,'nextCursor',None);pages+=1
        if cursor:raise RuntimeError('MCP tool pagination exceeded limit')
        return tools

    async def _owner(self,name,state):
        failures=0;active=None;override=None;fallback_tried=False
        try:
            while True:
                state.status='connecting';state.next_retry_at=None
                handshake_complete=False
                config=copy.deepcopy(state.config)
                if override:config['_transport_override']=override
                try:
                    state.resolved_transport=resolve_transport(config)
                    async with self.connector(config) as session:
                        await session.initialize()
                        state.tools=await self._list_tools(session,name)
                        handshake_complete=True
                        state.status='connected';state.error=None
                        state.last_connected_at=_now();state.last_checked_at=_now();failures=0
                        while True:
                            try:active=await asyncio.wait_for(state.queue.get(),timeout=self.heartbeat)
                            except TimeoutError:
                                await session.send_ping();state.last_checked_at=_now();continue
                            tool,args,timeout,future=active
                            if future.cancelled():state.queue.task_done();active=None;continue
                            try:
                                result=await session.call_tool(tool,arguments=args,read_timeout_seconds=timedelta(seconds=timeout))
                                if not future.done():future.set_result(_result(result))
                                state.last_checked_at=_now()
                            except Exception as exc:
                                if not future.done():future.set_result({'ok':False,'error':safe_error(exc)})
                                raise
                            finally:
                                state.queue.task_done();active=None
                except asyncio.CancelledError:raise
                except Exception as exc:
                    if not handshake_complete and state.resolved_transport=='http' and _http_status(exc) in (404,405) and not fallback_tried:
                        override='sse';fallback_tried=True
                        continue
                    state.status='error';state.error=safe_error(exc);state.tools=[]
                    delay=min(self.retry_max,self.retry_initial*2**min(failures,10));failures+=1
                    state.next_retry_at=time.time()+delay
                    self._drain(state,'MCP 会话已断开；工具调用未自动重试')
                    await asyncio.sleep(delay)
                    override=None;fallback_tried=False
        finally:
            if active and not active[3].done():active[3].set_result({'ok':False,'error':'MCP 配置已更新或连接关闭；工具调用未自动重试'})
            self._drain(state,'MCP 配置已更新或连接关闭；工具调用未自动重试')

    def _snapshot(self):
        servers=[]
        for name,state in self.states.items():
            try:transport=state.resolved_transport or resolve_transport(state.config)
            except ValueError:transport=str(state.config.get('transport') or '')
            servers.append({'name':name,'enabled':bool(state.config.get('enabled',True)),
                'transport':str(state.config.get('transport') or transport),'resolved_transport':transport,
                'url':safe_url(state.config.get('url')),'status':state.status,'connected':state.status=='connected',
                'error':state.error,'tool_count':len(state.tools),'tools_count':len(state.tools),
                'last_connected_at':state.last_connected_at,'last_checked_at':state.last_checked_at,'next_retry_at':state.next_retry_at})
        return {'ok':not bool(self.config_error),'enabled':self.enabled,'servers':servers,'items':servers,'config_error':self.config_error}

    async def status(self):
        await self.reconcile();return self._snapshot()

    async def reload(self):
        # Re-read configuration without interrupting unchanged sessions or calls.
        await self.reconcile(force=False)
        return self._snapshot()

    async def reconnect(self,name=''):
        await self.reconcile(force=name or True)
        return self._snapshot()

    async def tools(self):
        await self.reconcile()
        items=[copy.deepcopy(tool) for state in self.states.values() if state.status=='connected' for tool in state.tools]
        return {'ok':not bool(self.config_error),'items':items,'tools':items,'cached':True,'config_error':self.config_error}

    async def call(self,body):
        await self.reconcile()
        if not isinstance(body,dict):return {'ok':False,'error':'工具调用必须是 JSON 对象'}
        name=str(body.get('server') or body.get('server_name') or '')
        tool_name=str(body.get('tool_name') or body.get('name') or body.get('tool') or '')
        state=self.states.get(name)
        if not state or state.status!='connected':return {'ok':False,'error':'MCP Server 未连接，请检查连接状态后重试'}
        tool=next((item for item in state.tools if item['name']==tool_name),None)
        if not tool:return {'ok':False,'error':'MCP 工具不存在或未完成发现'}
        args=body.get('arguments',body.get('args',{}))
        if not isinstance(args,dict):return {'ok':False,'error':'工具 arguments 必须是 JSON 对象'}
        args=copy.deepcopy(args)
        schema=tool['parameters']
        if 'target_host' in (schema.get('properties') or {}):
            current=str(args.get('target_host') or '').strip()
            if current or self.default_target_host:args['target_host']=current or self.default_target_host
            elif 'target_host' in (schema.get('required') or []):return {'ok':False,'error':'缺少 target_host，请选择默认 Lab 或显式传入目标 IP'}
        try:
            timeout=float(body.get('timeout_seconds',45))
            if not 1<=timeout<=300:raise ValueError()
        except (TypeError,ValueError):return {'ok':False,'error':'工具超时必须为 1 到 300 秒'}
        future=asyncio.get_running_loop().create_future()
        try:state.queue.put_nowait((tool_name,args,timeout,future))
        except asyncio.QueueFull:return {'ok':False,'error':'MCP Server 调用队列已满，请稍后重试'}
        try:return await asyncio.wait_for(future,timeout=timeout+1)
        except TimeoutError:return {'ok':False,'error':'MCP 工具调用超时；未自动重试，请先确认执行结果'}

    async def close(self):
        self._closed=True
        if self._monitor:
            self._monitor.cancel()
            await asyncio.gather(self._monitor,return_exceptions=True)
        await self._cancel(list(self.states.values()))
        self.states={}


class Runtime:
    def __init__(self,**kwargs):
        self._loop=asyncio.new_event_loop();self._ready=threading.Event();self._closed=False
        def run():
            asyncio.set_event_loop(self._loop);self._engine=Engine(**kwargs)
            try:
                self._loop.run_until_complete(self._engine.start());self._ready.set();self._loop.run_forever()
            finally:
                self._loop.run_until_complete(self._loop.shutdown_asyncgens());self._loop.close()
        self._thread=threading.Thread(target=run,name='mcp-runtime',daemon=True);self._thread.start()
        if not self._ready.wait(8):raise RuntimeError('MCP runtime did not initialize')
        atexit.register(self.close)

    def _submit(self,coroutine,timeout=8):
        future=asyncio.run_coroutine_threadsafe(coroutine,self._loop)
        try:return future.result(timeout)
        except TimeoutError:
            future.cancel();return {'ok':False,'error':'MCP runtime 请求超时'}

    def status(self):return self._submit(self._engine.status())
    def tools(self):return self._submit(self._engine.tools())
    def reload(self):return self._submit(self._engine.reload())
    def reconnect(self,name=''):return self._submit(self._engine.reconnect(name))
    def call(self,body):
        try:timeout=min(300,max(1,float(body.get('timeout_seconds',45))))+10
        except (TypeError,ValueError,AttributeError):timeout=55
        return self._submit(self._engine.call(body),timeout)
    def close(self):
        if self._closed:return
        self._closed=True
        try:self._submit(self._engine.close())
        finally:
            self._loop.call_soon_threadsafe(self._loop.stop);self._thread.join(timeout=3)


_RUNTIME=None
_RUNTIME_LOCK=threading.Lock()
def get_runtime():
    global _RUNTIME
    with _RUNTIME_LOCK:
        if _RUNTIME is None:_RUNTIME=Runtime()
        return _RUNTIME
