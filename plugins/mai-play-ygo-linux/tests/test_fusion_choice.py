"""Visible-scene preferences keep uncertainty distinct from verified facts."""
from pathlib import Path
from types import SimpleNamespace
import copy
import json
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from duel.board_state import parse_board_state
from duel.fusion_choice import FusionChoiceMemory, guard_fusion_choice_answer, render_fusion_choice_advice


def case():
    value = json.loads((Path(__file__).parent / 'fixtures/dark_fusion_choice_20261028.json').read_text(encoding='utf-8'))
    return value['question'], value['state']


def prepared(question, state):
    question = {**question, 'state': json.dumps(state, ensure_ascii=False)}
    return question, parse_board_state(question['state'])


def apply(question, state, answer='5', **kwargs):
    question, board = prepared(question, state)
    return guard_fusion_choice_answer(question, board, answer, **kwargs)


class Database:
    def __init__(self, effect='', missing=False, unavailable=False):
        self.effect, self.missing, self.unavailable = effect, missing, unavailable

    def card_details(self, codes):
        if self.unavailable:
            raise RuntimeError('test database unavailable')
        return {} if self.missing else {code: SimpleNamespace(effect=self.effect) for code in codes}


def test_recorded_q28_prefers_a_real_sheou_without_inventing_missing_facts():
    question, state = case(); before = copy.deepcopy((question, state))
    result = apply(question, state, database=Database())
    assert result['changed'] and result['answer'] == '1' and result['original_answer'] == '5'
    assert result['reason'] == 'prefer_sheou_over_house_visible_battle_threshold'
    evidence = result['evidence']
    assert evidence['preference_kind'] == 'visible_scene_strategy'
    for name in ('tactical_optimality_proven', 'normal_material_pool_verified', 'attack_permission_verified', 'effect_history_complete', 'event_window_covers_turn'):
        assert evidence[name] is False
    assert evidence['house_remains_in_extra_candidates'] == ['3', '4', '5']
    assert evidence['selected_sheou']['sequence'] == 13
    assert evidence['unknown_opponent_backrow_count'] == 1
    assert evidence['battle_text_checked'] is True
    assert (question, state) == before


@pytest.mark.parametrize('answer', ['3', '4', '5'])
def test_either_house_print_is_eligible_but_same_name_sheou_copies_are_distinct(answer):
    question, state = case()
    assert apply(question, state, answer)['answer'] == '1'


@pytest.mark.parametrize('answer', ['1', '2', '6', '0', '99', '1,2'])
def test_other_choices_including_furious_are_not_overridden(answer):
    question, state = case(); result = apply(question, state, answer)
    assert result['answer'] == answer and not result['changed']


def test_disabled_switch_preserves_the_house_answer():
    question, state = case(); result = apply(question, state, enabled=False)
    assert result['answer'] == '5' and result['skipped_reason'] == 'disabled'


def test_reordered_menu_uses_current_indices_not_a_remembered_one():
    question, state = case(); mapping = {'1': '8', '2': '2', '3': '9', '4': '7', '5': '4', '6': '5'}
    lines = []
    for line in question['option'].splitlines():
        index, rest = line.split(';', 1); lines.append(mapping[index] + ';' + rest)
    question['option'] = '\n'.join(reversed(lines))
    result = apply(question, state, '4')
    assert result['changed'] and result['answer'] == '2' and result['evidence']['selected_sheou']['sequence'] == 12


@pytest.mark.parametrize('mutation', ['duplicate_index', 'duplicate_identity', 'bad_row', 'opponent_option', 'grave_option', 'missing_sheou', 'attack_changed'])
def test_uncertain_or_different_target_menu_preserves_the_original(mutation):
    question, state = case(); rows = [line.split(';') for line in question['option'].splitlines()]
    if mutation == 'duplicate_index': rows[1][0] = rows[0][0]
    elif mutation == 'duplicate_identity': rows[1][7] = rows[0][7]
    elif mutation == 'bad_row': rows[0].pop()
    elif mutation == 'opponent_option': rows[0][5] = '1'
    elif mutation == 'grave_option': rows[0][6] = '16'
    elif mutation == 'missing_sheou': rows = rows[2:]
    elif mutation == 'attack_changed': rows[0][3] = '3400'
    question['option'] = '\n'.join(';'.join(row) for row in rows)
    assert not apply(question, state)['changed']


