"""作者：连茂森（AI）。文件分页、自动定位与内容范围展示回归。"""
from pathlib import Path

from test_analysis_progress_ui import run_node


def test_archive_displays_content_times_and_sampling_hides_end():
    run_node(r'''
      const archived=execute("analysisFileRangeHtml({name:'archive.log.zst',range_status:'ready',sampling:false,start_time:'2026-11-01 08:00:00',end_time:'2026-11-01 09:00:00'})");
      assert.ok(archived.includes('开始：2026-11-01 08:00:00'));
      assert.ok(archived.includes('结束：2026-11-01 09:00:00'));
      const active=execute("analysisFileRangeHtml({name:'current.log',range_status:'ready',sampling:true,start_time:'2026-11-02 08:00:00',end_time:'2026-11-02 09:00:00'})");
      assert.ok(active.includes('结束：采集中'));
      assert.ok(!active.includes('2026-11-02 09:00:00'));
      assert.ok(execute("analysisFileRangeHtml({range_status:'pending'})").includes('正在识别日志内容时间'));
      assert.ok(!execute("analysisFileRangeHtml({range_status:'error',error:'<script>bad</script>'})").includes('<script>'));
    ''')


def test_metadata_poll_keeps_located_page_without_relocating():
    run_node(r'''
      execute("wireSeq=7;analysisWaiting=false;analysisHost=wireIp;");
      responses.push({current_page:3,page_size:20,total_pages:27,total_files:533,auto_files:['vmstat_20261102_010000.log'],candidate_count:6,files:[{name:'vmstat_20261102_010000.log',range_status:'pending'}],complete:false});
      await execute('loadAnalysisFileRanges(wireIp,7,0,1,true)');
      assert.ok(requests[0].url.includes('locate=1'));
      assert.ok(element('analysisPageInfo').textContent.includes('第 3 / 27 页'));
      assert.ok(element('analysisFileCount').textContent.includes('自动匹配 6 份'));
      assert.ok(element('analysisFiles').innerHTML.includes('本次自动匹配'));
      assert.ok(!element('analysisFiles').innerHTML.includes('checkbox'));
      responses.push({current_page:3,page_size:20,total_pages:27,total_files:533,auto_files:['vmstat_20261102_010000.log'],candidate_count:6,files:[{name:'vmstat_20261102_010000.log',range_status:'ready',sampling:true,start_time:'2026-11-02 08:00:00'}],complete:true});
      await fireTimer();
      assert.ok(requests[1].url.includes('page=3'));
      assert.ok(!requests[1].url.includes('locate=1'));
      assert.equal(timers.size,0);
      assert.ok(element('analysisFiles').innerHTML.includes('结束：采集中'));
    ''')


def test_true_paging_replaces_twenty_cards_instead_of_appending():
    run_node(r'''
      execute("wireSeq=7;analysisWaiting=false;analysisHost=wireIp;");
      const page1=Array.from({length:20},(_,i)=>({name:'first_'+i+'.log',range_status:'ready'}));
      const page2=Array.from({length:20},(_,i)=>({name:'second_'+i+'.log',range_status:'ready'}));
      context.page1=page1;
      execute('applyAnalysisCatalog({files:page1,current_page:1,total_pages:3,total_files:45,auto_files:[],candidate_count:0})');
      assert.equal(element('analysisPrevious').disabled,true);
      assert.equal(element('analysisNext').disabled,false);
      responses.push({files:page2,current_page:2,total_pages:3,total_files:45,auto_files:[],candidate_count:0,complete:true});
      await element('analysisNext').listeners.click();await flush();
      assert.ok(requests[0].url.includes('page=2'));
      assert.ok(!requests[0].url.includes('locate=1'));
      assert.equal((element('analysisFiles').innerHTML.match(/<article /g)||[]).length,20);
      assert.ok(!element('analysisFiles').innerHTML.includes('first_'));
      assert.ok(element('analysisFiles').innerHTML.includes('second_19.log'));
      assert.equal(element('analysisPrevious').disabled,false);
    ''')


