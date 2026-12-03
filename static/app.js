const state = {
  file: null, result: null, fpeFile: null, fpeTask: null, pollTimer: null,
  aiFile: null, aiTask: null, aiPlan: null, aiPollTimer: null,
  batchMode: 'document',
  batchViews: {
    document: { files: [], algorithms: [], task: null, pollTimer: null, busy: false },
    structured: { files: [], algorithms: [], task: null, pollTimer: null, busy: false }
  }
};
const $ = (selector) => document.querySelector(selector);
const $$ = (selector) => [...document.querySelectorAll(selector)];
const labels = { PHONE:'手机号', ID_CARD:'身份证', BANK_CARD:'银行卡', EMAIL:'邮箱', NAME:'姓名', ADDRESS:'地址', BLACKLIST:'黑名单词' };
const riskCopy = {
  high: ['高风险', '存在可直接关联个人的敏感信息组合', '建议立即核对并使用脱敏版本外发。'],
  medium: ['中风险', '文档包含较强身份关联信息', '建议确认使用目的并复核脱敏范围。'],
  low: ['低风险', '未发现高关联度隐私组合', '仍建议在外发前进行人工复核。']
};

document.addEventListener('DOMContentLoaded', () => {
  lucide.createIcons();
  bindEvents();
  bindFpeEvents();
  bindAiEvents();
  bindBatchEvents();
  bindLexiconEvents();
  loadCapabilities();
});

function bindEvents() {
  const drop = $('#dropZone');
  $('#fileInput').addEventListener('change', (event) => selectFile(event.target.files[0]));
  ['dragenter','dragover'].forEach(name => drop.addEventListener(name, event => { event.preventDefault(); drop.classList.add('dragover'); }));
  ['dragleave','drop'].forEach(name => drop.addEventListener(name, event => { event.preventDefault(); drop.classList.remove('dragover'); }));
  drop.addEventListener('drop', event => selectFile(event.dataTransfer.files[0]));
  $('#clearBtn').addEventListener('click', clearFile);
  $('#scanBtn').addEventListener('click', upload);
  $('#capabilityBtn').addEventListener('click', () => {
    $('#moreMenu').open = false;
    switchMode('document');
    $('#capabilities').scrollIntoView({ behavior:'smooth' });
  });
  document.addEventListener('click', event => { if (!$('#moreMenu').contains(event.target)) $('#moreMenu').open = false; });
  document.addEventListener('keydown', event => { if (event.key === 'Escape') $('#moreMenu').open = false; });
  $$('.tabs button').forEach(button => button.addEventListener('click', () => switchTab(button.dataset.tab)));
  $('#entityFilter').addEventListener('change', renderEntities);
}

function selectFile(file) {
  if (!file) return;
  const ext = file.name.split('.').pop().toLowerCase();
  if (!['docx','pdf','png','jpg','jpeg'].includes(ext)) return toast('请选择 DOCX、PDF、PNG 或 JPG 文件', true);
  if (file.size > 25 * 1024 * 1024) return toast('文件不能超过 25 MB', true);
  state.file = file;
  $('#fileName').textContent = file.name;
  $('#fileSize').textContent = formatSize(file.size);
  $('#fileRow').classList.remove('d-none');
  $('#scanBtn').disabled = false;
  $('#progressBar').style.width = '0';
}

function clearFile() {
  state.file = null; $('#fileInput').value = ''; $('#fileRow').classList.add('d-none'); $('#scanBtn').disabled = true;
}

async function upload() {
  if (!state.file) return;
  showState('processing');
  $('#scanBtn').disabled = true; $('#progressBar').style.width = '35%';
  const stages = ['解析文件结构与文本内容…','识别身份证、联系方式、姓名与地址…','计算上下文组合风险…','生成脱敏文件与合规报告…'];
  let stage = 0;
  const timer = setInterval(() => { stage = Math.min(stage + 1, 3); $('#processingText').textContent = stages[stage]; $$('.stage-track span').forEach((el,i) => el.classList.toggle('active', i <= stage)); $('#progressBar').style.width = `${35 + stage * 18}%`; }, 850);
  try {
    const form = new FormData(); form.append('file', state.file);
    const response = await fetch('/api/v1/files', { method:'POST', body:form });
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || '文件处理失败');
    state.result = data; $('#progressBar').style.width = '100%'; renderResult(); showState('results'); toast('审查完成，脱敏文件已生成');
  } catch (error) { showState('empty'); toast(error.message, true); }
  finally { clearInterval(timer); $('#scanBtn').disabled = false; }
}

function renderResult() {
  const r = state.result; const copy = riskCopy[r.risk.level];
  $('#resultFileName').textContent = r.file.name;
  $('#resultMeta').textContent = `${formatSize(r.file.size)} · ${r.file.pages} 页 · 发现 ${r.entities.length} 项敏感信息`;
  $('#maskedDownload').href = r.downloads.masked; $('#reportDownload').href = r.downloads.report;
  $('#riskScore').textContent = r.risk.score;
  $('#scoreRing').style.setProperty('--score', r.risk.score);
  $('#scoreRing').style.setProperty('--ring-color', r.risk.level === 'high' ? '#b9382d' : r.risk.level === 'medium' ? '#b36b00' : '#176d58');
  $('#riskLevel').textContent = copy[0]; $('#riskLevel').className = `risk-pill ${r.risk.level}`;
  $('#riskTitle').textContent = copy[1]; $('#riskDescription').textContent = copy[2];
  const stats = Object.entries(r.risk.counts).map(([type,count]) => `<div class="stat"><strong>${count}</strong><span>${labels[type] || type}</span></div>`).join('');
  $('#statGrid').innerHTML = stats || '<div class="stat"><strong>0</strong><span>敏感信息</span></div>';
  $('#warningStrip').classList.toggle('d-none', !r.warnings.length); $('#warningStrip').classList.toggle('d-flex', !!r.warnings.length); $('#warningText').textContent = r.warnings.join(' ');
  const types = [...new Set(r.entities.map(e => e.type))]; $('#entityFilter').innerHTML = '<option value="all">全部类型</option>' + types.map(type => `<option value="${type}">${labels[type] || type}</option>`).join('');
  renderEntities(); renderRisks(); lucide.createIcons();
}

