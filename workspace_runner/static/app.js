const $ = (s, root = document) => root.querySelector(s);
const $$ = (s, root = document) => [...root.querySelectorAll(s)];
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const paths = {
  grid:'<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/>',
  box:'<path d="m12 3 9 5-9 5-9-5 9-5Z"/><path d="M3 8v9l9 5 9-5V8M12 13v9M7.5 5.5l9 5"/>',
  activity:'<path d="M3 12h4l3-8 4 16 3-8h4"/>',
  file:'<path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9Z"/><path d="M14 3v6h6M8 13h8M8 17h5"/>',
  folder:'<path d="M3 7V5a2 2 0 0 1 2-2h5l2 3h7a2 2 0 0 1 2 2v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7Z"/>',
  layers:'<path d="m12 3 10 5-10 5L2 8l10-5ZM2 12l10 5 10-5M2 16l10 5 10-5"/>',
  plus:'<path d="M12 5v14M5 12h14"/>',
  play:'<path d="m8 4 12 8-12 8V4Z"/>',
  refresh:'<path d="M20 7V3l-3 3a8 8 0 0 0-13 5M4 17v4l3-3a8 8 0 0 0 13-5M20 3h-4M4 21h4"/>',
  x:'<path d="m6 6 12 12M6 18 18 6"/>',
  terminal:'<path d="m5 7 5 5-5 5M13 17h6"/><rect x="2" y="3" width="20" height="18" rx="3"/>',
  check:'<path d="m5 12 4 4L19 6"/>',
  branch:'<circle cx="6" cy="5" r="2"/><circle cx="6" cy="19" r="2"/><circle cx="18" cy="6" r="2"/><path d="M6 7v10M6 14h5a7 7 0 0 0 7-6"/>',
  clock:'<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  search:'<circle cx="10" cy="10" r="6"/><path d="m15 15 6 6"/>',
  edit:'<path d="m16 3 5 5L8 21H3v-5L16 3ZM13 6l5 5"/>',
  link:'<path d="m10 13 4-4M8 15l-2 2a4 4 0 0 1-6-6l5-5a4 4 0 0 1 6 0M16 9l2-2a4 4 0 0 1 6 6l-5 5a4 4 0 0 1-6 0" transform="translate(0 -1) scale(.92)"/>',
  arrow:'<path d="M5 12h14m-5-5 5 5-5 5"/>',
  download:'<path d="M12 3v12m-5-5 5 5 5-5M5 16v4h14v-4"/>',
  shield:'<path d="m12 3 8 3v6c0 5-8 9-8 9s-8-4-8-9V6l8-3Z"/><path d="m8 12 3 3 5-6"/>',
};
const icon = name => `<svg viewBox="0 0 24 24" aria-hidden="true">${paths[name] || paths.box}</svg>`;
function hydrateIcons(root = document) { $$('[data-icon]', root).forEach(el => el.innerHTML = icon(el.dataset.icon)); }
hydrateIcons();

const states = {preparing:'准备中',running:'运行中',collecting:'回收中',ready:'待发布',validating:'检查中',publishing:'发布中',completed:'已完成',failed:'失败',conflict:'存在冲突',cancelled:'已取消',needs_recovery:'待恢复'};
const activeStates = new Set(['preparing','running','collecting','validating','publishing']);
const pageInfo = {
  overview:['WORKSPACE OVERVIEW','项目总览','从独立的工作区，到协作的项目。掌握每一次运行。','总览'],
  modules:['MODULE WORKSPACES','模块工作区','每个模块都有独立目录、公开接口和自己的执行环境。','模块工作区'],
  tasks:['AGENT RUNS','运行任务','启动、观察、检查与发布。让每一次执行都有迹可循。','运行任务'],
  logs:['RUN LOGS','运行日志','任务输出、检查结果与运行状态。','运行日志'],
  interfaces:['PUBLIC INTERFACES','公开接口','通过接口协作，让模块之间的依赖清晰可见。','公开接口'],
};
let data = null, view = 'overview', filter = 'all', search = '', preset = 'inspect';
let fetching = false, detail = null, detailFetching = false, submitting = false, creatingModule = false;
const trackedOperations = new Set();
const logPageSize = 64000;
const logs = {jobs:[],modules:[],module:'',backend:'',state:'',query:'',selectedId:null,detail:null,source:'',listLoading:false,listError:'',loading:false,error:'',autoRefresh:true,follow:true,search:'',listSequence:0,detailSequence:0};
let logQueryTimer;

