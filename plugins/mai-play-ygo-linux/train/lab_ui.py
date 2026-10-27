"""Decision-lab fragment for the existing authenticated WebUI.

Only browser presentation lives here. The server validates imported records,
labels, budgets and model requests; neither model credentials nor a provider URL
are needed by this page. Include LAB_STYLE/LAB_SCRIPT once and call loadLab when
the ``lab`` tab opens, stopLabPolling when it closes.
"""

LAB_STYLE = r"""
#view-lab .lab-stack { display:grid; gap:14px; }
#view-lab .lab-layout { display:grid; grid-template-columns:minmax(230px, .8fr) minmax(0, 1.8fr); gap:14px; }
#view-lab .lab-import { display:flex; align-items:end; flex-wrap:wrap; gap:10px; }
#view-lab .lab-import .field { flex:1; min-width:200px; }
#view-lab .lab-note { font-size:12px; line-height:1.8; color:var(--muted); margin:0 0 12px; }
#view-lab .lab-list { max-height:620px; overflow:auto; margin-top:10px; }
#view-lab .lab-row { display:flex; gap:9px; align-items:start; border:1px solid var(--line-soft); border-radius:10px; padding:10px; margin-bottom:7px; }
#view-lab .lab-row.selected { border-color:var(--brand); background:rgba(124,108,246,.09); }
#view-lab input[type=checkbox] { width:auto; margin-top:5px; flex:none; }
#view-lab .lab-open { background:none; border:0; padding:0; color:var(--text); text-align:left; cursor:pointer; flex:1; min-width:0; }
#view-lab .lab-open strong { display:block; overflow-wrap:anywhere; font-size:13px; margin-bottom:5px; }
#view-lab .lab-meta { color:var(--faint); font-size:11.5px; line-height:1.7; overflow-wrap:anywhere; }
#view-lab .lab-code { white-space:pre-wrap; overflow-wrap:anywhere; word-break:break-word; margin:0; max-height:480px; overflow:auto; background:#0b101a; border:1px solid var(--line-soft); border-radius:9px; padding:12px; font-size:12px; line-height:1.75; font-family:var(--mono, monospace); }
#view-lab .lab-section-title { font-size:13px; margin:16px 0 8px; }
#view-lab .lab-answer-buttons { display:flex; flex-wrap:wrap; gap:6px; margin:9px 0; }
#view-lab .lab-answer-buttons .btn { overflow-wrap:anywhere; white-space:normal; }
#view-lab .lab-form { display:grid; gap:10px; margin-top:14px; }
#view-lab textarea { resize:vertical; }
#view-lab .lab-inline { display:flex; flex-wrap:wrap; gap:8px; align-items:center; }
#view-lab .lab-result-table { width:100%; border-collapse:collapse; font-size:12px; }
#view-lab .lab-result-table th, #view-lab .lab-result-table td { padding:10px; border-bottom:1px solid var(--line-soft); text-align:left; vertical-align:top; overflow-wrap:anywhere; }
#view-lab .lab-result-table th { color:var(--faint); font-weight:500; }
#view-lab .lab-table-scroll { overflow:auto; }
#view-lab .lab-result-table { min-width:680px; }
#view-lab progress { width:100%; height:10px; accent-color:var(--brand); margin:8px 0; }
#view-lab .lab-status { min-height:24px; margin-top:8px; font-size:12px; line-height:1.7; }
#view-lab .lab-status.error { color:#ffb3bd; }
#view-lab .lab-status.ok { color:var(--ok); }
#view-lab .lab-stats { display:grid; grid-template-columns:repeat(auto-fit,minmax(180px,1fr)); gap:9px; margin:12px 0; }
#view-lab .lab-stat { border:1px solid var(--line); border-radius:9px; padding:11px; line-height:1.8; font-size:12px; }
#view-lab .lab-stat b { display:block; color:var(--text); }
#view-lab details { margin-top:10px; }
#view-lab summary { cursor:pointer; color:var(--muted); font-size:12px; margin-bottom:8px; }
@media(max-width:900px) { #view-lab .lab-layout { grid-template-columns:minmax(0,1fr); } #view-lab .lab-list { max-height:300px; } }
"""


