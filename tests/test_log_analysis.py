import json
import pytest
from pucaibot.services.agent import log_sandbox as sandbox
from pucaibot.services.agent import log_analysis as analysis

@pytest.mark.parametrize('packages',[['x;echo hi'],['https://bad/a.whl'],['../evil==1'],['numpy'],[],['x==1','--index-url=x']])
def test_reject_unsafe_packages(packages):
    with pytest.raises(ValueError):sandbox.environment_key(packages)

def test_environment_identity():
    assert sandbox.environment_key(['numpy==2.2.6','pandas==2.2.3']) == sandbox.environment_key(['pandas==2.2.3','numpy==2.2.6'])

def test_task_owner_and_path(tmp_path,monkeypatch):
    monkeypatch.setenv('LOG_ANALYSIS_ROOT',str(tmp_path))
    with pytest.raises(Exception):analysis.path_for('../x')
    task='a'*32;p=analysis.path_for(task);p.mkdir(parents=True)
    analysis.save(p,{'owner':'alice','status':'completed','report':'done'})
    with pytest.raises(Exception):analysis.read(task,'bob')
    assert analysis.read(task,'alice')['report']=='done'

def test_loop_runs_python_then_report(tmp_path,monkeypatch):
    monkeypatch.setenv('LOG_ANALYSIS_ROOT',str(tmp_path))
    task='b'*32;p=analysis.path_for(task)
    for d in ('input','work','code'):(p/d).mkdir(parents=True)
    state={'id':task,'owner':'alice','ip':'host','question':'fault','manifest':[{'file':'log_0.log','lines':1}],'steps':[],'environment':''}
    actions=iter([{'action':'python','code':'print(42)'},{'action':'finish','report':'log_0.log:1 value 42'}])
    monkeypatch.setattr(analysis,'complete',lambda _,**kwargs: next(actions))
    def job(*a,**k):(p/'work'/'result.json').write_text(json.dumps({'exit_code':0,'stdout':'42'}))
    monkeypatch.setattr(sandbox,'job',job)
    analysis.run(p,state)
    assert state['status']=='completed'
    assert len(state['steps'])==1

def test_no_report_without_execution(tmp_path,monkeypatch):
    task='c'*32;p=tmp_path;p.mkdir(exist_ok=True)
    state={'id':task,'ip':'host','question':'fault','manifest':[{'file':'log_0.log','lines':1}],'steps':[],'environment':''}
    monkeypatch.setattr(analysis,'complete',lambda _,**kwargs: {'action':'finish','report':'all normal'})
    analysis.run(p,state)
    assert state['status']=='failed'

def test_jobs_are_isolated(tmp_path,monkeypatch):
    monkeypatch.setenv('LOG_ANALYSIS_ROOT',str(tmp_path))
    captured=[]
    (tmp_path/'tasks'/('a'*32)/'work').mkdir(parents=True)
    def api(path,body=None,raw=False):
        if body:captured.append(body);return {}
        if '/log?' in path:return 'ANALYSIS_RESULT='+json.dumps({'exit_code':0,'stdout':'42','stderr':''})
        if '/pods?' in path:return {'items':[{'metadata':{'name':'python-test'}}]}
        return {'status':{'succeeded':1}}
    monkeypatch.setattr(sandbox,'api',api)
    sandbox.job('a'*32,'step0')
    pod=captured[0]['spec']['template']['spec']
    assert pod['automountServiceAccountToken'] is False
    c=pod['containers'][0]
    assert c['securityContext']['readOnlyRootFilesystem'] is True
    assert next(x for x in c['volumeMounts'] if x['mountPath']=='/input')['readOnly'] is True
    sandbox.job('a'*32,'step1',environment='abc',packages=['numpy==2.2.6'])
    mounts=captured[1]['spec']['template']['spec']['containers'][0]['volumeMounts']
    assert not any(x['mountPath'] in ('/input','/code','/output') for x in mounts)



def _fake_environment_install(tmp_path, environment):
    env=tmp_path/'environments'/environment
    (env/'site').mkdir(exist_ok=True)
    (env/'resolved.json').write_text(json.dumps([
        {'name':'numpy','version':'2.2.6'},
        {'name':'pip','version':'25.0'},
    ]))
    (env/'ready').write_text('ready')


