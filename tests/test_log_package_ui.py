"""作者：连茂森（AI）。上传日志包双视图和浏览器交互契约。"""
from pathlib import Path
import shutil
import subprocess
import pytest

ROOT=Path(__file__).resolve().parents[1]
NODE=shutil.which('node')
HARNESS=r'''
const assert=require('node:assert/strict'),vm=require('node:vm'),fs=require('node:fs');
let source=fs.readFileSync(process.argv[1],'utf8');
source=source.replace('})(window);','global.__packageTest={loadList,selectPackage,confirmRange,analyze,upload,switchView,pollAnalysis,renderMembers};})(window);');
const elements=new Map(),storage=new Map(),timers=new Map();
let timer=0,requests=[],responses=[],uploads=[],rendered=[];
function element(id){if(!elements.has(id)){const classes=new Set();elements.set(id,{id,value:'',files:[],hidden:false,disabled:false,textContent:'',innerHTML:'',listeners:{},classList:{toggle(name,value){if(value===undefined)value=!classes.has(name);value?classes.add(name):classes.delete(name);},contains:name=>classes.has(name)},setAttribute(name,value){this[name]=value;},addEventListener(name,handler){this.listeners[name]=handler;}});}return elements.get(id);}
class XHR{constructor(){this.upload={};this.status=0;}open(method,url){this.method=method;this.url=url;}send(data){this.data=data;uploads.push(this);}}
const context=vm.createContext({console,Date,Number,Set,Map,JSON,Promise,AbortController,FormData,File,Blob,XMLHttpRequest:XHR,confirm:()=>false,
 document:{getElementById:element,querySelectorAll:()=>[{value:'CPU'},{value:'内存'}]},
 sessionStorage:{getItem:key=>storage.get(key)||null,setItem:(key,value)=>storage.set(key,value),removeItem:key=>storage.delete(key)},
 setTimeout:(fn,delay)=>{const id=++timer;timers.set(id,{fn,delay});return id;},clearTimeout:id=>timers.delete(id),
 fetch:async(url,options)=>{requests.push({url,options});assert.ok(responses.length,'Unexpected request '+url);const row=responses.shift();if(row instanceof Error)throw row;const result=typeof row==='function'?await row():row;return {ok:true,status:200,json:async()=>result};},
 PucAnalysisReport:{render:(target,state)=>{rendered.push(state);target.textContent=state.report||state.stage||'';}}
});context.window=context;
vm.runInContext(source,context);
const execute=code=>vm.runInContext(code,context);
const api=context.__packageTest;
const flush=async()=>{for(let i=0;i<6;i++)await new Promise(resolve=>setImmediate(resolve));};
const file=(id,start,end)=>({id,name:'vmstat.log',member_name:'machine/vmstat.log',size:1024,start_time:start,end_time:end,range_status:'ready'});
const row=(id='pkg-a',extra={})=>({id,filename:'logs.zip',size:4096,source_host:'external-host',description:'现场采样',status:'ready',created_at:'2026-11-02T00:00:00Z',files:[file('member-a','2026-10-28 11:05:00','2026-10-28 11:15:00')],...extra});
'''


def run_node(scenario):
    if not NODE:pytest.skip('Node.js is required for upload UI checks')
    script=HARNESS+'\n(async()=>{'+scenario+'\n})().catch(e=>{console.error(e);process.exit(1);});'
    result=subprocess.run([NODE,'-e',script,str(ROOT/'web/static/package-upload.js')],capture_output=True,encoding='utf-8',errors='replace',timeout=15)
    assert result.returncode==0,result.stdout+result.stderr


def test_tabs_open_upload_without_requiring_a_registered_machine():
    run_node(r'''
      responses.push({items:[],total:0,page:1,total_pages:1});
      element('uploadedLogsTab').listeners.click();await flush();
      assert.equal(element('serverLogsView').hidden,true);assert.equal(element('uploadedLogsView').hidden,false);
      assert.equal(requests[0].url,'/api/monitor-packages?q=&page=1');
      assert.equal(storage.get('pucaibotLogView'),'uploaded');
      element('serverLogsTab').listeners.click();
      assert.equal(element('serverLogsView').hidden,false);assert.equal(element('uploadedLogsView').hidden,true);
    ''')


def test_library_paging_and_search_escape_untrusted_metadata():
    run_node(r'''
      responses.push({items:[row('pkg-a',{filename:'<img src=x onerror=alert(1)>.zip',description:'<script>bad</script>'})],total:45,page:2,total_pages:3});
      await api.loadList(2);
      const text=element('packageList').innerHTML;
      assert.ok(text.includes('&lt;img'));assert.ok(!text.includes('<script>'));
      assert.ok(text.includes('aria-label="下载原日志包"')&&text.includes('<svg'));
      assert.equal(element('packagePrevious').disabled,false);assert.equal(element('packageNext').disabled,false);
      element('packageSearch').value='外场 & 日志';
      element('packageSearch').listeners.input();
      const entry=[...timers].find(([id,value])=>value.delay===300);assert.ok(entry);
      timers.delete(entry[0]);responses.push({items:[],total:0,page:1,total_pages:1});await entry[1].fn();await flush();
      assert.ok(requests[1].url.includes('q='+encodeURIComponent('外场 & 日志')));
    ''')