def test_date_changes_wait_for_confirmation_before_locating():
    run_node(r'''
      execute("wireSeq=7;analysisWaiting=false;analysisHost=wireIp;");
      element('analysisFrom').value='2026-10-28T11:05:00';
      element('analysisTo').value='2026-10-28T11:15:00';
      element('analysisFrom').listeners.input();
      element('analysisTo').listeners.input();
      assert.equal(timers.size,0);
      assert.equal(requests.length,0);
      assert.equal(execute('analysisRangeDirty'),true);
      assert.ok(element('analysisTimeStatus').textContent.includes('确认时间范围'));
      element('analysisConfirmTime').listeners.click();
      assert.equal(execute('analysisRangeDirty'),false);
      assert.equal(timers.size,1);
      assert.equal([...timers.values()][0].delay,0);
      responses.push({files:[],current_page:8,total_pages:27,total_files:533,auto_files:['candidate.log.zst'],candidate_count:1,complete:true});
      await fireTimer();await flush();
      const url=requests[0].url;
      assert.ok(url.includes('locate=1'));
      assert.ok(url.includes('start_time=2026-10-28T11%3A05%3A00'));
      assert.ok(url.includes('end_time=2026-10-28T11%3A15%3A00'));
      assert.ok(element('analysisPageInfo').textContent.includes('第 8 / 27 页'));
      assert.ok(element('analysisTimeStatus').textContent.includes('已确认'));
    ''')


def test_range_poll_ignores_response_after_switching_machine():
    run_node(r'''
      execute("wireSeq=7;analysisWaiting=false;analysisHost=wireIp;");
      let finish;
      responses.push(()=>new Promise(resolve=>{finish=resolve;}));
      const pending=execute('loadAnalysisFileRanges(wireIp,7)');
      execute("wireIp='10.8.8.9';wireSeq=8;");
      element('analysisFiles').innerHTML='new host loading';
      finish({files:[{name:'old.log.zst',range_status:'ready'}],current_page:9,complete:true});
      await pending;
      assert.equal(element('analysisFiles').innerHTML,'new host loading');
      assert.equal(timers.size,0);
    ''')


def test_new_time_selection_rejects_late_old_page_result():
    run_node(r'''
      execute("wireSeq=7;analysisWaiting=false;analysisHost=wireIp;");
      let finish;
      responses.push(()=>new Promise(resolve=>{finish=resolve;}));
      const pending=execute('loadAnalysisFileRanges(wireIp,7,0,2,false)');
      element('analysisFrom').value='2026-10-28T11:05:00';element('analysisTo').value='2026-10-28T11:15:00';
      element('analysisTo').listeners.input();
      element('analysisFiles').innerHTML='new time loading';
      finish({files:[{name:'wrong.log'}],current_page:2,complete:true});
      await pending;
      assert.equal(element('analysisFiles').innerHTML,'new time loading');
      assert.equal(timers.size,0);
      assert.equal(execute('analysisRangeDirty'),true);
    ''')


def test_analysis_request_has_no_manual_file_list():
    run_node(r'''
      execute("wireSeq=7;analysisWaiting=false;analysisHost=wireIp;");
      element('analysisFrom').value='2026-10-28T11:05:00';element('analysisTo').value='2026-10-28T11:15:00';
      execute('confirmAnalysisRange(false)');
      responses.push(state('queued'),state('completed',{report:'done'}));
      await element('analysisRun').listeners.click();
      const body=JSON.parse(requests[0].options.body);
      assert.equal(body.start_time,'2026-10-28T11:05:00');
      assert.equal(body.end_time,'2026-10-28T11:15:00');
      assert.equal(body.files,undefined);
      assert.equal(body.ip,'10.8.8.8');
      assert.deepEqual(body.focus,['CPU']);
      assert.ok(element('analysisOutput').textContent.includes('done'));
    ''')


def test_chart_default_range_can_trigger_automatic_location():
    run_node(r'''
      execute("wireSeq=7;analysisWaiting=false;analysisHost=wireIp;setAnalysisRange(10,new Date('2026-10-28T11:15:00+08:00'),true)");
      assert.equal(element('analysisFrom').value,'2026-10-28T11:05:00');
      assert.equal(element('analysisTo').value,'2026-10-28T11:15:00');
      assert.equal([...timers.values()][0].delay,0);
      assert.equal(execute('analysisRangeDirty'),false);
      const chartSource=original.slice(original.indexOf('  function renderWireCharts('),original.indexOf('  async function loadWireCharts('));
      assert.ok(chartSource.includes('setAnalysisRange(10, date, true)'));
    ''')


