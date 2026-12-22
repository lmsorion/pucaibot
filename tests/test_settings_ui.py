"""Configuration page loading, explicit saving, and connection tests."""
from pathlib import Path
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which('node')
HARNESS = r'''
const assert = require('node:assert/strict'), fs = require('node:fs'), vm = require('node:vm');
const html = fs.readFileSync(process.argv[2], 'utf8');
function makeElement(id='', tagName='div') {
  return {id,tagName,value:'',textContent:'',className:'',title:'',disabled:false,hidden:false,
    dataset:{},style:{},listeners:{},children:[],
    querySelector:selector=>selector==='.dot'?{className:''}:null,
    addEventListener(name,fn){(this.listeners[name] ||= []).push(fn);},
    replaceChildren(...items){this.children=items;},append(...items){this.children.push(...items);}};
}
const elements = new Map([...html.matchAll(/\bid="([^"]+)"/g)].map(match=>[match[1],makeElement(match[1])]));
const buttons = [...html.matchAll(/<button\b[^>]*data-test="([^"]+)"[^>]*>/g)].map(match=>{
  const button=makeElement();button.dataset.test=match[1];return button;
});
const documentListeners={},windowListeners={},requests=[],responses=[],timers=[];
const doc={getElementById:id=>elements.get(id)||null,createElement:tag=>makeElement('',tag),
  querySelectorAll:selector=>selector==='.btn-test'?buttons:selector==='.test-msg'?[...elements.values()].filter(el=>el.id.endsWith('TestMsg')):[],
  addEventListener:(name,fn)=>documentListeners[name]=fn};
const context=vm.createContext({document:doc,console,Date,JSON,Object,Array,String,Number,Promise,
  URL,fetch:async(url,options)=>{
    requests.push({url,options});assert.ok(responses.length,'Unexpected request '+url);
    let item=responses.shift();if(item instanceof Error)throw item;if(typeof item==='function')item=await item();
    const status=typeof item.status==='number'?item.status:200;
    const body=Object.hasOwn(item,'body')?item.body:item;
    return {ok:status>=200&&status<300,status,statusText:'Mock HTTP',json:async()=>body};
  },setTimeout:(...args)=>timers.push(args),clearTimeout:()=>{}});
context.window={location:{host:'new-site.internal:31490'},addEventListener:(name,fn)=>windowListeners[name]=fn};
vm.runInContext(fs.readFileSync(process.argv[1],'utf8'),context);
const execute=source=>vm.runInContext(source,context),element=id=>elements.get(id);
const flush=async()=>{for(let i=0;i<5;i++)await new Promise(resolve=>setImmediate(resolve));};
const config=(extra={})=>({can_edit_config:true,config_path:'/etc/legacy-aibot/config.toml',
  agent_user:{username:'admin'},llm:{endpoint:'https://model.invalid/v1',model:'actual-model',api_key_set:true,temperature:0},
  postgres:{host:'database.internal',port:5432,database:'puc',user:'reader',password_set:true,schema:'puc_aibot'},
  redis:{enabled:true,addresses:['redis.internal:6379'],password_set:true,db:0},
  ftp:{enabled:true,host:'ftp.internal',port:21,user:'bot',password_set:true,base_path:'/puc',passive:true},
  knowledge:{enabled:true,backend:'postgres',embedding_dim:1024,top_k:4},
  jenkins:{enabled:false},mcp:{enabled:true,servers:[{name:'saved-server',transport:'http',url:'http://saved-host/mcp',enabled:true}]},
  status:{llm_ok:true,postgres_ok:true,redis_ok:true,ftp_ok:true,knowledge_ok:true},...extra});
async function initialize(cfg=config()){responses.push(cfg);await execute('loadConfig()');execute('bindUi()');}
function fire(id,name='input'){for(const fn of element(id).listeners[name]||[])fn();}
function keyValues(field, values) { execute('setMcpKeyValues('+JSON.stringify(field)+','+JSON.stringify(values)+')'); }
function buildCandidate(){return JSON.parse(execute('JSON.stringify(buildMcpModalState())'));}
function queueMcpSave(mcp,extra={}) {
  const publicMcp=JSON.parse(JSON.stringify(mcp));
  publicMcp.servers.forEach(server => {for(const field of ['headers','env']) for(const key in server[field]||{}) server[field][key]='********';});
  responses.push({ok:true,save_confirmed:true,saved_at:'2026-11-03T12:12:36Z',config:config({mcp:publicMcp,config_saved_at:'2026-11-03T12:12:36Z'}),...extra});
  responses.push({ok:true,enabled:publicMcp.enabled,servers:publicMcp.servers.map(server=>({name:server.name,connected:server.enabled!==false&&publicMcp.enabled,status:server.enabled===false||!publicMcp.enabled?'disabled':'connected',tools_count:1}))});
  responses.push({ok:true,tools:[]});
}
function click(element) {for(const fn of element.listeners.click || []) fn();}
'''


