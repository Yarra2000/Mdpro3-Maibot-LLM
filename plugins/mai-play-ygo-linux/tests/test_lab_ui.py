"""Frontend contract and browser-state checks without model/network requests."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
from html.parser import HTMLParser

import pytest


ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("lab_ui_tests_module", ROOT / "train/lab_ui.py")
lab = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lab)


class Elements(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = []
        self.labels = []
        self.tags = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        self.tags.append((tag, attrs))
        if "id" in attrs:
            self.ids.append(attrs["id"])
        if tag == "label" and "for" in attrs:
            self.labels.append(attrs["for"])


def test_lab_fragment_has_unique_ids_accessible_controls_and_no_external_assets():
    parser = Elements()
    parser.feed(lab.render_lab_html())
    assert len(parser.ids) == len(set(parser.ids))
    assert set(parser.labels) <= set(parser.ids)
    controls = {attrs.get("id"): attrs for tag, attrs in parser.tags if tag in {"input", "button", "select"}}
    assert "disabled" in controls["lab-start"]
    assert controls["lab-file"]["accept"].startswith(".json,.jsonl")
    assert {"lab-mode", "lab-rounds", "lab-prev", "lab-next", "lab-cancel"} <= set(controls)
    assert not any(tag in {"iframe", "script", "img"} for tag, _ in parser.tags)
    assert "不会训练模型权重" in lab.render_lab_html()
    assert "不会改动线上出牌配置" in lab.render_lab_html()
    assert "生产桥与历史实验桥" in lab.render_lab_html()
    assert "其他实现差异" in lab.render_lab_html()
    assert "同一版本" not in lab.render_lab_html()


def test_lab_mutations_use_dedicated_header_and_no_provider_secrets():
    assert "'X-YGO-Lab':'1'" in lab.LAB_SCRIPT
    assert "credentials:'same-origin'" in lab.LAB_SCRIPT
    assert "snapshot_hash:quote.snapshot_hash" in lab.LAB_SCRIPT
    for secret_field in ("api_key", "base_url", "Authorization", "Bearer "):
        assert secret_field not in lab.LAB_SCRIPT


def _node():
    executable = shutil.which("node")
    bundled = Path.home() / ".cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin/node.exe"
    if executable:
        return executable
    if bundled.is_file():
        return str(bundled)
    pytest.skip("Node is required for browser-JavaScript state checks; Python markup checks still run")


def test_lab_javascript_budget_labels_escaping_and_explicit_start():
    """Execute the shipped JS, including estimate/start/cancel event handlers."""
    harness = r"""
const assert=require('node:assert/strict');
const vm=require('node:vm');
const script=JSON.parse(require('node:fs').readFileSync(0,'utf8'));
const elements=new Map();
function element(id) {
  if(!elements.has(id)) elements.set(id,{id,value:'',disabled:false,innerHTML:'',textContent:'',dataset:{},listeners:{},
    addEventListener(name,fn){this.listeners[name]=fn;},querySelectorAll(){return [];}});
  return elements.get(id);
}
element('lab-filter').value='all'; element('lab-mode').value='single'; element('lab-rounds').value='1';
const samples=[{id:'s1',session_id:'game',split:'test',title:'one',kind:'select_card',labeled:true,accepted_answers:['1']},
  {id:'s2',session_id:'game',split:'test',title:'two',kind:'select_card',labeled:true,accepted_answers:['2']}];