def test_chart_hover_remains_without_raw_log_click_navigation():
    run_node(r'''
      const chartSource=original.slice(original.indexOf('  function bindChart('),original.indexOf('  function legendHtml('));
      vm.runInContext(chartSource,context);
      context.chartIndex=()=>0;
      context.canvas={};context.points=[{value:10},{value:20}];context.shown=[];context.draws=0;
      execute('bindChart(canvas,points,point=>shown.push(point.value),()=>draws++)');
      assert.equal(context.canvas.onclick,undefined);
      assert.equal(typeof context.canvas.onmousemove,'function');
      assert.deepEqual(context.shown,[20]);
      context.canvas.onmousemove({});
      assert.deepEqual(context.shown,[20,10]);
      assert.equal(context.draws,2);
    ''')


def test_manual_file_selection_and_raw_log_viewer_are_removed():
    root=Path(__file__).resolve().parents[1]
    script=(root/'web/static/puc-version.js').read_text(encoding='utf-8')
    html=(root/'web/static/puc-version.html').read_text(encoding='utf-8')
    for removed in ('loadWireText','paintWireSlice','loadWireSlice','seekWirePoint','describeTail','/wire/text','data-wire-file','wireTail','wireLines','wireNote','analysisSelected','analysisMore','analysisCommon','analysisClear','data-analysis-file'):
        assert removed not in script
    for removed in ('.wire-layout','.wire-tail','.wire-log','.wire-lines','.wire-file{','analysisCommon','analysisClear','analysisMore','选择日志'):
        assert removed not in html
    assert 'loadWireCharts' in script and 'wireCharts' in script
    assert 'analysisPrevious' in html and 'analysisNext' in html and 'analysisPageInfo' in html


def test_invalid_time_range_cannot_be_confirmed_or_analyzed():
    run_node(r'''
      execute("wireSeq=7;analysisWaiting=false;analysisHost=wireIp;analysisCatalogBusy=true;analysisCatalogPage=2;analysisCatalogPages=3;");
      const previous=execute('analysisRangeQuery()');
      element('analysisFrom').value='2026-10-28T11:05:00';element('analysisTo').value='2026-10-30T11:15:00';
      element('analysisTo').listeners.input();
      assert.equal(element('analysisConfirmTime').listeners.click(),false);
      assert.equal(timers.size,0);
      assert.equal(requests.length,0);
      assert.equal(element('analysisPrevious').disabled,true);
      assert.equal(element('analysisNext').disabled,true);
      assert.equal(execute('analysisRangeQuery()'),previous);
      assert.equal(execute('analysisRangeDirty'),true);
      assert.ok(element('analysisTimeStatus').textContent.includes('24小时'));
      await element('analysisRun').listeners.click();
      assert.equal(requests.length,0);
      assert.ok(element('analysisTimeStatus').textContent.includes('确认时间范围'));
    ''')


def test_first_catalog_does_not_overwrite_dates_entered_while_loading():
    run_node(r'''
      execute("wireSeq=7;analysisWaiting=true;analysisHost=wireIp;analysisTimeTouched=true;");
      element('analysisFrom').value='2026-10-28T11:05:00';element('analysisTo').value='2026-10-28T11:15:00';
      responses.push({id:''});
      execute('applyAnalysisCatalog({files:[],current_page:1,total_files:0,total_pages:1})');
      await flush();
      assert.equal(element('analysisFrom').value,'2026-10-28T11:05:00');
      assert.equal(element('analysisTo').value,'2026-10-28T11:15:00');
      assert.equal(execute('analysisTimeTouched'),true);
    ''')


def test_unconfirmed_draft_cannot_leak_into_paging_or_analysis_requests():
    run_node(r'''
      execute("wireSeq=7;analysisWaiting=false;analysisHost=wireIp;analysisCatalogPage=2;analysisCatalogPages=3;");
      const confirmed=execute('analysisRangeQuery()');
      element('analysisFrom').value='2026-10-28T11:05:00';
      element('analysisTo').value='2026-10-28T11:15:00';
      element('analysisFrom').listeners.input();
      element('analysisTo').listeners.input();
      assert.equal(execute('analysisRangeQuery()'),confirmed);
      assert.equal(element('analysisPrevious').disabled,true);
      assert.equal(element('analysisNext').disabled,true);
      assert.ok(element('analysisFileCount').textContent.includes('待确认'));
      await execute('loadAnalysisFileRanges(wireIp,7,0,2,false)');
      await element('analysisNext').listeners.click();
      await element('analysisPrevious').listeners.click();
      await element('analysisRun').listeners.click();
      assert.equal(requests.length,0);
      assert.equal(timers.size,0);
      assert.ok(element('analysisTimeStatus').textContent.includes('确认时间范围'));
    ''')