function renderEntities() {
  if (!state.result) return;
  const filter = $('#entityFilter').value;
  const entities = state.result.entities.filter(e => filter === 'all' || e.type === filter);
  $('#findingCount').textContent = `共 ${entities.length} 项识别结果`;
  $('#findingList').innerHTML = entities.length ? entities.map(entity => `<div class="finding-row"><span class="type-tag">${escapeHtml(entity.label)}</span><span class="finding-value">${escapeHtml(entity.masked)}</span><span class="finding-context" title="${escapeHtml(entity.context)}">${escapeHtml(entity.context)}</span><span class="confidence">置信度 ${Math.round(entity.confidence*100)}%</span></div>`).join('') : '<div class="finding-row"><span class="finding-context">当前筛选下没有识别结果</span></div>';
}

function renderRisks() {
  const items = state.result.risk.items;
  $('#riskList').innerHTML = items.length ? items.map(item => `<article class="risk-item ${item.level}"><span class="risk-pill ${item.level}">${riskCopy[item.level][0]}</span><div><strong>${escapeHtml(item.reason)}</strong><p>${item.page ? `第 ${item.page} 页` : '文档正文'} · ${item.entity_types.map(type => labels[type] || type).join(' + ')}</p></div><span class="risk-score">${item.score}</span><div class="evidence">${item.evidence.map(e => `<span>${escapeHtml(e)}</span>`).join('')}</div></article>`).join('') : '<article class="risk-item"><div><strong>未发现上下文组合风险</strong><p>请仍然进行人工复核。</p></div></article>';
}

async function loadCapabilities() {
  try {
    const response = await fetch('/api/v1/capabilities'); const data = await response.json();
    const entries = [['regex','常见隐私信息'],['ocr','扫描件文字'],['ner','姓名与地址'],['fpe','多种脱敏方式']];
    $('#engineList').innerHTML = entries.map(([key,name]) => `<div class="engine-item"><span class="engine-dot ${data[key].available ? 'on':''}"></span><strong>${name}</strong><small>${escapeHtml(data[key].message || '')}</small></div>`).join('');
    $('#engineCount').textContent = `${entries.filter(([key]) => data[key].available).length}/${entries.length} 可用`;
  } catch { $('#engineCount').textContent = '服务未连接'; }
}

function showState(name) { $('#emptyState').classList.toggle('d-none', name !== 'empty'); $('#processingState').classList.toggle('d-none', name !== 'processing'); $('#results').classList.toggle('d-none', name !== 'results'); }
function switchTab(name) { $$('.tabs button').forEach(b => b.classList.toggle('active', b.dataset.tab === name)); ['findings','risks','report'].forEach(tab => $(`#${tab}View`).classList.toggle('d-none', tab !== name)); }
function formatSize(bytes) { return bytes < 1024*1024 ? `${(bytes/1024).toFixed(1)} KB` : `${(bytes/1024/1024).toFixed(1)} MB`; }
function toast(message, error=false) { const el=$('#toast'); el.textContent=message; el.className=`toast-wrap show${error?' error':''}`; setTimeout(()=>el.classList.remove('show'),3500); }
function escapeHtml(text='') { const div=document.createElement('div'); div.textContent=text; return div.innerHTML; }

function bindFpeEvents() {
  $$('.mode-switch button').forEach(button => button.addEventListener('click', () => switchMode(button.dataset.mode)));
  $$('#fpeWorkspace .source-tabs button').forEach(button => button.addEventListener('click', () => switchFpeSource(button.dataset.source)));
  const drop = $('#fpeDropZone');
  $('#fpeFileInput').addEventListener('change', event => selectFpeFile(event.target.files[0]));
  ['dragenter','dragover'].forEach(name => drop.addEventListener(name, event => { event.preventDefault(); drop.classList.add('dragover'); }));
  ['dragleave','drop'].forEach(name => drop.addEventListener(name, event => { event.preventDefault(); drop.classList.remove('dragover'); }));
  drop.addEventListener('drop', event => selectFpeFile(event.dataTransfer.files[0]));
  $('#fpeClearBtn').addEventListener('click', clearFpeTask);
  $('#mysqlSource').addEventListener('submit', connectMySql);
  $('#oneClickFpeBtn').addEventListener('click', executeOneClickFpe);
  $('#executeFpeBtn').addEventListener('click', executeFpe);
  $('#ruleList').addEventListener('change', event => {
    if (event.target.classList.contains('algorithm-select')) {
      updateRuleControls(event.target.closest('.rule-row'));
      updateRuleCount();
    }
  });
  $('#keyList').addEventListener('click', event => {
    const button = event.target.closest('[data-rotate-key]');
    if (button) rotateKey(button.dataset.rotateKey, button.dataset.field);
  });
}

function bindAiEvents() {
  $$('#aiWorkspace .source-tabs button').forEach(button => button.addEventListener('click', () => switchAiSource(button.dataset.aiSource)));
  const drop = $('#aiDropZone');
  $('#aiFileInput').addEventListener('change', event => selectAiFile(event.target.files[0]));
  ['dragenter','dragover'].forEach(name => drop.addEventListener(name, event => { event.preventDefault(); drop.classList.add('dragover'); }));
  ['dragleave','drop'].forEach(name => drop.addEventListener(name, event => { event.preventDefault(); drop.classList.remove('dragover'); }));
  drop.addEventListener('drop', event => selectAiFile(event.dataTransfer.files[0]));
  $('#aiClearBtn').addEventListener('click', clearAiTask);
  $('#aiMysqlSource').addEventListener('submit', connectAiMySql);
  $('#aiGenerateBtn').addEventListener('click', generateAiPlan);
  $('#aiConfirmBtn').addEventListener('click', executeAiPlan);
  $('#aiPlanClose').addEventListener('click', () => showAiState('empty'));
  $('#aiTaskPrompt').addEventListener('keydown', event => {
    if ((event.ctrlKey || event.metaKey) && event.key === 'Enter') generateAiPlan();
  });
}

function switchMode(mode) {
  $$('.mode-switch button').forEach(button => button.classList.toggle('active', button.dataset.mode === mode));
  $('#documentWorkspace').classList.toggle('d-none', mode !== 'document');
  $('#batchWorkspace').classList.toggle('d-none', mode !== 'batch');
  $('#fpeWorkspace').classList.toggle('d-none', mode !== 'fpe');
  $('#aiWorkspace').classList.toggle('d-none', mode !== 'ai');
}

