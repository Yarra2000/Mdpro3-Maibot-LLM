"""Online feedback must never reuse a previous game's same-ID receipts."""
import json
import sys
from pathlib import Path
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lab_experimental_imports import audit
capture_trace_anchor = audit.capture_trace_anchor
live_execution_report = audit.live_execution_report
from test_decision_audit import receipts


def append(prefix, events):
    with Path(str(prefix) + '.trace.jsonl').open('a', encoding='utf8') as handle:
        for row in events:
            handle.write(json.dumps({'schema': 1, **row}) + '\n')


def setup(prefix):
    append(prefix, [{'event': 'question_emitted', 'question_id': 19}])
    return {'question': {'id': '19', 'kind': 'select_card'}, 'kind': 'select_card',
            'answer': '2', 'status': 'answered', 'memory_trace_anchor': capture_trace_anchor(prefix)}


def test_only_current_instance_complete_verified_receipts_are_feedback(tmp_path):
    p = tmp_path / 'brain'
    append(p, receipts())  # Same ID and answer, but a previous duel.
    previous = setup(p)
    report = live_execution_report(p, previous)
    assert report['decisions'][0]['status'] == 'unconfirmed'
    append(p, receipts())
    report = live_execution_report(p, previous)
    assert report['decisions'][0]['status'] == 'client_selection_submitted'
    assert report['decisions'][0]['server_acceptance_confirmed'] is False


@pytest.mark.parametrize('change', ['missing_anchor', 'truncated', 'rotated', 'same_id_emitted', 'wrong_wire'])
def test_stale_or_inconsistent_receipts_never_claim_submission(tmp_path, change):
    p = tmp_path / 'brain'; previous = setup(p); path = Path(str(p) + '.trace.jsonl')
    if change == 'missing_anchor':
        previous['memory_trace_anchor'] = None
    if change == 'truncated':
        previous['memory_trace_anchor']['offset'] = 999999
    if change == 'rotated':
        previous['memory_trace_anchor']['inode'] += 1
    if change == 'same_id_emitted':
        append(p, [{'event': 'question_emitted', 'question_id': 19}])
    events = receipts()
    if change == 'wrong_wire':
        events[-1]['payload_hex'] = '0100'
    append(p, events)
    assert all(row['status'] != 'client_selection_submitted'
               for row in live_execution_report(p, previous)['decisions'])


def test_partial_last_line_and_other_question_not_counted(tmp_path):
    p = tmp_path / 'brain'; previous = setup(p)
    append(p, [{'event': 'answer_read', 'question_id': 18, 'answer': '2'}])
    with Path(str(p) + '.trace.jsonl').open('a') as handle:
        handle.write(json.dumps({'schema': 1, 'event': 'answer_read', 'question_id': 19, 'answer': '2'}))
    assert live_execution_report(p, previous)['decisions'][0]['status'] == 'unconfirmed'


def test_tail_budget_may_drop_evidence_but_not_guess_it(tmp_path):
    p = tmp_path / 'brain'; previous = setup(p)
    append(p, receipts())
    append(p, [{'event': 'noise', 'data': 'x' * 5000}])
    assert live_execution_report(p, previous, max_bytes=1024)['decisions'][0]['status'] == 'unconfirmed'


def test_correlated_fallback_remains_distinct(tmp_path):
    p = tmp_path / 'brain'; previous = setup(p)
    append(p, [{'event': 'fallback', 'related_question_id': 19, 'reason': 'timeout'},
               {'event': 'fallback', 'related_question_id': 17, 'reason': 'unrelated'}])
    report = live_execution_report(p, previous)
    assert len(report['fallbacks']) == 1
    assert report['fallbacks'][0]['related_question_id'] == 19