def test_upload_sends_file_formdata_with_native_progress_without_blob_read():
    run_node(r'''
      const original=new File([new Uint8Array([1,2,3])],'outside.zip',{type:'application/zip'});
      original.arrayBuffer=()=>{throw new Error('Must not read entire upload into JS memory');};
      element('packageFile').files=[original];element('packageDescription').value='故障采集';element('packageSource').value='10.9.9.9';
      api.upload();assert.equal(uploads.length,1);
      const xhr=uploads[0];assert.equal(xhr.method,'POST');assert.equal(xhr.url,'/api/monitor-packages');assert.equal(xhr.withCredentials,true);
      assert.ok(xhr.data instanceof FormData);assert.equal(xhr.data.get('file').name,'outside.zip');assert.equal(xhr.data.get('source_host'),'10.9.9.9');
      xhr.upload.onprogress({lengthComputable:true,loaded:50,total:100});
      assert.equal(element('packageUploadProgress').value,50);
      assert.ok(element('packageUploadStatus').textContent.includes('50%'));
      responses.push({items:[row()],total:1,page:1,total_pages:1},row());
      xhr.status=202;xhr.responseText=JSON.stringify({id:'pkg-a',status:'processing'});xhr.onload();await flush();
      assert.equal(element('packageUpload').disabled,false);
      assert.equal(storage.get('pucaibotSelectedLogPackage'),'pkg-a');
    ''')


def test_package_selection_defaults_times_and_members_have_download_icons():
    run_node(r'''
      responses.push(row());await api.selectPackage('pkg-a');
      assert.equal(element('packageFrom').value,'2026-10-28T11:05:00');assert.equal(element('packageTo').value,'2026-10-28T11:15:00');
      assert.equal(element('packageAnalyze').disabled,false);
      assert.ok(element('packageFiles').innerHTML.includes('/pkg-a/files/member-a/download'));
      assert.ok(element('packageFiles').innerHTML.includes('<svg'));
      element('packageTo').value='2026-10-28T11:20:00';element('packageTo').listeners.input();
      assert.equal(element('packageAnalyze').disabled,true);
      await api.analyze();assert.ok(element('packageTimeStatus').textContent.includes('确认'));
      element('packageConfirmTime').listeners.click();assert.equal(element('packageAnalyze').disabled,false);
      responses.push({id:'task-a',status:'collecting'},{id:'task-a',status:'completed',report:'Rendered report',steps:[]});
      await api.analyze();
      const request=requests.find(x=>x.options.method==='POST');const body=JSON.parse(request.options.body);
      assert.equal(body.start_time,'2026-10-28T11:05:00');assert.equal(body.end_time,'2026-10-28T11:20:00');assert.deepEqual(body.focus,['CPU','内存']);
      assert.equal(rendered.length,1);assert.equal(element('packageReport').textContent,'Rendered report');
    ''')


def test_changed_package_rejects_a_late_old_analysis_response():
    run_node(r'''
      storage.set('pucaibotPackageAnalysis:pkg-a','task-a');let resolveOld;
      responses.push(row('pkg-a'),()=>new Promise(resolve=>{resolveOld=resolve;}));
      await api.selectPackage('pkg-a');await flush();
      responses.push(row('pkg-b'));await api.selectPackage('pkg-b');
      resolveOld({id:'task-a',status:'completed',report:'OLD DATA',steps:[]});await flush();
      assert.ok(!element('packageReport').textContent.includes('OLD DATA'));
      assert.equal(element('packageDetailTitle').textContent,'logs.zip');
    ''')


def test_large_or_unsupported_uploads_are_rejected_and_ranges_are_bounded():
    run_node(r'''
      element('packageFile').files=[{name:'tool.exe',size:3}];api.upload();assert.equal(uploads.length,0);
      element('packageFile').files=[{name:'logs.zip',size:513*1024*1024}];api.upload();assert.equal(uploads.length,0);
      assert.ok(context.PucPackageUpload.validateRange('2026-10-28T11:00:00','2026-10-30T11:00:00').includes('24'));
      responses.push(row('pkg-a',{files:[file('member-a','2026-10-28 11:05:00','2026-10-30 11:15:00')]}));
      await api.selectPackage('pkg-a');assert.equal(element('packageTo').value,'2026-10-28T11:15:00');
    ''')


def test_template_has_distinct_views_and_icon_only_server_download():
    html=(ROOT/'web/static/puc-version.html').read_text(encoding='utf-8')
    script=(ROOT/'web/static/puc-version.js').read_text(encoding='utf-8')
    assert 'id="serverLogsView"' in html and 'id="uploadedLogsView"' in html
    assert 'id="packageUploadForm"' in html and 'id="packageReport"' in html
    assert 'package-upload.js' in html and 'package-upload.css' in html
    assert 'aria-label="下载原日志文件"' in script
    assert '>下载</a>' not in script


