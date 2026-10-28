"""Decision-lab fragment for the existing authenticated WebUI.

Only browser presentation lives here. The server validates imported records,
labels, budgets and model requests; neither model credentials nor a provider URL
are needed by this page. Include LAB_STYLE/LAB_SCRIPT once and call loadLab when
the ``lab`` tab opens, stopLabPolling when it closes.
"""

LAB_STYLE = r"""
#view-lab .lab-stack { display:grid; grid-template-columns:minmax(0,1fr); gap:14px; }
#view-lab .panel, #view-lab .bd, #view-lab .field, #view-lab .lab-table-scroll { min-width:0; max-width:100%; }
#view-lab .lab-layout { display:grid; grid-template-columns:minmax(230px, .8fr) minmax(0, 1.8fr); gap:14px; align-items:start; }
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
#view-lab .lab-table { border:1px solid var(--line); border-radius:14px; padding:14px; background:radial-gradient(ellipse at center,rgba(85,107,169,.15),rgba(10,17,28,.8)); }
#view-lab .lab-player { padding:10px 0; }
#view-lab .lab-player + .lab-player { border-top:1px dashed var(--line); margin-top:10px; }
#view-lab .lab-player-head { display:flex; gap:12px; align-items:center; flex-wrap:wrap; margin-bottom:9px; font-size:12px; }
#view-lab .lab-player-head b { color:var(--text); font-size:14px; }
#view-lab .lab-zones { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:8px; }
#view-lab .lab-zone { min-width:0; padding:8px; border:1px solid var(--line-soft); border-radius:9px; }
#view-lab .lab-zone.wide { grid-column:1/-1; }
#view-lab .lab-zone-title { color:var(--muted); font-size:11px; margin-bottom:6px; }
#view-lab .lab-cards { display:flex; flex-wrap:wrap; gap:6px; }
#view-lab .lab-card { min-width:80px; flex:1 0 84px; max-width:145px; min-height:92px; display:flex; flex-direction:column; gap:6px; justify-content:space-between; border:1px solid #5d5477; border-top:3px solid #a18bd1; background:#1a2030; color:var(--text); border-radius:8px; padding:9px; text-align:left; cursor:pointer; overflow-wrap:anywhere; }
#view-lab .lab-card strong { font-size:12px; line-height:1.5; }
#view-lab .lab-card small { font-size:10px; color:var(--muted); }
#view-lab .lab-card.hidden { border-color:#38415a; background:repeating-linear-gradient(135deg,#1a2131,#1a2131 8px,#1c2639 8px,#1c2639 16px); }
#view-lab .lab-card.chosen, #view-lab .lab-choice.chosen { outline:2px solid var(--brand); background:rgba(124,108,246,.18); }
#view-lab .lab-card:focus-visible, #view-lab .lab-choice:focus-visible { outline:3px solid var(--brand); outline-offset:2px; }
#view-lab .lab-card-detail { border-left:3px solid var(--brand); background:rgba(124,108,246,.07); padding:12px; margin-top:10px; font-size:12px; line-height:1.8; white-space:pre-wrap; overflow-wrap:anywhere; }
#view-lab .lab-timeline { display:flex; gap:6px; overflow:auto; padding:8px 0; margin-bottom:8px; }
#view-lab .lab-timeline .btn { flex:none; }
#view-lab .lab-answer-compare { display:grid; grid-template-columns:1fr 1fr; gap:8px; margin:12px 0; }
#view-lab .lab-answer-compare > div { border:1px solid var(--line-soft); border-radius:9px; padding:10px; font-size:12px; }
#view-lab .lab-answer-compare b { display:block; margin-top:5px; }
#view-lab .lab-candidate-grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(140px,1fr)); gap:8px; }
#view-lab .lab-choice { border:1px solid var(--line); border-radius:9px; background:var(--bg); padding:12px; color:var(--text); cursor:pointer; text-align:left; line-height:1.6; overflow-wrap:anywhere; }
#view-lab .lab-choice small { display:block; color:var(--muted); }
#view-lab .lab-teach-grid { display:grid; grid-template-columns:1fr 1fr; gap:10px; }
#view-lab .lab-lesson { border:1px solid var(--line); border-radius:10px; padding:12px; margin-bottom:9px; }
#view-lab .lab-lesson h4 { margin:0; font-size:14px; }
#view-lab .lab-lesson p { font-size:12px; line-height:1.8; white-space:pre-wrap; overflow-wrap:anywhere; }
#view-lab .lab-lesson-actions { display:flex; flex-wrap:wrap; gap:7px; margin-top:9px; }
@media(max-width:900px) { #view-lab .lab-layout { grid-template-columns:minmax(0,1fr); } #view-lab .lab-list { max-height:300px; } }
@media(max-width:520px) { #view-lab .lab-teach-grid, #view-lab .lab-zones { grid-template-columns:minmax(0,1fr); } #view-lab .lab-table { padding:8px; } #view-lab .lab-answer-compare { grid-template-columns:1fr; } #view-lab .lab-card { min-width:72px; flex-basis:72px; } }
"""