def render_lab_html() -> str:
    """Return trusted, static markup; imported/user/model text is escaped in JS."""
    return r"""
<section class="view" id="view-lab" aria-label="决策练习">
  <div class="lab-stack">
    <div class="panel"><div class="hd"><h3>1. 收集错题</h3><span class="sp"></span><span class="chip brand">标注 · 对照测试</span></div>
      <div class="bd">
        <p class="lab-note">把对局里的具体决策整理成题目，告诉小蓝哪些回答正确，再比较生产桥接逻辑与隔离实验逻辑，使用同一个模型和同一批题。隔离实验包含「上步反馈 + 短计划」。这里保存样本、导出数据并测试模型，<b>不会训练模型权重，也不会改动线上出牌配置</b>。</p>
        <div class="lab-import">
          <label class="field"><span>服务器已有的对局记录</span><select id="lab-source"><option value="">加载中…</option></select></label>
          <button class="btn" id="lab-import-server" type="button">导入这份记录</button>
          <label class="btn" for="lab-file">选择本地 JSON / JSONL</label>
          <input type="file" id="lab-file" accept=".json,.jsonl,application/json,application/x-ndjson,text/plain" hidden>
          <button class="btn sm" id="lab-refresh" type="button">刷新</button>
        </div>
        <div class="lab-status" id="lab-import-status" role="status" aria-live="polite"></div>
      </div>
    </div>

    <div class="lab-layout">
      <div class="panel"><div class="hd"><h3>2. 样本与标注</h3><span class="sp"></span><span class="chip" id="lab-count">0 题</span></div>
        <div class="bd">
          <label class="field"><span>搜索本页题目 / 编号 / 决策类型</span><input id="lab-search" type="search" placeholder="例如：融合、select_card"></label>
          <div class="lab-inline" style="margin-top:10px">
            <label class="field" style="flex:1"><span>标注状态</span><select id="lab-filter"><option value="all">全部样本</option><option value="unlabeled">未标注</option><option value="labeled">已标注</option></select></label>
            <button class="btn sm" id="lab-select" type="button">勾选已标注测试题</button>
            <button class="btn sm" id="lab-clear" type="button">清空勾选</button>
          </div>
          <p class="lab-meta">勾选已标注的测试集样本用于对照；最多 8 题。训练集样本需先在右侧改为测试集，才能参与测试。</p>
          <div class="lab-list" id="lab-list"><div class="empty">还没有样本，先导入一份记录。</div></div>
          <div class="lab-inline"><button class="btn sm" id="lab-prev" type="button" disabled>上一页</button><span class="lab-meta" id="lab-page">第 1 页</span><button class="btn sm" id="lab-next" type="button" disabled>下一页</button></div>
          <div class="lab-inline">
            <button class="btn sm" id="lab-export-train" type="button">导出训练 JSONL</button>
            <button class="btn sm" id="lab-export-test" type="button">导出测试 JSONL</button>
          </div>
        </div>
      </div>
      <div class="panel"><div class="hd"><h3 id="lab-detail-title">选择一道题</h3></div>
        <div class="bd" id="lab-detail"><div class="empty">在左侧点击样本，查看当时可见的局面与合法候选。</div></div>
      </div>
    </div>

    <div class="panel"><div class="hd"><h3>3. 小批量对照测试</h3><span class="sp"></span><span class="chip" id="lab-model">使用服务器配置的模型</span></div>
      <div class="bd">
        <p class="lab-note">同一批已标注题分别测试「生产逻辑基线」和「隔离实验（反馈 + 短计划）」，使用同一个模型。测试会调用现有模型 API 并产生费用；只有点击「开始对照测试」才会调用。正确答案与标注说明只用于评分，不会作为提示发送给被测模型。</p>
        <div class="lab-inline" style="margin-bottom:10px"><label class="field" style="min-width:240px"><span>测试方式</span><select id="lab-mode"><option value="single">独立单题：检查选项与回答格式</option><option value="sequence">连续片段：检查上步反馈与短计划</option></select></label><label class="field" style="min-width:100px"><span>重复轮数</span><select id="lab-rounds"><option value="1">1 轮</option><option value="2">2 轮</option></select></label></div>
        <p class="lab-meta" id="lab-mode-note">独立单题之间不传递记忆，用于检查选项与回答格式，不能验证跨步骤计划。</p>
        <div class="lab-inline">
          <strong id="lab-estimate">已选 0 题 × 2 组 × 1 轮 = 最多 0 次请求</strong>
          <span class="sp"></span>
          <button class="btn primary" id="lab-start" type="button" disabled>开始对照测试</button>
          <button class="btn danger" id="lab-cancel" type="button" disabled>取消测试</button>
        </div>
        <div class="lab-status" id="lab-run-status" role="status" aria-live="polite"></div>
        <progress id="lab-progress" value="0" max="1" aria-label="测试进度"></progress>
        <div class="lab-meta">默认最多 8 题 × 2 组 × 1 轮 = 16 次请求；选择 2 轮后最多 32 次。取消后不会继续发起新请求，已在途的请求可能仍会计费。这里重放记录中的问题，不会启动实战；正确率不等于实战胜率，保护规则兜底与模型原答分别统计。</div>
        <div id="lab-summary" class="lab-stats"></div>
        <div class="lab-inline" style="margin:12px 0"><label class="field" style="min-width:240px"><span>查看已保存的测试（北京时间）</span><select id="lab-history"><option value="">本次测试</option></select></label></div>
        <div id="lab-results"></div>
      </div>
    </div>
  </div>
</section>
"""