@pytest.mark.parametrize('field,value', [('kind', 'select_option'), ('hint', '511'), ('min', '2'), ('max', '2'), ('tribute', '1'),
    ('selection_source_status', 'unknown'), ('selection_source_status', 'activating'), ('selection_source_card', '48658295'),
    ('selection_source_description', '992045410'), ('selection_source_player', '1'), ('selection_source_location', '2'), ('selection_source_chain_index', '2')])
def test_other_effects_material_windows_and_unbound_sources_are_untouched(field, value):
    question, state = case(); question[field] = value
    assert not apply(question, state)['changed']
    question, board = prepared(question, state)
    assert render_fusion_choice_advice(question, board) == ''


@pytest.mark.parametrize('mutation', ['opponent_turn', 'main2', 'wrong_solving', 'wrong_chain_card', 'wrong_chain_description', 'wrong_chain_sequence', 'chain_response'])
def test_timing_and_actual_source_are_checked(mutation):
    question, state = case()
    if mutation == 'opponent_turn': state['turn_player'] = 1
    elif mutation == 'main2': state['phase'] = 256
    elif mutation == 'wrong_solving': state['solving_chain_index'] = 0
    elif mutation == 'wrong_chain_card': state['chain'][0]['code'] = 40110009
    elif mutation == 'wrong_chain_description': state['chain'][0]['description'] += 1
    elif mutation == 'wrong_chain_sequence': state['chain'][0]['sequence'] = 2
    else:
        state['chain'].append({**state['chain'][0], 'player': 1}); state['chain_depth'] = 2
    assert not apply(question, state)['changed']


def test_question_board_mismatch_is_not_reused():
    question, state = case(); question, board = prepared(question, state)
    state['players'][0]['lp'] = 7000; question['state'] = json.dumps(state)
    assert not guard_fusion_choice_answer(question, board, '5')['changed']


def test_small_dragon_in_hand_is_still_a_visible_legal_resource():
    question, state = case(); own = state['players'][0]
    lower = own['zones']['monster'].pop(0); lower.update(zone='hand', sequence=0, position=10)
    own['zones']['hand'] = [lower]; own['counts'].update(hand=1, monster=1)
    assert apply(question, state)['changed']


@pytest.mark.parametrize('mutation', ['third_body', 'other_hand_card', 'unknown_hand_count', 'unknown_lower', 'borrowed_lower', 'dark_level', 'dark_race', 'lower_level', 'lower_race', 'disabled', 'unknown_disabled', 'facedown_dark', 'link_material', 'extra_material_resource'])
def test_complex_or_unverified_own_resources_only_receive_advice(mutation):
    question, state = case(); own = state['players'][0]; lower, dark = own['zones']['monster']
    if mutation == 'third_body':
        own['zones']['monster'].append({**lower, 'code': 24799107, 'sequence': 2, 'level': 10}); own['counts']['monster'] = 3
    elif mutation == 'other_hand_card':
        own['zones']['hand'] = [{**lower, 'zone': 'hand', 'sequence': 0, 'position': 10}]; own['counts']['hand'] = 1
    elif mutation == 'unknown_hand_count': own['counts']['hand'] = None
    elif mutation == 'unknown_lower': lower['known'] = False; lower['code'] = 0
    elif mutation == 'borrowed_lower': lower['owner'] = 1
    elif mutation == 'dark_level': dark['level'] = 4
    elif mutation == 'dark_race': dark['race'] = 16
    elif mutation == 'lower_level': lower['level'] = 9
    elif mutation == 'lower_race': lower['race'] = 16
    elif mutation == 'disabled': dark['disabled'] = True
    elif mutation == 'unknown_disabled': lower['disabled'] = None
    elif mutation == 'facedown_dark': dark['position'] = 2
    elif mutation == 'link_material': lower['link'] = 1
    else:
        own['zones']['grave'][0]['code'] = 39980304
    assert not apply(question, state)['changed']


