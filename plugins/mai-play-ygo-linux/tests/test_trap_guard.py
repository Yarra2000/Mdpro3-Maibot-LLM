"""Real incident fixtures and fail-open resource/chain boundary regressions."""
from pathlib import Path
import copy
import json
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from duel.board_state import parse_board_state
from duel.trap_guard import guard_trap_answer, render_trap_advice


def case(name='self_chain_q58'):
    data = json.loads((Path(__file__).parent / 'fixtures/trap_resources_20261027.json').read_text(encoding='utf8'))['cases'][name]
    return data['question'], data['state']


def prepared(question, state):
    question = {**question, 'state': json.dumps(state, ensure_ascii=False)}
    return question, parse_board_state(question['state'])


def apply(question, state, answer='1', **kwargs):
    question, board = prepared(question, state)
    return guard_trap_answer(question, board, answer, **kwargs)


def test_real_duplicate_set_q47_preserves_the_second_copy_and_enters_battle():
    question, state = case('duplicate_set_q47')
    original = copy.deepcopy((question, state))
    result = apply(question, state)
    assert result['changed'] and result['answer'] == '2' and result['original_answer'] == '1'
    assert result['reason'] == 'preserve_redundant_psychic_mirror_set'
    assert result['evidence']['existing_sequences'] == [1]
    assert result['evidence']['hand_count'] == 2
    assert (question, state) == original


def test_real_first_trap_q57_remains_legal_and_untouched():
    question, state = case('first_response_q57')
    assert not apply(question, state)['changed']
    question, board = prepared(question, state)
    assert render_trap_advice(question, board) == ''


def test_real_self_chain_q58_skips_only_the_second_pending_copy():
    question, state = case()
    original = copy.deepcopy((question, state))
    result = apply(question, state)
    assert result['changed'] and result['answer'] == '0' and result['original_answer'] == '1'
    assert result['reason'] == 'avoid_duplicate_pending_psychic_mirror'
    assert result['evidence']['first_sequence'] == 1 and result['evidence']['second_sequence'] == 2
    assert result['evidence']['first_chain_index'] == 1 and result['evidence']['attack_event_seq'] == 114
    assert (question, state) == original


@pytest.mark.parametrize('name', ['self_chain_q58', 'duplicate_set_q47', 'set_q43'])
@pytest.mark.parametrize('mutation', ['gospel', 'unknown_card', 'unknown_count', 'hidden_banished',
                                     'unknown_banished', 'wrong_owner'])
def test_visible_outside_replacement_or_unverified_resources_preserve_two_wipes(name, mutation):
    if name == 'set_q43':
        data = json.loads((Path(__file__).parent / 'fixtures/spheres_refresh_20261027.json').read_text(encoding='utf8'))
        question, state, answer = data['question'], data['state'], '3'
    else:
        question, state = case(name)
        answer = '1'
    opponent = state['players'][1]
    if mutation == 'unknown_count':
        opponent['counts']['grave'] = None
    elif mutation == 'wrong_owner':
        opponent['zones']['grave'][0]['owner'] = 0
    elif mutation in {'hidden_banished', 'unknown_banished'}:
        card = dict(opponent['zones']['grave'][0], zone='banished', sequence=0)
        if mutation == 'hidden_banished': card.update(known=False, code=0, position=10)
        else: card['code'] = 12345678
        opponent['zones']['banished'] = [card]
        opponent['counts']['banished'] = 1
    else:
        card = dict(opponent['zones']['grave'][0], code=6853254 if mutation == 'gospel' else 12345678,
                    sequence=len(opponent['zones']['grave']))
        opponent['zones']['grave'].append(card)
        opponent['counts']['grave'] += 1
    result = apply(question, state, answer)
    assert not result['changed'] and result['answer'] == answer
    assert result['skipped_reason'] == 'outside_destruction_replacement_unverified'


@pytest.mark.parametrize('name', ['self_chain_q58', 'duplicate_set_q47'])
def test_only_verified_empty_outside_resources_are_also_safe(name):
    question, state = case(name)
    for zone in ('grave', 'banished'):
        state['players'][1]['zones'][zone] = []
        state['players'][1]['counts'][zone] = 0
    assert apply(question, state)['changed']


def test_real_q43_uses_verified_spheres_preservation_instead_of_redundant_set():
    data = json.loads((Path(__file__).parent / 'fixtures/spheres_refresh_20261027.json').read_text(encoding='utf8'))
    result = apply(data['question'], data['state'], '3')
    assert result['changed'] and result['answer'] == '4' and result['original_answer'] == '3'
    assert result['evidence']['mode'] == 'verified_spheres_preservation'
    assert result['evidence']['optional_upgrade_code'] == 29301450
    assert result['evidence']['tactical_optimality_proven'] is False
    question, board = prepared(data['question'], data['state'])
    assert '可能放弃本次S:P升级' in render_trap_advice(question, board)


