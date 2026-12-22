"""作者：连茂森（AI）。用 Node vm 验证分析状态轮询，无浏览器或额外依赖。"""
from pathlib import Path
import shutil
import subprocess

import pytest


_NODE = shutil.which('node')
_PAGE = Path(__file__).resolve().parents[1] / 'web' / 'static' / 'puc-version.js'
_HARNESS = r'''
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const original = fs.readFileSync(process.argv[1], 'utf8');
const marker = '// 作者：连茂森（AI）。文件、指标与时间范围独立选择，按机器恢复分析结果。';
const start = original.indexOf(marker);
assert.ok(start >= 0, 'analysis module marker exists');
const source = original.slice(start, original.lastIndexOf('})();'));
const elements = new Map();
function element(id) {
  if (!elements.has(id)) elements.set(id, {id, value:'', textContent:'', innerHTML:'', disabled:false,
    listeners:{}, addEventListener(name, handler) {this.listeners[name] = handler;}});
  return elements.get(id);
}
const storage = new Map();
const timers = new Map();
let timerId = 0;
let requests = [];
let responses = [];
const context = vm.createContext({
  console, Date, Number, Set, Map, JSON, AbortController,
  wireIp:'10.8.8.8', wireFiles:[{name:'vmstat_20261102_010000.log'}],
  $:element,
  escapeHtml:value=>String(value).replaceAll('&','&amp;').replaceAll('"','&quot;').replaceAll('<','&lt;'),
  document:{querySelectorAll:()=>[{value:'CPU'}]},
  sessionStorage:{getItem:key=>storage.get(key)||null,setItem:(key,value)=>storage.set(key,value)},
  setTimeout:(fn,delay)=>{const id=++timerId;timers.set(id,{fn,delay});return id;},
  clearTimeout:id=>timers.delete(id),
  requestJson:async(url,options)=>{
    requests.push({url,options});
    assert.ok(responses.length, 'unexpected request: '+url);
    const next=responses.shift();
    if (next instanceof Error) throw next;
    if (typeof next==='function') return await next(url,options);
    return next;
  },
});
vm.runInContext(source,context);
const execute = expression=>vm.runInContext(expression,context);
const state = (status, extra={})=>({id:'task-1',status,stage:status,manifest:[],steps:[],updated_at:1700000000,...extra});
const flush = async()=>{for(let i=0;i<4;i++)await new Promise(resolve=>setImmediate(resolve));};
async function fireTimer() {
  const [id,timer] = timers.entries().next().value;
  timers.delete(id);
  await timer.fn();
}
'''


def run_node(scenario):
    if not _NODE:
        pytest.skip('Node.js is required for the frontend behavior checks')
    script = _HARNESS + '\n(async()=>{\n' + scenario + '\n})().catch(error=>{console.error(error);process.exit(1);});\n'
    result = subprocess.run([_NODE, '-e', script, str(_PAGE)], capture_output=True, text=True, timeout=15, encoding='utf-8')
    assert result.returncode == 0, result.stdout + result.stderr


def test_collecting_keeps_polling_and_completion_releases_button():
    run_node(r'''
      execute("analysisTask='task-1';analysisGeneration=1;");
      responses.push(state('collecting'));
      await execute("pollAnalysis('task-1',wireIp,1)");
      assert.equal(element('analysisRun').disabled,true);
      assert.equal([...timers.values()][0].delay,2500);
      assert.ok(element('analysisProgress').textContent.includes('正在采集'));
      responses.push(state('completed',{report:'完成报告'}));
      await fireTimer();
      assert.equal(element('analysisRun').disabled,false);
      assert.equal(timers.size,0);
      assert.ok(element('analysisOutput').textContent.includes('完成报告'));
    ''')


def test_network_poll_failure_preserves_report_and_retries():
    run_node(r'''
      execute("analysisTask='task-1';analysisGeneration=1;");
      element('analysisOutput').textContent='已有采集进度';
      responses.push(new Error('temporary disconnect'));
      await execute("pollAnalysis('task-1',wireIp,1)");
      assert.equal(element('analysisOutput').textContent,'已有采集进度');
      assert.ok(element('analysisProgress').textContent.includes('正在重试'));
      assert.equal([...timers.values()][0].delay,5000);
      responses.push(state('running'));
      await fireTimer();
      assert.equal(execute('analysisPollErrors'),0);
      assert.equal([...timers.values()][0].delay,2500);
    ''')


def test_manual_refresh_recovers_latest_without_local_task_id():
    run_node(r'''
      execute("analysisTask='';analysisGeneration=1;");
      responses.push(state('running'),state('running'));
      element('analysisRefresh').listeners.click();
      await flush();
      assert.equal(requests.length,2);
      assert.ok(requests[0].url.endsWith('/latest?ip=10.8.8.8'));
      assert.ok(requests[1].url.endsWith('/task-1'));
      assert.equal(storage.get('pucaibotAnalysisTask:10.8.8.8'),'task-1');
      assert.equal(element('analysisRun').disabled,true);
      assert.equal(timers.size,1);
    ''')