def run_node(scenario):
    if not NODE:
        pytest.skip('Node.js is required for configuration page interaction checks')
    script=HARNESS+'\n(async()=>{'+scenario+'\n})().catch(error=>{console.error(error);process.exit(1);});'
    result=subprocess.run([NODE,'-e',script,str(ROOT/'web/static/settings.js'),str(ROOT/'web/static/settings.html')],
        capture_output=True,encoding='utf-8',errors='replace',timeout=15)
    assert result.returncode==0,result.stdout+result.stderr


def test_load_failure_cannot_overwrite_config_and_real_server_data_is_displayed():
    run_node(r'''
      execute('applyFieldAccess()');assert.equal(element('saveBtn').disabled,true);assert.equal(element('llmModel').disabled,true);
      responses.push({status:503,body:{detail:'configuration unavailable'}});assert.equal(await execute('loadConfig()'),false);
      assert.equal(await execute('saveConfig()'),false);assert.equal(requests.length,1);
      await initialize();assert.equal(element('llmModel').value,'actual-model');assert.equal(element('llmApiKey').value,'********');
      assert.equal(element('llmTemp').value,'0');assert.equal(element('stLlmTxt').textContent,'已配置');
      assert.equal(element('saveBtn').disabled,false);assert.equal(requests.length,2);assert.equal(timers.length,0);
    ''')


def test_edit_and_all_six_connection_tests_never_save_implicitly():
    run_node(r'''
      await initialize();element('llmModel').value='draft-model';fire('llmModel');assert.equal(requests.length,1);assert.equal(timers.length,0);
      assert.deepEqual(buttons.map(button=>button.dataset.test).sort(),['ftp','jenkins','knowledge','llm','postgres','redis']);
      for(const button of buttons){
        assert.ok(element(button.dataset.test+'TestMsg'),'missing test result message element');
        responses.push({ok:true,message:'probe completed'});for(const fn of button.listeners.click)await fn();
        assert.equal(requests.at(-1).url,'/api/test/'+button.dataset.test);
        assert.equal(element(button.dataset.test+'TestMsg').textContent,'probe completed');
      }
      assert.ok(requests.slice(1).every(req=>req.url.startsWith('/api/test/')));assert.equal(element('stLlmTxt').textContent,'已配置');
      let prevented=false;windowListeners.beforeunload({preventDefault(){prevented=true;}});assert.equal(prevented,true);assert.equal(requests.length,7);
    ''')


def test_explicit_save_preserves_masked_secrets_zero_temperature_and_mcp():
    run_node(r'''
      await initialize();fire('llmModel');responses.push({ok:true,save_confirmed:true,config:config(),restart_required:true,message:'配置已保存'});
      assert.equal(await execute('saveConfig()'),true);const request=requests[1],payload=JSON.parse(request.options.body);
      assert.equal(request.url,'/api/config');assert.equal(payload.llm.api_key,'********');assert.equal(payload.postgres.password,'********');
      assert.equal(payload.llm.temperature,0);assert.equal(payload.mcp.servers[0].name,'saved-server');assert.ok(element('banner').textContent.includes('重启后生效'));
      let prevented=false;windowListeners.beforeunload({preventDefault(){prevented=true;}});assert.equal(prevented,false);
    ''')


def test_malformed_save_response_keeps_input_and_reports_failure():
    run_node(r'''
      await initialize();element('llmModel').value='draft-not-saved';fire('llmModel');responses.push({ok:true});
      assert.equal(await execute('saveConfig()'),false);assert.equal(element('llmModel').value,'draft-not-saved');
      assert.ok(element('banner').textContent.includes('保存失败'));assert.equal(element('saveBtn').disabled,false);
    ''')