function bindBatchEvents() {
  const drop = $('#batchDropZone');
  $$('.batch-mode-tabs button').forEach(button => button.addEventListener('click', () => switchBatchMode(button.dataset.batchMode)));
  $('#batchAlgorithm').addEventListener('change', event => {
    const view = activeBatchView();
    view.algorithms = view.algorithms.map(() => event.target.value);
    renderBatchSelection();
  });
  $('#batchFileInput').addEventListener('change', event => {
    addBatchFiles(event.target.files);
    event.target.value = '';
  });
  ['dragenter','dragover'].forEach(name => drop.addEventListener(name, event => {
    event.preventDefault(); drop.classList.add('dragover');
  }));
  ['dragleave','drop'].forEach(name => drop.addEventListener(name, event => {
    event.preventDefault(); drop.classList.remove('dragover');
  }));
  drop.addEventListener('drop', event => addBatchFiles(event.dataTransfer.files));
  $('#batchSelectedList').addEventListener('click', event => {
    const button = event.target.closest('[data-batch-remove]');
    const view = activeBatchView();
    if (!button || view.busy) return;
    const index = Number(button.dataset.batchRemove);
    view.files.splice(index, 1);
    view.algorithms.splice(index, 1);
    renderBatchSelection();
  });
  $('#batchSelectedList').addEventListener('change', event => {
    const select = event.target.closest('[data-batch-algorithm]');
    const view = activeBatchView();
    if (select && !view.busy) view.algorithms[Number(select.dataset.batchAlgorithm)] = select.value;
  });
  $('#batchResultList').addEventListener('click', event => {
    const button = event.target.closest('[data-batch-detail]');
    if (button) openBatchStructuredTask(button.dataset.batchDetail);
  });
  $('#batchStartBtn').addEventListener('click', startBatch);
}

function activeBatchView() { return state.batchViews[state.batchMode]; }

function switchBatchMode(mode) {
  if (mode === state.batchMode) return;
  state.batchMode = mode;
  $$('.batch-mode-tabs button').forEach(button => {
    const selected = button.dataset.batchMode === mode;
    button.classList.toggle('active', selected);
    if (selected) button.setAttribute('aria-current', 'true');
    else button.removeAttribute('aria-current');
  });
  const structured = mode === 'structured';
  $('#batchHeading').textContent = structured ? '批量导入数据' : '批量导入文档';
  $('#batchLimitNote').textContent = structured ? '批量处理 XLSX、CSV、TXT、JSON，每份可单独选择算法并导出。最多 20 份，总量不超过 100 MB，JSON 单份不超过 20 MB。' : '一次审查多份 Word、PDF 或图片，逐份输出风险结果。最多 20 份，单份不超过 25 MB，总量不超过 100 MB。';
  $('#batchFileInput').accept = structured ? '.xlsx,.csv,.txt,.json' : '.docx,.pdf,.png,.jpg,.jpeg';
  $('#batchFileInput').value = '';
  $('#batchFileTypes').innerHTML = (structured ? ['XLSX','CSV','TXT','JSON'] : ['DOCX','PDF','PNG','JPG']).map(type => `<b>${type}</b>`).join('');
  $('#batchAlgorithmWrap').classList.toggle('d-none', !structured);
  $('#batchStartBtn span').textContent = structured ? '开始批量脱敏' : '开始批量审查';
  $('#batchEmptyTitle').textContent = structured ? '等待批量数据脱敏' : '等待批量文档审查';
  $('#batchEmptyCopy').textContent = structured ? '每份数据文件独立选算法、展示前后对比，完成后可单独下载或整批导出。' : '每份文档独立识别并评级，完成后可分别下载脱敏文件、风险报告或整批导出。';
  $('#batchResultsTitle').textContent = structured ? '批量数据脱敏' : '批量文档审查';
  const view = activeBatchView();
  $('#batchResults').classList.toggle('d-none', !view.task && !view.busy);
  $('#batchEmptyState').classList.toggle('d-none', !!view.task || view.busy);
  if (view.task) renderBatch(view.task);
  else if (view.busy) showBatchUploading(mode);
  renderBatchSelection();
}

function addBatchFiles(fileList) {
  const view = activeBatchView();
  if (view.busy || !fileList.length) return;
  const added = [...fileList];
  if (view.files.length + added.length > 20) return toast('每批最多选择 20 个文件', true);
  const structured = state.batchMode === 'structured';
  if (added.some(file => !(structured ? /\.(xlsx|csv|txt|json)$/i : /\.(docx|pdf|png|jpe?g)$/i).test(file.name))) return toast(structured ? '仅支持 XLSX、CSV、TXT、JSON 文件' : '仅支持 DOCX、PDF、PNG、JPG 文件', true);
  if (added.some(file => file.size > (structured ? (/\.json$/i.test(file.name) ? 20 : 100) : 25) * 1024 * 1024)) return toast(structured ? 'JSON 单份不能超过 20 MB，其他文件不能超过 100 MB' : '单份文件不能超过 25 MB', true);
  if ([...view.files, ...added].reduce((sum, file) => sum + file.size, 0) > 100 * 1024 * 1024) return toast('每批文件总量不能超过 100 MB', true);
  view.files.push(...added);
  view.algorithms.push(...added.map(() => $('#batchAlgorithm').value));
  renderBatchSelection();
}

function renderBatchSelection() {
  const view = activeBatchView();
  const files = view.files;
  $('#batchDropZone').classList.toggle('is-disabled', view.busy);
  $('#batchSelection').classList.toggle('d-none', !files.length);
  $('#batchSelectionMeta').textContent = `${files.length} 份 · ${formatSize(files.reduce((sum, file) => sum + file.size, 0))}`;
  $('#batchSelectedList').innerHTML = files.map((file, index) => `<div class="batch-selected-row ${state.batchMode === 'structured' ? 'with-algorithm' : ''}"><i data-lucide="file-text"></i><span title="${escapeHtml(file.name)}">${escapeHtml(file.name)}</span><small>${formatSize(file.size)}</small>${state.batchMode === 'structured' ? `<select data-batch-algorithm="${index}" aria-label="${escapeHtml(file.name)} 的脱敏算法" ${view.busy ? 'disabled' : ''}>${[...$('#batchAlgorithm').options].map(option => `<option value="${option.value}" ${view.algorithms[index] === option.value ? 'selected' : ''}>${escapeHtml(option.textContent)}</option>`).join('')}</select>` : ''}<button class="icon-btn" type="button" data-batch-remove="${index}" title="移除文件" ${view.busy ? 'disabled' : ''}><i data-lucide="x"></i></button></div>`).join('');
  $('#batchStartBtn').disabled = view.busy || !files.length;
  $('#batchFileInput').disabled = view.busy;
  $('#batchAlgorithm').disabled = view.busy;
  lucide.createIcons();
}