def test_manual_draft_does_not_interrupt_running_task_polling():
    run_node(r'''
      execute("wireSeq=7;analysisWaiting=false;analysisHost=wireIp;analysisTask='task-1';analysisGeneration=3;");
      responses.push(state('running',{stage:'正在运行Python'}));
      await execute("pollAnalysis('task-1',wireIp,3)");
      assert.equal(timers.size,1);
      element('analysisFrom').value='2026-10-28T11:05:00';
      element('analysisTo').value='2026-10-28T11:15:00';
      element('analysisTo').listeners.input();
      assert.equal(execute('analysisGeneration'),3);
      assert.equal(execute('analysisTask'),'task-1');
      assert.equal(timers.size,1);
      responses.push(state('completed',{report:'之前任务的报告'}));
      await fireTimer();
      assert.ok(element('analysisOutput').textContent.includes('之前任务的报告'));
      assert.equal(execute('analysisRangeDirty'),true);
      assert.equal(element('analysisRun').disabled,true);
      await element('analysisRun').listeners.click();
      assert.equal(requests.length,2);
      assert.ok(requests.every(item=>!item.options || item.options.method!=='POST'));
      assert.ok(element('analysisTimeStatus').textContent.includes('确认时间范围'));
    ''')


def test_shortcut_is_an_explicit_application_of_the_range():
    run_node(r'''
      execute("wireSeq=7;analysisWaiting=false;analysisHost=wireIp;");
      element('analysisFrom').value='2026-10-28T11:05:00';
      element('analysisTo').value='2026-10-28T11:15:00';
      element('analysisFrom').listeners.input();
      assert.equal(execute('analysisRangeDirty'),true);
      element('analysisPresets').listeners.click({target:{closest:()=>({dataset:{minutes:'30'}})}});
      assert.equal(execute('analysisRangeDirty'),false);
      assert.equal(execute('analysisTimeTouched'),true);
      assert.equal(new Date(element('analysisTo').value+'+08:00')-new Date(element('analysisFrom').value+'+08:00'),30*60000);
      assert.ok(element('analysisTimeStatus').textContent.includes('已确认'));
      assert.equal(timers.size,1);
      assert.equal([...timers.values()][0].delay,0);
    ''')


def test_confirm_cannot_apply_missing_or_reversed_dates():
    run_node(r'''
      execute("wireSeq=7;analysisWaiting=false;analysisHost=wireIp;");
      const original=execute('analysisRangeQuery()');
      for (const dates of [['','2026-10-28T11:15:00'],['2026-10-28T11:16:00','2026-10-28T11:15:00']]) {
        element('analysisFrom').value=dates[0];element('analysisTo').value=dates[1];
        element('analysisFrom').listeners.input();
        assert.equal(element('analysisConfirmTime').listeners.click(),false);
        await element('analysisRun').listeners.click();
        assert.equal(requests.length,0);
        assert.equal(timers.size,0);
        assert.equal(execute('analysisRangeQuery()'),original);
        assert.equal(execute('analysisRangeDirty'),true);
      }
    ''')

def test_every_log_card_has_original_file_download_without_loading_a_blob():
    run_node(r'''
      execute("analysisWaiting=false;analysisHost=wireIp;");
      context.downloadFiles=[{name:'current_20261102_090000.log',range_status:'ready',sampling:true},{name:'archive_20261101_090000.log.zst',range_status:'ready'}];
      execute('applyAnalysisCatalog({files:downloadFiles,current_page:1,total_pages:1,total_files:2,complete:true})');
      const markup=element('analysisFiles').innerHTML;
      assert.equal((markup.match(/class="analysis-file-download"/g)||[]).length,2);
      assert.ok(markup.includes('/wire/download?ip=10.8.8.8&amp;file=current_20261102_090000.log'));
      assert.ok(markup.includes('download="archive_20261101_090000.log.zst"'));
      assert.ok(!markup.includes('blob:'));
    ''')