def test_edits_during_save_are_not_replaced_by_old_response():
    run_node(r'''
      await initialize();let finish;responses.push(()=>new Promise(resolve=>finish=resolve));const saving=execute('saveConfig()');await flush();
      element('llmModel').value='newer-edit';fire('llmModel');finish({ok:true,save_confirmed:true,config:config()});assert.equal(await saving,true);
      assert.equal(element('llmModel').value,'newer-edit');assert.ok(element('banner').textContent.includes('再次保存'));
    ''')


def test_managed_fields_are_excluded_and_non_admin_cannot_save_or_test():
    run_node(r'''
      await initialize(config({managed_fields:['redis','llm.model'],field_notes:{'llm.model':'部署固定模型'},runtime_notes:['仅显示运行中配置']}));
      assert.equal(element('llmModel').disabled,true);assert.equal(element('llmModel').title,'部署固定模型');
      assert.equal(element('redisAddr').disabled,true);assert.equal(execute('collect().redis'),undefined);
      assert.equal(execute('collect().llm.model'),undefined);assert.equal(element('managedFieldsHint').hidden,false);
      // Managed fields stay testable: tests use the active configuration for missing fields.
      assert.ok(buttons.every(button=>!button.disabled));
      responses.push(config({can_edit_config:false}));await execute('loadConfig()');assert.equal(element('saveBtn').disabled,true);
      assert.ok(buttons.every(button=>button.disabled));assert.equal(await execute('saveConfig()'),false);
      const before=requests.length;await execute("runTest('llm',document.querySelectorAll('.btn-test')[0])");assert.equal(requests.length,before);
    ''')


def test_mcp_is_text_only_and_configuration_never_implies_connection():
    run_node(r'''
      await initialize(config({mcp:{enabled:true,servers:[{name:'<img onerror=bad()>',enabled:true,url:'http://host/mcp'}]}}));
      assert.equal(requests.length,1);assert.equal(element('mcpList').children[0].children[1].children[0].children[0].textContent,'<img onerror=bad()>');
      assert.equal(element('stMcpTxt').textContent,'状态待获取');assert.equal(element('mcpAddBtn').disabled,false);
      assert.equal(element('mcpModalSave').disabled,false);
    ''')


def test_mcp_key_value_editor_masks_values_and_supports_add_remove_reveal():
    run_node(r'''
      await initialize(config({mcp:{enabled:true,servers:[{name:'saved-server',url:'http://host/mcp',headers:{Authorization:'********',Other:'********'},env:{TOKEN:'********'}}]}}));
      execute('openMcpModal(0)');assert.equal(element('mcpFName').readOnly,true);
      assert.equal(element('mcpHeaderRows').children.length,2);assert.equal(element('mcpEnvRows').children.length,1);
      let row=element('mcpHeaderRows').children[0];assert.equal(row.children[0].value,'Authorization');assert.equal(row.children[1].type,'password');
      responses.push({ok:true,value:'Bearer saved-synthetic-token'});click(row.children[2]);await flush();assert.equal(row.children[1].type,'text');assert.equal(row.children[1].value,'Bearer saved-synthetic-token');click(row.children[2]);assert.equal(row.children[1].type,'password');assert.equal(row.children[1].value,'********');
      click(element('mcpHeaderAdd'));assert.equal(element('mcpHeaderRows').children.length,3);
      row=element('mcpHeaderRows').children[2];row.children[0].value='X-Test';row.children[1].value='entered-value';
      assert.equal(execute("readMcpKeyValues('headers')['X-Test']"),'entered-value');click(row.children[3]);assert.equal(element('mcpHeaderRows').children.length,2);
      execute('closeMcpModal()');assert.equal(element('mcpHeaderRows').children.length,0);assert.equal(element('mcpEnvRows').children.length,0);
    ''')