function showBatchUploading(mode) {
  const view = state.batchViews[mode];
  $('#batchStage').textContent = '正在上传';
  $('#batchSummary').textContent = `${view.files.length} 份文件`;
  $('#batchResultList').innerHTML = '';
  $('#batchDownload').classList.add('d-none');
  $('#batchProgressText').textContent = '正在上传文件…';
  $('#batchProgressPercent').textContent = '0%';
  $('#batchProgressBar').style.width = '0%';
  $('#batchProgress').setAttribute('aria-valuenow', 0);
  $('#batchResultCount').textContent = `${view.files.length} 份文件`;
}

async function startBatch() {
  const mode = state.batchMode;
  const view = state.batchViews[mode];
  if (view.busy || !view.files.length) return;
  view.busy = true;
  view.task = null;
  renderBatchSelection();
  $('#batchEmptyState').classList.add('d-none');
  $('#batchResults').classList.remove('d-none');
  showBatchUploading(mode);
  try {
    const form = new FormData();
    view.files.forEach(file => form.append('files', file));
    if (mode === 'structured') view.algorithms.forEach(algorithm => form.append('algorithms', algorithm));
    const response = await fetch(mode === 'structured' ? '/api/v1/structured/batches' : '/api/v1/batches', { method:'POST', body:form });
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || '批量上传失败');
    view.task = data;
    if (state.batchMode === mode) renderBatch(data);
    pollBatch(mode);
  } catch (error) {
    if (state.batchMode === mode) {
      $('#batchStage').textContent = '上传失败';
      $('#batchProgressText').textContent = error.message;
    }
    toast(error.message, true);
    view.busy = false;
    if (state.batchMode === mode) renderBatchSelection();
  }
}

async function pollBatch(mode) {
  const view = state.batchViews[mode];
  try {
    const response = await fetch(`/api/v1/batches/${view.task.batch_id}`);
    if (!response.ok) throw new Error('查询批量进度失败');
    const batch = await response.json();
    view.task = batch;
    if (state.batchMode === mode) renderBatch(batch);
    if (['queued', 'running'].includes(batch.status)) {
      view.pollTimer = setTimeout(() => pollBatch(mode), 1000);
    } else {
      view.busy = false;
      if (state.batchMode === mode) renderBatchSelection();
      toast(batch.status === 'failed' ? '全部文件处理失败，请查看逐文件原因' : '批量处理完成', batch.status === 'failed');
    }
  } catch (error) {
    if (state.batchMode === mode) $('#batchProgressText').textContent = '连接中断，正在重试…';
    view.pollTimer = setTimeout(() => pollBatch(mode), 3000);
  }
}

function renderBatch(batch) {
  const terminal = !['queued', 'running'].includes(batch.status);
  const structured = batch.mode === 'structured';
  $('#batchStage').textContent = terminal ? (batch.status === 'failed' ? '处理失败' : '处理完成') : '正在处理';
  $('#batchSummary').textContent = `共 ${batch.total} 份 · 成功 ${batch.completed_count} 份 · 失败 ${batch.failed_count} 份`;
  $('#batchProgressText').textContent = batch.archive_error ? '打包失败，可逐份下载结果' : terminal ? '已完成全部文件' : `已处理 ${batch.completed_count + batch.failed_count} / ${batch.total} 份`;
  $('#batchProgressPercent').textContent = `${batch.progress}%`;
  $('#batchProgressBar').style.width = `${batch.progress}%`;
  $('#batchProgress').setAttribute('aria-valuenow', batch.progress);
  $('#batchResultCount').textContent = `${batch.total} 份文件`;
  $('#batchDownload').classList.toggle('d-none', !batch.download);
  if (batch.download) $('#batchDownload').href = batch.download;
  $('#batchResultList').innerHTML = batch.items.map((item, index) => {
    const label = { queued:'等待中', running:'处理中', completed:'已完成', failed:'失败' }[item.status];
    const risk = item.risk && riskCopy[item.risk] ? `<span class="risk-pill ${item.risk}">${riskCopy[item.risk][0]}</span>` : '';
    const detail = item.status === 'failed' ? `<p class="batch-error">${escapeHtml(item.error || '处理失败')}</p>` : item.status === 'completed' ? `<p>${structured ? `${Number(item.rows_processed || 0).toLocaleString()} 行 · ${item.field_count} 个字段` : `识别 ${item.entity_count} 项敏感信息`}</p>` : item.status === 'running' ? `<p>${escapeHtml(item.stage || '处理中')} · ${item.progress || 0}%</p>` : '';
    const links = item.downloads ? `<div class="batch-links"><a href="${item.downloads.masked}"><i data-lucide="download"></i> 脱敏文件</a>${structured ? `<button type="button" data-batch-detail="${item.job_id}"><i data-lucide="columns-2"></i> 对比详情</button>` : `<a href="${item.downloads.report}"><i data-lucide="file-down"></i> 风险报告</a>`}</div>` : '';
    const algorithmName = { 'ff3-1':'保格式加密', 'aes-128':'可逆加密', sm4:'国密级脱敏', 'sha-256':'不可逆摘要', mask:'字符遮盖' }[item.algorithm] || item.algorithm;
    return `<div class="batch-result-row"><span class="batch-index">${String(index + 1).padStart(2, '0')}</span><div class="batch-result-info"><strong title="${escapeHtml(item.name)}">${escapeHtml(item.name)}</strong>${detail}</div>${risk}${structured && item.algorithm ? `<span class="batch-algorithm-tag">${escapeHtml(algorithmName)}</span>` : ''}<span class="batch-status ${item.status}">${label}</span>${links}</div>`;
  }).join('');
  lucide.createIcons();
}

async function openBatchStructuredTask(taskId) {
  try {
    const task = await jsonRequest(`/api/v1/structured/tasks/${taskId}`);
    clearTimeout(state.pollTimer);
    state.fpeTask = task;
    loadFpeTask(task);
    syncRuleControls(task.rules);
    $('#fpeFileName').textContent = task.source.name;
    $('#fpeFileMeta').textContent = `${task.source.format.toUpperCase()} · 批量任务`;
    $('#fpeFileRow').classList.remove('d-none');
    renderFpeResult(task);
    switchMode('fpe');
  } catch (error) { toast(error.message, true); }
}

function switchFpeSource(source) {
  $$('.source-tabs button').forEach(button => button.classList.toggle('active', button.dataset.source === source));
  $('#fpeFileSource').classList.toggle('d-none', source !== 'file');
  $('#mysqlSource').classList.toggle('d-none', source !== 'mysql');
}