LAB_SCRIPT = r"""
(function(global) {
  'use strict';
  const S = { samples:[], sources:[], selected:new Set(), detail:null, run:null, activeRun:null, runs:[],
    timer:null, polling:false, loading:false, starting:false, importing:false, initialized:false,
    detailToken:0, maxSamples:8, maxCalls:32, maxUploadBytes:4 * 1024 * 1024,
    offset:0, limit:100, total:0, modelAvailable:true };
  const byId = id => document.getElementById(id);
  const text = value => value == null ? '' : typeof value === 'string' ? value : JSON.stringify(value, null, 2);
  const safe = value => text(value).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const idOf = item => String(item.id || item.sample_id || '');
  const labeled = item => item.labeled === true || item.label_status==='labeled' || (Array.isArray(item.accepted_answers) && item.accepted_answers.length > 0);
  const testable = item => labeled(item) && item.split==='test';
  const running = run => !!run && ['queued','running','cancelling'].includes(run.status);
  const armName = arm => ({baseline:'生产逻辑基线',candidate:'隔离实验（反馈 + 短计划）'})[arm] || String(arm || '');
  const statusName = status => ({queued:'等待开始',running:'正在测试',cancelling:'正在取消',cancelled:'已取消',done:'已完成',completed:'已完成',failed:'测试失败',interrupted:'已中断'})[status] || '未知状态';
  function formatRunTime(value) {
    if(value==null || value==='') return '时间未知';
    const numeric=typeof value==='number' || /^\d+(?:\.\d+)?$/.test(String(value));
    const stamp=numeric?Number(value):null;
    const date=new Date(numeric?(stamp<1e12?stamp*1000:stamp):value);
    if(!Number.isFinite(date.getTime())) return '时间未知';
    const parts=Object.fromEntries(new Intl.DateTimeFormat('en-GB',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23'}).formatToParts(date).map(part=>[part.type,part.value]));
    return `${parts.year}-${parts.month}-${parts.day} ${parts.hour}:${parts.minute}:${parts.second}`;
  }
  function resultLabel(row, frozen) {
    const sample=frozen.get(row.sample_id) || {}, question=sample.question || {};
    const qid=question.id ?? sample.question_id ?? row.question_id;
    const kind=sample.kind || question.kind || row.kind || '';
    return qid!=null && String(qid)!=='' ? `第 ${qid} 步${kind?' · '+kind:''}` : row.title || '未记录步骤';
  }
  function announce(id, value, error) { const el=byId(id); if (el) { el.textContent=value; el.className='lab-status ' + (error?'error':'ok'); } }
  async function get(path) { const data=await api(path); if (!data.ok) throw new Error(data.error || '读取失败'); return data; }
  async function post(path, payload) {
    const headers={'Content-Type':'application/json','X-YGO-Lab':'1'};
    if(typeof Key!=='undefined' && Key.value) headers['X-API-Key']=Key.value;
    const response=await fetch(path,{method:'POST',credentials:'same-origin',headers,body:JSON.stringify(payload || {})});
    if(response.status===401) { location.href='/login'; throw new Error('请重新登录面板。'); }
    const data=await response.json(); if(!response.ok || !data.ok) throw new Error(data.error || '操作失败'); return data;
  }
  function matching(items, filter, query) {
    const needle=String(query || '').trim().toLowerCase();
    return items.filter(item => (filter==='all' || (filter==='labeled')===labeled(item)) &&
      (!needle || [idOf(item),item.title,item.kind,item.source].join(' ').toLowerCase().includes(needle)));
  }
  function estimate(ids, items, maxSamples, maxCalls, rounds=1, mode='single') {
    const unique=Array.from(new Set(ids));
    const selected=unique.map(id => items.find(item=>idOf(item)===id));
    const calls=unique.length * 2 * rounds;
    const error=!unique.length ? '先勾选至少一道已标注题。' : unique.length>maxSamples || calls>maxCalls ?
      `本次最多 ${maxSamples} 题 / ${maxCalls} 次请求，请减少勾选。` :
      ![1,2].includes(rounds) || !['single','sequence'].includes(mode) ? '测试参数无效。' :
      selected.some(item=>!item || !labeled(item)) ? '所选题目包含未标注或已失效的样本，请重新选择。' :
      selected.some(item=>item.split!=='test') ? '只允许已标注的测试集样本；请先按整场将样本划入测试集。' :
      mode==='sequence' && (selected.length<2 || new Set(selected.map(item=>item.session_id)).size!==1 || !selected[0].session_id) ? '连续片段需选择同一场对局的 2–8 道连续题。' : '';
    return { sample_ids:unique, samples:unique.length, calls, rounds, mode, error };
  }
  function answerLines(value) { return Array.from(new Set(String(value || '').split(/\r?\n/).map(x=>x.trim()).filter(Boolean))); }
  function updateEstimate() {
    const e=estimate(S.selected,S.samples,S.maxSamples,S.maxCalls,Number(byId('lab-rounds').value),byId('lab-mode').value);
    byId('lab-estimate').textContent=`已选 ${e.samples} 题 × 2 组 × ${e.rounds} 轮 = 最多 ${e.calls} 次请求`;
    byId('lab-start').disabled=!!e.error || S.starting || running(S.activeRun) || !S.modelAvailable;
    byId('lab-start').title=e.error;
    byId('lab-cancel').disabled=!running(S.activeRun) || S.activeRun.status==='cancelling';
    return e;
  }
  function renderList() {
    const items=matching(S.samples,byId('lab-filter').value,byId('lab-search').value);
    byId('lab-count').textContent=`共 ${S.total} 题 · 本页 ${S.samples.filter(labeled).length} 已标注`;
    byId('lab-page').textContent=`第 ${Math.floor(S.offset/S.limit)+1} 页`;
    byId('lab-prev').disabled=S.offset===0; byId('lab-next').disabled=S.offset+S.limit>=S.total;
    byId('lab-list').innerHTML=items.length ? items.map(item=>{
      const id=idOf(item), done=labeled(item), active=S.detail && idOf(S.detail)===id;
      return `<div class="lab-row ${active?'selected':''}"><input type="checkbox" data-lab-check="${safe(id)}" aria-label="选择题目 ${safe(item.title || id)}" ${S.selected.has(id)?'checked':''} ${testable(item)?'':'disabled'}>
        <button class="lab-open" type="button" data-lab-open="${safe(id)}"><strong>${safe(item.title || id)}</strong>
        <span class="chip ${done?'ok':'dim'}">${done?'已标注':'未标注'}</span> <span class="lab-meta">${safe(item.kind || '')} · ${item.split==='train'?'训练集':'测试集'}</span><br><span class="lab-meta">${safe(id)}</span></button></div>`;
    }).join('') : '<div class="empty">没有符合筛选条件的样本。</div>';
    byId('lab-list').querySelectorAll('[data-lab-open]').forEach(el=>el.addEventListener('click',()=>openSample(el.dataset.labOpen)));
    byId('lab-list').querySelectorAll('[data-lab-check]').forEach(el=>el.addEventListener('change',()=>{
      if(el.checked) S.selected.add(el.dataset.labCheck); else S.selected.delete(el.dataset.labCheck);
      const e=updateEstimate(); if(e.error) announce('lab-run-status',e.error,true);
    }));
    updateEstimate();
  }
  function displayDetail(item) {
    const question=item.question || {};
    const choices=item.choices_text || item.legal_choices || question.choices || question.options || question.cards || question.actions || item.legal_answers || [];
    const board=item.board_text || item.visible_state || question.state || question.board_state || question.field || question;
    const legal=Array.isArray(item.legal_answers) ? item.legal_answers : [];
    byId('lab-detail-title').textContent=item.title || idOf(item);
    byId('lab-detail').innerHTML=`<div class="lab-meta">${safe(item.kind || question.kind || '')} · 来源 ${safe(item.source || '导入文件')} · ${safe(idOf(item))}</div>
      ${item.deck_counts?`<details><summary>我方完整构筑（卡号与数量）</summary><pre class="lab-code">${safe(item.deck_counts)}</pre></details>`:'<p class="lab-meta">这条记录没有完整构筑；仅有当前可见局面，不能据此补猜未知牌。</p>'}
      <h4 class="lab-section-title">当时的完整可见局面</h4><pre class="lab-code">${safe(board)}</pre>
      <h4 class="lab-section-title">合法候选与选择要求</h4><pre class="lab-code">${safe(choices)}</pre>
      <p class="lab-meta">只按这道题提供的编号回答。单选题填一个编号；多选题用英文逗号连接；发动动作等格式以候选要求为准。</p>
      <details><summary>查看完整原始问题（包括所有可见字段）</summary><pre class="lab-code">${safe(question)}</pre></details>
      <div class="lab-meta" style="margin-top:10px">当时模型原答：<b>${safe(item.model_original_answer ?? item.original_answer ?? '未记录')}</b> · 录制提交答案：<b>${safe(item.recorded_answer ?? item.actual_answer ?? '未记录')}</b>（不自动当作正确答案）</div>
      <form class="lab-form" id="lab-label-form">
        <label class="field"><span>正确答案（每行一个完整回答，可写多种正确解）</span><textarea id="lab-answer" rows="3" maxlength="8192" required placeholder="例如：1\n另一种正确解放在下一行">${safe((item.accepted_answers || []).join('\n'))}</textarea></label>
        <div class="lab-answer-buttons">${legal.slice(0,60).map((answer,index)=>`<button type="button" class="btn sm" data-lab-answer="${index}">${safe(answer)}</button>`).join('')}</div>
        <label class="field"><span>为什么这样打（只用于人工解释与数据导出）</span><textarea id="lab-note" rows="3" maxlength="2000" placeholder="例如：场上已有耀光，应保留它，优先用墓地资源做贴身。">${safe(item.notes || item.note || '')}</textarea></label>
        <div class="lab-inline"><label class="field" style="min-width:150px"><span>样本用途</span><select id="lab-split"><option value="test" ${item.split!=='train'?'selected':''}>测试集：保留检验效果</option><option value="train" ${item.split==='train'?'selected':''}>训练集：用于后续学习</option></select></label><span class="sp"></span><button class="btn primary" type="submit" id="lab-save-label">保存标注</button></div>
        <p class="lab-meta">切换用途会同时调整这一整场对局，避免同局样本混入训练集和测试集。多个正确答案中，第一行作为训练数据的监督目标。</p>
        <div class="lab-status" id="lab-label-status" role="status" aria-live="polite"></div>
      </form>`;
    byId('lab-detail').querySelectorAll('[data-lab-answer]').forEach(el=>el.addEventListener('click',()=>{
      const next=answerLines(byId('lab-answer').value); const value=String(legal[Number(el.dataset.labAnswer)]);
      if(!next.includes(value)) next.push(value); byId('lab-answer').value=next.join('\n');
    }));
    byId('lab-label-form').addEventListener('submit',saveLabel);
  }
  async function openSample(id) {
    const token=++S.detailToken;
    byId('lab-detail').innerHTML='<div class="empty">读取完整局面…</div>';
    try { const data=await get('/api/lab/sample/'+encodeURIComponent(id)); if(token!==S.detailToken) return;
      S.detail=data.sample; displayDetail(S.detail); renderList();
    } catch(error) { if(token===S.detailToken) byId('lab-detail').innerHTML=`<div class="banner err">${safe(error.message)}</div>`; }
  }
  async function saveLabel(event) {
    event.preventDefault(); const item=S.detail; if(!item) return;
    const answers=answerLines(byId('lab-answer').value);
    if(!answers.length) { announce('lab-label-status','请填写至少一个正确答案。',true); return; }
    const button=byId('lab-save-label'); button.disabled=true;
    try { const data=await post('/api/lab/sample/'+encodeURIComponent(idOf(item))+'/label',{
        accepted_answers:answers,note:byId('lab-note').value.trim(),split:byId('lab-split').value });
      if(S.detail===item) { S.detail=data.sample || {...item,accepted_answers:answers,labeled:true}; displayDetail(S.detail); announce('lab-label-status','标注已保存。'); }
      await refresh();
    } catch(error) { if(S.detail===item) announce('lab-label-status',error.message,true); }
    finally { button.disabled=false; }
  }
  async function importRecord(payload) {
    if(S.importing) return; S.importing=true; byId('lab-import-server').disabled=true;
    announce('lab-import-status','正在读取并校验记录…');
    try { const data=await post('/api/lab/import',payload); const report=data.result || data;
      announce('lab-import-status',`已导入 ${report.inserted ?? report.imported ?? report.count ?? 0} 题；重复 ${report.duplicates || 0} 条，拒绝 ${report.rejected || 0} 条。${(report.errors || []).slice(0,3).map(text).join('；')}`,!!report.rejected); await refresh(); }
    catch(error) { announce('lab-import-status',error.message,true); }
    finally { S.importing=false; byId('lab-import-server').disabled=!S.sources.length; }
  }
  async function uploadFile(event) {
    const file=event.target.files[0]; event.target.value=''; if(!file) return;
    if(!/\.(json|jsonl)$/i.test(file.name)) { announce('lab-import-status','请选择 .json 或 .jsonl 文件。',true); return; }
    if(file.size>S.maxUploadBytes) { announce('lab-import-status',`文件过大，请使用不超过 ${Math.floor(S.maxUploadBytes/1048576)} MiB 的文件。`,true); return; }
    try { await importRecord({filename:file.name,content:await file.text()}); }
    catch(error) { announce('lab-import-status','无法读取文件：'+error.message,true); }
  }
  async function exportSamples(split) {
    try {
      const data=await get('/api/lab/export?split='+encodeURIComponent(split));
      const content=data.content ?? (Array.isArray(data.records)?data.records.map(x=>JSON.stringify(x)).join('\n')+'\n':'');
      if(!content.trim()) throw new Error('这个集合还没有已标注样本。');
      const url=URL.createObjectURL(new Blob([content],{type:'application/x-ndjson;charset=utf-8'}));
      const anchor=document.createElement('a'); anchor.href=url; anchor.download='xiaolan-'+split+'.jsonl'; document.body.appendChild(anchor); anchor.click(); anchor.remove();
      setTimeout(()=>URL.revokeObjectURL(url),1000); announce('lab-import-status','已导出'+(split==='train'?'训练':'测试')+'数据。');
    } catch(error) { announce('lab-import-status',error.message,true); }
  }
  function verdict(value) { return value===true?'正确':value===false?'错误':'未评分'; }
  function pct(correct,total) { return total ? `${(100*correct/total).toFixed(1)}%（${correct}/${total}）` : '暂无结果'; }
  function seconds(value) { const n=Number(value); return Number.isFinite(n)?(n/1000).toFixed(2)+' 秒':'—'; }
  function normalizeRow(row) {
    return {...row,raw_answer:row.normalized_raw_answer ?? row.raw_answer,
      raw_correct:row.raw_label_hit ?? row.raw_correct,effective_correct:row.effective_label_hit ?? row.effective_correct,
      elapsed_ms:row.latency_ms ?? row.elapsed_ms,error:row.failure || row.error,
      guard_changed:!!((row.guard && row.guard.changed) || row.guard_changed)};
  }
  function summarize(rows, arm) {
    const items=rows.filter(row=>row.arm===arm);
    return {total:items.length,labeled:items.filter(row=>typeof row.raw_correct==='boolean').length,raw:items.filter(row=>row.raw_correct===true).length,
      effective:items.filter(row=>row.effective_correct===true).length,errors:items.filter(row=>row.error || ['error','timeout','invalid'].includes(row.status)).length,
      elapsed:items.reduce((sum,row)=>sum+(Number(row.elapsed_ms)||0),0)};
  }
  function renderRun(run) {
    S.run=run;
    if(running(run)) S.activeRun=run;
    else if(S.activeRun && run && (S.activeRun.id || S.activeRun.run_id)===(run.id || run.run_id)) S.activeRun=null;
    updateEstimate(); if(!run) return;
    const frozen=new Map((run.frozen_samples || []).map(item=>[idOf(item),item]));
    const rows=(run.rows || run.results || []).map(row=>normalizeRow({...row,accepted_answers:row.accepted_answers || (frozen.get(row.sample_id) || {}).accepted_answers}));
    const total=run.planned_calls ?? run.call_limit ?? run.total_calls ?? run.estimated_calls ?? (run.sample_ids || []).length*2;
    const done=run.completed_calls ?? rows.length;
    byId('lab-progress').max=Math.max(1,total); byId('lab-progress').value=done;
    const label=statusName(run.status);
    announce('lab-run-status',`${label} · ${done}/${total} 次${run.error?' · '+run.error:''}`,run.status==='failed');
    byId('lab-summary').innerHTML=['baseline','candidate'].map(arm=>{
      const s=summarize(rows,arm);
      return `<div class="lab-stat"><b>${armName(arm)}</b>模型原答正确率：${pct(s.raw,s.labeled)}<br>保护后正确率：${pct(s.effective,s.labeled)}<br>错误/超时/非法：${s.errors} · 平均耗时：${s.total?seconds(s.elapsed/s.total):'—'}</div>`;
    }).join('');
    const stopped=(run.series || []).filter(series=>series.status==='branch_diverged');
    const stopNote=stopped.length?`<div class="banner warn">${stopped.map(series=>`${safe(armName(series.arm))}第 ${safe(Number(series.repeat)+1)} 轮在${safe(resultLabel({sample_id:series.stopped_at_sample},frozen))}偏离原录制答案，已停止这一片段。`).join('<br>')}<br>未执行的后续题不计入正确率，也不消耗后续请求。</div>`:'';
    byId('lab-results').innerHTML=stopNote+(rows.length ? `<div class="lab-table-scroll"><table class="lab-result-table"><thead><tr><th>题目 / 分组</th><th>模型原答</th><th>保护后答案</th><th>正确答案</th><th>耗时 / 错误</th></tr></thead><tbody>${rows.map(row=>`<tr><td><strong title="样本编号：${safe(row.sample_id)}">${safe(resultLabel(row,frozen))}</strong><br><span class="lab-meta">${safe(armName(row.arm))} · 第 ${safe(Number(row.repeat || 0)+1)} 轮</span></td>
      <td>${safe(row.raw_answer ?? '无回答')}<br><span class="chip ${row.raw_correct===true?'ok':row.raw_correct===false?'err':'dim'}">${verdict(row.raw_correct)}</span>${row.raw_response?`<details><summary>模型原始输出</summary><pre class="lab-code">${safe(row.raw_response)}</pre></details>`:''}</td>
      <td>${safe(row.effective_answer ?? '未提交')}<br><span class="chip ${row.effective_correct===true?'ok':'err'}">${verdict(row.effective_correct)}</span>${row.guard_changed?'<br><span class="lab-meta">保护规则改答</span>':''}</td>
      <td>${safe((row.accepted_answers || []).join(' / ') || '未返回冻结标注')}</td><td>${seconds(row.elapsed_ms)}${row.error?`<br><span class="lab-status error">${safe(row.error)}</span>`:''}${row.status==='invalid'?'<br>回答不符合合法选择要求':''}${row.status==='branch_diverged'?'<br>已偏离录制路线，本组后续停止':''}</td></tr>`).join('')}</tbody></table></div>` : '<div class="empty">等待测试结果。</div>');
  }
  async function startRun() {
    if(S.starting || running(S.activeRun) || !S.modelAvailable) return;
    const e=updateEstimate(); if(e.error) { announce('lab-run-status',e.error,true); return; }
    S.starting=true; updateEstimate();
    try {
      const request={sample_ids:e.sample_ids,rounds:e.rounds,mode:e.mode};
      const estimateData=await post('/api/lab/run/estimate',request), quote=estimateData.estimate || estimateData;
      if(!quote.snapshot_hash || !Number.isInteger(quote.call_limit) || quote.call_limit<1 || quote.call_limit>e.calls || quote.call_limit>S.maxCalls)
        throw new Error('服务器预计请求数与页面不一致，已停止启动，请刷新后重试。');
      const current=updateEstimate();
      if(current.error || JSON.stringify(current.sample_ids)!==JSON.stringify(e.sample_ids) || current.rounds!==e.rounds || current.mode!==e.mode)
        throw new Error('勾选题目或测试参数已变化，请重新点击开始。');
      const data=await post('/api/lab/run',{...request,confirm_calls:quote.call_limit,snapshot_hash:quote.snapshot_hash});
      renderRun(data.run); startPolling();
    }
    catch(error) { announce('lab-run-status',error.message,true); }
    finally { S.starting=false; updateEstimate(); }
  }
  async function cancelRun() {
    if(!running(S.activeRun)) return;
    byId('lab-cancel').disabled=true;
    try { const data=await post('/api/lab/run/'+encodeURIComponent(S.activeRun.id || S.activeRun.run_id)+'/cancel',{}); if(data.run) renderRun(data.run); else { S.activeRun.status='cancelling'; renderRun(S.activeRun); } startPolling(); }
    catch(error) { announce('lab-run-status',error.message,true); updateEstimate(); }
  }
  async function pollRun() {
    if(S.polling || !S.run) return; S.polling=true;
    try { const id=S.run.id || S.run.run_id; const data=await get('/api/lab/run/'+encodeURIComponent(id));
      if(S.run && (S.run.id || S.run.run_id)===id) renderRun(data.run);
      if(!running(S.run)) { stopPolling(); await refresh(); }
    } catch(error) { announce('lab-run-status','进度暂时无法读取：'+error.message,true); }
    finally { S.polling=false; }
  }
  function stopPolling() { if(S.timer) clearInterval(S.timer); S.timer=null; }
  function startPolling() { stopPolling(); if(running(S.run)) S.timer=setInterval(pollRun,2000); }
  async function viewRun(id) {
    if(!id) return;
    try { const data=await get('/api/lab/run/'+encodeURIComponent(id)); renderRun(data.run); startPolling(); }
    catch(error) { announce('lab-run-status',error.message,true); }
  }
  async function refresh() {
    if(S.loading) return; S.loading=true;
    try {
      const filter=byId('lab-filter').value, labeledFilter=({labeled:'yes',unlabeled:'no'})[filter] || 'all';
      const data=await get('/api/lab?labeled='+labeledFilter+'&offset='+S.offset+'&limit='+S.limit);
      S.samples=data.samples || []; S.sources=data.sources || []; S.runs=data.runs || []; S.total=data.total ?? S.samples.length;
      const limits=data.limits || {}; S.maxSamples=Math.min(8,Number(limits.max_samples)||8); S.maxCalls=Math.min(32,Number(limits.max_calls)||32);
      S.maxUploadBytes=Math.min(4*1048576,Number(limits.max_upload_bytes)||4*1048576);
      const select=byId('lab-source'), previous=select.value;
      select.innerHTML=S.sources.length?S.sources.map(source=>`<option value="${safe(source.id || source.source_id)}">${safe(source.title || source.label || source.name || source.id)}${source.count!=null?' · '+safe(source.count)+' 条':''}</option>`).join(''):'<option value="">暂无可导入的服务器记录</option>';
      if(S.sources.some(source=>(source.id || source.source_id)===previous)) select.value=previous;
      byId('lab-import-server').disabled=S.importing || !S.sources.length;
      if(data.model) { S.modelAvailable=data.model.available!==false; byId('lab-model').textContent=data.model.label || '模型未配置'; }
      if(!S.modelAvailable) announce('lab-run-status','服务器没有可用的模型配置；可以先导入、标注和导出样本。',true);
      const history=byId('lab-history'), old=history.value;
      history.innerHTML='<option value="">选择历史测试</option>'+S.runs.map(run=>`<option value="${safe(run.id || run.run_id)}">${safe(formatRunTime(run.created_at))} · ${safe(statusName(run.status))}</option>`).join('');
      history.value=old;
      S.activeRun=data.active_run || null;
      if(data.active_run && !running(S.run)) { renderRun(data.active_run); startPolling(); }
      renderList();
    } catch(error) { announce('lab-import-status',error.message,true); }
    finally { S.loading=false; }
  }
  function initialize() {
    if(S.initialized) return; S.initialized=true;
    byId('lab-refresh').addEventListener('click',refresh);
    byId('lab-search').addEventListener('input',renderList);
    byId('lab-filter').addEventListener('change',()=>{ S.offset=0; S.selected.clear(); refresh(); });
    byId('lab-prev').addEventListener('click',()=>{ S.offset=Math.max(0,S.offset-S.limit); S.selected.clear(); refresh(); });
    byId('lab-next').addEventListener('click',()=>{ S.offset+=S.limit; S.selected.clear(); refresh(); });
    byId('lab-select').addEventListener('click',()=>{ S.selected=new Set(matching(S.samples,byId('lab-filter').value,byId('lab-search').value).filter(testable).slice(0,S.maxSamples).map(idOf)); renderList(); });
    byId('lab-clear').addEventListener('click',()=>{ S.selected.clear(); renderList(); });
    byId('lab-import-server').addEventListener('click',()=>{ const id=byId('lab-source').value; if(id) importRecord({source_id:id}); });
    byId('lab-file').addEventListener('change',uploadFile);
    byId('lab-export-train').addEventListener('click',()=>exportSamples('train')); byId('lab-export-test').addEventListener('click',()=>exportSamples('test'));
    byId('lab-start').addEventListener('click',startRun); byId('lab-cancel').addEventListener('click',cancelRun);
    ['lab-mode','lab-rounds'].forEach(id=>byId(id).addEventListener('change',()=>{
      byId('lab-mode-note').textContent=byId('lab-mode').value==='sequence'?
        '连续片段需同场连续的 2–8 道题。任一步提交答案偏离原录制答案就停止这一组；即使是另一种正确解，也不会虚构后续局面。没有执行回执时，反馈只会说明证据缺失。':
        '独立单题之间不传递记忆，用于检查选项与回答格式，不能验证跨步骤计划。';
      updateEstimate();
    }));
    byId('lab-history').addEventListener('change',event=>viewRun(event.target.value));
  }
  global.loadLab=function() { initialize(); refresh(); startPolling(); };
  global.stopLabPolling=stopPolling;
  global.LabUI={matching,estimate,answerLines,summarize,safe,running,normalizeRow,formatRunTime,statusName,resultLabel};
})(window);
"""