def test_mcp_modal_saves_only_mcp_immediately_and_keeps_other_unsaved_inputs():
    run_node(r'''
      await initialize();element('llmModel').value='unsaved-model';fire('llmModel');execute('openMcpModal(0)');
      keyValues('headers',{Authorization:'Bearer changed-secret'});queueMcpSave(buildCandidate());
      assert.equal(await execute('saveMcpModal()'),true);const payload=JSON.parse(requests[1].options.body);
      assert.deepEqual(Object.keys(payload),['mcp']);assert.equal(payload.mcp.servers[0].headers.Authorization,'Bearer changed-secret');
      assert.equal(element('llmModel').value,'unsaved-model');assert.ok(element('banner').textContent.includes('其他设置'));
      assert.equal(element('mcpModal').style.display,'flex');assert.equal(execute("readMcpKeyValues('headers').Authorization"),'********');
      assert.ok(element('mcpModalSaveStatus').textContent.includes('保存成功'));assert.ok(element('mcpModalSaveStatus').textContent.includes('20:12:36'));
      execute('closeMcpModal()');assert.equal(element('mcpModal').style.display,'none');assert.equal(element('mcpHeaderRows').children.length,0);
      assert.equal(execute('collect().mcp.servers[0].headers.Authorization'),'********');
      assert.equal(requests.filter(req=>req.options?.method==='POST').length,1);
      assert.ok(!element('mcpActionMsg').textContent.includes('changed-secret'));
      let prevented=false;windowListeners.beforeunload({preventDefault(){prevented=true;}});assert.equal(prevented,true);
    ''')


def test_mcp_add_import_toggle_and_delete_keep_persistent_state_consistent():
    run_node(r'''
      await initialize();execute('openMcpModal()');element('mcpFName').value='new-http';element('mcpFUrl').value='http://host/mcp';
      keyValues('headers',{Authorization:'Bearer new-secret'});queueMcpSave(buildCandidate());assert.equal(await execute('saveMcpModal()'),true);
      assert.equal(execute('collect().mcp.servers.length'),2);assert.ok(!element('stMcpTxt').textContent.includes('未保存'));
      execute('openMcpImportModal()');element('mcpFJson').value=JSON.stringify({mcpServers:{'json-server':{command:'python',args:['-m','demo'],env:{API_KEY:'secret'}}}});
      queueMcpSave(buildCandidate());assert.equal(await execute('saveMcpModal()'),true);assert.equal(execute('collect().mcp.servers[2].transport'),'stdio');
      element('mcpMaster').checked=false;fire('mcpMaster','change');assert.equal(execute('collect().mcp.enabled'),false);
      execute('deleteMcpServer(1)');assert.equal(execute('collect().mcp.servers.length'),2);assert.ok(element('stMcpTxt').textContent.includes('未保存'));
      assert.equal(requests.filter(req=>req.options?.method==='POST').length,2);
    ''')


def test_mcp_invalid_json_and_rename_do_not_send_or_destroy_configuration():
    run_node(r'''
      await initialize();execute('openMcpModal(0)');execute("setMcpEditMode('json')");
      element('mcpFJson').value='{';assert.equal(await execute('saveMcpModal()'),false);assert.equal(execute('collect().mcp.servers.length'),1);
      element('mcpFJson').value=JSON.stringify({name:'renamed',url:'http://host/mcp'});assert.equal(await execute('saveMcpModal()'),false);
      assert.ok(element('mcpModalError').textContent.includes('不能改名'));assert.equal(requests.length,1);
    ''')


def test_mcp_modal_failure_preserves_credentials_and_existing_runtime_config():
    run_node(r'''
      await initialize();execute('openMcpModal(0)');keyValues('headers',{Authorization:'Bearer unsaved-secret'});
      responses.push({status:503,body:{detail:'configuration is read-only'}});assert.equal(await execute('saveMcpModal()'),false);
      assert.equal(element('mcpModal').style.display,'flex');assert.equal(execute("readMcpKeyValues('headers').Authorization"),'Bearer unsaved-secret');
      assert.ok(element('mcpModalError').textContent.includes('当前输入已保留'));assert.ok(!element('mcpModalError').textContent.includes('unsaved-secret'));
      assert.equal(execute('mcpSavedState.servers[0].headers.Authorization'),undefined);assert.equal(execute('mcpHasDraftChanges()'),false);
      assert.equal(element('mcpModalSave').disabled,false);assert.equal(element('mcpModalSave').textContent,'保存并连接');
    ''')


def test_mcp_modal_serializes_saves_and_keeps_general_edits_made_while_waiting():
    run_node(r'''
      await initialize();execute('openMcpModal(0)');let finish;
      responses.push(()=>new Promise(resolve=>finish=resolve));const saving=execute('saveMcpModal()');await flush();
      assert.equal(element('mcpModalSave').disabled,true);assert.equal(element('saveBtn').disabled,true);
      assert.equal(await execute('saveMcpModal()'),false);execute('closeMcpModal()');assert.equal(element('mcpModal').style.display,'flex');
      element('llmModel').value='newer-edit';fire('llmModel');
      responses.push({ok:true,enabled:true,servers:[]});responses.push({ok:true,tools:[]});finish({ok:true,save_confirmed:true,config:config()});
      assert.equal(await saving,true);assert.equal(element('llmModel').value,'newer-edit');assert.equal(execute('dirty'),true);
      assert.equal(requests.filter(req=>req.options?.method==='POST').length,1);
    ''')