async function selectFpeFile(file) {
  if (!file) return;
  const ext = file.name.split('.').pop().toLowerCase();
  if (!['xlsx','csv','txt','json'].includes(ext)) return toast('请选择 XLSX、CSV、TXT 或 JSON 文件', true);
  const limit = ext === 'json' ? 20 : 100;
  if (file.size > limit * 1024 * 1024) return toast(`${ext.toUpperCase()} 文件不能超过 ${limit} MB`, true);
  state.fpeFile = file;
  $('#fpeFileName').textContent = file.name;
  $('#fpeFileMeta').textContent = `${formatSize(file.size)} · 正在读取字段`;
  $('#fpeFileRow').classList.remove('d-none');
  const form = new FormData(); form.append('file', file);
  try {
    const response = await fetch('/api/v1/structured/files', { method:'POST', body:form });
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || '表格读取失败');
    loadFpeTask(data);
  } catch (error) { toast(error.message, true); clearFpeTask(); }
}

async function connectMySql(event) {
  event.preventDefault();
  const button = event.currentTarget.querySelector('button');
  button.disabled = true;
  const payload = Object.fromEntries(new FormData(event.currentTarget).entries());
  payload.port = Number(payload.port);
  try {
    const data = await jsonRequest('/api/v1/structured/mysql', { method:'POST', body:JSON.stringify(payload) });
    loadFpeTask(data);
    $('#fpeFileName').textContent = data.source.name;
    $('#fpeFileMeta').textContent = 'MySQL 直连数据源';
    $('#fpeFileRow').classList.remove('d-none');
  } catch (error) { toast(error.message, true); }
  finally { button.disabled = false; }
}

function loadFpeTask(task) {
  state.fpeTask = task;
  $('#fpeFileMeta').textContent = `${task.fields.length} 个字段 · ${task.source.format.toUpperCase()}`;
  $('#ruleSection').classList.remove('d-none');
  $('#fpeActions').classList.remove('d-none');
  $('#ruleList').innerHTML = task.fields.map((field, index) => {
    const sample = (task.sample || []).map(row => row[field] || '').find(Boolean) || '';
    const radix = /^\d+$/.test(sample) ? '10' : /^[A-Za-z]+$/.test(sample) ? '26' : 'auto';
    return `<div class="rule-row" data-field="${escapeHtml(field)}"><div class="rule-head"><strong title="${escapeHtml(field)}">${escapeHtml(field)}</strong><select class="algorithm-select" aria-label="${escapeHtml(field)} 的算法"><option value="none">不处理</option><option value="ff3-1">保格式加密</option><option value="aes-128">可逆加密</option><option value="sm4">国密级脱敏</option><option value="sha-256">不可逆摘要</option><option value="mask">字符遮盖</option></select></div><div class="rule-controls ff3-controls d-none"><label class="rule-control">字符集<select class="radix-select"><option value="auto" ${radix==='auto'?'selected':''}>自动</option><option value="10" ${radix==='10'?'selected':''}>数字</option><option value="26" ${radix==='26'?'selected':''}>字母</option></select></label><label class="rule-control">字段扰动值<input class="tweak-input" value="${randomTweak()}" maxlength="14" spellcheck="false" title="56 bit tweak，14 位十六进制字符"></label><label class="switch-control"><input type="checkbox" class="reversible-input" checked> 可逆</label></div><div class="rule-controls cipher-controls d-none"><label class="switch-control"><input type="checkbox" class="cipher-reversible-input" checked> 保留解密密钥</label></div><div class="rule-controls mask-controls d-none"><label class="rule-control">保留开头<input type="number" class="keep-start-input" min="0" max="32" value="3"></label><label class="rule-control">保留末尾<input type="number" class="keep-end-input" min="0" max="32" value="4"></label><label class="rule-control">遮盖字符<input class="mask-char-input" value="*" maxlength="1"></label></div></div>`;
  }).join('');
  updateRuleCount();
  showFpeState('empty');
  lucide.createIcons();
}

function updateRuleCount() {
  const count = $$('.algorithm-select').filter(select => select.value !== 'none').length;
  $('#ruleCount').textContent = `${count} 个字段启用`;
}

function updateRuleControls(row) {
  const algorithm = row.querySelector('.algorithm-select').value;
  row.querySelector('.ff3-controls').classList.toggle('d-none', algorithm !== 'ff3-1');
  row.querySelector('.cipher-controls').classList.toggle('d-none', !['aes-128','sm4'].includes(algorithm));
  row.querySelector('.mask-controls').classList.toggle('d-none', algorithm !== 'mask');
}

function randomTweak() {
  const bytes = crypto.getRandomValues(new Uint8Array(7));
  return [...bytes].map(value => value.toString(16).padStart(2,'0')).join('').toUpperCase();
}

function collectRules() {
  return $$('.rule-row').flatMap(row => {
    const algorithm = row.querySelector('.algorithm-select').value;
    if (algorithm === 'none') return [];
    const rule = {field:row.dataset.field, algorithm};
    if (algorithm === 'ff3-1') Object.assign(rule, {radix:row.querySelector('.radix-select').value, tweak:row.querySelector('.tweak-input').value.trim(), reversible:row.querySelector('.reversible-input').checked});
    if (['aes-128','sm4'].includes(algorithm)) rule.reversible = row.querySelector('.cipher-reversible-input').checked;
    if (algorithm === 'mask') Object.assign(rule, {keep_start:Number(row.querySelector('.keep-start-input').value), keep_end:Number(row.querySelector('.keep-end-input').value), mask_char:row.querySelector('.mask-char-input').value});
    return [rule];
  });
}

function switchAiSource(source) {
  $$('#aiWorkspace .source-tabs button').forEach(button => button.classList.toggle('active', button.dataset.aiSource === source));
  $('#aiFileSource').classList.toggle('d-none', source !== 'file');
  $('#aiMysqlSource').classList.toggle('d-none', source !== 'mysql');
}

async function selectAiFile(file) {
  if (!file) return;
  const ext = file.name.split('.').pop().toLowerCase();
  if (!['xlsx','csv','txt','json'].includes(ext)) return toast('请选择 XLSX、CSV、TXT 或 JSON 文件', true);
  const limit = ext === 'json' ? 20 : 100;
  if (file.size > limit * 1024 * 1024) return toast(`${ext.toUpperCase()} 文件不能超过 ${limit} MB`, true);
  state.aiFile = file;
  $('#aiFileName').textContent = file.name;
  $('#aiFileMeta').textContent = `${formatSize(file.size)} · 正在读取字段`;
  $('#aiFileRow').classList.remove('d-none');
  setAiControlsDisabled(true);
  const form = new FormData(); form.append('file', file);
  try {
    const response = await fetch('/api/v1/structured/files', {method:'POST', body:form});
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || '数据读取失败');
    loadAiTask(data);
  } catch (error) { toast(error.message, true); clearAiTask(); }
}

