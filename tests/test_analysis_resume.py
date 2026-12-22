"""作者：连茂森（AI）。仅复用已有统计的报告恢复与模型错误展示。"""
from copy import deepcopy
import json
from types import SimpleNamespace
import time
import grpc
import pytest
from pucaibot.common.errors import AppError
from pucaibot.services.agent import log_analysis as analysis
from pucaibot.services.agent import log_sandbox as sandbox


class ModelRpcError(grpc.RpcError):
    def __init__(self,code=grpc.StatusCode.INTERNAL,details='bad_gateway|无法连接大模型'):
        self._code=code;self._details=details
    def code(self):return self._code
    def details(self):return self._details
    def __str__(self):return '<_MultiThreadedRendezvous StatusCode.INTERNAL debug_error_string="INTERNAL:bad_gateway|无法连接大模型">'


@pytest.fixture
def saved(tmp_path,monkeypatch):
    monkeypatch.setenv('LOG_ANALYSIS_ROOT',str(tmp_path))
    previous=set(analysis.ACTIVE);analysis.ACTIVE.clear()
    task='a'*32;path=analysis.path_for(task)
    for name in ('input','work','code'):(path/name).mkdir(parents=True)
    state={'id':task,'owner':'alice','ip':'upload:synthetic-package','question':'fault','focus':['CPU'],
           'time_range':{'start':'2026-11-03 11:00:00','end':'2026-11-03 11:10:00'},
           'manifest':[{'name':'cpu.log','file':'log_0.log','lines':2,'start':500}],
           'status':'partial','stage':'部分分析结果','error':'模型连接中断','report':'统计已保存',
           'steps':[{'action':'python','request':{'action':'python','code':'must_not_run()'},'result':{'exit_code':0,'stdout':'log_0.log:1 cpu=42\nlog_0.log:2 cpu=43'}}],
           'environment':'existing-environment','current_round':18,'updated_at':time.time()}
    analysis.save(path,state)
    yield path,state
    analysis.ACTIVE.clear();analysis.ACTIVE.update(previous)


def test_resume_keeps_task_and_statistics_without_running_or_collecting(saved,monkeypatch):
    path,state=saved;calls=[]
    def complete(messages,**kwargs):
        calls.append(deepcopy(messages));return {'action':'finish','report':'CPU max 43，证据 log_0.log:2。'}
    monkeypatch.setattr(analysis,'complete',complete)
    def forbidden(*a,**k):raise AssertionError('Report recovery must not run Python or install packages')
    monkeypatch.setattr(sandbox,'job',forbidden)
    monkeypatch.setattr(analysis,'prepare_environment',forbidden)
    monkeypatch.setattr(analysis,'POOL',SimpleNamespace(submit=lambda fn,*args,**kwargs:fn(*args,**kwargs)))
    result=analysis.resume({'task_id':state['id']},'alice')
    assert result['id']==state['id'] and result['status']=='completed'
    assert result['environment']=='existing-environment'
    assert len(result['steps'])==1 and result['steps'][0]['request']['code']=='must_not_run()'
    assert result['recovery_attempt']==1 and result['evidence'][0]['source_line']==501
    assert result['recovery_log'][-1]['status']=='completed'
    assert result['resume_available'] is False and state['id'] not in analysis.ACTIVE
    context=''.join(x['text'] for x in calls[0]);assert 'cpu=42' in context and 'CPU' in context
    assert 'must_not_run()' not in context
    assert analysis.read(state['id'],'alice')['status']=='completed'


def test_invalid_references_and_tool_request_are_corrected_without_execution(saved,monkeypatch):
    path,state=saved
    actions=iter([{'action':'python','code':'print(42)'},{'action':'finish','report':'log_0.log:500 CPU 42'},
                  {'action':'finish','partial':True,'report':'log_0.log:1 CPU 42；磁盘未核实'}])
    captured=[]
    def complete(messages,**kwargs):captured.append(deepcopy(messages));return next(actions)
    monkeypatch.setattr(analysis,'complete',complete)
    monkeypatch.setattr(sandbox,'job',lambda *a,**k:(_ for _ in ()).throw(AssertionError('No job allowed')))
    state['recovery_attempt']=1
    analysis.run(path,state,report_only=True)
    assert state['status']=='partial' and state['complete_report'] is False
    assert [x['status'] for x in state['recovery_log']]==['invalid','invalid','completed']
    assert '只允许finish' in captured[1][-1]['text']
    assert 'manifest bounds' in captured[2][-1]['text']
    assert len(state['steps'])==1 and state['resume_available']