def test_mcp_actual_status_tools_folding_and_polling_do_not_replace_unsaved_drafts():
    run_node(r'''
      await initialize();responses.push({ok:true,enabled:true,servers:[{name:'saved-server',connected:true,status:'connected',tools_count:1}]});
      responses.push({ok:true,tools:[{server:'saved-server',name:'<unsafe-tool>',description:'desc'}]});await execute('refreshMcpRuntime()');
      assert.equal(element('stMcpTxt').textContent,'已连接 1 / 1 个 Server');const detail=element('mcpList').children[1];
      assert.equal(detail.tagName,'details');assert.equal(detail.open,false);assert.equal(detail.children[0].textContent,'查看 1 个工具');
      assert.equal(detail.children[1].children[0].textContent,'<unsafe-tool>');detail.open=true;for(const fn of detail.listeners.toggle)fn();
      execute('renderMcpList()');assert.equal(element('mcpList').children[1].open,true);
      element('mcpMaster').checked=false;fire('mcpMaster','change');
      responses.push({ok:true,enabled:true,servers:[{name:'saved-server',status:'error',error:'<bad token>'}]});responses.push({ok:true,tools:[]});
      await execute('refreshMcpRuntime()');assert.equal(execute('collect().mcp.enabled'),false);assert.ok(element('stMcpTxt').textContent.includes('未保存'));
      responses.push({status:503,body:{detail:'unavailable'}});responses.push({ok:true,tools:[]});await execute('refreshMcpRuntime()');
      assert.ok(element('stMcpTxt').textContent.includes('未保存'));assert.equal(element('mcpList').children.length,1);
      assert.ok(requests.slice(1).every(req=>req.url.startsWith('/api/mcp/')));
    ''')


def test_mcp_reconnect_feedback_and_lab_selection_survive_refresh():
    run_node(r'''
      await initialize();responses.push({ok:true});responses.push({ok:true,enabled:true,servers:[{name:'saved-server',connected:true,status:'connected'}]});responses.push({ok:true,tools:[]});
      await execute("reconnectMcp('saved-server')");assert.equal(requests[1].url,'/api/mcp/reconnect');assert.ok(element('mcpActionMsg').textContent.includes('重连成功'));
      element('mcpDefaultTarget').value='10.1.1.9';fire('mcpDefaultTarget','change');responses.push({servers:[{ip:'10.1.1.10',description:'Other'}]});
      await execute('refreshMcpLabTargets()');assert.equal(element('mcpDefaultTarget').value,'10.1.1.9');assert.equal(execute('collect().mcp.default_target_host'),'10.1.1.9');
      const before=requests.length;await execute('reconnectMcp()');assert.equal(requests.length,before);assert.ok(element('mcpErrBanner').textContent.includes('先保存'));
    ''')


def test_mcp_partial_import_keeps_credentials_and_key_row_removal_is_explicit():
    run_node(r'''
      await initialize(config({mcp:{enabled:true,servers:[{name:'saved-server',url:'http://host/mcp',enabled:true,headers:{Authorization:'********',Other:'********'},env:{TOKEN:'********'}}]}}));
      execute('openMcpImportModal()');element('mcpFJson').value=JSON.stringify({mcpServers:{'saved-server':{url:'http://new-host/mcp'}}});
      let candidate=buildCandidate();assert.equal(candidate.servers[0].headers.Authorization,'********');assert.equal(candidate.servers[0].env.TOKEN,'********');
      queueMcpSave(candidate);assert.equal(await execute('saveMcpModal()'),true);
      execute('openMcpModal(0)');click(element('mcpHeaderRows').children[1].children[3]);click(element('mcpEnvRows').children[0].children[3]);
      candidate=buildCandidate();assert.deepEqual(candidate.servers[0].__remove_headers,['Other']);assert.deepEqual(candidate.servers[0].__remove_env,['TOKEN']);
      queueMcpSave(candidate);assert.equal(await execute('saveMcpModal()'),true);
      assert.equal(element('mcpModal').style.display,'flex');
      execute('closeMcpModal()');assert.equal(element('mcpFUrl').value,'');assert.equal(element('mcpHeaderRows').children.length,0);
    ''')