async function connectAiMySql(event) {
  event.preventDefault();
  const button = event.currentTarget.querySelector('button');
  button.disabled = true;
  const payload = Object.fromEntries(new FormData(event.currentTarget).entries());
  payload.port = Number(payload.port);
  try {
    const data = await jsonRequest('/api/v1/structured/mysql', {method:'POST', body:JSON.stringify(payload)});
    loadAiTask(data);
    $('#aiFileName').textContent = data.source.name;
    $('#aiFileMeta').textContent = 'MySQL 直连数据源';
    $('#aiFileRow').classList.remove('d-none');
  } catch (error) { toast(error.message, true); }
  finally { button.disabled = false; }
}

function loadAiTask(task) {
  state.aiTask = task;
  state.aiPlan = null;
  $('#aiFileMeta').textContent = `${task.fields.length} 个字段 · ${task.source.format.toUpperCase()}`;
  $('#aiTaskPrompt').disabled = false;
  $('#aiGenerateBtn').disabled = false;
  $('#aiConfirmBtn').disabled = true;
  showAiState('empty');
}

async function generateAiPlan() {
  if (!state.aiTask) return toast('请先导入数据或连接数据源', true);
  const prompt = $('#aiTaskPrompt').value.trim();
  if (!prompt) return toast('请输入脱敏要求', true);
  state.aiPlan = null;
  setAiControlsDisabled(true);
  showAiState('processing');
  $('#aiStage').textContent = '正在理解任务';
  $('#aiProgressText').textContent = '匹配字段、算法配置与导出要求…';
  $('#aiProgressBar').style.width = '35%';
  try {
    const plan = await jsonRequest(`/api/v1/structured/tasks/${state.aiTask.task_id}/ai-plan`, {
      method:'POST', body:JSON.stringify({prompt})
    });
    state.aiPlan = plan;
    renderAiPlan(plan);
    toast(`已生成 ${plan.rules.length} 个字段规则，请确认后执行`);
  } catch (error) {
    showAiState('empty');
    toast(error.message, true);
  } finally {
    setAiControlsDisabled(false);
    $('#aiConfirmBtn').disabled = !state.aiPlan;
  }
}

function renderAiPlan(plan) {
  $('#aiPlanSummary').textContent = plan.summary;
  $('#aiPlanRuleCount').textContent = `${plan.rules.length} 个字段`;
  $('#aiPlanRules').innerHTML = plan.decisions.map(item => `<div class="ai-plan-rule"><div><strong title="${escapeHtml(item.field)}">${escapeHtml(item.field)}</strong><small>${escapeHtml(item.type)}</small></div><span>${escapeHtml(item.configuration)}</span></div>`).join('');
  $('#aiExportName').textContent = plan.export.file_name;
  $('#aiExportDetail').textContent = `${plan.export.format} · ${plan.export.description}`;
  $('#aiPlanWarnings').classList.toggle('d-none', !plan.warnings.length);
  $('#aiPlanWarnings').innerHTML = plan.warnings.map(item => `<div>${escapeHtml(item)}</div>`).join('');
  showAiState('plan');
  lucide.createIcons();
}

async function executeAiPlan() {
  if (!state.aiPlan || !state.aiTask) return toast('请先生成任务方案', true);
  setAiControlsDisabled(true);
  showAiState('processing');
  $('#aiStage').textContent = '正在执行 AI 任务';
  $('#aiProgressText').textContent = '方案已确认，等待执行…';
  $('#aiProgressBar').style.width = '2%';
  try {
    state.aiTask = await jsonRequest(`/api/v1/structured/tasks/${state.aiTask.task_id}/execute`, {
      method:'POST', body:JSON.stringify({rules:state.aiPlan.rules})
    });
    pollAiTask();
  } catch (error) {
    showAiState('plan');
    setAiControlsDisabled(false);
    toast(error.message, true);
  }
}

async function pollAiTask() {
  clearTimeout(state.aiPollTimer);
  try {
    const task = await jsonRequest(`/api/v1/structured/tasks/${state.aiTask.task_id}`);
    state.aiTask = task;
    $('#aiStage').textContent = task.stage || '正在执行 AI 任务';
    $('#aiProgressText').textContent = `${task.progress || 0}%`;
    $('#aiProgressBar').style.width = `${task.progress || 0}%`;
    if (task.status === 'completed') { renderAiResult(task); return; }
    if (task.status === 'failed') throw new Error(task.error || '任务执行失败');
    state.aiPollTimer = setTimeout(pollAiTask, 700);
  } catch (error) {
    showAiState('plan');
    setAiControlsDisabled(false);
    toast(error.message, true);
  }
}

function renderAiResult(task) {
  const algorithmNames = {'ff3-1':'保格式加密','aes-128':'可逆加密','sm4':'国密级脱敏','sha-256':'不可逆摘要','mask':'字符遮盖'};
  $('#aiResultName').textContent = task.source.name;
  $('#aiResultMeta').textContent = `${task.source.format.toUpperCase()} · AI 方案已执行${task.blacklist_hits ? ` · 黑名单命中 ${task.blacklist_hits} 次` : ''}`;
  $('#aiAlgorithms').textContent = [...new Set(task.rules.map(rule => algorithmNames[rule.algorithm] || rule.algorithm))].join(' · ');
  $('#aiRows').textContent = Number(task.rows_processed || 0).toLocaleString();
  $('#aiFields').textContent = task.rules.length;
  $('#aiDownload').href = `/api/v1/structured/tasks/${task.task_id}/download`;
  const rows = [];
  (task.preview || []).slice(0, 8).forEach((sample, index) => Object.keys(sample.before).forEach(field => rows.push(`<div class="comparison-row"><span class="field-name">${escapeHtml(field)} · ${index+1}</span><span class="comparison-value before" title="${escapeHtml(sample.before[field])}">${escapeHtml(sample.before[field])}</span><i data-lucide="arrow-right"></i><span class="comparison-value" title="${escapeHtml(sample.after[field])}">${escapeHtml(sample.after[field])}</span></div>`)));
  $('#aiPreview').innerHTML = rows.join('') || '<div class="comparison-row"><span class="field-name">无可预览数据</span></div>';
  $('#aiResultRules').innerHTML = task.rules.map(rule => `<div class="key-list-row"><strong>${escapeHtml(rule.field)} · ${escapeHtml(algorithmNames[rule.algorithm] || rule.algorithm)}</strong><span>${rule.reversible ? '可逆密钥已安全封存' : '<span class="irreversible-tag">不可逆处理</span>'}</span></div>`).join('');
  showAiState('results');
  setAiControlsDisabled(false);
  lucide.createIcons();
  toast('AI 脱敏任务完成，导出文件已生成');
}

