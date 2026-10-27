"""Recorded first selection and explicitly synthetic second-selection branches."""
import copy
import json
import os
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from duel.board_state import parse_board_state
from duel.link_material_guard import (CHAMBER, DISTILL, LADYS, MAX_TRACE_BYTES, MAX_QUESTION_BYTES, guard_link_material_answer,
                                      render_link_material_advice)


@pytest.fixture
def case():
    return json.loads((Path(__file__).parent / 'fixtures/ladys_link_material_20261027.json').read_text(encoding='utf8'))


def lines(question):
    return [key + '=' + value for key, text in question.items() for value in text.splitlines()]


def session(tmp_path, case, current='38', *, synthetic_first=None):
    """Synthetic branches alter q38 submission and q39 candidates explicitly."""
    case = copy.deepcopy(case)
    questions = {qid: dict(q, state=json.dumps(case['state'], ensure_ascii=False))
                 for qid, q in case['questions'].items()}
    rows = copy.deepcopy(case['trace'])
    if synthetic_first is not None:
        # This is NOT a recorded continuation: native engine validation is separate.
        assert current == '39'
        assert synthetic_first in {DISTILL, CHAMBER}
        chosen = {'index': 2 if synthetic_first == DISTILL else 3, 'code': synthetic_first,
                  'controller': 0, 'location': 4, 'sequence': 1 if synthetic_first == DISTILL else 2}
        remaining = ('2;32600024;半龙女仆·寝室龙女;500;1800;0;4;2' if synthetic_first == DISTILL else
                     '2;16960120;半龙女仆·蒸馏室龙女;500;1700;0;4;1')
        questions['39']['option'] = '1;48658295;半龙女仆·贴身龙女;2000;3000;0;4;0\n' + remaining
        for row in rows:
            if row.get('question_id') == 38 and row['event'] == 'answer_read':
                row['answer'] = str(chosen['index'])
            elif row.get('question_id') == 38 and row['event'] in {'selection_decoded', 'selection_final'}:
                row['selected'] = [dict(chosen, wire_index=chosen['index']-1 if row['event'] == 'selection_final' else None)]
            elif row.get('question_ids') == [38]:
                row['payload_hex'] = bytes([1, chosen['index']-1]).hex()
    active = []
    for row in rows:
        row['created_at_ms'] = 1_000_000 + row['sequence']
        if row['event'] == 'question_emitted':
            row['question_lines'] = lines(questions[str(row['question_id'])])
        active.append(row)
        if row['event'] == 'question_emitted' and str(row['question_id']) == current:
            break
    prefix = tmp_path / 'test-duel'
    q = questions[current]
    write_files(prefix, q, active)
    return prefix, q, parse_board_state(q['state']), active


def write_files(prefix, q, rows):
    Path(str(prefix) + '.q').write_text('\n'.join(lines(q)) + '\n', encoding='utf8')
    stamp = rows[-1]['created_at_ms'] / 1000
    os.utime(str(prefix) + '.q', (stamp, stamp))
    Path(str(prefix) + '.trace.jsonl').write_text(''.join(json.dumps(row, ensure_ascii=False) + '\n' for row in rows), encoding='utf8')


def test_recorded_q38_preserves_ladys_using_actual_current_distill_index(case, tmp_path):
    prefix, q, board, rows = session(tmp_path, case)
    result = guard_link_material_answer(q, board, '1', prefix=prefix)
    assert result['changed'] and result['answer'] == '2'
    assert result['reason'] == 'preserve_ladys_in_verified_spheres_materials'
    assert result['evidence']['summon_code'] == 24361622
    assert result['evidence']['replacement'] == {'index': 2, 'code': DISTILL, 'controller': 0, 'location': 4, 'sequence': 1}
    assert result['evidence']['server_acceptance_confirmed'] is False
    assert '候选2' in render_link_material_advice(q, board, prefix=prefix)


@pytest.mark.parametrize('first,second', [(DISTILL, CHAMBER), (CHAMBER, DISTILL)])
def test_synthetic_second_material_uses_remaining_small_dragon_and_preserves_ladys(case, tmp_path, first, second):
    prefix, q, board, rows = session(tmp_path, case, '39', synthetic_first=first)
    result = guard_link_material_answer(q, board, '1', prefix=prefix)
    assert result['answer'] == '2' and result['evidence']['material_number'] == 2
    assert result['evidence']['consumed_material']['code'] == first
    assert result['evidence']['replacement']['code'] == second


def test_recorded_q39_does_not_pretend_to_undo_already_consumed_ladys(case, tmp_path):
    prefix, q, board, rows = session(tmp_path, case, '39')
    result = guard_link_material_answer(q, board, '1', prefix=prefix)
    assert not result['changed'] and result['skipped_reason'] == 'cannot_restore_consumed_core'
    assert result['evidence']['consumed_material']['code'] == LADYS
    assert '无法撤回' in render_link_material_advice(q, board, prefix=prefix)