@pytest.mark.parametrize('mutation', ['ordinary_summon', 'activation', 'other_extra', 'another_action',
                                     'old_spheres', 'main_zone_spheres', 'disabled_spheres', 'unknown_spheres',
                                     'no_fresh_events', 'different_partner'])
def test_q43_preservation_exception_requires_the_exact_verified_resource_scene(mutation):
    data = json.loads((Path(__file__).parent / 'fixtures/spheres_refresh_20261027.json').read_text(encoding='utf8'))
    question, state = data['question'], data['state']
    if mutation == 'ordinary_summon': question['action_card'] = question['action_card'].replace('29301450;SpSummon', '29301450;Summon')
    elif mutation == 'activation': question['action_card'] = question['action_card'].replace('29301450;SpSummon', '29301450;Activate')
    elif mutation == 'other_extra': question['action_card'] = question['action_card'].replace('29301450;', '99999999;')
    elif mutation == 'another_action': question['option'] += '\n6;发动其他卡'; question['action_card'] += '\n6;10045474;Activate;0'
    elif mutation == 'no_fresh_events': state['events'] = []
    elif mutation == 'different_partner': state['players'][0]['zones']['monster'][0]['code'] = 88453933
    else:
        spheres = next(card for card in state['players'][0]['zones']['monster'] if card['code'] == 24361622)
        if mutation == 'old_spheres': spheres['special_summoned'] = False
        elif mutation == 'main_zone_spheres': spheres['sequence'] = 4
        elif mutation == 'disabled_spheres': spheres['disabled'] = True
        elif mutation == 'unknown_spheres': spheres['disabled'] = None
    result = apply(question, state, '3')
    assert not result['changed'] and result['answer'] == '3'


@pytest.mark.parametrize('operation', ['Activate', 'Summon', 'SpSummon', 'SetSpell'])
def test_duplicate_set_never_skips_an_independent_available_action(operation):
    question, state = case('duplicate_set_q47')
    question['option'] += '\n4;另一个合法动作'
    question['action_card'] += f'\n4;10045474;{operation};0'
    assert not apply(question, state)['changed']


@pytest.mark.parametrize('mutation', [
    'disabled_existing', 'unknown_disabled', 'faceup_existing', 'other_trap', 'stolen_existing',
    'unknown_existing', 'no_existing', 'incomplete_spells', 'incomplete_hand', 'duplicate_sequence',
    'hand_limit', 'empty_hand_benefit', 'hand_source_missing', 'hand_source_duplicate',
    'opponent_five_faceup', 'opponent_count_unknown', 'opponent_turn', 'wrong_phase', 'chain_pending',
])
def test_duplicate_set_exceptions_preserve_original(mutation):
    question, state = case('duplicate_set_q47')
    own = state['players'][0]
    existing = own['zones']['spell'][1]
    if mutation == 'disabled_existing': existing['disabled'] = True
    elif mutation == 'unknown_disabled': existing['disabled'] = None
    elif mutation == 'faceup_existing': existing['position'] = 5
    elif mutation == 'other_trap': existing['code'] = 10045474
    elif mutation == 'stolen_existing': existing['owner'] = 1
    elif mutation == 'unknown_existing': existing.update(known=False, code=0)
    elif mutation == 'no_existing': own['zones']['spell'].pop(); own['counts']['spell'] -= 1
    elif mutation == 'incomplete_spells': own['counts']['spell'] = None
    elif mutation == 'incomplete_hand': own['counts']['hand'] = None
    elif mutation == 'duplicate_sequence': existing['sequence'] = 0
    elif mutation == 'hand_limit':
        own['zones']['hand'] += [{**own['zones']['hand'][0], 'sequence': i} for i in range(2, 7)]
        own['counts']['hand'] = 7
    elif mutation == 'empty_hand_benefit': own['zones']['hand'] = own['zones']['hand'][1:]; own['counts']['hand'] = 1
    elif mutation == 'hand_source_missing': own['zones']['hand'][1]['code'] = 10045474
    elif mutation == 'hand_source_duplicate': own['zones']['hand'][0]['code'] = 66247040
    elif mutation == 'opponent_five_faceup':
        enemy = state['players'][1]
        card = enemy['zones']['monster'][0]
        enemy['zones']['monster'] = [{**card, 'sequence': i} for i in range(5)]
        enemy['counts']['monster'] = 5
    elif mutation == 'opponent_count_unknown': state['players'][1]['counts']['spell'] = None
    elif mutation == 'opponent_turn': state['turn_player'] = 1
    elif mutation == 'wrong_phase': state['phase'] = 512
    elif mutation == 'chain_pending': state['chain_depth'] = 1
    result = apply(question, state)
    assert not result['changed'] and result['answer'] == '1'