def test_switch_machine_ignores_old_poll_result():
    run_node(r'''
      execute("analysisTask='task-1';analysisGeneration=1;");
      let resolveOld;
      responses.push(()=>new Promise(resolve=>{resolveOld=resolve;}));
      const pending=execute("pollAnalysis('task-1',wireIp,1)");
      execute("wireIp='10.8.8.9';resetAnalysisPanel();");
      resolveOld(state('completed',{report:'旧机器报告'}));
      await pending;
      assert.equal(element('analysisOutput').textContent,'正在加载监控信息…');
      assert.equal(timers.size,0);
      assert.equal(element('analysisRun').disabled,true);
    ''')


def test_late_old_poll_cannot_replace_new_completed_result():
    run_node(r'''
      execute("analysisTask='task-1';analysisGeneration=1;");
      let resolveOld;
      responses.push(()=>new Promise(resolve=>{resolveOld=resolve;}),state('completed',{report:'最新完成报告'}));
      const older=execute("pollAnalysis('task-1',wireIp,1)");
      await execute("pollAnalysis('task-1',wireIp,1)");
      assert.equal(element('analysisRun').disabled,false);
      resolveOld(state('collecting'));
      await older;
      assert.ok(element('analysisOutput').textContent.includes('最新完成报告'));
      assert.equal(element('analysisRun').disabled,false);
      assert.equal(timers.size,0);
    ''')


def test_status_request_timeout_retries_instead_of_stalling():
    run_node(r'''
      execute("analysisTask='task-1';analysisGeneration=1;");
      responses.push((_url,options)=>new Promise((_resolve,reject)=>{
        options.signal.addEventListener('abort',()=>{
          const error=new Error('aborted');error.name='AbortError';reject(error);
        });
      }));
      const pending=execute("pollAnalysis('task-1',wireIp,1)");
      assert.equal([...timers.values()][0].delay,15000);
      await fireTimer();
      await pending;
      assert.ok(element('analysisProgress').textContent.includes('15秒'));
      assert.ok(element('analysisProgress').textContent.includes('正在重试'));
      assert.equal([...timers.values()][0].delay,5000);
    ''')


def test_latest_lookup_timeout_remains_recoverable_by_refresh():
    run_node(r'''
      execute("analysisTask='';analysisGeneration=1;");
      responses.push((_url,options)=>new Promise((_resolve,reject)=>{
        options.signal.addEventListener('abort',()=>{
          const error=new Error('aborted');error.name='AbortError';reject(error);
        });
      }));
      const pending=execute("restoreLatestAnalysis(wireIp,1)");
      assert.equal([...timers.values()][0].delay,15000);
      await fireTimer();await pending;
      assert.ok(element('analysisProgress').textContent.includes('刷新任务状态'));
      assert.equal(timers.size,0);
      responses.push(state('completed'),state('completed',{report:'恢复结果'}));
      element('analysisRefresh').listeners.click();await flush();
      assert.ok(element('analysisOutput').textContent.includes('恢复结果'));
    ''')


def test_script_error_counts_explain_types_without_claiming_host_failures():
    run_node(r'''
      const steps=[];
      for(let i=0;i<2;i++)steps.push({action:'python',result:{exit_code:1,stderr:'SyntaxError: invalid syntax',not_executed:true}});
      for(let i=0;i<5;i++)steps.push({action:'python',result:{exit_code:1,stderr:'statistics.StatisticsError: mean requires at least one data point'}});
      context.checkState=state('completed',{steps});
      const message=execute('analysisStatusText(checkState)');
      assert.ok(message.includes('Python 执行 5 次'));
      assert.ok(message.includes('预检拦截 2 次'));
      assert.ok(message.includes('空样本统计5次'));
      assert.ok(message.includes('不代表主机故障次数'));
    ''')


def test_interrupted_task_can_resume_report_without_starting_new_collection():
    run_node(r'''
      execute("analysisTask='task-1';analysisGeneration=1;");
      responses.push(state('partial',{report:'已保存统计结果',resume_available:true}));
      await execute("pollAnalysis('task-1',wireIp,1)");
      assert.equal(element('analysisResume').hidden,false);
      responses.push(state('queued'),state('completed',{report:'恢复生成报告'}));
      await element('analysisResume').listeners.click();
      assert.ok(requests.some(x=>x.url.endsWith('/task-1/resume')&&x.options.method==='POST'));
      assert.ok(element('analysisOutput').textContent.includes('恢复生成报告'));
      assert.equal(element('analysisResume').hidden,true);
    ''')
