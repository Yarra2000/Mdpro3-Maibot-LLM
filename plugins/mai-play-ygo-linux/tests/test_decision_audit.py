"""A written answer is not executed; client receipts need identity and wire agreement."""
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from duel.decision_audit import DecisionJournal,execution_report,read_events
from duel.brain_bridge import BrainBridge


def append_engine(prefix, rows):
    Path(str(prefix)+'.trace.jsonl').write_text(''.join(json.dumps({'schema':1,**r})+'\n' for r in rows),encoding='utf-8')


def receipts():
    selected={'index':2,'code':41232647,'controller':1,'location':4,'sequence':3}
    return [
        {'event':'answer_read','question_id':19,'answer':'2'},
        {'event':'selection_decoded','question_id':19,'selected':[selected]},
        {'event':'selection_final','question_id':19,'selected':[{**selected,'wire_index':1}],'repaired_by_script':False},
        {'event':'wire_response_queued','question_ids':[19],'payload_hex':'0101'},
    ]


async def test_model_journal_preserves_question_prompt_and_normalized_written_answer(tmp_path):
    prefix=tmp_path/'brain'
    Path(str(prefix)+'.q').write_text('id=19\nkind=select_card\nmin=1\nmax=1\nhint=505\noption=1;101;own;1;1;0;4;0\noption=2;202;enemy;2;2;1;4;3\n')
    async def generate(prompt):return '2'
    bridge=BrainBridge(prefix=prefix,generate=generate)
    await bridge._tick()
    rows=read_events(str(prefix)+'.decisions.jsonl')
    assert [r['event'] for r in rows]==['model_question','model_answer_written']
    assert rows[0]['question']['id']=='19' and '回手选目标' in rows[0]['prompt']
    assert rows[1]['answer']=='2'
    assert execution_report(prefix)['decisions'][0]['status']=='unconfirmed'


def test_receipts_confirm_only_submitted_selection_not_server_execution(tmp_path):
    prefix=tmp_path/'brain';DecisionJournal(prefix).append('model_answer_written',question_id='19',kind='select_card',answer='2')
    append_engine(prefix,receipts())
    row=execution_report(prefix)['decisions'][0]
    assert row['status']=='client_selection_submitted' and row['client_read_same_answer']
    assert row['wire_payload_hex']=='0101' and not row['server_acceptance_confirmed']


@pytest.mark.parametrize('change',['missing_read','wrong_answer','changed_side','changed_sequence','wrong_wire','repaired','wire_failed'])
def test_mismatch_or_fallback_is_never_credited_as_model_selection(tmp_path,change):
    prefix=tmp_path/'brain';DecisionJournal(prefix).append('model_answer_written',question_id='19',kind='select_card',answer='2')
    rows=receipts()
    if change=='missing_read':rows.pop(0)
    elif change=='wrong_answer':rows[0]['answer']='1'
    elif change=='changed_side':rows[2]['selected'][0]['controller']=0
    elif change=='changed_sequence':rows[2]['selected'][0]['sequence']=1
    elif change=='wrong_wire':rows[3]['payload_hex']='0100'
    elif change=='repaired':rows[2]['repaired_by_script']=True
    else:rows[3]['event']='wire_response_failed'
    append_engine(prefix,rows)
    assert execution_report(prefix)['decisions'][0]['status']!='client_selection_submitted'


def test_budget_fallback_without_question_and_truncated_journal_are_explicit(tmp_path):
    prefix=tmp_path/'brain'
    append_engine(prefix,[{'event':'fallback','reason':'turn_budget_exhausted','related_question_id':None},
                         {'event':'wire_response_queued','question_ids':[],'payload_hex':'0102'}])
    with Path(str(prefix)+'.trace.jsonl').open('a') as handle:handle.write('{"schema":')
    report=execution_report(prefix)
    assert report['decisions']==[] and report['fallbacks'][0]['reason']=='turn_budget_exhausted'


def test_unwritable_or_oversize_journal_never_breaks_duel(tmp_path,monkeypatch):
    bad=tmp_path/'not-directory';bad.write_text('file')
    journal=DecisionJournal(bad/'brain');journal.append('test')
    assert journal.unavailable
    import duel.decision_audit as module
    monkeypatch.setattr(module,'MAX_AUDIT_BYTES',10)
    journal=DecisionJournal(tmp_path/'limited');journal.append('test',answer='2')
    assert journal.unavailable