def test_database_task_id_recovers_analysis_and_unstored_archive_cannot_download():
    run_node(r'''
      responses.push({items:[row('failed',{status:'failed',archive_stored:false})],total:1,page:1,total_pages:1});
      await api.loadList(1);
      assert.ok(!element('packageList').innerHTML.includes('/failed/download'));
      assert.ok(element('packageList').innerHTML.includes('aria-disabled="true"'));
      responses.push(row('pkg-a',{last_analysis_id:'database-task'}),{id:'database-task',status:'completed',report:'Recovered database report',steps:[]});
      await api.selectPackage('pkg-a');await flush();
      assert.equal(storage.get('pucaibotPackageAnalysis:pkg-a'),'database-task');
      assert.ok(requests.some(x=>x.url.endsWith('/pkg-a/analysis/database-task')));
      assert.equal(element('packageReport').textContent,'Recovered database report');
    ''')

def test_failed_stored_package_offers_retry_without_file_upload():
    run_node(r'''
      const failed=row('pkg-a',{status:'failed',archive_stored:true,error:'日志包识别失败：decoder window'});
      responses.push({items:[failed],total:1,page:1,total_pages:1});
      await api.loadList(1);
      assert.ok(element('packageList').innerHTML.includes('data-package-retry="pkg-a"'));
      assert.ok(element('packageList').innerHTML.includes('重新识别'));
      const processing=row('pkg-a',{status:'processing'});
      responses.push(processing,{items:[processing],total:1,page:1,total_pages:1},processing);
      element('packageList').listeners.click({target:{closest:selector=>selector.includes('data-package-retry')?{dataset:{packageRetry:'pkg-a'}}:null}});
      await flush();
      assert.ok(requests.some(x=>x.url.endsWith('/pkg-a/retry')&&x.options.method==='POST'));
      assert.equal(uploads.length,0);
    ''')

def test_delete_icon_requires_confirmation_and_cancel_sends_no_delete():
    run_node(r'''
      responses.push({items:[row('pkg-a')],total:1,page:1,total_pages:1});await api.loadList(1);
      assert.ok(element('packageList').innerHTML.includes('data-package-delete="pkg-a"'));
      assert.ok(element('packageList').innerHTML.includes('aria-label="删除日志包"'));
      let message='';context.confirm=text=>{message=text;return false;};
      element('packageList').listeners.click({target:{closest:selector=>selector.includes('data-package-delete')?{dataset:{packageDelete:'pkg-a',packageFilename:'logs.zip'},disabled:false}:null}});
      await flush();
      assert.ok(message.includes('logs.zip')&&message.includes('FTP'));
      assert.ok(!requests.some(x=>x.options.method==='DELETE'));
    ''')


def test_confirmed_delete_clears_selected_detail_and_refreshes_list():
    run_node(r'''
      responses.push(row('pkg-a'));await api.selectPackage('pkg-a');
      context.confirm=()=>true;
      responses.push({ok:true},{items:[],total:0,page:1,total_pages:1});
      const button={dataset:{packageDelete:'pkg-a',packageFilename:'logs.zip'},disabled:false};
      element('packageList').listeners.click({target:{closest:selector=>selector.includes('data-package-delete')?button:null}});
      await flush();
      const deletion=requests.find(x=>x.options.method==='DELETE');
      assert.ok(deletion.url.endsWith('/pkg-a'));
      assert.equal(JSON.parse(deletion.options.body).confirm_filename,'logs.zip');
      assert.equal(element('packageDetail').hidden,true);
      assert.equal(storage.get('pucaibotSelectedLogPackage'),undefined);
    ''')


def test_processing_package_delete_icon_is_disabled():
    run_node(r'''
      responses.push({items:[row('pkg-a',{status:'processing'})],total:1,page:1,total_pages:1});await api.loadList(1);
      assert.ok(/data-package-delete="pkg-a"[^>]* disabled/.test(element('packageList').innerHTML));
    ''')


def test_saved_package_analysis_resumes_same_task_without_reupload():
    run_node(r'''
      responses.push(row('pkg-a',{last_analysis_id:'task-a'}),{id:'task-a',status:'partial',resume_available:true,report:'已有结果',steps:[]});
      await api.selectPackage('pkg-a');await flush();
      assert.equal(element('packageAnalysisResume').hidden,false);
      responses.push({id:'task-a',status:'queued'},{id:'task-a',status:'completed',report:'Recovered report',steps:[]});
      await element('packageAnalysisResume').listeners.click();await flush();
      assert.ok(requests.some(x=>x.url.endsWith('/pkg-a/analysis/task-a/resume')&&x.options.method==='POST'));
      assert.equal(uploads.length,0);
      assert.equal(element('packageReport').textContent,'Recovered report');
      assert.equal(element('packageAnalysisResume').hidden,true);
    ''')