function setAiControlsDisabled(disabled) {
  $('#aiTaskPrompt').disabled = disabled || !state.aiTask;
  $('#aiGenerateBtn').disabled = disabled || !state.aiTask;
  $('#aiConfirmBtn').disabled = disabled || !state.aiPlan;
  $('#aiClearBtn').disabled = disabled;
  $('#aiFileInput').disabled = disabled;
}

function clearAiTask() {
  clearTimeout(state.aiPollTimer);
  state.aiFile = null; state.aiTask = null; state.aiPlan = null;
  $('#aiFileInput').value = '';
  $('#aiFileRow').classList.add('d-none');
  $('#aiTaskPrompt').value = '';
  setAiControlsDisabled(false);
  showAiState('empty');
}

function showAiState(name) {
  $('#aiEmptyState').classList.toggle('d-none', name !== 'empty');
  $('#aiProcessingState').classList.toggle('d-none', name !== 'processing');
  $('#aiPlan').classList.toggle('d-none', name !== 'plan');
  $('#aiResults').classList.toggle('d-none', name !== 'results');
}

async function executeFpe(rulesOverride=null) {
  const rules = Array.isArray(rulesOverride) ? rulesOverride : collectRules();
  if (!rules.length) return toast('请至少为一个字段选择脱敏算法', true);
  if (rules.some(rule => rule.algorithm === 'ff3-1' && !/^[0-9a-fA-F]{14}$/.test(rule.tweak))) return toast('Tweak 必须为 14 位十六进制字符', true);
  setFpeActionsDisabled(true);
  showFpeState('processing');
  try {
    state.fpeTask = await jsonRequest(`/api/v1/structured/tasks/${state.fpeTask.task_id}/execute`, { method:'POST', body:JSON.stringify({rules}) });
    pollFpeTask();
  } catch (error) { showFpeState('empty'); setFpeActionsDisabled(false); toast(error.message, true); }
}

async function executeOneClickFpe() {
  if (!state.fpeTask) return;
  const algorithm = $('#oneClickAlgorithm').value;
  setFpeActionsDisabled(true);
  showFpeState('processing');
  $('#fpeStage').textContent = '正在自动识别可处理字段';
  $('#fpeProgressText').textContent = '生成字段规则…';
  $('#fpeProgressBar').style.width = '2%';
  try {
    const task = await jsonRequest(`/api/v1/structured/tasks/${state.fpeTask.task_id}/one-click`, { method:'POST', body:JSON.stringify({algorithm}) });
    state.fpeTask = task;
    syncRuleControls(task.rules);
    toast(`已自动选择 ${task.rules.length} 个字段`);
    pollFpeTask();
  } catch (error) { showFpeState('empty'); setFpeActionsDisabled(false); toast(error.message, true); }
}

function syncRuleControls(rules) {
  const byField = new Map(rules.map(rule => [rule.field, rule]));
  $$('.rule-row').forEach(row => {
    const rule = byField.get(row.dataset.field);
    const algorithm = row.querySelector('.algorithm-select');
    algorithm.value = rule ? rule.algorithm : 'none';
    updateRuleControls(row);
    if (rule) {
      if (rule.algorithm === 'ff3-1') {
        row.querySelector('.radix-select').value = rule.radix;
        row.querySelector('.tweak-input').value = rule.tweak;
        row.querySelector('.reversible-input').checked = rule.reversible;
      }
      if (['aes-128','sm4'].includes(rule.algorithm)) row.querySelector('.cipher-reversible-input').checked = rule.reversible;
      if (rule.algorithm === 'mask') {
        row.querySelector('.keep-start-input').value = rule.keep_start;
        row.querySelector('.keep-end-input').value = rule.keep_end;
        row.querySelector('.mask-char-input').value = rule.mask_char;
      }
    }
  });
  updateRuleCount();
}

function setFpeActionsDisabled(disabled) {
  $('#executeFpeBtn').disabled = disabled;
  $('#oneClickFpeBtn').disabled = disabled;
  $('#oneClickAlgorithm').disabled = disabled;
}

async function pollFpeTask() {
  clearTimeout(state.pollTimer);
  try {
    const task = await jsonRequest(`/api/v1/structured/tasks/${state.fpeTask.task_id}`);
    state.fpeTask = task;
    $('#fpeStage').textContent = task.stage || '正在处理数据';
    $('#fpeProgressText').textContent = `${task.progress || 0}%`;
    $('#fpeProgressBar').style.width = `${task.progress || 0}%`;
    if (task.status === 'completed') { renderFpeResult(task); return; }
    if (task.status === 'failed') throw new Error(task.error || '任务执行失败');
    state.pollTimer = setTimeout(pollFpeTask, 700);
  } catch (error) {
    showFpeState('empty'); setFpeActionsDisabled(false); toast(error.message, true);
  }
}

