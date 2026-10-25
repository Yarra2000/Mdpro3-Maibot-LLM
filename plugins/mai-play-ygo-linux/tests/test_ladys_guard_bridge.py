"""The written answer, progress and audit must describe the guard's actual choice."""
import json

import pytest

from test_ladys_planner import planner
from test_ladys_guard import recovery, solo_sheou, prepare
from duel.brain_bridge import BrainBridge
from duel.decision_audit import read_events, execution_report
from duel.decision_review import build_evidence, review_prompt, parse_review, render_review


@pytest.mark.parametrize("scenario,expected", [(recovery, "2"), (solo_sheou, "4")])
@pytest.mark.parametrize("enabled", [True, False])
def test_written_history_and_journal_distinguish_model_and_guard(tmp_path, planner, scenario, expected, enabled):
    q,state=scenario()
    # Actual WindBot selection indices are contiguous; planner unit tests also
    # use sparse indices to exercise identity matching independently.
    if scenario is recovery:
        q['option']=q['option'].replace('9;', '2;')
    q,ev=prepare(planner,q,state)
    bridge=BrainBridge(prefix=tmp_path/'brain',generate=None,protect_core_monsters=enabled)
    bridge._ladys_planner=planner
    bridge._ladys_evidence=ev
    bridge._write_answer(q,"1",prompt="test",kind=q["kind"],board=state)
    submitted=expected if enabled else "1"
    assert (tmp_path/'brain.a').read_text()==f"id={q['id']}\nanswer={submitted}\n"
    item=bridge._history[-1]
    assert item['answer']==submitted and item['model_original_answer']=='1'
    assert item['resource_guard']['changed'] is enabled
    journal=read_events(tmp_path/'brain.decisions.jsonl')[-1]
    assert journal['answer']==submitted and journal['model_original_answer']=='1'
    assert journal['resource_guard']==item['resource_guard']
    receipt=execution_report(tmp_path/'brain')['decisions'][0]
    assert receipt['model_answer']==submitted and receipt['model_original_answer']=='1'
    assert receipt['resource_guard']==item['resource_guard']
    # An adjustment is recorded independently of client/server execution proof.
    assert receipt['status']=='unconfirmed' and not receipt['server_acceptance_confirmed']
    evidence=build_evidence(bridge._history)
    record=evidence['records'][0]
    assert record['model_original_answer']=='1' and record['answer']==submitted
    assert record['resource_guard']==item['resource_guard'] and record['ladys_plan']==ev
    prompt=review_prompt(evidence,{},[])
    assert '不得把保护器的选择归咎于模型' in prompt
    raw=json.dumps({'findings':[{'step_id':'D1','verdict':'okay','reason':'核对资源保护前后的选择', 'confidence':.9}]})
    report,_=parse_review(raw,evidence)
    assert report['findings'][0]['resource_guard']==item['resource_guard']
    rendered=render_review(report)
    assert ('本步实际答复经资源保护器改写' in rendered) is enabled


def test_no_planner_or_no_board_keeps_original_without_fabricating_protection(tmp_path, planner):
    q,state=solo_sheou();q,ev=prepare(planner,q,state)
    bridge=BrainBridge(prefix=tmp_path/'brain',generate=None)
    bridge._ladys_evidence=ev
    bridge._write_answer(q,'1',prompt='test',kind=q['kind'],board=state)
    assert bridge._history[-1]['resource_guard']['skipped_reason']=='disabled'
    bridge._ladys_planner=planner
    bridge._write_answer(q,'1',prompt='test',kind=q['kind'])
    assert bridge._history[-1]['answer']=='1'
    assert bridge._history[-1]['resource_guard']['skipped_reason']=='state_or_planner_unavailable'
