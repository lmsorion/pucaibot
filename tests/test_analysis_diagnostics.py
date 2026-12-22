"""作者：连茂森（AI）。空统计与代码预检诊断回归，不读取业务日志。"""
import json
import math
from pathlib import Path

import pytest

from pucaibot.services.agent import log_analysis as analysis
from pucaibot.services.agent import log_sandbox as sandbox
from pucaibot.services.agent.analysis_tools import safe_stats


def test_safe_stats_empty_is_missing_not_zero():
    result=safe_stats([])
    assert result['count']==0 and result['missing'] is True
    assert all(result[name] is None for name in ('min','max','mean','median','p95'))
    assert safe_stats(None)==result


def test_safe_stats_filters_invalid_and_non_finite_values():
    result=safe_stats([None,True,'header',[],float('nan'),float('inf'),'-inf','3.0',1,2,4])
    assert result['count']==4 and result['discarded']==7 and not result['missing']
    assert result['min']==1 and result['max']==4
    assert result['mean']==2.5 and result['median']==2.5
    assert result['p95']==pytest.approx(3.85)
    assert safe_stats([None,'not a number',math.nan])['mean'] is None


def test_safe_stats_single_value_and_large_finite_values():
    one=safe_stats([7])
    assert all(one[name]==7 for name in ('min','max','mean','median','p95'))
    large=safe_stats([1e308,1e308])
    assert math.isfinite(large['mean']) and math.isfinite(large['median']) and math.isfinite(large['p95'])


@pytest.mark.parametrize('code',['if True print(1)','return 42','await missing()'])
def test_syntax_precheck_does_not_execute_or_launch(code):
    result=analysis.syntax_precheck(code)
    assert result['not_executed'] and result['exit_code']==1 and result['error_type']=='SyntaxError'
    assert '未启动Pod' in result['diagnostic']
    assert analysis.syntax_precheck('bad()') is None


def analysis_state(tmp_path,monkeypatch):
    monkeypatch.setenv('LOG_ANALYSIS_ROOT',str(tmp_path))
    task='d'*32;path=analysis.path_for(task)
    for part in ('input','work','code'):(path/part).mkdir(parents=True)
    state={'id':task,'owner':'alice','ip':'synthetic','question':'test','manifest':[{'file':'log_0.log','name':'sample.log','lines':1}],'steps':[],'environment':''}
    return path,state


def test_syntax_failure_is_returned_without_creating_pod_then_corrected(tmp_path,monkeypatch):
    path,state=analysis_state(tmp_path,monkeypatch)
    actions=iter([
        {'action':'python','code':'if True print(1)'},
        {'action':'python','code':'from analysis_tools import safe_stats; print(safe_stats([1,2,3]))'},
        {'action':'finish','report':'log_0.log:1 metric 42'},
    ])
    messages=[];jobs=[]
    def complete(items,**kwargs):messages.append(list(items));return next(actions)
    def job(*args,**kwargs):
        jobs.append(args)
        (path/'work'/'result.json').write_text(json.dumps({'exit_code':0,'stdout':'42','stderr':''}))
    monkeypatch.setattr(analysis,'complete',complete);monkeypatch.setattr(sandbox,'job',job)
    analysis.run(path,state)
    assert len(jobs)==1 and state['status']=='completed'
    assert state['steps'][0]['result']['not_executed'] is True
    assert state['execution_errors']['total']==1 and state['execution_errors']['not_executed']==1
    assert 'SyntaxError' in messages[1][-1]['text'] and '未启动Pod' in messages[1][-1]['text']