def test_dependency_environment_is_reused_with_full_snapshot(tmp_path, monkeypatch):
    monkeypatch.setenv('LOG_ANALYSIS_ROOT',str(tmp_path))
    calls=[]
    def install(task,step,environment='',packages=None):
        calls.append(environment)
        _fake_environment_install(tmp_path,environment)
    monkeypatch.setattr(sandbox,'job',install)
    first=analysis.prepare_environment('a'*32,'step1',['numpy==2.2.6'])
    second=analysis.prepare_environment('b'*32,'step1',['numpy==2.2.6'])
    assert len(calls)==1
    assert first['environment']==second['environment']
    assert second['reused'] is True
    assert {'name':'pip','version':'25.0'} in second['resolved']
    path=tmp_path/'environments'/first['environment']
    assert (path/'environment.json').is_file()
    assert not (tmp_path/'environments'/calls[0]).exists()


def test_failed_install_does_not_poison_retry(tmp_path,monkeypatch):
    monkeypatch.setenv('LOG_ANALYSIS_ROOT',str(tmp_path))
    calls=[]
    def install(task,step,environment='',packages=None):
        calls.append(environment)
        if len(calls)==1:raise RuntimeError('package download interrupted')
        _fake_environment_install(tmp_path,environment)
    monkeypatch.setattr(sandbox,'job',install)
    with pytest.raises(RuntimeError):analysis.prepare_environment('a'*32,'step1',['numpy==2.2.6'])
    result=analysis.prepare_environment('a'*32,'step2',['numpy==2.2.6'])
    assert result['reused'] is False
    assert len(calls)==2 and calls[0]!=calls[1]
    assert (tmp_path/'environments'/calls[0]/'failure.json').is_file()
    assert (tmp_path/'environments'/result['environment']/'ready').is_file()


def test_concurrent_installs_publish_once(tmp_path,monkeypatch):
    import threading
    import time
    from concurrent.futures import ThreadPoolExecutor
    monkeypatch.setenv('LOG_ANALYSIS_ROOT',str(tmp_path))
    calls=[]
    barrier=threading.Barrier(2)
    def install(task,step,environment='',packages=None):
        calls.append(environment)
        time.sleep(0.2)
        _fake_environment_install(tmp_path,environment)
    def prepare(i):
        barrier.wait(timeout=5)
        return analysis.prepare_environment(str(i)*32,'step1',['numpy==2.2.6'])
    monkeypatch.setattr(sandbox,'job',install)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(prepare,[1,2]))
    assert len(calls)==1
    assert sorted(x['reused'] for x in results)==[False,True]
    assert results[0]['environment']==results[1]['environment']


def test_invalid_finish_is_returned_to_model_for_correction(tmp_path,monkeypatch):
    monkeypatch.setenv('LOG_ANALYSIS_ROOT',str(tmp_path))
    task='d'*32;p=analysis.path_for(task)
    for part in ('input','work','code'):(p/part).mkdir(parents=True)
    state={'id':task,'owner':'alice','ip':'host','question':'fault','manifest':[{'file':'log_0.log','name':'top.log','start':500,'lines':2}],'steps':[],'environment':''}
    actions=iter([
        {'action':'python','code':'print(42)'},
        {'action':'finish','report':'log_0.log:500 value 42'},
        {'action':'finish','report':'log_0.log:1 value 42'},
    ])
    messages=[]
    def complete(items,**kwargs):
        messages.append(list(items))
        return next(actions)
    monkeypatch.setattr(analysis,'complete',complete)
    monkeypatch.setattr(sandbox,'job',lambda *a,**k:(p/'work'/'result.json').write_text(json.dumps({'exit_code':0,'stdout':'42'})))
    analysis.run(p,state)
    assert state['status']=='completed'
    assert state['steps'][1]['action']=='finish'
    assert 'error' in state['steps'][1]['result']
    assert state['evidence'][0]['source_line']==500
    assert 'manifest bounds' in messages[2][-1]['text']