def test_failed_report_recovery_can_be_retried_and_never_exposes_rpc_dump(saved,monkeypatch):
    path,state=saved
    def disconnected(*a,**k):raise ModelRpcError()
    monkeypatch.setattr(analysis,'complete',disconnected)
    monkeypatch.setattr(analysis,'POOL',SimpleNamespace(submit=lambda fn,*args,**kwargs:fn(*args,**kwargs)))
    result=analysis.resume({'task_id':state['id']},'alice')
    assert result['status']=='partial' and result['resume_available']
    assert result['recovery_attempt']==1 and len(result['steps'])==1
    assert '_MultiThreaded' not in result['error']+result['report']
    assert 'StatusCode' not in result['error']+result['report']
    assert result['error'] not in result['report']
    assert state['id'] not in analysis.ACTIVE
    monkeypatch.setattr(analysis,'complete',lambda *a,**k:{'action':'finish','report':'log_0.log:1 CPU 42'})
    second=analysis.resume({'task_id':state['id']},'alice')
    assert second['status']=='completed' and second['recovery_attempt']==2 and len(second['steps'])==1


def test_resume_rejects_wrong_owner_active_task_and_capacity(saved,monkeypatch):
    path,state=saved
    monkeypatch.setattr(analysis,'POOL',SimpleNamespace(submit=lambda *a,**k:None))
    with pytest.raises(AppError) as exc:analysis.resume({'task_id':state['id']},'bob')
    assert exc.value.name=='permission_denied'
    analysis.ACTIVE.update(['b'*32,'c'*32])
    with pytest.raises(AppError) as exc:analysis.resume({'task_id':state['id']},'alice')
    assert exc.value.name=='unavailable'
    analysis.ACTIVE.clear();analysis.resume({'task_id':state['id']},'alice')
    with pytest.raises(AppError) as exc:analysis.resume({'task_id':state['id']},'alice')
    assert exc.value.name=='conflict'


@pytest.mark.parametrize('status,steps',[('completed',True),('collecting',True),('failed',False)])
def test_only_partial_failed_or_interrupted_with_existing_success_can_resume(saved,status,steps):
    path,state=saved;state['status']=status
    if not steps:state['steps']=[]
    analysis.save(path,state)
    with pytest.raises(AppError):analysis.resume({'task_id':state['id']},'alice')
    assert not analysis.read(state['id'],'alice')['resume_available']


def test_legacy_rpc_fallback_is_cleaned_only_in_response(saved):
    path,state=saved;state['error']='分析中断：'+str(ModelRpcError())
    state['report']=state['error']+'\n已保留 14 次成功的Python统计结果。\n尚未生成通过证据校验的报告。'
    analysis.save(path,state);original=(path/'state.json').read_bytes()
    found=analysis.read(state['id'],'alice')
    assert found['resume_available'] and '_MultiThreaded' not in found['error']+found['report']
    assert '继续生成报告' in found['friendly_error']
    assert (path/'state.json').read_bytes()==original
    assert found['steps'][0]['request']['code']=='must_not_run()'


def test_valid_partial_report_is_not_rewritten_when_old_error_is_sanitized(saved):
    path,state=saved;state['error']=str(ModelRpcError());state['report']='已验证 CPU 42，证据 log_0.log:1。'
    analysis.save(path,state)
    assert analysis.read(state['id'],'alice')['report']==state['report']


@pytest.mark.parametrize('error,expected',[
    (ModelRpcError(grpc.StatusCode.DEADLINE_EXCEEDED),'超时'),
    (ModelRpcError(grpc.StatusCode.UNAUTHENTICATED,'unavailable|大模型鉴权失败'),'鉴权'),
    (TimeoutError('socket timed out'),'超时'),
    (ConnectionError('Connection refused by secret.host'),'连接'),
])
def test_friendly_model_errors_do_not_leak_details(error,expected):
    text=analysis.friendly_error(error)
    assert expected in text and '_MultiThreaded' not in text and 'secret.host' not in text


def test_recovery_context_is_bounded_without_original_code_or_full_outputs(saved):
    path,state=saved
    state['steps']=[{'action':'python','request':{'code':'secret code'},'result':{'exit_code':0,'stdout':str(i)+'\n'+('x'*25000)}} for i in range(30)]
    messages=analysis._recovery_messages(state);text=''.join(x['text'] for x in messages)
    assert len(text)<=analysis.RECOVERY_CONTEXT_CHARS
    context=json.loads(messages[1]['text'].split('：',1)[1])
    assert context['omitted_results']>0
    assert all(len(x.get('stdout',''))<=8000 for x in context['saved_results'])
    assert 'secret code' not in text


def test_normal_analysis_model_disconnect_sets_resumable_friendly_partial(saved,monkeypatch):
    path,state=saved
    monkeypatch.setattr(analysis,'complete',lambda *a,**k:(_ for _ in ()).throw(ModelRpcError()))
    analysis.run(path,state)
    assert state['status']=='partial' and state['resume_available']
    assert state['error'] not in state['report']
    assert '_MultiThreaded' not in state['error']+state['report']


def test_resume_operation_is_available_through_agent_events(saved,monkeypatch):
    path,state=saved
    monkeypatch.setattr(analysis,'POOL',SimpleNamespace(submit=lambda *a,**k:None))
    events=list(analysis.events({'operation':'resume','task_id':state['id']},'alice'))
    response=json.loads(events[0].json)
    assert response['id']==state['id'] and response['status']=='queued' and response['report_only']
