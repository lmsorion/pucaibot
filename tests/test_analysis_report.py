"""作者：连茂森（AI）。真实浏览器验证报告Markdown、XSS过滤与增量重绘。"""
from pathlib import Path
import html
import json
import re
import shutil
import subprocess
import pytest

ROOT=Path(__file__).resolve().parents[1]


def browser():
    for command in ('chromium','chromium-browser','google-chrome'):
        if shutil.which(command):return shutil.which(command)
    for path in (Path('C:/Program Files/Google/Chrome/Application/chrome.exe'),Path('C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe')):
        if path.is_file():return str(path)
    pytest.skip('A Chromium browser is required for real-DOM report checks')


def test_report_renders_gfm_and_blocks_untrusted_markup(tmp_path):
    assets=ROOT/'web/static'
    scripts=''.join('<script src="'+(assets/name).as_uri()+'"></script>' for name in ['vendor/analysis-markdown/marked.umd.js','vendor/analysis-markdown/purify.min.js','analysis-report.js'])
    scenario=r'''
const assert=(value,message)=>{if(!value)throw new Error(message)};
const report='## 监控分析报告\n\n### 数据质量\n上文没有空行\n| 指标 | 数值 |\n--- | ---\n| **CPU** | `31.4%` |\n| 内存 | 10 GiB |\n\n- 第一项\n- 第二项\n\n> 仅代表所选窗口\n\n```python\nprint("<script>unsafe</script>")\n| x | y |\n--- | ---\n```\n\n'+
 '<img src=x onerror="window.attack=1"><svg onload="window.attack=2"></svg><script>window.attack=3</script>\n'+
 '[bad](javascript:alert(1)) [encoded](javascript&#58;alert(1)) [safe](https://example.com/report) [file](file:///etc/passwd)\n'+
 '![tracking](https://example.com/image.png)';
window.attack=0;
const container=document.getElementById('report');
const state={status:'completed',stage:'分析完成',report,time_range:{start:'2026-11-02 19:49:25',end:'2026-11-02 19:59:25'},manifest:[{name:'<img src=x onerror=alert(1)>',lines:5520,observed_start:'19:49:26',observed_end:'19:59:22'}],collection_notes:[]};
PucAnalysisReport.render(container,state,'');
const body=container.querySelector('.analysis-md');
assert(body.querySelector('h2').textContent==='监控分析报告','headings must render');
assert(body.querySelectorAll('table').length===1,'GFM table including omitted outer separator pipes');
assert(body.querySelectorAll('tbody tr').length===2,'table rows');
assert(body.querySelector('strong').textContent==='CPU','strong');
assert(body.querySelectorAll('ul li').length===2,'list');
assert(body.querySelector('blockquote'),'blockquote');
assert(body.querySelector('pre code').textContent.includes('<script>unsafe</script>'),'fenced code preserved as text');
assert(body.querySelector('pre code').textContent.includes('--- | ---'),'table normalization must not modify fenced code');
assert(!body.querySelector('img,svg,script,iframe,form,style,input,button'),'no executable or tracking elements');
assert(window.attack===0,'untrusted code did not execute');
assert(!body.querySelector('[onerror],[onload],[style],[id],[name]'),'no unsafe attributes');
assert([...body.querySelectorAll('a')].every(a=>!a.hasAttribute('href')||/^(https?:\/\/|mailto:|#)/i.test(a.getAttribute('href'))),'unsafe link protocols removed');
const safe=[...body.querySelectorAll('a')].find(a=>a.textContent==='safe');
assert(safe.target==='_blank'&&safe.rel.includes('noopener'),'safe links isolated');
assert(container.querySelector('.analysis-report-sources').open===false,'source details collapsed for finished report');
assert(container.querySelector('.analysis-report-sources td').textContent===state.manifest[0].name,'file names are plain text');
const first=body.firstChild,details=container.querySelector('details');details.open=true;
PucAnalysisReport.render(container,{...state,stage:'更新状态'},'');
assert(body.firstChild===first && details.open,'same report keeps DOM and detail state');
window.marked=null;
PucAnalysisReport.render(container,{...state,report:'## fallback <img onerror=alert(1)>'},'');
assert(body.classList.contains('analysis-report-fallback'),'missing dependency uses text fallback');
assert(!body.querySelector('h2,img')&&body.textContent.includes('<img'),'fallback cannot inject HTML');
'''
    scenario=scenario.replace('</script', '<\\/script')
    page=tmp_path/'report-test.html'
    page.write_text('<!doctype html><meta charset="UTF-8"><div id="report"></div><pre id="result"></pre>'+scripts+'<script>try{'+scenario+'document.getElementById("result").textContent=JSON.stringify({ok:true});}catch(error){document.getElementById("result").textContent=JSON.stringify({ok:false,error:error.message,stack:error.stack});}</script>',encoding='utf-8')
    command=[browser(),'--headless','--disable-gpu','--no-first-run','--no-default-browser-check','--no-sandbox','--user-data-dir='+str(tmp_path/'profile'),'--dump-dom',page.as_uri()]
    result=subprocess.run(command,capture_output=True,encoding='utf-8',errors='replace',timeout=40)
    matched=re.search(r'<pre id="result">(.*?)</pre>',result.stdout,re.S)
    assert matched,result.stderr[-1500:]
    outcome=json.loads(html.unescape(matched[1]));assert outcome.get('ok'),outcome