def test_known_level_dragons_need_not_report_a_link_or_rank_of_zero():
    question, state = case()
    for card in state['players'][0]['zones']['monster']:
        card['rank'] = None; card['link'] = None
    assert apply(question, state)['changed']
    state['players'][0]['zones']['monster'][1]['rank'] = 8
    assert not apply(question, state)['changed']


@pytest.mark.parametrize('code,player,turn,expected', [(39980304, 0, 2, False), (58199906, 0, 2, False),
    (24799107, 0, 2, False), (36361633, 1, 2, False), (12607053, 1, 2, False),
    (24799107, 1, 2, True), (24799107, 0, 1, True), (39980304, 0, 1, True)])
def test_observed_effects_keep_player_and_turn_identity(code, player, turn, expected):
    question, state = case(); state['events'][-2] = {
        'seq': 116, 'kind': 'chain_activated', 'player': player, 'turn': turn, 'phase': 4,
        'card': {**state['players'][0]['zones']['monster'][1], 'code': code, 'controller': player, 'owner': player}}
    assert apply(question, state)['changed'] is expected


@pytest.mark.parametrize('mutation', ['all_below', 'all_above', 'defense_position', 'unknown_opponent', 'own_faceup_spell', 'enemy_faceup_spell'])
def test_the_visible_attack_comparison_does_not_apply_to_every_board(mutation):
    question, state = case()
    for card in state['players'][1]['zones']['monster']:
        if mutation == 'all_below': card['attack'] = 2900
        elif mutation == 'all_above': card['attack'] = 4000
        elif mutation == 'defense_position': card['position'] = 4
    if mutation == 'unknown_opponent':
        state['players'][1]['zones']['monster'][0].update(code=0, known=False)
    if mutation == 'own_faceup_spell': state['players'][0]['zones']['spell'][0]['position'] = 5
    if mutation == 'enemy_faceup_spell': state['players'][1]['zones']['spell'][0]['position'] = 5
    assert not apply(question, state)['changed']


@pytest.mark.parametrize('database', [Database('这张卡不能被战斗破坏。'), Database('对方不能进行攻击宣言。'), Database(missing=True), Database(unavailable=True)])
def test_known_special_battle_effects_or_missing_requested_card_text_preserve_choice(database):
    question, state = case()
    assert not apply(question, state, database=database)['changed']


def test_advice_explains_actual_choices_and_never_claims_automatic_house_float():
    question, state = case(); question, board = prepared(question, state)
    advice = render_fusion_choice_advice(question, board, Database())
    for text in ('当前候选：1、2', '管家当前候选：3、4、5', '不是选择素材', '耀光不是被解就自动换管家', '未知本回合效果次数不能当作未用', '不是最优性证明', '未确认完整素材池', '狂怒龙'):
        assert text in advice


def test_changeover_comparison_is_advisory_without_applying_dark_end_preference():
    question, state = case()
    question.update(selection_source_card='40110009', selection_source_location='8', selection_source_description='641760144')
    state['chain'][0].update(code=40110009, location=8, description=641760144)
    question, board = prepared(question, state)
    assert render_fusion_choice_advice(question, board)
    assert not guard_fusion_choice_answer(question, board, '5')['changed']