def test_mcp_masked_url_can_be_preserved_but_not_used_for_new_servers():
    run_node(r'''
      await initialize(config({mcp:{enabled:true,servers:[{name:'saved-server',transport:'http',enabled:true,url:'********',headers:{Authorization:'********'}}]}}));
      execute('openMcpModal(0)');queueMcpSave(buildCandidate());assert.equal(await execute('saveMcpModal()'),true);
      execute('openMcpModal()');element('mcpFName').value='masked-new';element('mcpFUrl').value='********';
      assert.equal(await execute('saveMcpModal()'),false);assert.ok(element('mcpModalError').textContent.includes('有效 MCP URL'));
      execute('openMcpModal()');element('mcpFName').value='saved-server';element('mcpFUrl').value='http://other/mcp';
      assert.equal(await execute('saveMcpModal()'),false);assert.ok(element('mcpModalError').textContent.includes('名称已存在'));
    ''')


def test_mcp_tool_list_error_does_not_discard_connection_status_and_polling_stops():
    run_node(r'''
      await initialize();responses.push({ok:true,enabled:true,servers:[{name:'saved-server',connected:true,status:'connected',tools_count:2}]});
      responses.push({status:503,body:{detail:'temporary tool error'}});await execute('refreshMcpRuntime()');
      assert.equal(element('stMcpTxt').textContent,'已连接 1 / 1 个 Server');
      assert.ok(element('mcpList').children[0].children[1].children[1].textContent.includes('2 个工具'));
      assert.ok(element('mcpRuntimeHint').textContent.includes('工具列表读取失败'));
      responses.push({ok:true,enabled:true,servers:[]});responses.push({ok:true,tools:[]});await execute('startMcpRuntime()');
      assert.equal(execute('mcpRuntimeStarted'),true);assert.equal(timers.length,1);
      windowListeners.pagehide();assert.equal(execute('mcpRuntimeStarted'),false);
    ''')


def test_mcp_duplicate_keys_missing_names_and_blank_rows_are_handled_without_requests():
    run_node(r'''
      await initialize();execute('openMcpModal(0)');keyValues('headers',{Authorization:'********'});click(element('mcpHeaderAdd'));
      assert.equal(execute("readMcpKeyValues('headers').Authorization"),'********');
      const row=element('mcpHeaderRows').children[1];row.children[0].value='authorization';row.children[1].value='Bearer different';
      assert.equal(await execute('saveMcpModal()'),false);assert.ok(element('mcpModalError').textContent.includes('重复'));
      row.children[0].value='';assert.equal(await execute('saveMcpModal()'),false);assert.ok(element('mcpModalError').textContent.includes('名称'));
      assert.equal(requests.length,1);
    ''')


def test_saved_configuration_with_runtime_auth_error_is_not_reported_as_connected():
    run_node(r'''
      await initialize();execute('openMcpModal(0)');keyValues('headers',{Authorization:'Bearer user-edited-secret'});
      responses.push({ok:true,save_confirmed:true,config:config()});responses.push({ok:true,enabled:true,servers:[{name:'saved-server',status:'error',connected:false,error:'HTTP 401: authentication failed'}]});responses.push({ok:true,tools:[]});
      assert.equal(await execute('saveMcpModal()'),true);assert.ok(element('mcpActionMsg').textContent.includes('连接失败'));
      assert.ok(element('mcpList').children[0].children[1].children[1].textContent.includes('HTTP 401'));
      assert.ok(!element('mcpActionMsg').textContent.includes('user-edited-secret'));assert.equal(element('stMcpTxt').textContent,'已连接 0 / 1 个 Server');
    ''')


def test_site_identity_displays_actual_host_and_configuration_is_independent():
    run_node(r'''
      await initialize();assert.equal(element('siteHost').textContent,'new-site.internal:31490');
      assert.ok(element('siteIdentity').title.includes('独立保存'));assert.ok(html.includes('PUC AI Bot · 微服务版'));
      assert.ok(html.includes('id="mcpModalSave">保存并连接'));
    ''')