def test_report_dependencies_are_local_and_loaded_before_page_logic():
    page=(ROOT/'web/static/puc-version.html').read_text(encoding='utf-8')
    scripts=re.findall(r'<script src="([^"]+)',page)
    assert next(i for i,x in enumerate(scripts) if x.lstrip('/').startswith('vendor/analysis-markdown/marked.umd.js'))<next(i for i,x in enumerate(scripts) if x.lstrip('/').startswith('analysis-report.js'))
    assert next(i for i,x in enumerate(scripts) if x.lstrip('/').startswith('analysis-report.js'))<next(i for i,x in enumerate(scripts) if x.startswith('puc-version.js'))
    assert '<pre id="analysisOutput"' not in page
    versions=json.loads((ROOT/'web/static/vendor/analysis-markdown/versions.json').read_text())
    import hashlib
    for data in versions.values():
        assert hashlib.sha256((ROOT/'web/static/vendor/analysis-markdown'/data['file']).read_bytes()).hexdigest()==data['sha256']


def test_old_page_without_report_scripts_recovers_markdown_assets(tmp_path):
    assets=ROOT/'web/static'
    source=(assets/'puc-version.js').read_text(encoding='utf-8')
    start=source.index('// 作者：连茂森（AI）。兼容已打开的旧页面')
    stop=source.index('function beijingInput',start)
    loader=source[start:stop]
    result_code=r"""
(async()=>{
 try {
  if(window.PucAnalysisReport)throw new Error('Test must start without report module');
  const renderer=await ensureAnalysisReport(BASE);
  if(!renderer)throw new Error('Lazy loading did not recover the renderer');
  const container=document.getElementById('report');
  renderer.render(container,{status:'completed',stage:'done',report:'# Recovered report\n\n| Metric | Value |\n| --- | --- |\n| CPU | **25%** |',manifest:[]},'');
  if(!container.querySelector('h1')||!container.querySelector('table'))throw new Error('Markdown was not rendered after recovering scripts');
  if(!document.querySelector('link[data-analysis-report-style]'))throw new Error('Stylesheet missing');
  document.getElementById('result').textContent=JSON.stringify({ok:true});
 }catch(error){document.getElementById('result').textContent=JSON.stringify({ok:false,error:error.message});}
})();
"""
    content='<!doctype html><meta charset="UTF-8"><pre id="report"></pre><pre id="result">pending</pre><script>const BASE='+json.dumps(assets.as_uri()+'/')+';'+loader+result_code+'</script>'
    page=tmp_path/'old-page.html';page.write_text(content,encoding='utf-8')
    command=[browser(),'--headless','--disable-gpu','--no-first-run','--no-default-browser-check','--no-sandbox','--allow-file-access-from-files','--user-data-dir='+str(tmp_path/'profile'),'--virtual-time-budget=12000','--dump-dom',page.as_uri()]
    result=subprocess.run(command,capture_output=True,encoding='utf-8',errors='replace',timeout=40)
    matched=re.search(r'<pre id="result">(.*?)</pre>',result.stdout,re.S)
    assert matched,result.stderr[-1000:]
    outcome=json.loads(html.unescape(matched[1]));assert outcome.get('ok'),outcome