function renderFpeResult(task) {
  $('#fpeResultName').textContent = task.source.name;
  $('#fpeResultMeta').textContent = `${task.source.format.toUpperCase()} · ${task.rules.length} 个字段规则${task.blacklist_hits ? ` · 黑名单命中 ${task.blacklist_hits} 次` : ''}${task.lexicon_overrides ? ` · ${task.lexicon_overrides} 个词库遮盖值不可解密` : ''}`;
  $('#fpeRows').textContent = Number(task.rows_processed || 0).toLocaleString();
  $('#fpeFields').textContent = task.rules.length;
  const algorithmNames = {'ff3-1':'保格式加密','aes-128':'可逆加密','sm4':'国密级脱敏','sha-256':'不可逆摘要','mask':'字符遮盖'};
  $('#fpeAlgorithms').textContent = [...new Set(task.rules.map(rule => algorithmNames[rule.algorithm] || rule.algorithm))].join(' · ') || '黑名单强制遮盖';
  $('#fpeDownload').href = `/api/v1/structured/tasks/${task.task_id}/download`;
  const rows = [];
  (task.preview || []).slice(0, 8).forEach((sample, index) => Object.keys(sample.before).forEach(field => rows.push(`<div class="comparison-row"><span class="field-name">${escapeHtml(field)} · ${index+1}</span><span class="comparison-value before" title="${escapeHtml(sample.before[field])}">${escapeHtml(sample.before[field])}</span><i data-lucide="arrow-right"></i><span class="comparison-value" title="${escapeHtml(sample.after[field])}">${escapeHtml(sample.after[field])}</span></div>`)));
  $('#fpePreview').innerHTML = rows.join('') || '<div class="comparison-row"><span class="field-name">无可预览数据</span></div>';
  $('#keyList').innerHTML = task.rules.map(rule => rule.reversible ? `<div class="key-list-row"><strong>${escapeHtml(rule.field)} · ${algorithmNames[rule.algorithm]}</strong><code title="密钥编号">${escapeHtml(rule.key_id)}</code><button data-rotate-key="${escapeHtml(rule.key_id)}" data-field="${escapeHtml(rule.field)}">更换密钥</button></div>` : `<div class="key-list-row"><strong>${escapeHtml(rule.field)} · ${algorithmNames[rule.algorithm]}</strong><span class="irreversible-tag">${rule.algorithm === 'sha-256' ? '随机盐摘要 · 不可逆' : rule.algorithm === 'mask' ? '字符遮盖 · 不可逆' : '密钥未保留 · 不可逆'}</span></div>`).join('');
  showFpeState('results');
  setFpeActionsDisabled(false);
  lucide.createIcons();
  toast('数据脱敏完成，导出文件已生成');
}

async function rotateKey(keyId, field) {
  try {
    const result = await jsonRequest(`/api/v1/fpe/keys/${keyId}/rotate`, { method:'POST' });
    const rule = state.fpeTask.rules.find(item => item.field === field);
    if (rule) rule.key_id = result.key_id;
    renderFpeResult(state.fpeTask);
    toast('新密钥已生成，旧密钥材料已销毁');
  } catch (error) { toast(error.message, true); }
}

function clearFpeTask() {
  clearTimeout(state.pollTimer); state.fpeFile = null; state.fpeTask = null;
  $('#fpeFileInput').value = ''; $('#fpeFileRow').classList.add('d-none'); $('#ruleSection').classList.add('d-none'); $('#fpeActions').classList.add('d-none');
  showFpeState('empty');
}

function showFpeState(name) {
  $('#fpeEmptyState').classList.toggle('d-none', name !== 'empty');
  $('#fpeProcessingState').classList.toggle('d-none', name !== 'processing');
  $('#fpeResults').classList.toggle('d-none', name !== 'results');
}

async function jsonRequest(url, options={}) {
  const response = await fetch(url, { headers:{'Content-Type':'application/json', ...(options.headers || {})}, ...options });
  const data = await response.json();
  if (!response.ok) throw new Error(data.detail || '请求失败');
  return data;
}

const lexiconState = {kind:'whitelist', data:{whitelist:[], blacklist:[]}};

function bindLexiconEvents() {
  const dialog = $('#lexiconDialog');
  $('#lexiconBtn').addEventListener('click', async () => {
    $('#moreMenu').open = false;
    dialog.showModal();
    try { lexiconState.data = await jsonRequest('/api/v1/lexicon'); renderLexicon(); }
    catch (error) { toast(error.message, true); }
  });
  $('#lexiconClose').addEventListener('click', () => dialog.close());
  dialog.addEventListener('click', event => { if (event.target === dialog) dialog.close(); });
  $$('.lexicon-tabs button').forEach(button => button.addEventListener('click', () => {
    lexiconState.kind = button.dataset.lexiconKind;
    renderLexicon();
  }));
  $('#lexiconForm').addEventListener('submit', async event => {
    event.preventDefault();
    const input = $('#lexiconTerm');
    try {
      lexiconState.data = await jsonRequest(`/api/v1/lexicon/${lexiconState.kind}`, {
        method:'POST', body:JSON.stringify({term:input.value.trim()})
      });
      input.value = '';
      renderLexicon();
      toast('词条已保存');
    } catch (error) { toast(error.message, true); }
  });
  $('#lexiconList').addEventListener('click', async event => {
    const button = event.target.closest('[data-remove-term]');
    if (!button) return;
    button.disabled = true;
    try {
      lexiconState.data = await jsonRequest(`/api/v1/lexicon/${lexiconState.kind}?term=${encodeURIComponent(button.dataset.removeTerm)}`, {method:'DELETE'});
      renderLexicon();
    } catch (error) { button.disabled = false; toast(error.message, true); }
  });
  $('#lexiconTxtBtn').addEventListener('click', () => $('#lexiconTxtInput').click());
  $('#lexiconRestoreBtn').addEventListener('click', () => $('#lexiconJsonInput').click());
  $('#lexiconTxtInput').addEventListener('change', async event => {
    const file = event.target.files[0];
    event.target.value = '';
    if (!file) return;
    if (file.size > 1024 * 1024) return toast('TXT 词库不能超过 1 MB', true);
    const form = new FormData(); form.append('file', file);
    try {
      const response = await fetch('/api/v1/lexicon/blacklist/import', {method:'POST', body:form});
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail || '导入失败');
      lexiconState.data = data;
      lexiconState.kind = 'blacklist';
      renderLexicon();
      toast('黑名单已导入');
    } catch (error) { toast(error.message, true); }
  });
  $('#lexiconJsonInput').addEventListener('change', async event => {
    const file = event.target.files[0];
    event.target.value = '';
    if (!file) return;
    if (file.size > 1024 * 1024) return toast('配置不能超过 1 MB', true);
    try {
      lexiconState.data = await jsonRequest('/api/v1/lexicon', {method:'PUT', body:await file.text()});
      renderLexicon();
      toast('词库配置已恢复');
    } catch (error) { toast(error.message, true); }
  });
}

function renderLexicon() {
  $('#whiteCount').textContent = lexiconState.data.whitelist.length;
  $('#blackCount').textContent = lexiconState.data.blacklist.length;
  $$('.lexicon-tabs button').forEach(button => button.classList.toggle('active', button.dataset.lexiconKind === lexiconState.kind));
  const terms = lexiconState.data[lexiconState.kind];
  $('#lexiconList').innerHTML = terms.length ? terms.map(term => `<div class="lexicon-item"><span title="${escapeHtml(term)}">${escapeHtml(term)}</span><button type="button" title="删除 ${escapeHtml(term)}" aria-label="删除 ${escapeHtml(term)}" data-remove-term="${escapeHtml(term)}"><i data-lucide="trash-2"></i></button></div>`).join('') : '<p class="lexicon-empty">暂无词条</p>';
  lucide.createIcons();
}