def test_bare_user_token_is_normalized_once_and_existing_mask_is_preserved():
    run_node(r'''
      await initialize();execute('openMcpModal(0)');keyValues('headers',{Authorization:'  pucut_synthetic_user_token  ',Other:'********'});
      queueMcpSave(buildCandidate());assert.equal(await execute('saveMcpModal()'),true);
      const payload=JSON.parse(requests[1].options.body);assert.equal(payload.mcp.servers[0].headers.Authorization,'Bearer pucut_synthetic_user_token');
      assert.equal(payload.mcp.servers[0].headers.Other,'********');execute('openMcpModal(0)');
      assert.equal(execute("readMcpKeyValues('headers').Authorization"),'********');
    ''')


def test_poll_started_before_token_save_cannot_restore_stale_auth_failure():
    run_node(r'''
      await initialize();execute('openMcpModal(0)');keyValues('headers',{Authorization:'pucut_new_user_token'});
      let finishPoll;responses.push(()=>new Promise(resolve=>finishPoll=resolve));responses.push({ok:true,tools:[]});
      const polling=execute('refreshMcpRuntime()');await flush();
      responses.push({ok:true,save_confirmed:true,config:config({mcp:{enabled:true,servers:[{name:'saved-server',url:'http://saved-host/mcp',enabled:true,headers:{Authorization:'********'}}]}})});
      assert.equal(await execute('saveMcpModal()'),true);assert.ok(element('mcpActionMsg').textContent.includes('核对连接状态'));
      finishPoll({ok:true,enabled:true,servers:[{name:'saved-server',connected:false,status:'error',error:'HTTP 401 old token'}]});await polling;
      assert.equal(execute("mcpRuntime.servers['saved-server'].status"),'connecting');
      assert.ok(!element('mcpList').children[0].children[1].children[1].textContent.includes('401'));
      responses.push({ok:true,enabled:true,servers:[{name:'saved-server',connected:true,status:'connected',tools_count:3}]});responses.push({ok:true,tools:[]});
      await execute('refreshMcpRuntime()');assert.equal(element('stMcpTxt').textContent,'已连接 1 / 1 个 Server');
    ''')


def test_modal_keeps_server_save_confirmation_and_auth_failure_visible_together():
    run_node(r'''
      await initialize();execute('openMcpModal(0)');keyValues('headers',{Authorization:'Bearer synthetic'});
      responses.push({ok:true,save_confirmed:true,saved_at:'2026-11-03T12:12:36Z',config:config({mcp:{enabled:true,servers:[{name:'saved-server',transport:'http',url:'http://saved-host/mcp',enabled:true,headers:{Authorization:'********'}}]}})});
      responses.push({ok:true,enabled:true,servers:[{name:'saved-server',status:'error',connected:false,error:'HTTP 401: authentication failed'}]});responses.push({ok:true,tools:[]});
      assert.equal(await execute('saveMcpModal()'),true);
      assert.equal(element('mcpModal').style.display,'flex');
      assert.ok(element('mcpModalSaveStatus').textContent.includes('保存成功'));
      assert.ok(element('mcpModalSaveStatus').textContent.includes('20:12:36'));
      assert.ok(element('mcpModalConnectionStatus').textContent.includes('连接失败'));
      assert.ok(element('mcpModalConnectionStatus').textContent.includes('401'));
      assert.equal(element('mcpModalCancel').textContent,'完成');
      assert.ok(!element('mcpModalConnectionStatus').textContent.includes('Bearer synthetic'));
    ''')

def test_edit_after_save_changes_receipt_to_unsaved_without_hiding_previous_values():
    run_node(r'''
      await initialize();execute('openMcpModal(0)');keyValues('headers',{Authorization:'Bearer synthetic'});queueMcpSave(buildCandidate());
      await execute('saveMcpModal()');
      const input=element('mcpHeaderRows').children[0].children[1];input.value='pucut_new-synthetic';
      for (const fn of input.listeners.input||[])fn();
      assert.ok(element('mcpModalSaveStatus').textContent.includes('未保存'));
      assert.ok(element('mcpModalConnectionStatus').textContent.includes('本次修改保存后'));
    ''')

def test_reopened_modal_reads_last_saved_time_from_server_config():
    run_node(r'''
      await initialize(config({config_saved_at:'2026-11-03T12:12:36Z'}));execute('openMcpModal(0)');
      assert.ok(element('mcpModalSaveStatus').textContent.includes('服务器已保存配置'));
      assert.ok(element('mcpModalSaveStatus').textContent.includes('20:12:36'));
    ''')