def test_main_two_duplicate_set_can_use_only_the_actual_end_main_choice():
    question, state = case('duplicate_set_q47')
    state['phase'] = 256
    question['option'] = '1;盖放 神圣心灵防护罩\n3;结束主要阶段'
    assert apply(question, state)['answer'] == '3'


@pytest.mark.parametrize('mutation', ['no_exit', 'duplicate_exit', 'unknown_exit', 'menu_index_duplicate', 'action_index_duplicate'])
def test_set_menu_ambiguity_is_not_repaired(mutation):
    question, state = case('duplicate_set_q47')
    if mutation == 'no_exit': question['option'] = question['option'].splitlines()[0]
    elif mutation == 'duplicate_exit': question['option'] = '1;盖放\n2;进入战斗阶段\n3;进入战斗阶段'
    elif mutation == 'unknown_exit': question['option'] = '1;盖放\n2;未知动作'
    elif mutation == 'menu_index_duplicate': question['option'] += '\n1;重复'
    elif mutation == 'action_index_duplicate': question['action_card'] += '\n' + question['action_card']
    assert not apply(question, state)['changed']


@pytest.mark.parametrize('mutation', [
    'first_disabled', 'first_unknown_disabled', 'first_facedown', 'first_missing', 'second_faceup',
    'second_disabled', 'second_owner', 'first_owner', 'same_sequence', 'wrong_source_code',
    'wrong_source_player', 'wrong_source_location', 'different_description', 'apply_effect_offset',
    'enemy_response', 'partial_chain', 'solving', 'no_chain', 'not_attack_phase', 'not_enemy_turn',
    'missing_attack', 'different_attack', 'events_gap', 'later_event_missing', 'intervening_move',
    'intervening_chain_end', 'event_unknown_source', 'event_wrong_source', 'event_disabled_source',
    'attacker_moved', 'attacker_hidden', 'opponent_monsters_unknown', 'backrow_unknown',
])
def test_self_chain_exceptions_never_force_decline(mutation):
    question, state = case()
    first, second = state['players'][0]['zones']['spell'][1:]
    if mutation == 'first_disabled': first['disabled'] = True
    elif mutation == 'first_unknown_disabled': first['disabled'] = None
    elif mutation == 'first_facedown': first['position'] = 10
    elif mutation == 'first_missing': state['players'][0]['zones']['spell'].pop(1); state['players'][0]['counts']['spell'] -= 1
    elif mutation == 'second_faceup': second['position'] = 5
    elif mutation == 'second_disabled': second['disabled'] = True
    elif mutation == 'second_owner': second['owner'] = 1
    elif mutation == 'first_owner': first['owner'] = 1
    elif mutation == 'same_sequence': question['option'] = question['option'].replace('sequence=2', 'sequence=1')
    elif mutation == 'wrong_source_code': state['chain'][0]['code'] = 10045474
    elif mutation == 'wrong_source_player': state['chain'][0]['player'] = 1
    elif mutation == 'wrong_source_location': state['chain'][0]['location'] = 16
    elif mutation == 'different_description': state['chain'][0]['description'] += 1
    elif mutation == 'apply_effect_offset': question['option'] = question['option'].replace('1059952624', '1059952625')
    elif mutation == 'enemy_response': state['chain'].append({'code': 24299458, 'player': 1, 'location': 8, 'sequence': 2, 'description': 0}); state['chain_depth'] = 2
    elif mutation == 'partial_chain': state['chain_depth'] = 2
    elif mutation == 'solving': state['solving_chain_index'] = 1
    elif mutation == 'no_chain': state.update(chain=[], chain_depth=0)
    elif mutation == 'not_attack_phase': state['phase'] = 4
    elif mutation == 'not_enemy_turn': state['turn_player'] = 0
    elif mutation == 'missing_attack': state['events'] = state['events'][1:]
    elif mutation == 'different_attack': state['events'].append({**copy.deepcopy(state['events'][0]), 'seq': 117}); state['event_seq'] = 117
    elif mutation == 'events_gap': state['events'].pop(1)
    elif mutation == 'later_event_missing': state['event_seq'] += 1
    elif mutation in ('intervening_move', 'intervening_chain_end'):
        state['event_seq'] += 1
        event = {'seq': 117, 'kind': 'chain_end', 'player': -1, 'turn': 4, 'phase': 8}
        if mutation == 'intervening_move': event.update(kind='move', player=1, from_player=1, from_zone='hand', to_zone='spell')
        state['events'].append(event)
    elif mutation == 'event_unknown_source': state['events'][-1]['card'].update(known=False, code=0)
    elif mutation == 'event_wrong_source': state['events'][-1]['card']['sequence'] = 2
    elif mutation == 'event_disabled_source': state['events'][-1]['card']['disabled'] = True
    elif mutation == 'attacker_moved': state['players'][1]['zones']['monster'][1]['sequence'] = 4
    elif mutation == 'attacker_hidden': state['events'][0]['card'].update(known=False, code=0)
    elif mutation == 'opponent_monsters_unknown': state['players'][1]['counts']['monster'] = None
    elif mutation == 'backrow_unknown': state['players'][0]['counts']['spell'] = None
    result = apply(question, state)
    assert not result['changed'] and result['answer'] == '1'