@pytest.mark.parametrize('code,player', [(39980304, 0), (58199906, 0), (24799107, 0), (36361633, 1), (12607053, 1)])
def test_observed_positive_evidence_survives_the_rolling_event_window(code, player):
    question, state = case(); prior = copy.deepcopy(state); prior['event_seq'] = 100
    prior['events'] = [{'seq': 100, 'kind': 'chain_activated', 'player': player, 'turn': 2, 'phase': 4,
                       'card': {**state['players'][0]['zones']['monster'][1], 'code': code, 'controller': player, 'owner': player}}]
    memory = FusionChoiceMemory(); memory.observe(prepared(question, prior)[1])
    memory.observe(None)
    question, board = prepared(question, state); memory.observe(board)
    result = guard_fusion_choice_answer(question, board, '5', memory=memory)
    assert not result['changed']
    assert result['evidence']['observed_contraindications'] == [{'player': player, 'code': code}]
    assert result['evidence']['effect_history_complete'] is False


@pytest.mark.parametrize('code,player', [(39980304, 0), (58199906, 0), (24799107, 0), (36361633, 1), (12607053, 1)])
def test_visible_chain_positive_evidence_survives_without_an_activation_event(code, player):
    question, state = case(); prior = copy.deepcopy(state)
    prior['event_seq'] = 100; prior['events'] = []
    prior['chain'][0].update(code=code, player=player)
    memory = FusionChoiceMemory(); memory.observe(prepared(question, prior)[1])
    question, board = prepared(question, state); memory.observe(board)
    result = guard_fusion_choice_answer(question, board, '5', memory=memory)
    assert not result['changed']
    assert result['evidence']['observed_contraindications'] == [{'player': player, 'code': code}]


def test_only_an_observed_forward_turn_change_clears_memory():
    question, state = case(); remembered = copy.deepcopy(state)
    remembered['event_seq'] = 200
    remembered['events'] = [{'seq': 200, 'kind': 'chain_activated', 'player': 0, 'turn': 2, 'phase': 4,
                            'card': {**state['players'][0]['zones']['monster'][1], 'code': 39980304}}]
    memory = FusionChoiceMemory(); memory.observe(prepared(question, remembered)[1])
    state['turn'] = 3
    state['turn_facts']['turn'] = 3
    state['event_seq'] = 300
    state['events'] = []
    question, board = prepared(question, state); memory.observe(board)
    assert guard_fusion_choice_answer(question, board, '5', memory=memory)['changed']
    assert memory.evidence()['observed_activations'] == []


@pytest.mark.parametrize('regression', ['event_sequence', 'turn'])
def test_regression_preserves_positive_evidence_and_blocks_until_a_real_new_turn(regression):
    question, state = case(); observed = copy.deepcopy(state)
    observed['event_seq'] = 200
    observed['events'] = [{'seq': 200, 'kind': 'chain_activated', 'player': 0, 'turn': 2, 'phase': 4,
                          'card': {**state['players'][0]['zones']['monster'][1], 'code': 39980304}}]
    memory = FusionChoiceMemory(); memory.observe(prepared(question, observed)[1])
    if regression == 'turn':
        state['turn'] = 1; state['turn_facts']['turn'] = 1; state['events'] = []
    question, board = prepared(question, state); memory.observe(board)
    assert not guard_fusion_choice_answer(question, board, '5', memory=memory)['changed']
    assert memory.evidence()['observed_activations'] == [{'player': 0, 'code': 39980304}]
    assert memory.evidence()['anomaly']
    state['turn'] = 2; state['turn_facts']['turn'] = 2; state['event_seq'] = 201; state['events'] = []
    question, board = prepared(question, state); memory.observe(board)
    assert guard_fusion_choice_answer(question, board, '5', memory=memory)['skipped_reason'] == 'observed_effect_memory_regressed'
    state['turn'] = 3; state['turn_facts']['turn'] = 3; state['event_seq'] = 300
    question, board = prepared(question, state); memory.observe(board)
    assert guard_fusion_choice_answer(question, board, '5', memory=memory)['changed']


def test_unobserved_current_snapshot_does_not_reuse_a_stale_memory_scope():
    question, state = case(); memory = FusionChoiceMemory()
    question, board = prepared(question, state)
    result = guard_fusion_choice_answer(question, board, '5', memory=memory)
    assert not result['changed'] and result['skipped_reason'] == 'observed_effect_memory_not_current'