let getCalls=[],posts=[],changeDuringEstimate=false;
let responseStatus='done';
const ctx={window:{},document:{getElementById:element},location:{},setInterval:()=>1,clearInterval:()=>{},
  setTimeout:()=>1,URL,Blob,console,api:async path=>{getCalls.push(path);return {ok:true,samples,sources:[],runs:[{run_id:'old',created_at:1793073606.679919,status:'done'}],total:2,model:{label:'fake',available:true}};},
  fetch:async(path,options)=>{const payload=JSON.parse(options.body);posts.push({path,payload,headers:options.headers});
    let data;
    if(path.endsWith('/estimate')) {data={ok:true,snapshot_hash:'frozen',call_limit:4}; if(changeDuringEstimate) element('lab-rounds').value='2';}
    else if(path.endsWith('/cancel')) data={ok:true,run:{run_id:'r1',status:'cancelled',planned_calls:4,completed_calls:0,rows:[]}};
    else data={ok:true,run:{run_id:'r1',status:responseStatus,planned_calls:4,completed_calls:1,
      frozen_samples:[{id:'s1',question:{id:'17',kind:'select_card'},accepted_answers:['snapshot-answer']}],
      series:[{arm:'candidate',repeat:0,status:'branch_diverged',stopped_at_sample:'s1'}],
      rows:[{sample_id:'s1',arm:'candidate',repeat:0,raw_answer:'1,2',raw_response:'<script>alert(1)</script>',
        effective_answer:'1',raw_label_hit:false,effective_label_hit:true,latency_ms:50,status:'answered',guard:{changed:true}}]}};
    return {ok:true,status:200,json:async()=>data};}};