@pytest.mark.parametrize('mutation', ['forced_selected', 'forced_other', 'no_cancel', 'missing_cancel',
                                      'missing_source_metadata', 'duplicate_metadata', 'duplicate_index', 'noncanonical_index'])
def test_decline_must_be_explicitly_legal_in_a_complete_activation_menu(mutation):
    question, state = case()
    if mutation == 'forced_selected': question['option'] = question['option'].replace('forced=0', 'forced=1', 1)
    elif mutation == 'forced_other': question['option'] = question['option'].rsplit('forced=0', 1)[0] + 'forced=1'
    elif mutation == 'no_cancel': question['cancelable'] = '0'
    elif mutation == 'missing_cancel': question.pop('cancelable')
    elif mutation == 'missing_source_metadata': question['option'] = question['option'].replace(';controller=0', '', 1)
    elif mutation == 'duplicate_metadata': question['option'] = question['option'].replace(';forced=0', ';forced=0;forced=0', 1)
    elif mutation == 'duplicate_index': question['option'] += '\n' + question['option'].splitlines()[0]
    elif mutation == 'noncanonical_index': question['option'] = '01' + question['option'][1:]
    assert not apply(question, state)['changed']


@pytest.mark.parametrize('answer', ['0', '2', '99', 'bad', '1,2'])
def test_other_choices_are_never_rewritten(answer):
    question, state = case()
    assert apply(question, state, answer)['answer'] == answer


def test_verified_original_print_alias_uses_the_same_real_effect_description():
    question, state = case()
    question = {key: value.replace('66247040', '66247039') for key, value in question.items()}
    state = json.loads(json.dumps(state).replace('66247040', '66247039'))
    assert apply(question, state)['answer'] == '0'


def test_guard_does_not_reuse_stale_board_or_legacy_chain_text():
    question, state = case()
    question, board = prepared(question, state)
    changed = copy.deepcopy(state); changed['chain'] = []; changed['chain_depth'] = 0
    question['state'] = json.dumps(changed)
    question['chain'] = '66247040;旧文字;0'
    assert not guard_trap_answer(question, board, '1')['changed']
    assert render_trap_advice(question, board) == ''


@pytest.mark.parametrize('name', ['self_chain_q58', 'duplicate_set_q47'])
def test_switch_and_invalid_snapshot_preserve_answer(name):
    question, state = case(name)
    assert not apply(question, state, enabled=False)['changed']
    question, board = prepared(question, state)
    question['state'] = 'invalid'
    assert not guard_trap_answer(question, board, '1')['changed']
    assert render_trap_advice(question, board) == ''


def test_advice_describes_the_actual_card_and_preserves_tactical_exceptions():
    question, state = case()
    question, board = prepared(question, state)
    text = render_trap_advice(question, board)
    assert '含魔法/陷阱，不只是攻击怪兽' in text
    assert '对方表侧卡达5张以上' in text and '盖放当回合也可发动' in text
    assert '不能直接攻击' in text and '第一张已被无效' in text
    assert '不同攻击或新出现的独立收益' in text and '强制效果或不可取消' in text
    assert '复活之福音' in text and '第一张未无效不等于第二张没有收益' in text
    assert '先无效场上效果不保证消除墓地代破或一切抗性' in text
    assert '必须不发动' not in text


def test_no_blanket_rule_for_different_target_traps_or_material_questions():
    question, state = case()
    question['option'] = question['option'].replace('66247040', '10045474')
    assert not apply(question, state)['changed']
    question, board = prepared(question, state)
    assert render_trap_advice(question, board) == ''
    question['kind'] = 'select_card'
    assert not guard_trap_answer(question, board, '1')['changed']