def test_modal_requires_explicit_server_write_confirmation():
    run_node(r'''
      await initialize();execute('openMcpModal(0)');keyValues('headers',{Authorization:'Bearer synthetic'});
      responses.push({ok:true,config:config()});
      assert.equal(await execute('saveMcpModal()'),false);
      assert.equal(element('mcpModal').style.display,'flex');
      assert.ok(element('mcpModalSaveStatus').textContent.includes('未确认保存成功'));
      assert.ok(!element('mcpModalSaveStatus').textContent.startsWith('✓ 保存成功'));
      assert.equal(execute("readMcpKeyValues('headers').Authorization"),'Bearer synthetic');
    ''')


def test_show_reads_real_saved_value_only_on_click_and_preserves_mask_in_save_payload():
    run_node(r'''
      await initialize(config({mcp:{enabled:true,servers:[{name:'saved-server',url:'http://host/mcp',enabled:true,headers:{Authorization:'********'}}]}}));execute('openMcpModal(0)');
      assert.equal(requests.length,1);const row=element('mcpHeaderRows').children[0];
      responses.push({ok:true,value:'Bearer saved-synthetic-token'});click(row.children[2]);await flush();
      assert.equal(requests[1].url,'/api/mcp/secret/reveal');
      assert.deepEqual(JSON.parse(requests[1].options.body),{server_name:'saved-server',field:'headers',key:'Authorization'});
      assert.equal(row.children[1].type,'text');assert.equal(row.children[1].value,'Bearer saved-synthetic-token');
      assert.equal(buildCandidate().servers[0].headers.Authorization,'********');
      click(row.children[2]);assert.equal(row.children[1].value,'********');assert.equal(row.children[1].type,'password');
    ''')

def test_newly_typed_value_is_shown_without_request_and_hidden_without_losing_edit():
    run_node(r'''
      await initialize();execute('openMcpModal(0)');keyValues('headers',{Authorization:'Bearer newly-entered'});
      const row=element('mcpHeaderRows').children[0];const count=requests.length;
      click(row.children[2]);await flush();assert.equal(row.children[1].value,'Bearer newly-entered');assert.equal(row.children[1].type,'text');
      click(row.children[2]);assert.equal(row.children[1].type,'password');assert.equal(row.children[1].value,'Bearer newly-entered');assert.equal(requests.length,count);
    ''')

def test_reveal_failure_keeps_mask_and_shows_no_private_error_details():
    run_node(r'''
      await initialize(config({mcp:{enabled:true,servers:[{name:'saved-server',url:'http://host/mcp',headers:{Authorization:'********'}}]}}));execute('openMcpModal(0)');
      responses.push({status:403,body:{detail:'Bearer leaked-private-token'}});
      const row=element('mcpHeaderRows').children[0];click(row.children[2]);await flush();
      assert.equal(row.children[1].value,'********');assert.equal(row.children[1].type,'password');
      assert.ok(element('mcpModalError').textContent.includes('无法显示'));assert.ok(!element('mcpModalError').textContent.includes('leaked-private-token'));
    ''')

def test_close_while_reveal_pending_discards_response_and_clears_value():
    run_node(r'''
      await initialize(config({mcp:{enabled:true,servers:[{name:'saved-server',url:'http://host/mcp',headers:{Authorization:'********'}}]}}));execute('openMcpModal(0)');
      let finish;responses.push(()=>new Promise(resolve=>finish=resolve));const row=element('mcpHeaderRows').children[0];click(row.children[2]);await flush();
      execute('closeMcpModal()');finish({ok:true,value:'Bearer stale-private-token'});await flush();
      assert.equal(row.children[1].value,'');assert.equal(element('mcpHeaderRows').children.length,0);
    ''')

def test_reveal_does_not_overwrite_edit_made_while_request_is_pending():
    run_node(r'''
      await initialize(config({mcp:{enabled:true,servers:[{name:'saved-server',url:'http://host/mcp',headers:{Authorization:'********'}}]}}));execute('openMcpModal(0)');
      let finish;responses.push(()=>new Promise(resolve=>finish=resolve));const row=element('mcpHeaderRows').children[0];click(row.children[2]);await flush();
      row.children[1].value='new-user-edit';for(const fn of row.children[1].listeners.input||[])fn();finish({ok:true,value:'old-server-value'});await flush();
      assert.equal(row.children[1].value,'new-user-edit');assert.equal(row.children[1].type,'password');
    ''')