@pytest.mark.parametrize('answer', ['2', '3', '0', '999', '1,2'])
def test_does_not_change_other_answers(case, tmp_path, answer):
    prefix, q, board, _ = session(tmp_path, case)
    assert guard_link_material_answer(q, board, answer, prefix=prefix)['answer'] == answer


def test_disabled_guard_never_reads_missing_files(case, tmp_path):
    q = case['questions']['38']
    assert guard_link_material_answer(q, None, '1', prefix=tmp_path/'missing', enabled=False)['skipped_reason'] == 'disabled'


def test_candidate_order_and_indices_are_resolved_by_identity(case, tmp_path):
    q = case['questions']['38']
    original = q['option'].splitlines()
    q['option'] = '\n'.join(['8;' + original[2].partition(';')[2],
                             '5;' + original[0].partition(';')[2],
                             '7;' + original[1].partition(';')[2]])
    prefix, q, board, _ = session(tmp_path, case)
    assert guard_link_material_answer(q, board, '5', prefix=prefix)['answer'] == '7'


@pytest.mark.parametrize('change', ['other_summon', 'wrong_wire', 'wrong_summon_slot', 'wrong_answer', 'no_answer', 'fallback',
                                   'batched_wire', 'wrong_qid', 'sequence_gap', 'session_reset', 'backward_time'])
def test_idle_intent_must_be_confirmed_and_consecutive(case, tmp_path, change):
    prefix, q, board, rows = session(tmp_path, case)
    if change == 'other_summon': rows[0]['question_lines'] = [s.replace('1;24361622;SpSummon;0', '1;29301450;SpSummon;0') for s in rows[0]['question_lines']]
    elif change == 'wrong_wire': rows[2]['payload_hex'] = '05000000'
    elif change == 'wrong_summon_slot': rows[2]['payload_hex'] = '01000200'
    elif change == 'wrong_answer': rows[1]['answer'] = '3'
    elif change == 'no_answer': rows.pop(1)
    elif change == 'fallback': rows[2]['fallback_reasons'] = ['idle_action:invalid']
    elif change == 'batched_wire': rows[2]['question_ids'] = [36, 37]
    elif change == 'wrong_qid': rows[1]['question_id'] = 36
    elif change == 'sequence_gap': rows[1]['sequence'] += 1
    elif change == 'session_reset': rows[1]['sequence'] = 1
    elif change == 'backward_time': rows[1]['created_at_ms'] -= 2
    write_files(prefix, q, rows)
    assert not guard_link_material_answer(q, board, '1', prefix=prefix)['changed']
    assert render_link_material_advice(q, board, prefix=prefix) == ''


@pytest.mark.parametrize('change', ['repaired', 'wrong_decoded', 'wrong_final', 'wrong_wire', 'matching_wrong_wire_index', 'missing_final', 'wrong_candidates'])
def test_second_step_requires_actual_consumption_of_first_low_dragon(case, tmp_path, change):
    prefix, q, board, rows = session(tmp_path, case, '39', synthetic_first=DISTILL)
    if change == 'repaired': rows[6]['repaired_by_script'] = True
    elif change == 'wrong_decoded': rows[5]['selected'][0]['sequence'] = 2
    elif change == 'wrong_final': rows[6]['selected'][0]['code'] = LADYS
    elif change == 'wrong_wire': rows[7]['payload_hex'] = '0100'
    elif change == 'matching_wrong_wire_index':
        rows[6]['selected'][0]['wire_index'] = 0
        rows[7]['payload_hex'] = '0100'
    elif change == 'missing_final': rows.pop(6)
    elif change == 'wrong_candidates': q['option'] = q['option'].splitlines()[0]
    write_files(prefix, q, rows)
    assert not guard_link_material_answer(q, board, '1', prefix=prefix)['changed']


@pytest.mark.parametrize('field,value', [('disabled', True), ('disabled', None), ('owner', 1),
                                       ('race', 2), ('attribute', 4), ('level', 7), ('link', 1),
                                       ('position', 2), ('known', False), ('sequence', 5)])
def test_unknown_ineffective_or_different_core_is_not_hard_protected(case, tmp_path, field, value):
    case['state']['players'][0]['zones']['monster'][0][field] = value
    prefix, q, board, _ = session(tmp_path, case)
    assert not guard_link_material_answer(q, board, '1', prefix=prefix)['changed']


@pytest.mark.parametrize('change', ['extra_body', 'missing_count', 'opponent_emz', 'opponent_count_unknown',
                                   'chain', 'opponent_turn', 'battle_phase', 'other_low_dragon', 'unknown_low_race'])