def test_statistics_error_instructs_specific_repair_and_keeps_failure(tmp_path,monkeypatch):
    path,state=analysis_state(tmp_path,monkeypatch)
    actions=iter([
        {'action':'python','code':'import statistics; print(statistics.mean([]))'},
        {'action':'python','code':'from analysis_tools import safe_stats; print(safe_stats([]))'},
        {'action':'finish','partial':True,'report':'log_0.log:1 当前指标缺少有效样本'},
    ])
    messages=[];jobs=[]
    def complete(items,**kwargs):messages.append(list(items));return next(actions)
    def job(*args,**kwargs):
        jobs.append(args)
        result={'exit_code':1,'stderr':'Traceback (most recent call last):\nstatistics.StatisticsError: mean requires at least one data point'} if len(jobs)==1 else {'exit_code':0,'stdout':'count=0, missing=True, mean=None'}
        (path/'work'/'result.json').write_text(json.dumps(result))
    monkeypatch.setattr(analysis,'complete',complete);monkeypatch.setattr(sandbox,'job',job)
    analysis.run(path,state)
    assert state['status']=='partial'
    assert state['steps'][0]['result']['exit_code']==1
    assert state['steps'][0]['result']['error_type']=='statistics.StatisticsError'
    assert 'safe_stats' in messages[1][-1]['text'] and '表头' in messages[1][-1]['text']
    assert state['execution_errors']['types'][0]['count']==1


def test_historical_read_classifies_failures_without_modifying_report(tmp_path,monkeypatch):
    path,state=analysis_state(tmp_path,monkeypatch)
    state.update(status='completed',report='saved report',steps=[
        {'action':'python','result':{'exit_code':1,'stderr':'SyntaxError: invalid syntax'}},
        {'action':'python','result':{'exit_code':1,'stderr':'statistics.StatisticsError: no data'}},
        {'action':'python','result':{'exit_code':0,'stdout':'valid evidence'}},
        {'action':'finish','result':{'error':'Invalid reference','exit_code':-1}},
    ])
    analysis.save(path,state)
    loaded=analysis.read(state['id'],'alice')
    assert loaded['report']=='saved report'
    summary=loaded['execution_errors']
    assert summary['total']==2 and len(summary['types'])==2
    assert loaded['steps'][1]['result']['diagnostic'].startswith('统计没有取得有效样本')
    # Reads annotate response only; saved historic evidence and reports remain untouched.
    assert 'execution_errors' not in json.loads((path/'state.json').read_text())


@pytest.mark.parametrize('result,expected',[
    ({'exit_code':-1,'timed_out':True},'TimeoutError'),
    ({'exit_code':1,'stderr':'ZeroDivisionError: division by zero'},'ZeroDivisionError'),
    ({'exit_code':1,'stderr':'IndexError'},'IndexError'),
    ({'exit_code':1,'stderr':'ModuleNotFoundError: missing package'},'ModuleNotFoundError'),
])
def test_other_errors_are_classified_without_masking_exit_code(result,expected):
    diagnosed=analysis.diagnose_result(result)
    assert diagnosed['exit_code']==result['exit_code']
    assert diagnosed['error_type']==expected and diagnosed['diagnostic']


def test_safe_toolkit_is_copied_into_readonly_code_mount(tmp_path,monkeypatch):
    monkeypatch.setenv('LOG_ANALYSIS_ROOT',str(tmp_path))
    task='a'*32
    (tmp_path/'tasks'/task/'work').mkdir(parents=True)
    captured=[]
    def api(path,body=None,raw=False):
        if body:captured.append(body);return {}
        if '/log?' in path:return 'ANALYSIS_RESULT='+json.dumps({'exit_code':0,'stdout':'ok','stderr':''})
        if '/pods?' in path:return {'items':[{'metadata':{'name':'test'}}]}
        return {'status':{'succeeded':1}}
    monkeypatch.setattr(sandbox,'api',api)
    sandbox.job(task,'step0')
    trusted=tmp_path/'tasks'/task/'code'/'analysis_tools.py'
    assert trusted.is_file() and 'def safe_stats' in trusted.read_text(encoding='utf-8')
    mounts=captured[0]['spec']['template']['spec']['containers'][0]['volumeMounts']
    assert next(x for x in mounts if x['mountPath']=='/code')['readOnly'] is True
    assert "'PYTHONPATH':'/code:/env/site'" in sandbox.EXECUTE