def test_incomplete_old_cache_is_archived_and_rebuilt(tmp_path,monkeypatch):
    monkeypatch.setenv('LOG_ANALYSIS_ROOT',str(tmp_path))
    packages=['numpy==2.2.6'];key=sandbox.environment_key(packages)
    old=tmp_path/'environments'/key;old.mkdir(parents=True)
    (old/'requested.json').write_text(json.dumps(packages))
    monkeypatch.setattr(sandbox,'job',lambda task,step,environment='',packages=None:_fake_environment_install(tmp_path,environment))
    result=analysis.prepare_environment('a'*32,'step1',packages)
    assert result['reused'] is False
    assert list((tmp_path/'environments').glob('invalid-'+key+'-*'))
    assert (old/'ready').is_file()


def _analysis_state(tmp_path,monkeypatch):
    monkeypatch.setenv('LOG_ANALYSIS_ROOT',str(tmp_path))
    task='e'*32;p=analysis.path_for(task)
    for part in ('input','work','code'):(p/part).mkdir(parents=True)
    return p,{'id':task,'owner':'alice','ip':'host','question':'fault','manifest':[{'file':'log_0.log','name':'top.log','start':100,'lines':2}],'steps':[],'environment':''}


def test_round_budget_reserves_calls_for_final_report(tmp_path,monkeypatch):
    p,state=_analysis_state(tmp_path,monkeypatch)
    monkeypatch.setattr(analysis,'MAX_ANALYSIS_ROUNDS',5)
    monkeypatch.setattr(analysis,'REPORT_RESERVE_ROUNDS',2)
    calls=[];jobs=[]
    def complete(messages,**kwargs):
        calls.append(list(messages))
        if any(m['role']=='system' and '报告收尾阶段' in m['text'] for m in messages):
            return {'action':'finish','report':'log_0.log:1 metric 42；其他指标缺少证据'}
        return {'action':'python','code':'print(42)'}
    def job(*a,**k):
        progress=json.loads((p/'state.json').read_text(encoding='utf-8'))
        jobs.append(progress)
        (p/'work'/'result.json').write_text(json.dumps({'exit_code':0,'stdout':'log_0.log:1 metric 42'}))
    monkeypatch.setattr(analysis,'complete',complete);monkeypatch.setattr(sandbox,'job',job)
    analysis.run(p,state)
    assert state['status']=='completed' and state['complete_report']
    assert len(calls)==4 and len(jobs)==3
    assert jobs[0]['phase']=='python' and '正在运行Python' in jobs[0]['stage']
    assert state['current_round']==4 and state['max_rounds']==5
    assert state['phase']=='finished'


def test_closing_rejects_new_exploration_and_can_correct_finish(tmp_path,monkeypatch):
    p,state=_analysis_state(tmp_path,monkeypatch)
    monkeypatch.setattr(analysis,'MAX_ANALYSIS_ROUNDS',5)
    monkeypatch.setattr(analysis,'REPORT_RESERVE_ROUNDS',3)
    actions=iter([
        {'action':'python','code':'print(42)'},
        {'action':'python','code':'print(42)'},
        {'action':'install','packages':['numpy==2.2.6']},
        {'action':'finish','report':'log_0.log:100 metric 42'},
        {'action':'finish','report':'log_0.log:1 metric 42'},
    ])
    jobs=[]
    monkeypatch.setattr(analysis,'complete',lambda *a,**k:next(actions))
    def job(*a,**k):
        jobs.append(a)
        (p/'work'/'result.json').write_text(json.dumps({'exit_code':0,'stdout':'42'}))
    monkeypatch.setattr(sandbox,'job',job)
    analysis.run(p,state)
    assert state['status']=='completed' and len(jobs)==2
    assert '收尾' in state['steps'][2]['result']['error']
    assert state['steps'][3]['action']=='finish' and 'manifest bounds' in state['steps'][3]['result']['error']


def test_uncooperative_model_exhaustion_preserves_evidence_as_partial(tmp_path,monkeypatch):
    p,state=_analysis_state(tmp_path,monkeypatch)
    monkeypatch.setattr(analysis,'MAX_ANALYSIS_ROUNDS',4)
    monkeypatch.setattr(analysis,'REPORT_RESERVE_ROUNDS',2)
    jobs=[]
    monkeypatch.setattr(analysis,'complete',lambda *a,**k:{'action':'python','code':'print(42)'})
    def job(*a,**k):
        jobs.append(a)
        (p/'work'/'result.json').write_text(json.dumps({'exit_code':0,'stdout':'42'}))
    monkeypatch.setattr(sandbox,'job',job)
    analysis.run(p,state)
    assert len(jobs)==2 and len(state['steps'])==4
    assert state['status']=='partial' and not state['complete_report']
    assert '尚未生成通过证据校验' in state['report']
    assert '轮数预算' in state['error']
    assert 'pending_action' not in state
    assert state['steps'][0]['result']['stdout']=='42'