def test_field_and_completion_boundaries(case, tmp_path, change):
    state = case['state']; own = state['players'][0]; opponent = state['players'][1]
    if change == 'extra_body':
        own['zones']['monster'].append(dict(own['zones']['monster'][1], sequence=3));own['counts']['monster'] = 4
    elif change == 'missing_count': own['counts']['monster'] = None
    elif change == 'opponent_emz': opponent['zones']['monster'][0]['sequence'] = 5
    elif change == 'opponent_count_unknown': opponent['counts']['monster'] = None
    elif change == 'chain': state['chain_depth'] = 1
    elif change == 'opponent_turn': state['turn_player'] = 1
    elif change == 'battle_phase': state['phase'] = 8
    elif change == 'other_low_dragon': own['zones']['monster'][1]['code'] = 88453933
    elif change == 'unknown_low_race': own['zones']['monster'][1]['race'] = None
    prefix, q, board, _ = session(tmp_path, case)
    assert not guard_link_material_answer(q, board, '1', prefix=prefix)['changed']


@pytest.mark.parametrize('field,value', [('kind','select_tribute'), ('hint','511'), ('tribute','1'),
                                       ('min','0'), ('max','2'), ('selection_source_status','resolving')])
def test_only_one_specific_material_prompt_is_guarded(case, tmp_path, field, value):
    case['questions']['38'][field] = value
    prefix, q, board, _ = session(tmp_path, case)
    assert not guard_link_material_answer(q, board, '1', prefix=prefix)['changed']


@pytest.mark.parametrize('change', ['partial', 'garbage', 'missing', 'stale_timestamp', 'q_changed',
                                   'trace_current_changed', 'extra_event', 'missing_current'])
def test_trace_failure_is_nonblocking_fail_open(case, tmp_path, change):
    prefix, q, board, rows = session(tmp_path, case)
    trace = Path(str(prefix) + '.trace.jsonl')
    if change == 'partial': trace.write_bytes(trace.read_bytes()[:-1])
    elif change == 'garbage': trace.write_bytes(b'invalid json\n')
    elif change == 'missing': trace.unlink()
    elif change == 'stale_timestamp': os.utime(str(prefix)+'.q', (0, 0))
    elif change == 'q_changed': Path(str(prefix)+'.q').write_text('id=1\nkind=idle_action\n',encoding='utf8')
    elif change == 'trace_current_changed':
        rows[-1]['question_lines'][0]='id=999';write_files(prefix,q,rows)
    elif change == 'extra_event':
        rows.append(dict(rows[-1], event='answer_read', sequence=rows[-1]['sequence']+1));write_files(prefix,q,rows)
    elif change == 'missing_current':
        rows.pop();write_files(prefix,q,rows)
    assert guard_link_material_answer(q, board, '1', prefix=prefix)['answer'] == '1'
    assert render_link_material_advice(q, board, prefix=prefix) == ''


def test_same_card_at_wrong_coordinate_is_rejected(case, tmp_path):
    case['questions']['38']['option'] = case['questions']['38']['option'].replace('500;1700;0;4;1', '500;1700;0;4;4')
    prefix, q, board, rows = session(tmp_path, case)
    assert not guard_link_material_answer(q, board, '1', prefix=prefix)['changed']


def test_duplicate_candidate_index_is_rejected(case, tmp_path):
    case['questions']['38']['option'] = case['questions']['38']['option'].replace('2;16960120;', '1;16960120;')
    prefix, q, board, rows = session(tmp_path, case)
    assert not guard_link_material_answer(q, board, '1', prefix=prefix)['changed']


def test_idle_snapshot_cannot_be_borrowed_across_a_board_change(case, tmp_path):
    prefix, q, board, rows = session(tmp_path, case)
    old = json.loads(q['state']);old['event_seq'] += 1
    rows[0]['question_lines'] = [line if not line.startswith('state=') else 'state='+json.dumps(old) for line in rows[0]['question_lines']]
    write_files(prefix,q,rows)
    assert not guard_link_material_answer(q, board, '1', prefix=prefix)['changed']


@pytest.mark.parametrize('extension,limit', [('.q', MAX_QUESTION_BYTES), ('.trace.jsonl', MAX_TRACE_BYTES)])
def test_oversized_local_input_fails_open_before_loading_it(case, tmp_path, extension, limit):
    prefix, q, board, rows = session(tmp_path, case)
    with Path(str(prefix)+extension).open('wb') as handle:
        handle.seek(limit)
        handle.write(b'\n')
    assert guard_link_material_answer(q, board, '1', prefix=prefix)['answer'] == '1'


def test_trace_for_current_qid_cannot_borrow_an_older_session(case, tmp_path):
    prefix, q, board, rows = session(tmp_path, case)
    old = copy.deepcopy(rows)
    for row in old:
        row['created_at_ms'] -= 60_000
    # A reused question ID with an incomplete new transaction must not select
    # the earlier, otherwise valid idle+material sequence.
    current = dict(rows[-1], sequence=1)
    write_files(prefix, q, old + [current])
    assert not guard_link_material_answer(q, board, '1', prefix=prefix)['changed']
