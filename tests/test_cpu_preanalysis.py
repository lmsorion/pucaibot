"""作者：连茂森（AI）。可信CPU突变预分析必须先于模型报告。"""
from pathlib import Path
import json
from pucaibot.services.agent import log_analysis as analysis
from pucaibot.services.agent import log_sandbox as sandbox


def state_at(tmp_path,monkeypatch,focus):
    monkeypatch.setenv('LOG_ANALYSIS_ROOT',str(tmp_path))
    task='e'*32;path=analysis.path_for(task)
    for part in ('input','work','code'):(path/part).mkdir(parents=True)
    (path/'input'/'log_0.log').write_text('2026-10-28 15:16:23 cpu spike\n')
    state={'id':task,'owner':'owner','ip':'synthetic','question':'find changes','focus':focus,'manifest':[{'file':'log_0.log','name':'top.log','lines':1}],'steps':[],'environment':''}
    return path,state


def test_cpu_preanalysis_is_automatically_included_before_model(tmp_path,monkeypatch):
    path,state=state_at(tmp_path,monkeypatch,['CPU']);jobs=[];messages=[]
    summary={'sample_count':8,'cpu_count':40,'idle_drop_events':[{'time':'2026-10-28 15:16:23','idle_before_pct':69.6,'idle_pct':26.4,'evidence':['log_0.log:1']}],'process_cpu_spikes':[]}
    def job(task,step,environment=''):
        jobs.append(step)
        assert step=='cpucheck'
        code=(path/'code'/'cpucheck.py').read_text()
        assert "analyze_cpu_logs('/input',max_events=10)" in code
        (path/'work'/'result.json').write_text(json.dumps({'exit_code':0,'stdout':json.dumps(summary),'stderr':''}))
    def complete(items,**kwargs):
        messages.extend(items)
        assert jobs==['cpucheck']
        return {'action':'finish','report':'CPU突变时间线：15:16:23 idle69.6%→26.4%，log_0.log:1；不能归因稳定40%的进程。'}
    monkeypatch.setattr(sandbox,'job',job);monkeypatch.setattr(analysis,'complete',complete)
    analysis.run(path,state)
    assert state['status']=='completed'
    assert state['cpu_analysis']['idle_drop_events'][0]['idle_pct']==26.4
    assert state['steps'][0]['trusted_tool']=='cpu_analysis'
    assert any('可信CPU时间基线' in x['text'] for x in messages)
    assert '排名' in messages[0]['text'] and 'top进程100%' in messages[0]['text']


def test_memory_only_does_not_run_cpu_tool(tmp_path,monkeypatch):
    path,state=state_at(tmp_path,monkeypatch,['内存'])
    monkeypatch.setattr(sandbox,'job',lambda *a,**k:(_ for _ in ()).throw(AssertionError('CPU tool must not run')))
    assert analysis._cpu_preanalysis(path,state) is None
    assert not state['steps']