def render_lab_html() -> str:
    """Return trusted, static markup; imported/user/model text is escaped in JS."""
    return r"""
<section class="view" id="view-lab" aria-label="决策练习">
  <div class="lab-stack">
    <div class="panel"><div class="hd"><h3>1. 收集错题</h3><span class="sp"></span><span class="chip brand">标注 · 对照测试</span></div>
      <div class="bd">
        <p class="lab-note">选一局，回到打错的那一步，点击你希望选择的卡。普通标注用于评分和导出；教学草稿经过匹配核验后，可由你启用为出牌建议。<b>不会训练模型权重</b>。保存草稿和核验匹配不调用模型；启用教学才会影响后续匹配局面的提示。</p>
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

    <div class="panel"><div class="hd"><h3>3. 教学草稿与使用情况</h3><span class="sp"></span><button class="btn sm" id="lab-teaching-refresh" type="button">刷新教学</button></div>
      <div class="bd"><p class="lab-note">教学是有适用条件的建议。核验教学匹配只检查来源、卡库、合法候选和提示匹配，不代表模型已经学会，也不代表完成实机验证。</p>
        <div id="lab-online-teaching" class="lab-note" role="status">正在读取线上教学总开关…</div>
        <div id="lab-mastery" class="lab-stats"></div><div id="lab-teaching-list"><div class="empty">尚未加载教学。</div></div>
        <div id="lab-teaching-status" class="lab-status" role="status" aria-live="polite"></div>
      </div>
    </div>
    <div class="panel"><div class="hd"><h3>4. 小批量对照测试</h3><span class="sp"></span><span class="chip" id="lab-model">使用服务器配置的模型</span></div>
      <div class="bd">
        <p class="lab-note" id="lab-comparison-note">可比较生产桥与历史实验桥（含反馈、短计划及其他实现差异，不能把结果全部归因于反馈），或比较同一生产桥在教学关闭 / 开启时的回答。测试不会改动线上出牌配置。只有点击「开始对照测试」才会调用现有模型 API 并产生费用。评分答案不发送给模型；教学测试的候选组会收到所选教学内容。</p>
        <div class="lab-inline" style="margin-bottom:10px"><label class="field"><span>比较内容</span><select id="lab-comparison"><option value="feedback">生产桥 / 历史实验桥</option><option value="teaching">教学关闭 / 开启</option></select></label><label class="field"><span>教学评估方式</span><select id="lab-teaching-mode" disabled><option value="held_out">独立测试：排除教学来源对局</option><option value="rehearsal">原题复习：不代表泛化</option></select></label></div>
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
    offset:0, limit:100, total:0, modelAvailable:true, lessons:[], teachingSelected:new Set(), teachingBusy:false, teachingAnswer:'', validationOverrides:new Map(), onlineEnabled:null };
  const byId = id => document.getElementById(id);
  const text = value => value == null ? '' : typeof value === 'string' ? value : JSON.stringify(value, null, 2);
  const safe = value => text(value).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const idOf = item => String(item.id || item.sample_id || '');
  const labeled = item => item.labeled === true || item.label_status==='labeled' || (Array.isArray(item.accepted_answers) && item.accepted_answers.length > 0);
  const rehearsal = () => byId('lab-comparison').value==='teaching' && byId('lab-teaching-mode').value==='rehearsal';
  const testable = item => labeled(item) && (item.split==='test' || rehearsal());
  const running = run => !!run && ['queued','running','cancelling'].includes(run.status);
  const armName = arm => ((S.run && S.run.comparison==='teaching')?{baseline:'教学关闭',candidate:'教学开启'}:{baseline:'生产逻辑基线',candidate:'历史实验桥（含反馈 + 短计划）'})[arm] || String(arm || '');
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
  function estimate(ids, items, maxSamples, maxCalls, rounds=1, mode='single',comparison='feedback',teachingMode='held_out',teachingIds=[]) {
    const unique=Array.from(new Set(ids));
    const selected=unique.map(id => items.find(item=>idOf(item)===id));
    const calls=unique.length * 2 * rounds;
    const error=!unique.length ? '先勾选至少一道已标注题。' : unique.length>maxSamples || calls>maxCalls ?
      `本次最多 ${maxSamples} 题 / ${maxCalls} 次请求，请减少勾选。` :
      ![1,2].includes(rounds) || !['single','sequence'].includes(mode) ? '测试参数无效。' :
      selected.some(item=>!item || !labeled(item)) ? '所选题目包含未标注或已失效的样本，请重新选择。' :
      selected.some(item=>item.split!=='test') && !(comparison==='teaching' && teachingMode==='rehearsal') ? '只允许已标注的测试集样本；请先按整场将样本划入测试集。' :
      comparison==='teaching' && (!teachingIds.length || teachingIds.length>32 || mode!=='single') ? '教学对照需勾选 1–32 条教学，且首版仅支持独立单题。' :
      mode==='sequence' && (selected.length<2 || new Set(selected.map(item=>item.session_id)).size!==1 || !selected[0].session_id) ? '连续片段需选择同一场对局的 2–8 道连续题。' : '';
    return { sample_ids:unique, samples:unique.length, calls, rounds, mode, comparison, teaching_mode:teachingMode, teaching_ids:comparison==='teaching'?Array.from(teachingIds):[], error };
  }
  function answerLines(value) { return Array.from(new Set(String(value || '').split(/\r?\n/).map(x=>x.trim()).filter(Boolean))); }
  function updateEstimate() {
    const e=estimate(S.selected,S.samples,S.maxSamples,S.maxCalls,Number(byId('lab-rounds').value),byId('lab-mode').value,
      byId('lab-comparison').value || 'feedback',byId('lab-teaching-mode').value || 'held_out',Array.from(S.teachingSelected));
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
  const zoneNames={hand:'手牌',monster:'怪兽区',spell:'魔法 / 陷阱区',grave:'墓地',banished:'除外区',extra_faceup:'公开额外'};
  function cardHTML(card) {
    const known=card.known===true, name=known?card.name:'未知卡';
    const monster=String(card.type || '').includes('怪兽') || (!card.type && card.level>0);
    return `<button type="button" class="lab-card ${known?'':'hidden'}" data-lab-card="${safe(card.key)}" aria-label="查看${safe(name)}"><strong>${safe(name)}</strong><small>${known && monster && card.attack!=null?`ATK ${safe(card.attack)} / DEF ${safe(card.defense ?? '?')}`:known?'点击查看卡文':'身份不可见'}<br>${safe(card.position || '')}</small></button>`;
  }
  function boardHTML(view) {
    if(!view || !view.available) return `<div class="empty">${safe(view && view.reason || '没有有效牌桌快照，见下方文本资料。')}</div>`;
    const ordered=[...(view.players || [])].sort((a,b)=>b.side-a.side);
    return `<div class="lab-table"><div class="lab-inline"><b>第 ${safe(view.turn)} 回合 · ${safe(view.phase)}</b><span class="sp"></span><span class="chip">${view.turn_player===0?'我方行动':'对方行动'}</span></div>${ordered.map(player=>`<div class="lab-player"><div class="lab-player-head"><b>${safe(player.label)} · LP ${safe(player.lp ?? '?')}</b>${['hand','deck','extra'].map(zone=>`<span>${({hand:'手牌',deck:'卡组',extra:'额外'})[zone]} ${safe(player.counts[zone] ?? '?')}</span>`).join('')}</div><div class="lab-zones">${['monster','spell','hand','grave','banished','extra_faceup'].filter(zone=>zone!=='hand' || player.side===0).map(zone=>{
      const cards=player.zones[zone] || [], count=zone==='extra_faceup'?cards.length:player.counts[zone];
      return `<div class="lab-zone ${['monster','spell'].includes(zone)?'wide':''}"><div class="lab-zone-title">${zoneNames[zone]} · ${safe(count ?? '数量未知')}${zone==='extra_faceup'?' 张可见':''}</div><div class="lab-cards">${cards.length?cards.map(cardHTML).join(''):`<span class="lab-meta">${count===0?'空':count==null?'区域资料未知':'未展示卡片身份'}</span>`}</div></div>`;
    }).join('')}</div></div>`).join('')}${view.chain && view.chain.length?`<div class="lab-zone-title">当前连锁</div><div class="lab-cards">${view.chain.map(cardHTML).join('')}</div>`:''}</div>`;
  }
  function timelineHTML(item) {
    const timeline=(item.timeline || S.samples.filter(s=>s.session_id===item.session_id)).slice().sort((a,b)=>Number(a.question_id ?? (a.question || {}).id)-Number(b.question_id ?? (b.question || {}).id));
    const index=timeline.findIndex(s=>idOf(s)===idOf(item));
    return `<div class="lab-inline"><button class="btn sm" type="button" data-lab-step="${safe(index>0?idOf(timeline[index-1]):'')}" ${index>0?'':'disabled'}>← 同场上一步</button><span class="lab-meta">同场决策时间轴</span><button class="btn sm" type="button" data-lab-step="${safe(index>=0 && index<timeline.length-1?idOf(timeline[index+1]):'')}" ${index>=0 && index<timeline.length-1?'':'disabled'}>同场下一步 →</button></div><div class="lab-timeline">${timeline.map(step=>`<button class="btn sm ${idOf(step)===idOf(item)?'primary':''}" type="button" data-lab-step="${safe(idOf(step))}">第 ${safe(step.question_id ?? (step.question || {}).id ?? '?')} 步</button>`).join('')}</div>`;
  }
  function answerLabel(item, answer) {
    if(answer==null || answer==='') return '未记录';
    const menu=(item.board_view || {}).candidates || [];
    return String(answer).split(',').map(index=>{const row=menu.find(c=>c.answer===index.trim());return row?row.label+'（'+index.trim()+'）':index.trim();}).join('、');
  }
  function showCard(card) {
    const el=byId('lab-card-detail'); if(!el) return;
    el.textContent=card && card.known ? [card.name,card.type,card.stats,card.attribute+' '+card.race,card.effect].filter(Boolean).join('\n') : '未知卡：这张卡的身份和卡文未公开，不能据此推测。';
  }
  function pickCandidate(item, answer) {
    const view=item.board_view || {}, selected=String(byId('lab-answer').value || '').split(',').map(s=>s.trim()).filter(Boolean);
    const multiple=view.selection && !view.selection.single && view.selection.kind==='select_card';
    const next=multiple?(selected.includes(answer)?selected.filter(x=>x!==answer):[...selected,answer]):[answer];
    byId('lab-answer').value=next.join(','); S.teachingAnswer=multiple?'':answer;
    byId('lab-picked-answer').textContent=next.length?'已选择：'+answerLabel(item,next.join(',')):'点击上方合法候选';
    byId('lab-detail').querySelectorAll('[data-lab-pick]').forEach(el=>el.classList.toggle('chosen',next.includes(el.dataset.labPick)));
    const candidate=(view.candidates || []).find(c=>c.answer===answer); if(candidate && candidate.card) showCard(candidate.card);
  }
  function displayDetail(item) {
    const question=item.question || {};
    const choices=item.choices_text || item.legal_choices || question.choices || question.options || question.cards || question.actions || item.legal_answers || [];
    const board=item.board_text || item.visible_state || question.state || question.board_state || question.field || question;
    const legal=Array.isArray(item.legal_answers) ? item.legal_answers : [];
    const view=item.board_view || {}, eligibility=item.teaching || {}, menu=view.candidates || [];
    S.teachingAnswer='';
    byId('lab-detail-title').textContent=item.title || idOf(item);
    byId('lab-detail').innerHTML=`<div class="lab-meta">${safe(item.kind || question.kind || '')} · 来源 ${safe(item.source || '导入文件')} · ${safe(idOf(item))}</div>
      ${item.deck_counts?`<details><summary>我方完整构筑（卡号与数量）</summary><pre class="lab-code">${safe(item.deck_counts)}</pre></details>`:'<p class="lab-meta">这条记录没有完整构筑；仅有当前可见局面，不能据此补猜未知牌。</p>'}
      ${timelineHTML(item)}${boardHTML(view)}
      <div id="lab-card-detail" class="lab-card-detail" role="status" aria-live="polite">点击牌桌上的卡，查看本地卡文。对手隐藏区域只显示数量和未知牌。</div>
      <div class="lab-answer-compare"><div>模型原答<b>${safe(answerLabel(item,item.model_original_answer ?? item.original_answer))}</b></div><div>Bridge 提交答案<b>${safe(answerLabel(item,item.recorded_answer ?? item.actual_answer))}</b><small class="lab-meta">仅提交记录，不等于客户端已执行。</small></div></div>
      <h4 class="lab-section-title">你会怎么选？</h4><div class="lab-candidate-grid">${menu.map(candidate=>`<button type="button" class="lab-choice" data-lab-pick="${safe(candidate.answer)}"><strong>${safe(candidate.label)}</strong><small>${safe(candidate.location || '')} · 候选 ${safe(candidate.answer)}</small></button>`).join('')}</div>
      <p class="lab-meta" id="lab-picked-answer">点击合法候选即可填入答案。多选题可依次点选，保存为普通标注。</p>
      <details><summary>文本局面与完整选择要求</summary><pre class="lab-code">${safe(board)}\n\n${safe(choices)}</pre></details>
      <details><summary>查看完整原始问题（包括所有可见字段）</summary><pre class="lab-code">${safe(question)}</pre></details>
      <form class="lab-form" id="lab-label-form">
        <details><summary>查看或编辑答案格式（高级）</summary><label class="field"><span>正确答案（每行一个完整回答，可写多种正确解）</span><textarea id="lab-answer" rows="3" maxlength="8192" placeholder="点击上方候选自动填写">${safe((item.accepted_answers || []).join('\n'))}</textarea></label></details>
        <div class="lab-answer-buttons">${legal.slice(0,60).map((answer,index)=>`<button type="button" class="btn sm" data-lab-answer="${index}">${safe(answer)}</button>`).join('')}</div>
        <label class="field"><span>为什么这样打（只用于人工解释与数据导出）</span><textarea id="lab-note" rows="3" maxlength="2000" placeholder="例如：场上已有耀光，应保留它，优先用墓地资源做贴身。">${safe(item.notes || item.note || '')}</textarea></label>
        <div class="lab-inline"><label class="field" style="min-width:150px"><span>样本用途</span><select id="lab-split"><option value="test" ${item.split!=='train'?'selected':''}>测试集：保留检验效果</option><option value="train" ${item.split==='train'?'selected':''}>训练集：用于后续学习</option></select></label><span class="sp"></span><button class="btn primary" type="submit" id="lab-save-label">保存标注</button></div>
        <p class="lab-meta">切换用途会同时调整这一整场对局，避免同局样本混入训练集和测试集。多个正确答案中，第一行作为训练数据的监督目标。</p>
        <div class="lab-status" id="lab-label-status" role="status" aria-live="polite"></div>
      </form>
      <h4 class="lab-section-title">把这一步整理为教学</h4><p class="lab-note">${eligibility.eligible?'这一步可保存教学草稿；启用前还需核验教学匹配。':safe(eligibility.reason || '此题暂不满足教学来源要求，仍可保存普通标注。')}</p>
      <form class="lab-form" id="lab-teach-form"><label class="field"><span>教学名称</span><input id="lab-teach-title" maxlength="120" placeholder="例如：暗龙融合时比较耀光与管家" ${eligibility.eligible?'':'disabled'}></label>
      <label class="field"><span>教学适用范围</span><select id="lab-teach-scope" ${eligibility.eligible?'':'disabled'}><option value="exact_scene">仅相同可见局面：用于原题复习</option><option value="same_effect">相同卡组、同一效果：相似局面参考</option></select></label><p class="lab-meta">相似效果参考需要填写适用条件；由模型结合实时局面判断，不强制照做，需要独立题目测试。</p>
      <label class="field"><span>推荐这样选择的理由</span><textarea id="lab-teach-reason" rows="2" maxlength="400" ${eligibility.eligible?'':'disabled'}></textarea></label>
      <div class="lab-teach-grid"><label class="field"><span>什么情况下适用</span><textarea id="lab-teach-conditions" rows="2" maxlength="400" ${eligibility.eligible?'':'disabled'} placeholder="写清当前资源与时点"></textarea></label><label class="field"><span>什么情况下不要照做</span><textarea id="lab-teach-exceptions" rows="2" maxlength="400" ${eligibility.eligible?'':'disabled'} placeholder="例外、限制或更好的路线"></textarea></label></div>
      <div><button type="submit" class="btn primary" id="lab-save-teaching" ${eligibility.eligible?'':'disabled'}>保存教学草稿</button><span class="lab-meta"> 不调用模型，不立即启用</span></div><div id="lab-draft-status" class="lab-status" role="status" aria-live="polite"></div></form>`;
    byId('lab-detail').querySelectorAll('[data-lab-step]').forEach(el=>el.addEventListener('click',()=>{if(el.dataset.labStep)openSample(el.dataset.labStep);}));
    const cards=[...(view.players || []).flatMap(p=>Object.values(p.zones).flat()),...(view.chain || []),...menu.map(c=>c.card).filter(Boolean)];
    byId('lab-detail').querySelectorAll('[data-lab-card]').forEach(el=>el.addEventListener('click',()=>showCard(cards.find(c=>c.key===el.dataset.labCard))));
    byId('lab-detail').querySelectorAll('[data-lab-pick]').forEach(el=>el.addEventListener('click',()=>pickCandidate(item,el.dataset.labPick)));
    byId('lab-detail').querySelectorAll('[data-lab-answer]').forEach(el=>el.addEventListener('click',()=>{
      const next=answerLines(byId('lab-answer').value); const value=String(legal[Number(el.dataset.labAnswer)]);
      if(!next.includes(value)) next.push(value); byId('lab-answer').value=next.join('\n');
    }));
    byId('lab-label-form').addEventListener('submit',saveLabel);
    byId('lab-teach-form').addEventListener('submit',saveTeaching);
  }
  async function openSample(id) {
    const token=++S.detailToken;
    byId('lab-detail').innerHTML='<div class="empty">读取完整局面…</div>';
    try { const data=await get('/api/lab/sample/'+encodeURIComponent(id)); if(token!==S.detailToken) return;
      S.detail=data.sample; displayDetail(S.detail); renderList();
    } catch(error) { if(token===S.detailToken) byId('lab-detail').innerHTML=`<div class="banner err">${safe(error.message)}</div>`; }
  }
  const lessonId = lesson => String(lesson.id ?? lesson.teaching_id ?? '');
  const lessonValid = lesson => !!lesson.validation && lesson.validation.passed===true && Number(lesson.validation.revision)===Number(lesson.revision);
  const lessonStatus = lesson => ({draft:'草稿',active:'已启用建议',revoked:'已撤销'})[lesson.status] || '未知状态';
  function renderMastery() {
    const hits=S.lessons.reduce((sum,l)=>sum+Math.max(0,Number(l.hit_count)||0),0), rows=(S.run && S.run.rows || []).map(normalizeRow);
    const context=S.run && S.run.comparison==='teaching'?(S.run.teaching_mode==='rehearsal'?'原题复习，不代表泛化':'独立题目评估'):'当前反馈对照';
    const evaluation=rows.length?['baseline','candidate'].map(arm=>{const s=summarize(rows,arm), matched=rows.filter(r=>r.arm===arm).reduce((n,r)=>n+(r.teaching_ids || []).length,0);return `<div class="lab-stat"><b>${safe(armName(arm))}</b>原答符合标注：${s.labeled?pct(s.raw,s.labeled):'未评估'}<br>保护后：${s.labeled?pct(s.effective,s.labeled):'未评估'}<br>测试资料命中 ${matched} 条次<br>${safe(context)}</div>`;}).join(''):'<div class="lab-stat"><b>未评估</b>先选择独立测试题；保存教学不代表掌握</div>';
    byId('lab-mastery').innerHTML=`<div class="lab-stat"><b>${S.lessons.filter(l=>l.status==='active').length} 条启用建议</b>只在匹配条件下提供参考</div><div class="lab-stat"><b>${hits} 次线上资料命中</b>命中次数不等于选择正确</div>`+evaluation;
  }
  function renderTeaching() {
    byId('lab-online-teaching').textContent=S.onlineEnabled===false?'线上教学总开关已关闭：即使条目显示已启用，实际对局也不会引用；本页仍可保存和测试。':S.onlineEnabled===true?'线上教学总开关已开启：已启用的建议仅在匹配局面提供参考。':'尚未确认线上教学总开关状态。';
    const validIds=new Set(S.lessons.filter(l=>l.status!=='revoked' && lessonValid(l)).map(lessonId));
    S.teachingSelected=new Set([...S.teachingSelected].filter(id=>validIds.has(id)));
    byId('lab-teaching-list').innerHTML=S.lessons.length?S.lessons.map(lesson=>{
      const id=lessonId(lesson), valid=lessonValid(lesson), eligible=lesson.status!=='revoked' && valid;
      return `<article class="lab-lesson"><div class="lab-inline"><input type="checkbox" data-lab-teach-check="${safe(id)}" aria-label="选择教学用于测试" ${S.teachingSelected.has(id)?'checked':''} ${eligible?'':'disabled'}><h4>${safe(lesson.title || '未命名教学')}</h4><span class="sp"></span><span class="chip">${safe(lessonStatus(lesson))}</span></div><div class="lab-meta">教学 ${safe(id)} · 修订 ${safe(lesson.revision)} · 命中 ${safe(lesson.hit_count || 0)} 次</div>
      <p>推荐：${safe(lesson.target_name || lesson.title_code || lesson.answer_label || '见来源步骤')}${lesson.target && lesson.target.code?' ['+safe(lesson.target.code)+']':''}<br>范围：${lesson.scope_mode==='same_effect'?'相似效果参考，适用条件由模型判断，需独立测试':'仅相同可见局面，用于复习；不能证明泛化'}<br>理由：${safe(lesson.reason || '未填写')}<br>适用：${safe(lesson.conditions || '仅匹配来源局面')}<br>例外：${safe(lesson.exceptions || '未填写')}</p>
      <div class="lab-meta">${valid?'源题结构核验通过；不代表当前实战局面适用，也未证明模型效果。':safe((lesson.validation || {}).reason || '尚未核验当前修订；不能启用。')}</div>
      <div class="lab-lesson-actions"><button class="btn sm" type="button" data-lab-teach-source="${safe(lesson.sample_id || '')}">查看来源</button><button class="btn sm" type="button" data-lab-teach-action="validate" data-id="${safe(id)}" ${lesson.status==='revoked'?'disabled':''}>核验教学匹配</button><button class="btn sm primary" type="button" data-lab-teach-action="active" data-id="${safe(id)}" ${valid && lesson.status==='draft'?'':'disabled'}>启用建议</button><button class="btn sm" type="button" data-lab-teach-action="revoked" data-id="${safe(id)}" ${lesson.status==='revoked'?'disabled':''}>撤销教学</button></div></article>`;
    }).join(''):'<div class="empty">还没有教学。先选择一道错题，点选推荐动作并保存草稿。</div>';
    byId('lab-teaching-list').querySelectorAll('[data-lab-teach-check]').forEach(el=>el.addEventListener('change',()=>{if(el.checked)S.teachingSelected.add(el.dataset.labTeachCheck);else S.teachingSelected.delete(el.dataset.labTeachCheck);updateEstimate();}));
    byId('lab-teaching-list').querySelectorAll('[data-lab-teach-source]').forEach(el=>el.addEventListener('click',()=>{if(el.dataset.labTeachSource)openSample(el.dataset.labTeachSource);}));
    byId('lab-teaching-list').querySelectorAll('[data-lab-teach-action]').forEach(el=>el.addEventListener('click',()=>changeTeaching(el.dataset.id,el.dataset.labTeachAction)));
    renderMastery(); updateEstimate();
  }
  async function refreshTeaching() {
    try { const data=await get('/api/lab/teaching'); S.onlineEnabled=typeof data.online_enabled==='boolean'?data.online_enabled:null; S.lessons=(data.lessons || []).map(lesson=>{
      const validation=S.validationOverrides.get(lessonId(lesson));
      return validation && Number(validation.revision)===Number(lesson.revision)?{...lesson,validation}:lesson;
    }); renderTeaching(); }
    catch(error) { announce('lab-teaching-status','教学读取失败：'+error.message,true); }
  }
  async function saveTeaching(event) {
    event.preventDefault(); const item=S.detail; if(!item || !(item.teaching || {}).eligible) return;
    const answers=answerLines(byId('lab-answer').value), candidates=(item.board_view || {}).candidates || [];
    if(answers.length!==1 || !candidates.some(c=>c.answer===answers[0])) {announce('lab-draft-status','请先点击一个合法候选，首版教学仅支持单张选卡。',true);return;}
    if(byId('lab-teach-scope').value==='same_effect' && !byId('lab-teach-conditions').value.trim()) {announce('lab-draft-status','相似效果参考需要填写适用条件。',true);return;}
    const button=byId('lab-save-teaching'); button.disabled=true;
    try { await post('/api/lab/teaching',{sample_id:idOf(item),answer:answers[0],title:byId('lab-teach-title').value.trim(),
      reason:byId('lab-teach-reason').value.trim(),conditions:byId('lab-teach-conditions').value.trim(),exceptions:byId('lab-teach-exceptions').value.trim(),scope_mode:byId('lab-teach-scope').value});
      if(S.detail===item)announce('lab-draft-status','教学草稿已保存。下一步在教学列表核验匹配；尚未启用。'); await refreshTeaching();
    } catch(error) {if(S.detail===item)announce('lab-draft-status',error.message,true);}
    finally {if(S.detail===item)button.disabled=false;}
  }
  async function changeTeaching(id, action) {
    if(S.teachingBusy) return;
    const lesson=S.lessons.find(l=>lessonId(l)===id); if(!lesson) return;
    if(action==='active' && !lessonValid(lesson)) {announce('lab-teaching-status','请先核验当前修订的教学匹配。',true);return;}
    S.teachingBusy=true;
    try { const payload={expected_revision:lesson.revision}; if(action!=='validate')payload.status=action;
      const data=await post('/api/lab/teaching/'+encodeURIComponent(id)+(action==='validate'?'/validate':'/status'),payload);
      if(action==='validate' && data.validation)S.validationOverrides.set(id,data.validation);
      await refreshTeaching();
      if(action==='validate' && data.validation && data.validation.passed!==true)announce('lab-teaching-status','当前教学匹配未通过：'+(data.validation.reason || '请检查来源与条件'),true);
      else announce('lab-teaching-status',action==='validate'?'教学匹配核验完成；未调用模型，尚不能判断学习效果。':action==='active'?'教学建议已启用；后续仅在匹配局面注入。':'教学已撤销，后续不再使用。');
    } catch(error) {announce('lab-teaching-status',error.message,true);await refreshTeaching();}
    finally {S.teachingBusy=false;}
  }
  async function saveLabel(event) {
    event.preventDefault(); const item=S.detail; if(!item) return;
    const answers=answerLines(byId('lab-answer').value);
    if(!answers.length) { announce('lab-label-status','请填写至少一个正确答案。',true); return; }
    const button=byId('lab-save-label'); button.disabled=true;
    try { const data=await post('/api/lab/sample/'+encodeURIComponent(idOf(item))+'/label',{
        accepted_answers:answers,note:byId('lab-note').value.trim(),split:byId('lab-split').value });
      if(S.detail===item) { S.detail={...item,...(data.sample || {accepted_answers:answers,labeled:true})}; displayDetail(S.detail); announce('lab-label-status','标注已保存。'); }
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
      const hits=rows.filter(r=>r.arm===arm).reduce((n,r)=>n+(Array.isArray(r.teaching_ids)?r.teaching_ids.length:0),0);
      return `<div class="lab-stat"><b>${armName(arm)}</b>模型原答正确率：${pct(s.raw,s.labeled)}<br>保护后正确率：${pct(s.effective,s.labeled)}<br>${run.comparison==='teaching'?`教学资料命中 ${hits} 条次<br>${run.teaching_mode==='rehearsal'?'原题复习，不代表泛化':'独立题目测试'}<br>`:''}错误/超时/非法：${s.errors} · 平均耗时：${s.total?seconds(s.elapsed/s.total):'—'}</div>`;
    }).join('');
    const stopped=(run.series || []).filter(series=>series.status==='branch_diverged');
    const stopNote=stopped.length?`<div class="banner warn">${stopped.map(series=>`${safe(armName(series.arm))}第 ${safe(Number(series.repeat)+1)} 轮在${safe(resultLabel({sample_id:series.stopped_at_sample},frozen))}偏离原录制答案，已停止这一片段。`).join('<br>')}<br>未执行的后续题不计入正确率，也不消耗后续请求。</div>`:'';
    byId('lab-results').innerHTML=stopNote+(rows.length ? `<div class="lab-table-scroll"><table class="lab-result-table"><thead><tr><th>题目 / 分组</th><th>模型原答</th><th>保护后答案</th><th>正确答案</th><th>耗时 / 错误</th></tr></thead><tbody>${rows.map(row=>`<tr><td><strong title="样本编号：${safe(row.sample_id)}">${safe(resultLabel(row,frozen))}</strong><br><span class="lab-meta">${safe(armName(row.arm))} · 第 ${safe(Number(row.repeat || 0)+1)} 轮</span></td>
      <td>${safe(row.raw_answer ?? '无回答')}<br><span class="chip ${row.raw_correct===true?'ok':row.raw_correct===false?'err':'dim'}">${verdict(row.raw_correct)}</span>${row.raw_response?`<details><summary>模型原始输出</summary><pre class="lab-code">${safe(row.raw_response)}</pre></details>`:''}</td>
      <td>${safe(row.effective_answer ?? '未提交')}<br><span class="chip ${row.effective_correct===true?'ok':'err'}">${verdict(row.effective_correct)}</span>${row.guard_changed?'<br><span class="lab-meta">保护规则改答</span>':''}</td>
      <td>${safe((row.accepted_answers || []).join(' / ') || '未返回冻结标注')}</td><td>${seconds(row.elapsed_ms)}${run.comparison==='teaching'?`<br>教学命中：${safe((row.teaching_ids || []).join('、') || '无')}`:''}${row.error?`<br><span class="lab-status error">${safe(row.error)}</span>`:''}${row.status==='invalid'?'<br>回答不符合合法选择要求':''}${row.status==='branch_diverged'?'<br>已偏离录制路线，本组后续停止':''}</td></tr>`).join('')}</tbody></table></div>` : '<div class="empty">等待测试结果。</div>');
  }
  async function startRun() {
    if(S.starting || running(S.activeRun) || !S.modelAvailable) return;
    const e=updateEstimate(); if(e.error) { announce('lab-run-status',e.error,true); return; }
    S.starting=true; updateEstimate();
    try {
      const request={sample_ids:e.sample_ids,rounds:e.rounds,mode:e.mode,comparison:e.comparison,teaching_mode:e.teaching_mode,teaching_ids:e.teaching_ids};
      const estimateData=await post('/api/lab/run/estimate',request), quote=estimateData.estimate || estimateData;
      if(!quote.snapshot_hash || !Number.isInteger(quote.call_limit) || quote.call_limit<1 || quote.call_limit>e.calls || quote.call_limit>S.maxCalls)
        throw new Error('服务器预计请求数与页面不一致，已停止启动，请刷新后重试。');
      const current=updateEstimate();
      if(current.error || JSON.stringify(current.sample_ids)!==JSON.stringify(e.sample_ids) || current.rounds!==e.rounds || current.mode!==e.mode || current.comparison!==e.comparison || current.teaching_mode!==e.teaching_mode || JSON.stringify(current.teaching_ids)!==JSON.stringify(e.teaching_ids))
        throw new Error('勾选题目或测试参数已变化，请重新点击开始。');
      const data=await post('/api/lab/run',{...request,confirm_calls:quote.call_limit,snapshot_hash:quote.snapshot_hash});
      renderRun(data.run); renderMastery(); startPolling();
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
      if(S.run && (S.run.id || S.run.run_id)===id) {renderRun(data.run);renderMastery();}
      if(!running(S.run)) { stopPolling(); await refresh(); }
    } catch(error) { announce('lab-run-status','进度暂时无法读取：'+error.message,true); }
    finally { S.polling=false; }
  }
  function stopPolling() { if(S.timer) clearInterval(S.timer); S.timer=null; }
  function startPolling() { stopPolling(); if(running(S.run)) S.timer=setInterval(pollRun,2000); }
  async function viewRun(id) {
    if(!id) return;
    try { const data=await get('/api/lab/run/'+encodeURIComponent(id)); renderRun(data.run); renderMastery(); startPolling(); }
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
    byId('lab-teaching-refresh').addEventListener('click',refreshTeaching);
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
    ['lab-mode','lab-rounds','lab-comparison','lab-teaching-mode'].forEach(id=>byId(id).addEventListener('change',()=>{
      const teaching=byId('lab-comparison').value==='teaching';
      byId('lab-teaching-mode').disabled=!teaching;
      if(teaching)byId('lab-mode').value='single';
      byId('lab-mode').disabled=teaching;
      byId('lab-mode-note').textContent=byId('lab-mode').value==='sequence'?
        '连续片段需同场连续的 2–8 道题。任一步提交答案偏离原录制答案就停止这一组；即使是另一种正确解，也不会虚构后续局面。没有执行回执时，反馈只会说明证据缺失。':
        teaching?(rehearsal()?'原题复习允许教学来源样本，只检查能否按已教内容回答，不能证明泛化。':'独立测试会排除教学来源对局及相同场景；请先勾选教学与已标注测试题。'):'独立单题之间不传递记忆，用于检查选项与回答格式，不能验证跨步骤计划。';
      renderList();
    }));
    byId('lab-history').addEventListener('change',event=>viewRun(event.target.value));
  }
  global.loadLab=function() { initialize(); refresh(); refreshTeaching(); startPolling(); };
  global.stopLabPolling=stopPolling;
  global.LabUI={matching,estimate,answerLines,summarize,safe,running,normalizeRow,formatRunTime,statusName,resultLabel,boardHTML,cardHTML,answerLabel,lessonValid};
})(window);
"""