vm.createContext(ctx);vm.runInContext(script,ctx);
const ui=ctx.window.LabUI;
const asPlain=value=>JSON.parse(JSON.stringify(value));
const tick=()=>new Promise(resolve=>setImmediate(resolve));
(async()=>{
  assert.equal(posts.length,0);assert.equal(getCalls.length,0);
  ctx.window.loadLab();await tick();assert.equal(getCalls.length,2);assert.equal(posts.length,0);
  assert.equal(element('lab-start').disabled,true);
  assert.equal(ui.formatRunTime(1793073606.679919),'2026-10-27 12:00:06');
  assert.equal(ui.formatRunTime('2026-10-26T16:00:00Z'),'2026-10-27 00:00:00');
  assert.equal(ui.formatRunTime('not-a-time'),'时间未知');
  assert.equal(ui.formatRunTime(null),'时间未知');
  assert.equal(ui.statusName('done'),'已完成');
  assert.equal(ui.statusName('interrupted'),'已中断');
  assert.ok(element('lab-history').innerHTML.includes('2026-10-27 12:00:06 · 已完成'));
  assert.ok(!element('lab-history').innerHTML.includes('1793073606'));
  assert.equal(ui.resultLabel({sample_id:'s1',question_id:'wrong'},new Map([['s1',{question:{id:'17',kind:'select_card'}}]])),'第 17 步 · select_card');
  assert.equal(ui.resultLabel({sample_id:'unknown',question_id:'9'},new Map()),'第 9 步');
  assert.equal(ui.safe('<img src=x onerror="x">'), '&lt;img src=x onerror=&quot;x&quot;&gt;');
  assert.deepEqual(asPlain(ui.answerLines('1\n 2 \n1\n')),['1','2']);
  assert.equal(ui.matching(samples,'labeled','SELECT_CARD').length,2);
  assert.equal(ui.matching(samples,'unlabeled','').length,0);
  const nine=Array.from({length:9},(_,i)=>({id:String(i),labeled:true}));
  assert.ok(ui.estimate(nine.map(x=>x.id),nine,8,32).error);
  assert.equal(ui.estimate(['s1','s1'],samples,8,32).calls,2);
  assert.ok(ui.estimate(['missing'],samples,8,32).error);
  assert.ok(ui.estimate(['s1'],[{...samples[0],split:'train'}],8,32).error);
  assert.ok(ui.estimate(['s1'],samples,8,32,1,'sequence').error);
  assert.equal(ui.estimate(['s1','s2'],samples,8,32,1,'sequence').error,'');
  assert.ok(ui.estimate(['s1','s2'],samples,8,32,3).error);
  const mixed=[samples[0],{...samples[1],session_id:'another'}];
  assert.ok(ui.estimate(['s1','s2'],mixed,8,32,1,'sequence').error);
  const row=ui.normalizeRow({arm:'candidate',raw_answer:'1,2',effective_answer:'1',raw_label_hit:false,effective_label_hit:true,latency_ms:50,guard:{changed:true}});
  const stats=ui.summarize([row],'candidate');assert.equal(stats.raw,0);assert.equal(stats.effective,1);assert.equal(stats.elapsed,50);
  assert.equal(ui.normalizeRow({guard:{}}).guard_changed,false);
  assert.equal(ui.lessonValid({revision:2,validation:{passed:true,revision:1}}),false);
  assert.equal(ui.lessonValid({revision:2,validation:{passed:true,revision:2}}),true);
  const hidden=ui.cardHTML({key:'x',known:false,name:'SECRET',code:123,effect:'SECRET'});
  assert.ok(hidden.includes('未知卡'));assert.ok(!hidden.includes('SECRET'));assert.ok(!hidden.includes('123'));
  assert.ok(ui.cardHTML({key:'x',known:true,name:'<svg onload=x>',attack:1}).includes('&lt;svg'));
  assert.ok(ui.estimate(['s1'],samples,8,32,1,'single','teaching','held_out',[]).error);
  assert.deepEqual(asPlain(ui.estimate(['s1'],samples,8,32,1,'single','feedback','held_out',['t1']).teaching_ids),[]);
  assert.equal(ui.estimate(['s1'],[{...samples[0],split:'train'}],8,32,1,'single','teaching','rehearsal',['t1']).error,'');
  assert.ok(ui.estimate(['s1'],samples,8,32,1,'sequence','teaching','rehearsal',['t1']).error);
  await element('lab-select').listeners.click();assert.equal(posts.length,0);assert.equal(element('lab-start').disabled,false);
  await element('lab-start').listeners.click();
  assert.deepEqual(posts.map(x=>x.path),['/api/lab/run/estimate','/api/lab/run']);
  assert.equal(posts[1].payload.confirm_calls,4);assert.equal(posts[1].payload.snapshot_hash,'frozen');
  assert.ok(posts.every(x=>x.headers['X-YGO-Lab']==='1'));
  assert.ok(posts.every(x=>!JSON.stringify(x.payload).includes('accepted_answers')));
  assert.ok(posts.every(x=>!JSON.stringify(x.payload).includes('notes')));
  assert.ok(element('lab-results').innerHTML.includes('&lt;script&gt;'));
  assert.ok(!element('lab-results').innerHTML.includes('<script>'));
  assert.ok(element('lab-results').innerHTML.includes('snapshot-answer'));
  assert.ok(element('lab-results').innerHTML.includes('偏离原录制答案'));
  assert.ok(element('lab-results').innerHTML.includes('第 17 步 · select_card'));
  assert.ok(element('lab-results').innerHTML.includes('title="样本编号：s1"'));
  posts=[];changeDuringEstimate=true;await element('lab-start').listeners.click();
  assert.equal(posts.length,1);assert.ok(element('lab-run-status').textContent.includes('已变化'));
  posts=[];changeDuringEstimate=false;element('lab-rounds').value='1';responseStatus='running';
  await element('lab-start').listeners.click();assert.equal(element('lab-start').disabled,true);assert.equal(element('lab-cancel').disabled,false);
  await element('lab-cancel').listeners.click();assert.equal(posts.at(-1).path,'/api/lab/run/r1/cancel');
  assert.equal(element('lab-start').disabled,false);
  posts=[];
  await element('lab-file').listeners.change({target:{files:[{name:'bad.exe',size:1}],value:'x'}});
  assert.equal(posts.length,0);assert.ok(element('lab-import-status').textContent.includes('.json'));
  await element('lab-file').listeners.change({target:{files:[{name:'large.json',size:100000000}],value:'x'}});
  assert.equal(posts.length,0);assert.ok(element('lab-import-status').textContent.includes('文件过大'));
  process.stdout.write('lab browser-state checks passed\n');
})().catch(error=>{console.error(error);process.exitCode=1;});
"""
    result = subprocess.run([_node(), "-e", harness], input=json.dumps(lab.LAB_SCRIPT), text=True,
                            capture_output=True, timeout=20)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "lab browser-state checks passed" in result.stdout