def test_time_budget_switches_to_report_and_bounds_model_timeout(tmp_path,monkeypatch):
    p,state=_analysis_state(tmp_path,monkeypatch)
    monkeypatch.setattr(analysis,'ANALYSIS_BUDGET_SECONDS',10)
    monkeypatch.setattr(analysis,'REPORT_RESERVE_SECONDS',2)
    clock=[0.0];calls=[]
    monkeypatch.setattr(analysis.time,'monotonic',lambda:clock[0])
    def complete(messages,**kwargs):
        calls.append((list(messages),kwargs))
        return {'action':'python','code':'print(42)'} if len(calls)==1 else {'action':'finish','report':'log_0.log:1 metric 42'}
    def job(*a,**k):
        clock[0]=9.0
        (p/'work'/'result.json').write_text(json.dumps({'exit_code':0,'stdout':'42'}))
    monkeypatch.setattr(analysis,'complete',complete);monkeypatch.setattr(sandbox,'job',job)
    analysis.run(p,state)
    assert state['status']=='completed' and len(calls)==2
    assert calls[1][1]['timeout_seconds']==1
    assert any(m['role']=='system' and '只允许返回finish' in m['text'] for m in calls[1][0])


def test_explicit_partial_report_is_never_marked_completed(tmp_path,monkeypatch):
    p,state=_analysis_state(tmp_path,monkeypatch)
    actions=iter([{'action':'python','code':'print(42)'},{'action':'finish','partial':True,'report':'log_0.log:1 metric 42；磁盘未核实'}])
    monkeypatch.setattr(analysis,'complete',lambda *a,**k:next(actions))
    monkeypatch.setattr(sandbox,'job',lambda *a,**k:(p/'work'/'result.json').write_text(json.dumps({'exit_code':0,'stdout':'42'})))
    analysis.run(p,state)
    assert state['status']=='partial' and state['complete_report'] is False
    assert state['report'].startswith('部分分析结果')
    assert state['evidence'][0]['source_line']==100


def test_python_failure_can_be_corrected_before_finish(tmp_path,monkeypatch):
    p,state=_analysis_state(tmp_path,monkeypatch)
    actions=iter([{'action':'python','code':'bad()'},{'action':'python','code':'print(42)'},{'action':'finish','report':'log_0.log:1 metric 42'}])
    calls=[]
    monkeypatch.setattr(analysis,'complete',lambda *a,**k:next(actions))
    def job(*a,**k):
        calls.append(a)
        result={'exit_code':1,'stderr':'IndexError'} if len(calls)==1 else {'exit_code':0,'stdout':'42'}
        (p/'work'/'result.json').write_text(json.dumps(result))
    monkeypatch.setattr(sandbox,'job',job)
    analysis.run(p,state)
    assert state['status']=='completed'
    assert [x['result']['exit_code'] for x in state['steps']]==[1,0]


def test_latest_task_filters_owner_and_host(tmp_path,monkeypatch):
    monkeypatch.setenv('LOG_ANALYSIS_ROOT',str(tmp_path))
    import time
    cases=[('a'*32,'alice','host',1),('b'*32,'alice','host',2),('c'*32,'bob','host',3),('d'*32,'alice','other',4)]
    for task,owner,host,offset in cases:
        p=analysis.path_for(task);p.mkdir(parents=True)
        analysis.save(p,{'id':task,'owner':owner,'ip':host,'status':'completed','updated_at':time.time()+offset})
    assert analysis.latest({'ip':'host'},'alice')['id']=='b'*32
    assert analysis.latest({'ip':'host'},'bob')['id']=='c'*32
    assert analysis.latest({'ip':'missing'},'alice')=={'id':''}
    with pytest.raises(Exception):analysis.latest({'ip':'host'},'')
