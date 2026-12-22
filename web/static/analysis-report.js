/* 分析报告的安全 Markdown 展示。作者：连茂森（AI）。 */
(function (global) {
  'use strict';
  const cache = new WeakMap();
  const labels = {collecting:'日志采集中', queued:'等待分析', running:'正在分析', completed:'分析完成', partial:'部分分析完成', failed:'分析失败', interrupted:'任务已中断'};
  const escape = value => String(value || '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;').replace(/'/g,'&#39;');
  let parser = null;

  function normalizeTables(source) {
    const lines = String(source || '').replace(/\r\n?/g,'\n').split('\n');
    let fence = null;
    for (let index=0; index<lines.length; index++) {
      const code = lines[index].match(/^\s{0,3}(`{3,}|~{3,})/);
      if (code) {
        if (!fence) fence = {char:code[1][0], length:code[1].length};
        else if (code[1][0]===fence.char && code[1].length>=fence.length) fence=null;
        continue;
      }
      if (fence || !index || !lines[index-1].includes('|')) continue;
      // GFM separator rows may omit the outer pipes; leave their content intact.
      const cells = lines[index].trim().replace(/^\|/,'').replace(/\|$/,'').split('|');
      if (cells.length<2 || !cells.every(cell => /^\s*:?-{3,}:?\s*$/.test(cell))) continue;
      if (index>1 && lines[index-2].trim()) { lines.splice(index-1,0,''); index++; }
    }
    return lines.join('\n');
  }

  function markdown(text) {
    if (typeof global.marked?.Marked !== 'function' || !global.DOMPurify?.isSupported) return null;
    if (!parser) parser = new global.marked.Marked({
      gfm:true, breaks:false,
      renderer:{html:token => escape(typeof token==='string' ? token : token.text)}
    });
    const rendered = parser.parse(normalizeTables(text));
    return global.DOMPurify.sanitize(rendered, {
      ALLOWED_TAGS:['p','br','hr','h1','h2','h3','h4','h5','h6','strong','em','del','blockquote','ul','ol','li','pre','code','table','thead','tbody','tr','th','td','a'],
      ALLOWED_ATTR:['href','title','align','start'],
      ALLOW_DATA_ATTR:false, ALLOW_ARIA_ATTR:false,
      FORBID_TAGS:['style','script','svg','math','img','iframe','form','input','button','object','embed'],
      FORBID_ATTR:['style','id','name']
    });
  }

  function element(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function mount(container) {
    let view = cache.get(container);
    if (view && container.contains(view.root)) return view;
    const root = element('section','analysis-report');
    const head = element('header','analysis-report-header');
    const status = element('span','analysis-report-badge');
    const title = element('span','analysis-report-title','监控日志分析报告');
    const heading = element('div','analysis-report-heading');
    heading.append(status,title);
    const period = element('div','analysis-report-period');
    head.append(heading,period);
    const stage = element('div','analysis-report-stage');
    const notice = element('div','analysis-report-notice');
    const body = element('div','analysis-md');
    const details = element('details','analysis-report-sources');
    const summary = element('summary');
    const sources = element('div','analysis-table-scroll');
    details.append(summary,sources);
    root.append(head,stage,notice,body,details);
    container.replaceChildren(root);
    view={root,status,period,stage,notice,body,details,summary,sources,report:null,metadata:null};
    cache.set(container,view);
    return view;
  }

  function render(container,state,error) {
    const view=mount(container);
    const status=Object.prototype.hasOwnProperty.call(labels,state.status) ? state.status : 'running';
    view.status.className='analysis-report-badge is-'+status;
    view.status.textContent=labels[status];
    view.stage.textContent=state.stage || '';
    view.stage.hidden=!state.stage || state.stage===labels[status];
    view.period.textContent=state.time_range ? state.time_range.start+' — '+state.time_range.end+'（北京时间）' : '';
    view.period.hidden=!state.time_range;
    view.notice.textContent=error || '';
    view.notice.hidden=!error;
    let report=String(state.report || '');
    if (error && report.startsWith(error)) report=report.slice(String(error).length).trim();
    const markdownReady=typeof global.marked?.Marked === 'function' && !!global.DOMPurify?.isSupported;
    if (view.report!==report || (view.renderMode==='text' && markdownReady)) {
      const previousScroll=container.scrollTop;
      if (!report) {
        view.body.textContent=['collecting','queued','running'].includes(state.status) ? '报告将在分析结束后显示，当前进度见上方。' : '本次任务尚未生成分析报告。';
        view.body.className='analysis-md analysis-report-empty';
      } else {
        let html=null;
        try { html=markdown(report); } catch (_) { /* 安全降级为纯文本。 */ }
        view.renderMode=html===null ? 'text' : 'html';
        view.body.className='analysis-md'+(html===null ? ' analysis-report-fallback' : '');
        if (html===null) view.body.textContent=report;
        else {
          view.body.innerHTML=html;
          view.body.querySelectorAll('a').forEach(link => {
            const href=link.getAttribute('href') || '';
            if (!/^(https?:\/\/|mailto:|#)/i.test(href)) link.removeAttribute('href');
            else if (!href.startsWith('#')) { link.target='_blank';link.rel='noopener noreferrer'; }
          });
          view.body.querySelectorAll('table').forEach(table => {
            const wrap=element('div','analysis-table-scroll');
            table.replaceWith(wrap);wrap.append(table);
          });
        }
      }
      view.report=report;
      if (previousScroll>0) container.scrollTop=previousScroll;
    }
    const manifest=state.manifest || [],notes=state.collection_notes || [];
    const signature=JSON.stringify([manifest,notes]);
    if (view.metadata!==signature) {
      const first=view.metadata===null;
      view.summary.textContent='采集详情 · '+manifest.length+' 份日志'+(notes.length ? ' · '+notes.length+' 项提示' : '');
      const table=element('table');
      const thead=element('thead'),row=element('tr');
      ['日志文件','覆盖时间','采集情况'].forEach(text => row.append(element('th','',text)));
      thead.append(row);table.append(thead);
      const tbody=element('tbody');
      manifest.forEach(item => {
        const tr=element('tr');
        tr.append(element('td','',item.name || item.file || ''),element('td','',(item.observed_start || '未知')+' — '+(item.observed_end || '未知')),
          element('td','',item.truncated ? '历史快照已截断' : '完整采集 '+Number(item.lines || 0).toLocaleString()+' 行'));
        tbody.append(tr);
      });
      table.append(tbody);view.sources.replaceChildren(table);
      notes.forEach(note => view.sources.append(element('p','analysis-source-note',(note.name || '')+'：'+(note.message || ''))));
      view.details.hidden=!manifest.length && !notes.length;
      if (first) view.details.open=false;
      view.metadata=signature;
    }
  }
  global.PucAnalysisReport={render,markdown,normalizeTables};
})(window);