async function api(path, payload) {
  const options = payload ? {method:'POST',headers:{'Content-Type':'application/json','X-Runner-Token':data?.token || ''},body:JSON.stringify(payload)} : {};
  const response = await fetch(path, options);
  const value = await response.json();
  if (!response.ok) throw new Error(value.error || `请求失败 (${response.status})`);
  return value;
}
function toast(message, error = false) {
  const el = document.createElement('div');
  el.className = `toast${error ? ' error' : ''}`;
  el.textContent = message;
  $('#toast-region').append(el);
  setTimeout(() => el.remove(), error ? 10000 : 5000);
}
function status(state) { return `<span class="status ${esc(state || 'idle')}">${esc(states[state] || '就绪')}</span>`; }
function relative(timestamp) {
  const diff = Math.max(0, Date.now()/1000 - timestamp);
  if (diff < 60) return '刚刚';
  if (diff < 3600) return `${Math.floor(diff/60)} 分钟前`;
  if (diff < 86400) return `${Math.floor(diff/3600)} 小时前`;
  return new Date(timestamp*1000).toLocaleDateString('zh-CN');
}
function duration(job) {
  const end = activeStates.has(job.state) ? Date.now()/1000 : job.updatedAt;
  const seconds = Math.max(0, Math.round(end-job.createdAt));
  return seconds < 60 ? `${seconds}s` : `${Math.floor(seconds/60)}m ${seconds%60}s`;
}
function jobTitle(job) {
  if (job.action === 'create-module' || job.backend === 'project-admin') return '建立模块';
  if (['codex-local','claude-volume'].includes(job.backend)) return (job.backend === 'codex-local' ? 'Codex · ' : 'Claude · ') + (job.prompt?.slice(0,22) || '模块任务') + (job.prompt?.length>22?'…':'');
  const command = job.command || [];
  const source = command.join(' ');
  if (source.includes('identityCount')) return '消费公开产物';
  if (source.includes('catalog.json') && source.includes('write_text')) return '更新模块产物';
  if (source.includes('WORKSPACE_READY')) return '检查工作区';
  return command[0] ? `运行 ${command[0]}` : '模块任务';
}
function moduleStatus(module) {
  const job = data.jobs.find(j => j.module === module.name && (activeStates.has(j.state) || j.state === 'ready' || j.state === 'needs_recovery'));
  if (job) return job.state;
  if (data.operations.some(o => o.module === module.name && o.state === 'running')) return 'preparing';
  return 'idle';
}
function renderModule(module, index) {
  return `<article class="module-card"><div class="module-card-top"><span class="module-icon ${index%2 ? 'mint' : ''}">${icon('box')}</span><div><h3>${esc(module.name)}</h3><p>/${esc(module.name)} · 独立工作区</p></div>${status(moduleStatus(module))}</div><div class="module-meta"><span>${icon('file')}${module.files.length} 个文件</span><span>${icon('layers')}v${esc(module.version)}</span><span>${icon('link')}${Object.keys(module.artifacts).length} 个公开产物</span></div><div class="module-divider"></div><div class="module-bottom"><div class="dependency-chips">依赖 ${module.dependencies.length ? module.dependencies.map(dep=>`<span class="chip">${esc(dep)}</span>`).join('') : '<span class="chip">独立模块</span>'}</div><div class="module-actions"><button class="button quiet" data-module="${esc(module.name)}">查看${icon('arrow')}</button><button class="icon-button" data-launch="${esc(module.name)}" aria-label="启动 ${esc(module.name)}">${icon('play')}</button></div></div></article>`;
}
function taskTable(jobs, title, all = false) {
  return `<section class="panel task-panel"><div class="table-toolbar"><h2>${title}<span class="count">${jobs.length} 次运行</span></h2>${all ? `<label class="search-box">${icon('search')}<input id="task-search" aria-label="搜索任务" placeholder="搜索模块或任务编号" value="${esc(search)}"></label>` : `<button class="button quiet" data-view="tasks">全部任务 ${icon('arrow')}</button>`}</div><div class="table-wrap"><table><thead><tr><th>任务</th><th>工作区</th><th>状态</th><th>耗时</th><th>启动时间</th><th></th></tr></thead><tbody>${jobs.map(job=>`<tr data-job="${esc(job.id)}" tabindex="0" role="button" aria-label="查看任务 ${esc(job.id.slice(0,8))}"><td><span class="task-title">${icon('terminal')}${esc(jobTitle(job))}</span><div class="task-id">${esc(job.id.slice(0,8))}</div></td><td><span class="table-module">${esc(job.module)}</span></td><td>${status(job.state)}</td><td>${duration(job)}</td><td>${relative(job.createdAt)}</td><td class="table-arrow">↗</td></tr>`).join('')}</tbody></table>${jobs.length ? '' : `<div class="empty-state">${icon('terminal')}还没有符合条件的任务<br>点击右上角「启动 Agent」开始一次运行。</div>`}</div></section>`;
}
function overview() {
  const running = data.jobs.filter(j=>activeStates.has(j.state)).length;
  const ready = data.jobs.filter(j=>j.state === 'ready').length;
  const done = data.jobs.filter(j=>j.state === 'completed').length;
  const stats = [ ['模块工作区',data.modules.length,'box','彼此独立，按接口协作'],['正在运行',running,'activity',running ? 'Agent 正在执行任务' : '所有工作区当前空闲'],['等待发布',ready,'branch',ready ? '候选改动等待发布' : '没有待处理的候选改动'],['已完成任务',done,'check','检查完成，产物已回归项目'] ];
  return `<div class="stats">${stats.map(([label,value,ico,help])=>`<article class="stat"><div class="stat-top">${label}${icon(ico)}</div><div class="stat-value">${value.toString().padStart(2,'0')}</div><div class="stat-bottom"><span class="accent">${label==='已完成任务'?'↗':''}</span>${help}</div></article>`).join('')}</div>
  <div class="layout-grid"><section class="panel"><div class="panel-heading"><div><h2>工作区结构</h2><p>一个项目，多个独立运行的模块</p></div><span class="panel-caption">${data.modules.length} MODULES</span></div><div class="graph"><div class="graph-root">${icon('folder')}<strong>${esc(data.project)}</strong></div><div class="graph-trunk"></div><div class="graph-scroll" tabindex="0" aria-label="模块结构，可横向滚动"><div class="graph-branches">${data.modules.map(m=>`<button class="graph-node" data-module="${esc(m.name)}"><span class="node-title">${icon('box')}${esc(m.name)}</span><small>工作区 + 公开接口</small></button>`).join('')}</div></div></div><div class="graph-legend"><span><i class="legend-dot"></i>模块工作区</span><span><i class="legend-line"></i>项目归属</span><span>内部文件独立隔离</span></div></section>
  <section class="panel runtime-panel"><div class="panel-heading"><h2>运行环境</h2><span class="panel-caption">LOCAL ENGINE</span></div><div class="runtime-body"><div class="runtime-title"><span class="runtime-icon">${icon('layers')}</span><div><strong>独立分区</strong><small>受限账户 · 按任务领取</small></div><span class="outline-tag">本地</span></div><div class="runtime-row"><span>当前分支</span><strong>${esc(data.branch)} <span class="panel-caption">/ ${esc(data.head.slice(0,7))}</span></strong></div><div class="runtime-row"><span>执行方式</span><strong>命令适配器</strong></div><div class="runtime-bottom">${icon('shield')} 公开指南只读 · 本模块副本可写</div></div></section></div>
  <div class="section-heading"><h2>模块工作区 <span>各自工作，一起交付</span></h2><button class="button quiet" data-view="modules">查看全部 ${icon('arrow')}</button></div><div class="module-grid">${data.modules.map(renderModule).join('')}</div>${taskTable(data.jobs.slice(0,5),'最近运行')}`;
}
function logBackend(value) { return value === 'claude-volume' ? 'Claude Code' : value === 'codex-local' ? '本机 Codex' : value === 'project-admin' ? '项目管理' : value === 'volume' ? '命令' : value; }
function logBytes(value) {
  if (value < 1024) return `${value} B`;
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KB`;
  return `${(value / (1024 * 1024)).toFixed(1)} MB`;
}
function logsPage() {
  return `<section id="logs-page" class="logs-page"><div class="logs-filters"><label>工作区<select id="logs-module" aria-label="按模块筛选日志"><option value="">全部模块</option></select></label><label>执行器<select id="logs-backend" aria-label="按执行器筛选日志"><option value="">全部执行器</option><option value="volume">命令</option><option value="claude-volume">Claude Code</option><option value="codex-local">本机 Codex</option><option value="project-admin">项目管理</option></select></label><label>任务状态<select id="logs-state" aria-label="按状态筛选日志"><option value="">全部状态</option>${Object.entries(states).map(([key,label])=>`<option value="${esc(key)}">${esc(label)}</option>`).join('')}</select></label><label class="logs-query-label">任务关键词<div class="log-search-field">${icon('search')}<input id="logs-query" aria-label="搜索日志任务" placeholder="模块、任务编号或任务内容" value="${esc(logs.query)}"></div></label></div><div class="logs-layout"><aside class="logs-task-list"><div class="logs-list-heading"><h2>任务日志 <span id="logs-count">0</span></h2><span id="logs-list-loading" class="spinner" hidden></span><button class="icon-button" id="logs-list-refresh" title="刷新任务列表" aria-label="刷新任务列表">${icon('refresh')}</button></div><div id="logs-list-error" class="log-list-error" role="alert" hidden></div><div id="logs-jobs" class="logs-jobs"></div></aside><section id="log-viewer" class="log-viewer" aria-label="日志查看器"><div class="log-viewer-heading"><div><h2 id="log-task-title">选择任务日志</h2><div id="log-task-meta" class="log-task-meta"></div></div><button class="icon-button" id="log-job-detail" title="查看任务详情" aria-label="查看任务详情" disabled>${icon('arrow')}</button></div><code id="log-save-path" class="log-save-path" hidden></code><div id="log-source-tabs" class="log-source-tabs" role="tablist" aria-label="日志来源"></div><div class="log-tools"><label class="log-search-field log-content-search">${icon('search')}<input id="log-search" aria-label="搜索当前页日志内容" placeholder="搜索当前页" value="${esc(logs.search)}"><span id="log-search-count"></span></label><div class="log-tool-actions"><label class="log-checkbox"><input type="checkbox" id="log-auto-refresh" ${logs.autoRefresh?'checked':''}>自动刷新</label><label class="log-checkbox"><input type="checkbox" id="log-follow" ${logs.follow?'checked':''}>跟随末尾</label><button class="icon-button" id="log-refresh" title="刷新当前日志" aria-label="刷新当前日志" disabled>${icon('refresh')}</button><a class="icon-button" id="log-download" title="下载完整日志" aria-label="下载完整日志" aria-disabled="true">${icon('download')}</a></div></div><div id="log-error" class="log-inline-error" role="alert" hidden></div><div class="log-content-wrap"><div id="log-loading" class="log-loading" hidden><span class="spinner"></span>读取中</div><div id="log-empty" class="log-empty">${icon('terminal')}选择一个任务查看保存的日志。</div><pre id="log-content" class="log-content" tabindex="0" aria-label="日志内容" hidden></pre></div><div class="log-pagination"><span id="log-page-range">暂无日志</span><span id="log-format" class="log-format" hidden></span><div><button class="icon-button log-back-arrow" id="log-start" title="跳到开头" aria-label="跳到开头" disabled>${icon('arrow')}</button><button class="icon-button log-back-arrow" id="log-prev" title="上一页" aria-label="上一页" disabled>${icon('arrow')}</button><button class="icon-button" id="log-next" title="下一页" aria-label="下一页" disabled>${icon('arrow')}</button><button class="icon-button" id="log-tail" title="跳到末尾" aria-label="跳到末尾" disabled>${icon('arrow')}</button></div></div></section></div></section>`;
}
function renderLogList() {
  if (!$('#logs-page')) return;
  const moduleNames = logs.modules.length ? logs.modules : (data?.modules || []).map(module=>module.name);
  const moduleSelect = $('#logs-module');
  const desiredOptions = `<option value="">全部模块</option>${moduleNames.map(name=>`<option value="${esc(name)}">${esc(name)}</option>`).join('')}`;
  if (moduleSelect.innerHTML !== desiredOptions) moduleSelect.innerHTML = desiredOptions;
  moduleSelect.value = logs.module; $('#logs-backend').value = logs.backend; $('#logs-state').value = logs.state;
  $('#logs-count').textContent = logs.jobs.length;
  $('#logs-list-loading').hidden = !logs.listLoading;
  $('#logs-list-error').textContent = logs.listError; $('#logs-list-error').hidden = !logs.listError;
  $('#logs-jobs').innerHTML = logs.jobs.length ? logs.jobs.map(job=>`<button class="logs-job ${logs.selectedId===job.id?'selected':''}" data-log-job="${esc(job.id)}" aria-pressed="${logs.selectedId===job.id}"><div class="logs-job-top"><strong>${esc(job.module)}</strong>${status(job.state)}</div><div class="logs-job-title">${esc(jobTitle(job))}</div><div class="logs-job-meta"><code>${esc(job.id.slice(0,10))}</code><span>${esc(logBackend(job.backend))}</span><span>${logBytes(job.logBytes || 0)}</span></div><small>${relative(job.createdAt)}</small></button>`).join('') : `<div class="log-list-empty">${logs.listLoading?'正在读取任务…':logs.listError?'任务列表暂不可用':'没有符合条件的任务'}</div>`;
}
function renderLogContent() {
  if (!$('#logs-page')) return;
  const job = logs.jobs.find(item=>item.id===logs.selectedId) || logs.detail?.job;
  const value = logs.detail;
  $('#log-task-title').textContent = job ? `${job.module} · ${jobTitle(job)}` : '选择任务日志';
  $('#log-task-meta').innerHTML = job ? `${status(job.state)}<span>${esc(logBackend(job.backend))}</span><code>${esc(job.id.slice(0,12))}</code>` : '';
  $('#log-save-path').textContent = job ? `.git/module-runner/jobs/${job.id}` : '';
  $('#log-save-path').hidden = !job;
  $('#log-job-detail').disabled = !job;
  $('#log-loading').hidden = !logs.loading;
  $('#log-error').textContent = logs.error; $('#log-error').hidden = !logs.error;
  const sources = value?.sources || job?.logFiles || [];
  $('#log-source-tabs').innerHTML = sources.map(source=>`<button class="log-source-tab ${source.name===logs.source?'selected':''}" data-log-source="${esc(source.name)}" role="tab" aria-selected="${source.name===logs.source}">${esc(source.name)}<small>${logBytes(source.bytes)}</small></button>`).join('');
  $('#log-auto-refresh').checked = logs.autoRefresh; $('#log-follow').checked = logs.follow;
  $('#log-refresh').disabled = !job || logs.loading;
  $('#log-search').disabled = !value;
  const download = $('#log-download');
  download.setAttribute('aria-disabled', String(!value?.source));
  if (value?.source) download.href = `/api/log-download?${new URLSearchParams({id:logs.selectedId,source:value.source})}`;
  else download.removeAttribute('href');
  const content = $('#log-content');
  const oldScroll = content.scrollTop;
  const text = value?.content || '';
  const needle = logs.search.toLowerCase();
  let markup = '', position = 0, matches = 0;
  if (needle) {
    const lower = text.toLowerCase();
    let found;
    while ((found=lower.indexOf(needle,position)) !== -1) {
      matches++;
      if (matches<=1000) markup += esc(text.slice(position,found)) + `<mark>${esc(text.slice(found,found+needle.length))}</mark>`;
      else markup += esc(text.slice(position,found+needle.length));
      position = found + needle.length;
    }
  }
  markup += esc(text.slice(position));
  content.innerHTML = markup;
  content.hidden = !text;
  $('#log-empty').hidden = Boolean(text);
  $('#log-empty').innerHTML = `${icon('terminal')}${!job?'选择一个任务查看保存的日志。':logs.loading&&!value?'正在读取日志…':logs.error&&!value?'当前日志暂不可用。':sources.length?'此日志尚无输出。':'此任务尚无保存的日志。'}`;
  $('#log-search-count').textContent = needle ? `${matches} 处` : '';
  $('#log-page-range').textContent = value ? `${value.offset.toLocaleString()} - ${value.nextOffset.toLocaleString()} / ${value.totalBytes.toLocaleString()} B` : '暂无日志';
  $('#log-format').textContent = value?.format === 'jsonl' ? 'JSONL' : 'TEXT'; $('#log-format').hidden = !value;
  $('#log-prev').disabled = !value || logs.loading || value.offset === 0;
  $('#log-start').disabled = !value || logs.loading || value.offset === 0;
  $('#log-next').disabled = !value || logs.loading || !value.hasMore;
  $('#log-tail').disabled = !value || logs.loading || (logs.follow && !value.hasMore);
  content.scrollTop = logs.follow && !logs.search ? content.scrollHeight : oldScroll;
}
async function refreshLogList() {
  const sequence = ++logs.listSequence;
  logs.listLoading = true; logs.listError = ''; renderLogList();
  try {
    const result = await api(`/api/logs?${new URLSearchParams({module:logs.module,backend:logs.backend,state:logs.state,q:logs.query})}`);
    if (sequence !== logs.listSequence) return false;
    logs.jobs = result.jobs; logs.modules = result.modules;
    if (!logs.jobs.some(job=>job.id===logs.selectedId)) {
      logs.selectedId = logs.jobs[0]?.id || null; logs.detail = null; logs.source = ''; logs.error = ''; logs.loading=false; logs.detailSequence++;
    }
    return true;
  } catch (error) {
    if (sequence === logs.listSequence) logs.listError = error.message;
    return false;
  } finally {
    if (sequence === logs.listSequence) { logs.listLoading=false; renderLogList(); renderLogContent(); }
  }
}
async function loadLogPage({offset=0,tail=false,quiet=false}={}) {
  if (!logs.selectedId) return;
  const sequence = ++logs.detailSequence;
  const id = logs.selectedId, source = logs.source;
  logs.loading = true; logs.error = '';
  if (!quiet) renderLogContent();
  const query = new URLSearchParams({id,limit:String(logPageSize)});
  if (source) query.set('source',source);
  if (tail) query.set('tail','1'); else query.set('offset',String(offset));
  try {
    const result = await api(`/api/log?${query}`);
    if (sequence !== logs.detailSequence || id!==logs.selectedId) return;
    logs.detail = result; logs.source = result.source || '';
  } catch (error) { if (sequence === logs.detailSequence) logs.error=error.message; }
  finally { if (sequence === logs.detailSequence) { logs.loading=false; renderLogContent(); } }
}
async function refreshLogsPage() {
  const ready = await refreshLogList();
  if (ready && logs.selectedId && !logs.loading) await loadLogPage({offset:logs.detail?.offset||0,tail:logs.follow,quiet:Boolean(logs.detail)});
}
function selectLogJob(id) {
  logs.selectedId=id; logs.detail=null; logs.source=''; logs.error=''; logs.search=''; logs.follow=true;
  if ($('#log-search')) $('#log-search').value='';
  renderLogList(); renderLogContent(); loadLogPage({tail:true});
}
function openLogs(id) {
  $('#detail-dialog').close(); detail=null;
  const mounted = Boolean($('#logs-page'));
  logs.module=''; logs.backend=''; logs.state=''; logs.query=''; logs.detail=null; logs.source=''; logs.follow=true; logs.search='';
  logs.selectedId=id;
  navigate('logs');
  if ($('#logs-query')) $('#logs-query').value='';
  renderLogList(); renderLogContent(); if (mounted) refreshLogsPage();
}
function render() {
  if (!data) return;
  const info = pageInfo[view];
  $('#page-eyebrow').textContent = info[0]; $('#page-title').textContent = info[1];
  $('#page-description').textContent = info[2]; $('#breadcrumb-page').textContent = info[3];
  $$('.nav-item').forEach(el=>el.classList.toggle('active',el.dataset.view===view));
  if (view === 'logs') {
    if (!$('#logs-page')) {
      $('#view-content').innerHTML = logsPage();
      renderLogList(); renderLogContent(); refreshLogsPage();
    }
    return;
  }
  const focused = document.activeElement?.id === 'task-search';
  const cursor = focused ? document.activeElement.selectionStart : 0;
  let content;
  if (view === 'overview') content = overview();
  else if (view === 'modules') content = `<div class="section-heading"><h2>${data.modules.length} 个模块 <span>点击模块查看文件与接口</span></h2><span class="panel-caption">${esc(data.branch)} · ${esc(data.head.slice(0,7))}</span></div><div class="module-grid">${data.modules.map(renderModule).join('')}</div>`;
  else if (view === 'tasks') {
    const filters = [['all','全部任务'],['running','正在运行'],['ready','待发布'],['completed','已完成'],['failed','异常']];
    const jobs = data.jobs.filter(j=>(filter==='all'||(filter==='running'?activeStates.has(j.state):filter==='failed'?['failed','conflict','needs_recovery'].includes(j.state):j.state===filter)) && `${j.module} ${j.id} ${jobTitle(j)}`.toLowerCase().includes(search.toLowerCase()));
    content = `<div class="filter-row">${filters.map(([id,label])=>`<button class="filter-button ${filter===id?'active':''}" data-filter="${id}">${label}</button>`).join('')}</div>${taskTable(jobs,'任务记录',true)}`;
  } else content = `<div class="interface-list">${data.modules.map((m,i)=>`<section class="panel interface-card"><div class="module-card-top"><span class="module-icon ${i%2?'mint':''}">${icon('file')}</span><div><h3>${esc(m.name)}.inquiry.md</h3><p>公开接口 · v${esc(m.version)}</p></div></div>${Object.entries(m.artifacts).map(([key,path])=>`<div class="artifact-row"><span>${icon('link')} ${esc(key)}</span><code>${esc(path)}</code></div>`).join('')}<button class="button secondary" data-guide="${esc(m.name)}">阅读调用指南 ${icon('arrow')}</button></section>`).join('')}</div>`;
  $('#view-content').innerHTML = content;
  if (view === 'overview' && data.executors?.codex?.available) {
    $('.runtime-bottom').insertAdjacentHTML('beforebegin', `<div class="runtime-row"><span>本机 Codex</span><strong>${esc(data.executors.codex.version)}</strong></div>`);
  }
  if (focused) { const input = $('#task-search'); input?.focus(); input?.setSelectionRange(cursor,cursor); }
}
function navigate(next) { if (!pageInfo[next]) return; view = next; location.hash = next; render(); }
async function refresh() {
  if (fetching) return;
  fetching = true;
  try {
    data = await api('/api/overview');
    $('#sidebar-project').textContent = data.project; $('#top-project').textContent = data.project;
    $('#module-count').textContent = data.modules.length;
    $('#running-count').textContent = data.jobs.filter(j=>activeStates.has(j.state)).length;
    $('#connection-label').textContent = '本地运行器已连接'; $('#connection-dot').classList.add('connected');
    $('#last-refresh').textContent = `最后同步 ${new Date().toLocaleTimeString('zh-CN',{hour12:false})}`;
    $('#loading').hidden = true; $('#view-content').hidden = false; $('#error-banner').hidden = true;
    for (const operation of data.operations) {
      if (trackedOperations.has(operation.id) && operation.state !== 'running') {
        trackedOperations.delete(operation.id);
        if (operation.state === 'failed') toast(operation.error,true);
        else toast(`${operation.module} · ${operation.action === 'create-module' ? '模块已建立，可以启动 Agent' : operation.action === 'run' ? '任务执行结束' : '操作已完成'}`);
      }
    }
    render();
  } catch (error) {
    $('#connection-label').textContent = '连接已断开'; $('#connection-dot').classList.remove('connected');
    $('#error-banner').textContent = `无法连接本地运行器：${error.message}`; $('#error-banner').hidden = false;
    $('#loading').hidden = true;
  } finally { fetching = false; }
}
function makeCommand(module) {
  if (preset === 'inspect') return ['python','-u','-c',`import os, time; from pathlib import Path; print('WORKSPACE_READY', flush=True); print('工作目录:', Path.cwd(), flush=True); time.sleep(1); print('模块文件:', ', '.join(sorted(p.name for p in Path('.').iterdir())), flush=True); print('公开指南:', ', '.join(p.name for p in Path('..').glob('*.inquiry.md')), flush=True); time.sleep(1); print('执行身份:', os.environ.get('USERNAME'), flush=True); print('工作区检查完成。', flush=True)`];
  if (preset === 'update') return ['python','-u','-c',`import json, time; from pathlib import Path; p=Path('catalog.json'); value=json.loads(p.read_text()); print('正在更新 ${module} 的产物…', flush=True); value['items'].append({'id': 'ui-'+str(int(time.time())), 'source': 'dashboard'}); p.write_text(json.dumps(value, indent=2)); print('已保存 catalog.json，共', len(value['items']), '条记录。', flush=True)`];
  return ['python','-u','-c',"print('Replace this command with your installed agent executable')"];
}
function updateCommand() { $('#launch-command').value = JSON.stringify(makeCommand($('#launch-module').value),null,2); }
function updateExecutor() {
  const backend = $('#launch-executor').value, local = backend !== 'volume', claude = backend === 'claude-volume';
  $('#codex-fields').hidden = !local; $('#command-fields').hidden = local;
  $('#launch-prompt').required = local; $('#launch-command').required = !local;
  $('#launch-timeout').value = claude ? 900 : local ? 600 : 120;
  const capability = data?.executors?.codex;
  $('#executor-status').textContent = claude ? '领取空闲分区，任务结束后自动清空' : local ? (capability?.available ? `${capability.version} · ${capability.authStatus}` : capability?.error || '未找到本机 Codex CLI') : '领取空闲分区执行命令，结束后自动清空';
  $('#executor-boundary').textContent = claude ? '独立分区 · 受限账户' : local ? '模块副本 · Codex 原生执行' : '独立分区 · 受限账户';
  $('#agent-help').textContent = claude ? '以受限 Windows 账户运行，无法打开已锁定的分区；网络和未锁定的分区仍可访问。' : '本机模式使用 Codex 写入沙箱；文件读取隔离弱于独立分区。模型连接沿用本机配置。';
}
function openLaunch(module) {
  if (!data) { toast('请等待项目加载',true); return; }
  $('#launch-module').innerHTML = data.modules.map(m=>`<option value="${esc(m.name)}">${esc(m.name)} · /${esc(m.name)}</option>`).join('');
  if (module) $('#launch-module').value = module;
  preset = 'inspect'; $$('.preset').forEach(el=>el.classList.toggle('selected',el.dataset.preset===preset));
  $('#launch-error').hidden = true; $('#launch-input').value = ''; $('#launch-publish').checked = false;
  $('#launch-executor').value = 'claude-volume';
  $('#launch-prompt').value = ''; $('#launch-model').value = '';
  updateExecutor();
  updateCommand(); $('#launch-dialog').showModal();
}
async function submitAction(payload) {
  const value = await api('/api/actions',payload);
  trackedOperations.add(value.operationId);
  return value;
}
function updateModulePaths() {
  const name = $('#create-module-name').value.trim() || 'payment';
  $('#create-module-path').textContent = `/${name}/`;
  $('#create-module-guide').textContent = `${name}.inquiry.md`;
}
function openCreateModule() {
  if (!data) { toast('请等待项目加载',true); return; }
  if (creatingModule) return;
  $('#create-module-form').reset();
  $('#create-module-error').hidden = true;
  $('#create-module-readable').innerHTML = data.modules.length ? data.modules.map(module => `<label class="module-access-option"><input type="checkbox" value="${esc(module.name)}" checked><span>${icon('box')}<strong>${esc(module.name)}</strong></span></label>`).join('') : '<p class="help">项目暂无其他模块，可以先建立一个独立模块。</p>';
  updateModulePaths();
  $('#create-module-dialog').showModal();
  $('#create-module-name').focus();
}
$('#create-module-name').addEventListener('input',updateModulePaths);
$('#create-module-form').addEventListener('submit', async event => {
  event.preventDefault(); if (creatingModule) return;
  $('#create-module-error').hidden = true;
  try {
    const name = $('#create-module-name').value.trim();
    if (!/^[a-z][a-zA-Z0-9]{0,63}$/.test(name)) throw new Error('模块名称应以小写字母开头，仅包含字母和数字，最多 64 个字符。');
    if (data.modules.some(module => module.name.toLowerCase() === name.toLowerCase())) throw new Error('该模块名称已存在，请使用其他名称。');
    if (data.operations.some(operation => operation.action === 'create-module' && operation.state === 'running' && operation.module.toLowerCase() === name.toLowerCase())) throw new Error('该模块正在建立中，请等待完成。');
    creatingModule = true; $('#create-module-submit').disabled = true;
    $('#create-module-submit').innerHTML = '<span class="spinner"></span>正在提交';
    await submitAction({action:'create-module',module:name,description:$('#create-module-description').value.trim(),readableModules:$$('#create-module-readable input:checked').map(input=>input.value),exposeToAll:$('#create-module-expose').checked});
    $('#create-module-dialog').close(); navigate('modules');
    toast(`${name} · 已提交建立请求，模块列表将自动更新。`); await refresh();
  } catch (error) { $('#create-module-error').textContent = error.message; $('#create-module-error').hidden = false; }
  finally { creatingModule = false; $('#create-module-submit').disabled = false; $('#create-module-submit').innerHTML = `${icon('plus')}建立模块`; }
});
$('#launch-form').addEventListener('submit', async event=>{
  event.preventDefault(); if (submitting) return;
  $('#launch-error').hidden = true;
  try {
    const backend = $('#launch-executor').value;
    let command;
    if (backend === 'volume') {
      command = JSON.parse($('#launch-command').value);
      if (!Array.isArray(command) || !command.length || command.some(x=>typeof x !== 'string' || !x)) throw new Error('启动命令必须是 JSON 字符串数组，例如 ["python", "agent.py"]');
    } else if (!$('#launch-prompt').value.trim()) throw new Error('请填写任务描述');
    submitting = true; $('#launch-submit').disabled = true;
    await submitAction({action:'run',backend,module:$('#launch-module').value,command,prompt:$('#launch-prompt').value,model:$('#launch-model').value.trim(),timeout:Number($('#launch-timeout').value),inputs:$('#launch-input').value.split(/[,，]/).map(x=>x.trim()).filter(Boolean),publish:$('#launch-publish').checked});
    $('#launch-dialog').close(); navigate('tasks'); filter='all'; search='';
    toast(backend === 'claude-volume' ? '任务已提交，正在领取空闲分区。' : backend === 'codex-local' ? '任务已提交，正在启动本机 Codex。' : '任务已提交，正在领取空闲分区。'); await refresh();
  } catch(error) { $('#launch-error').textContent = error.message; $('#launch-error').hidden = false; }
  finally { submitting = false; $('#launch-submit').disabled = false; }
});
$('#launch-module').addEventListener('change',()=>{if(preset!=='custom')updateCommand();});
$('#launch-executor').addEventListener('change',updateExecutor);
$('#launch-presets').addEventListener('click',event=>{
  const el=event.target.closest('[data-preset]'); if(!el)return;
  preset=el.dataset.preset; $$('.preset').forEach(p=>p.classList.toggle('selected',p===el)); updateCommand();
});
$('#launch-command').addEventListener('input',()=>{preset='custom';$$('.preset').forEach(el=>el.classList.toggle('selected',el.dataset.preset==='custom'));});
function openDetail(title, eyebrow) {
  $('#detail-title').textContent=title; $('#detail-eyebrow').textContent=eyebrow;
  if(!$('#detail-dialog').open) $('#detail-dialog').showModal();
}
async function openJob(id) {
  detail={type:'job',id}; openDetail('任务详情','AGENT RUN');
  $('#detail-content').innerHTML='<div class="loading-state"><span class="spinner"></span>正在读取任务…</div>';
  await refreshJob();
}
async function refreshJob() {
  if(detail?.type!=='job'||!$('#detail-dialog').open||detailFetching)return;
  detailFetching=true; const id=detail.id;
  try {
    const result=await api(`/api/job?id=${encodeURIComponent(id)}`);
    if(detail?.id!==id||detail?.type!=='job')return;
    const job=result.job;
    const claude = job.backend === 'claude-volume', codex = claude || job.backend === 'codex-local';
    const projectAdmin = job.action === 'create-module' || job.backend === 'project-admin';
    $('#detail-title').textContent=`${job.module} · ${jobTitle(job)}`;
    const actions=projectAdmin ? (job.state==='needs_recovery'?`<button class="button secondary" data-action="recover" data-id="${esc(id)}">${icon('refresh')}恢复模块建立</button>`:'') : job.state==='ready'?`<button class="button secondary" data-action="cancel" data-id="${esc(id)}">取消候选</button><button class="button primary" data-action="publish" data-id="${esc(id)}">${icon('branch')}检查并发布</button>`:(['needs_recovery','failed','conflict','cancelled'].includes(job.state)?`<button class="button secondary" data-action="recover" data-id="${esc(id)}">${icon('refresh')}恢复 / 清理资源</button>`:'');
    const logBlocks=result.logs.map(log=>`<div class="detail-section"><div class="log-heading"><h3>${icon('terminal')}${esc(log.name)}</h3><small>最多显示末尾 64 KB</small></div><pre class="code-block terminal-block">${esc(log.content || '暂无输出')}</pre></div>`).join('');
    const scroller=$('#detail-dialog'); const scrollTop=scroller.scrollTop;
    $('#detail-content').innerHTML=`<div class="detail-body"><div class="detail-metadata"><div><label>任务状态</label>${status(job.state)}</div><div><label>任务编号</label><code>${esc(id.slice(0,12))}</code></div><div><label>执行耗时</label><span>${duration(job)}</span></div><div><label>基础版本</label><code>${esc(job.baseCommit.slice(0,10))}</code></div><div><label>发布版本</label><code>${esc(job.publishedCommit?.slice(0,10)||'尚未发布')}</code></div><div><label>工作区</label><span>/${esc(job.module)}</span></div></div>${job.error?`<div class="error-banner">${esc(job.error)}</div>`:''}<div class="detail-section"><h3>启动命令</h3><pre class="code-block">${esc(JSON.stringify(job.command,null,2))}</pre></div>${result.diff?`<div class="detail-section"><h3>${icon('branch')}候选改动</h3><pre class="code-block">${esc(result.diff)}</pre></div>`:''}${logBlocks||`<div class="detail-section"><h3>执行日志</h3><pre class="code-block terminal-block">${activeStates.has(job.state)?'正在准备分区，日志将自动刷新…':'此任务尚无执行日志。'}</pre></div>`}<div class="detail-actions">${actions}</div></div>`;
    if (codex) {
      const body = $('.detail-body', $('#detail-content'));
      body.insertAdjacentHTML('afterbegin', `<div class="codex-job-header"><span class="outline-tag">${claude ? 'Claude Code · 独立分区 ' + esc(job.environment || '') : '本机 Codex · workspace-write'}</span><span class="panel-caption">${esc(job.model || (claude ? '默认模型' : '使用本机配置'))}</span></div><div class="detail-section"><h3>任务描述</h3><pre class="code-block">${esc(job.prompt)}</pre></div>`);
      if (result.response) $('.detail-actions', body).insertAdjacentHTML('beforebegin', `<div class="detail-section"><h3>${claude ? 'Claude' : 'Codex'} 回复</h3><pre class="code-block codex-response">${esc(result.response)}</pre></div>`);
      if (!result.logs.length) $('.terminal-block', body).textContent = activeStates.has(job.state) ? '正在启动 Agent，日志将自动刷新…' : '此任务尚无执行日志。';
    }
    if (projectAdmin) {
      const body = $('.detail-body', $('#detail-content'));
      body.insertAdjacentHTML('afterbegin', `<div class="codex-job-header"><span class="outline-tag">项目管理 · 建立模块</span><span class="panel-caption">${esc(job.module)}</span></div>`);
      const commandHeading = $$('.detail-section h3', body).find(heading=>heading.textContent === '启动命令');
      if (commandHeading) commandHeading.textContent = '管理操作';
      if (!result.logs.length) $('.terminal-block', body).textContent = activeStates.has(job.state) ? '正在建立工作区与调用指南，状态将自动刷新…' : '模块建立操作已结束。';
      if (job.state === 'completed' && data.modules.some(module=>module.name===job.module)) $('.detail-actions', body).innerHTML = `<button class="button secondary" data-module="${esc(job.module)}">查看模块</button><button class="button primary" data-launch="${esc(job.module)}">${icon('play')}启动 Agent</button>`;
    }
    $('.detail-actions', $('#detail-content')).insertAdjacentHTML('afterbegin', `<button class="button secondary detail-logs-link" data-open-logs="${esc(id)}">${icon('terminal')}查看全部日志</button>`);
    scroller.scrollTop=scrollTop;
  } catch(error){if(detail?.id===id)toast(error.message,true);}finally{detailFetching=false;}
}
function openModule(name) {
  const module=data.modules.find(m=>m.name===name); if(!module)return;
  detail={type:'module',id:name}; openDetail(name,'MODULE WORKSPACE');
  $('#detail-content').innerHTML=`<div class="detail-body"><div class="detail-metadata"><div><label>工作区</label><span>/${esc(name)}</span></div><div><label>接口版本</label><span>v${esc(module.version)}</span></div><div><label>工作区状态</label>${status(moduleStatus(module))}</div></div><div class="file-list"><div>${module.files.map(f=>`<button class="file-item" data-file="${esc(f.path)}" data-owner="${esc(name)}">${icon('file')}${esc(f.path)}</button>`).join('')}</div><pre class="code-block file-preview" id="file-preview">选择文件查看正式版本内容。</pre></div><div class="detail-actions"><button class="button secondary" data-guide="${esc(name)}">查看公开指南</button><button class="button primary" data-launch="${esc(name)}">${icon('play')}启动 Agent</button></div></div>`;
}
function openGuide(name) {
  const module=data.modules.find(m=>m.name===name); if(!module)return;
  detail={type:'guide',id:name}; openDetail(`${name}.inquiry.md`,'PUBLIC INTERFACE');
  $('#detail-content').innerHTML=`<div class="detail-body"><pre class="code-block">${esc(module.guide)}</pre><div class="detail-actions"><button class="button primary" data-launch="${esc(name)}">${icon('play')}启动模块 Agent</button></div></div>`;
}
document.addEventListener('click',async event=>{
  const button=event.target.closest('button,tr[data-job]'); if(!button)return;
  if(button.dataset.view)navigate(button.dataset.view);
  else if(button.dataset.openLogs)openLogs(button.dataset.openLogs);
  else if(button.dataset.logJob)selectLogJob(button.dataset.logJob);
  else if(button.dataset.logSource){logs.source=button.dataset.logSource;logs.detail=null;renderLogContent();await loadLogPage({tail:logs.follow});}
  else if(button.id==='logs-list-refresh')await refreshLogsPage();
  else if(button.id==='log-job-detail'&&logs.selectedId)await openJob(logs.selectedId);
  else if(button.id==='log-refresh')await loadLogPage({offset:logs.detail?.offset||0,tail:logs.follow});
  else if(['log-start','log-prev','log-next','log-tail'].includes(button.id)){
    if(button.disabled||!logs.detail)return;
    logs.follow=button.id==='log-tail';
    const offset=button.id==='log-start'?0:button.id==='log-prev'?Math.max(0,logs.detail.offset-logPageSize):logs.detail.nextOffset;
    await loadLogPage({offset,tail:logs.follow});
    if(!logs.follow)$('#log-content').scrollTop=0;
  }
  else if(button.dataset.launch){$('#detail-dialog').close();detail=null;openLaunch(button.dataset.launch);}
  else if(button.dataset.job)await openJob(button.dataset.job);
  else if(button.dataset.module)openModule(button.dataset.module);
  else if(button.dataset.guide)openGuide(button.dataset.guide);
  else if(button.dataset.filter){filter=button.dataset.filter;render();}
  else if(button.dataset.file){
    try{const value=await api(`/api/file?module=${encodeURIComponent(button.dataset.owner)}&path=${encodeURIComponent(button.dataset.file)}`);if(detail?.type!=='module'||detail.id!==button.dataset.owner)return;$('#file-preview').textContent=value.content+(value.truncated?'\n… 内容已截断':'');$$('.file-item').forEach(el=>el.classList.toggle('selected',el===button));}catch(error){toast(error.message,true);}
  } else if(button.dataset.action){
    button.disabled=true;
    try{await submitAction({action:button.dataset.action,jobId:button.dataset.id});toast('操作已提交，状态将自动更新。');await refresh();await refreshJob();}catch(error){toast(error.message,true);}finally{button.disabled=false;}
  }
});
document.addEventListener('keydown',event=>{if((event.key==='Enter'||event.key===' ')&&event.target.matches('tr[data-job]')){event.preventDefault();openJob(event.target.dataset.job);}});
document.addEventListener('input',event=>{
  if(event.target.id==='task-search'){search=event.target.value;render();}
  else if(event.target.id==='logs-query'){
    logs.query=event.target.value; clearTimeout(logQueryTimer); logQueryTimer=setTimeout(refreshLogsPage,250);
  } else if(event.target.id==='log-search'){
    logs.search=event.target.value;renderLogContent();
    const match=$('#log-content mark');if(match)match.scrollIntoView({block:'nearest'});
  }
});
document.addEventListener('change',event=>{
  const keys={'logs-module':'module','logs-backend':'backend','logs-state':'state'};
  if(keys[event.target.id]){logs[keys[event.target.id]]=event.target.value;refreshLogsPage();}
  else if(event.target.id==='log-auto-refresh'){
    logs.autoRefresh=event.target.checked;if(logs.autoRefresh)refreshLogsPage();
  } else if(event.target.id==='log-follow'){
    logs.follow=event.target.checked;if(logs.follow)loadLogPage({tail:true});
  }
});
$('#new-task').addEventListener('click',()=>openLaunch());
$('#new-module').addEventListener('click',openCreateModule);
$('#refresh-button').addEventListener('click',()=>{refresh();if(view==='logs')refreshLogsPage();});
$$('.close-dialog').forEach(el=>el.addEventListener('click',()=>$('#launch-dialog').close()));
$$('.close-create-module').forEach(el=>el.addEventListener('click',()=>$('#create-module-dialog').close()));
$('#close-detail').addEventListener('click',()=>{$('#detail-dialog').close();detail=null;});
$('#detail-dialog').addEventListener('close',()=>{detail=null;});
window.addEventListener('hashchange',()=>{const next=location.hash.slice(1);if(pageInfo[next]){view=next;render();}});
view=pageInfo[location.hash.slice(1)]?location.hash.slice(1):'overview';
refresh();
setInterval(()=>{if(!document.hidden){refresh();refreshJob();if(view==='logs'&&logs.autoRefresh&&!logs.listLoading&&!logs.loading)refreshLogsPage();}},3000);
