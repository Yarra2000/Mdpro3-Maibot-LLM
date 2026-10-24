"""A route match is an option, not evidence of a model's strategic intent."""
from types import SimpleNamespace

import pytest

from test_combo_routes import CODES, board, book, card, idle, select
from duel.combo_routes import ComboRouteEngine


CHAMBER='dragonmaid-basic/chamber-sheou'
PARLOR='dragonmaid-basic/parlor-sheou'


def comparison_question(qid='1'):
    q=idle(qid)
    q['option']+='\n8;客厅通常召唤'
    q['action_card']+=f'\n8;{CODES["parlor"]};Summon;0'
    return q


def comparison_board(**kwargs):
    return board(hand=['chamber','parlor','tinkhec'],**kwargs)


@pytest.mark.parametrize('turn',[0,1,5])
def test_cold_start_without_matching_plan_preserves_baseline_hint_exactly(turn):
    engine=ComboRouteEngine(book())
    assert engine.evidence()['reevaluation_reason'] is None
    text=engine.render(idle(),board(turn=turn))
    # This is the pre-comparison engine's full hint for the same empty board.
    assert text=='【Combo路线进度】状态：no_matching_action'
    assert engine.evidence()['reevaluation_reason'] is None
    assert not engine.comparison_candidates and not engine.journal


def test_new_turn_without_a_selected_plan_adds_no_reassessment_prompt():
    engine=ComboRouteEngine(book());engine.render(idle(),board(turn=1))
    text=engine.render(idle('2'),board(turn=2))
    assert text=='【Combo路线进度】状态：no_matching_action'
    assert engine.reevaluation_reason is None
    assert not any(event['event']=='plan_reevaluation' for event in engine.journal)


def test_legacy_action_match_is_not_a_plan_to_reassess_on_new_turn():
    engine=ComboRouteEngine(book());q=comparison_question()
    engine.render(q,comparison_board());engine.record(q,'7')
    text=engine.render(idle('2'),board(turn=2))
    assert engine.selected_plan is None and engine.reevaluation_reason is None
    assert '计划需重新评估' not in text
    assert not any(event['event']=='plan_reevaluation' for event in engine.journal)


def test_real_selected_plan_on_new_turn_is_recorded_and_prompted_for_reassessment():
    engine=ComboRouteEngine(book());q=comparison_question()
    engine.render(q,comparison_board());engine.record(q,'7',plan_id=CHAMBER)
    text=engine.render(idle('2'),board(turn=2))
    assert engine.selected_plan is None and engine.reevaluation_reason=='new_turn'
    assert '计划需重新评估：new_turn' in text
    assert any(event['event']=='plan_reevaluation' and event['route']==CHAMBER and event['reason']=='new_turn' for event in engine.journal)


def test_missing_state_without_selected_plan_preserves_baseline_warning():
    engine=ComboRouteEngine(book())
    assert engine.render(idle(),None)=='【Combo路线进度】实时局面缺失或无效，暂停路线推进；不从旧区域行猜测资源。'
    assert engine.reevaluation_reason is None


def test_two_real_candidates_are_compared_without_implying_model_selection():
    engine=ComboRouteEngine(book());q=comparison_question()
    text=engine.render(q,comparison_board());trace=engine.evidence()
    assert [c['route'] for c in trace['comparison_candidates']]==[CHAMBER,PARLOR]
    assert 'plan='+CHAMBER in text and 'plan='+PARLOR in text
    for candidate in trace['comparison_candidates']:
        assert candidate['goal'] and candidate['checkpoint'] and candidate['next_goal'] and candidate['on_blocked']
        assert candidate['known_materials']==[CODES['tinkhec']]
        assert '不保证终场收益' not in candidate['goal']  # Source title, not invented reward.
    assert trace['selected_plan'] is None and trace['selection_source'] is None
    assert trace['active_meaning']=='first_displayed_candidate_not_model_selection'
    assert '顺序不是收益排名' in text and '受阻退路' in text


def test_legacy_answer_for_second_plan_tracks_resources_without_claiming_intent():
    engine=ComboRouteEngine(book());q=comparison_question()
    engine.render(q,comparison_board());trace=engine.record(q,'8')
    assert trace['selected_plan'] is None and trace['selection_source'] is None
    assert trace['pending']['route']==PARLOR
    assert trace['pending']['intent_source']=='action_match_only'
    assert engine.progress[PARLOR]=='deploy'


def test_explicit_second_plan_is_retained_and_prioritized_without_hiding_first():
    engine=ComboRouteEngine(book());q=comparison_question()
    engine.render(q,comparison_board());trace=engine.record(q,'8',plan_id=PARLOR)
    assert trace['selected_plan']['route']==PARLOR
    assert trace['selection_source']=='explicit_model_plan'
    assert trace['pending']['intent_source']=='explicit_model_plan'
    assert trace['reevaluation_reason'] is None
    nextq=comparison_question('2');text=engine.render(nextq,comparison_board())
    assert [c['route'] for c in engine.comparison_candidates]==[PARLOR,CHAMBER]
    assert 'plan='+CHAMBER in text and 'plan='+PARLOR in text
    trace=engine.record(nextq,'8')
    assert trace['selected_plan']['question_id']=='1'
    assert trace['pending']['intent_source']=='retained_model_plan'
    assert engine.progress[PARLOR]=='deploy'  # Neither answer proves a summon.


def test_model_can_switch_plans_and_choose_actions_outside_them():
    engine=ComboRouteEngine(book());q=comparison_question()
    engine.render(q,comparison_board());engine.record(q,'8',plan_id=PARLOR)
    q=comparison_question('2');engine.render(q,comparison_board());trace=engine.record(q,'7',plan_id=CHAMBER)
    assert trace['selected_plan']['route']==CHAMBER and trace['pending']['route']==CHAMBER
    assert any(event['event']=='plan_switched' for event in trace['recent'])
    q=comparison_question('3');engine.render(q,comparison_board());trace=engine.record(q,'99')
    assert trace['selected_plan']['route']==CHAMBER
    assert trace['reevaluation_reason']=='action_deviates_from_selected_plan'
    assert any(event['event']=='selected_plan_deviation' for event in trace['recent'])
    assert trace['recent'][-1]['answer']=='99'


@pytest.mark.parametrize('answer,plan,reason',[
    ('7',PARLOR,'answer_not_advertised_for_plan'),
    ('99',CHAMBER,'answer_not_advertised_for_plan'),
    ('7','dragonmaid-basic/absent','plan_not_displayed'),
    ('7,7',CHAMBER,'answer_not_advertised_for_plan'),
    ('7,8',CHAMBER,'answer_not_advertised_for_plan'),
])
def test_invalid_plan_declarations_do_not_create_model_intent(answer,plan,reason):
    engine=ComboRouteEngine(book());q=comparison_question()
    engine.render(q,comparison_board());trace=engine.record(q,answer,plan_id=plan)
    assert trace['selected_plan'] is None and trace['selection_source'] is None
    rejection=next(event for event in trace['recent'] if event['event']=='plan_selection_rejected')
    assert rejection['reason']==reason


def test_partial_multi_select_match_is_not_confirmation_of_a_plan_or_resources():
    engine=ComboRouteEngine(book());q=select('changeover')
    q['max']='2';q['option']+=f'\n5;{CODES["tidying"]};整理;0;0;0;1;0'
    engine.render(q,board(monster=['chamber'],hand=['tinkhec']))
    trace=engine.record(q,'4,5',plan_id=CHAMBER)
    assert trace['selected_plan'] is None and trace['pending'] is None


@pytest.mark.parametrize('status',['timeout','invalid','cancelled'])
def test_unwritten_or_failed_answer_cannot_select_a_plan(status):
    engine=ComboRouteEngine(book());q=comparison_question()
    engine.render(q,comparison_board());trace=engine.record(q,'7',status,plan_id=CHAMBER)
    assert trace['selected_plan'] is None and trace['pending'] is None


def test_stale_question_cannot_change_selected_plan():
    engine=ComboRouteEngine(book());old=comparison_question()
    engine.render(old,comparison_board());engine.record(old,'7',plan_id=CHAMBER)
    engine.render(comparison_question('2'),comparison_board())
    trace=engine.record(old,'8',plan_id=PARLOR)
    assert trace['selected_plan']['route']==CHAMBER


def test_unrelated_response_window_retains_intent_but_has_no_forced_action():
    engine=ComboRouteEngine(book());q=comparison_question()
    engine.render(q,comparison_board());engine.record(q,'7',plan_id=CHAMBER)
    chain={'id':'2','kind':'chain_action','option':'9;结束连锁'}
    text=engine.render(chain,comparison_board())
    assert engine.selected_plan['route']==CHAMBER and not engine.recommendations
    assert '当前窗口没有匹配建议时仍需独立响应' in text
    assert not engine.comparison_candidates


def test_required_checkpoint_failure_offers_backup_for_a_new_model_choice():
    engine=ComboRouteEngine(book())
    q={'id':'1','kind':'select_effectyn','card':str(CODES['chamber']),'effect_description':str(CODES['chamber']*16),'effect_player':'0','effect_location':'4','option':'1;发动\n2;不发动'}
    engine.render(q,board(hand=['tinkhec','tidying'],monster=['chamber']))
    engine.record(q,'1',plan_id=CHAMBER)
    events=[{'seq':1,'turn':1,'phase':4,'kind':'chain_activated','player':0,'card':card('chamber','monster')},
            {'seq':2,'turn':1,'phase':4,'kind':'chain_end','player':-1}]
    engine.render(idle('2','SetSpell','tidying',8),board(seq=2,events=events,hand=['tinkhec','tidying'],monster=['chamber']))
    assert engine.selected_plan is None and engine.reevaluation_reason=='plan_checkpoint_blocked'
    assert engine.comparison_candidates[0]['node']=='backup'


@pytest.mark.parametrize('transition',['invalid','new_turn','new_game','pregame','resources','completed','phase'])
def test_invalidated_plans_are_cleared_and_have_an_explicit_reason(transition):
    engine=ComboRouteEngine(book());q=comparison_question()
    engine.render(q,comparison_board(turn=3));engine.record(q,'7',plan_id=CHAMBER)
    state=comparison_board(turn=3);q=comparison_question('2')
    if transition=='invalid':state=None
    elif transition=='new_turn':state=comparison_board(turn=4)
    elif transition=='new_game':state=comparison_board(turn=1)
    elif transition=='pregame':q={'id':'2','kind':'select_turn_order'}
    elif transition=='resources':state=board(turn=3,hand=['chamber'])
    elif transition=='completed':state=board(turn=3,monster=['sheou'],grave=['chamber','tinkhec','changeover'])
    elif transition=='phase':state=comparison_board(turn=3,phase=8)
    engine.render(q,state);trace=engine.evidence()
    assert trace['selected_plan'] is None and trace['selection_source'] is None
    assert trace['reevaluation_reason']


def test_only_three_displayed_candidates_can_be_explicitly_selected():
    knowledge=book();original=next(r for r in knowledge.recipes if r.identifier==CHAMBER)
    knowledge.recipes=[SimpleNamespace(**{**vars(original),'identifier':f'test/route-{i}'}) for i in range(4)]
    engine=ComboRouteEngine(knowledge);q=idle()
    text=engine.render(q,board(hand=['chamber','tinkhec']))
    assert len(engine.comparison_candidates)==3
    assert 'plan=test/route-3' not in text
    trace=engine.record(q,'7',plan_id='test/route-3')
    assert trace['selected_plan'] is None
    assert any(e.get('reason')=='plan_not_displayed' for e in trace['recent'])


@pytest.mark.parametrize('limit',[1,2])
def test_configured_recipe_limit_bounds_display_without_changing_legal_menu(limit):
    knowledge=book();original=next(r for r in knowledge.recipes if r.identifier==CHAMBER)
    knowledge.recipes=[SimpleNamespace(**{**vars(original),'identifier':f'test/route-{i}'}) for i in range(3)]
    knowledge.max_recipes=limit
    engine=ComboRouteEngine(knowledge);q=idle();original_menu=q['option']
    text=engine.render(q,board(hand=['chamber','tinkhec']))
    assert len(engine.comparison_candidates)==limit
    assert f'最多{limit}条' in text and f'plan=test/route-{limit}' not in text
    assert q['option']==original_menu and '99;结束回合' in q['option']
    trace=engine.record(q,'7',plan_id=f'test/route-{limit}')
    assert trace['selected_plan'] is None
    assert any(e.get('reason')=='plan_not_displayed' for e in trace['recent'])


def test_retained_plan_is_still_first_when_display_limit_becomes_one():
    knowledge=book();engine=ComboRouteEngine(knowledge);q=comparison_question()
    engine.render(q,comparison_board());engine.record(q,'8',plan_id=PARLOR)
    engine.max_recipes=1
    q=comparison_question('2');text=engine.render(q,comparison_board())
    assert [c['route'] for c in engine.comparison_candidates]==[PARLOR]
    assert 'plan='+PARLOR in text and 'plan='+CHAMBER not in text
    assert '7;' in q['option'] and '99;' in q['option']


def test_minimum_budget_still_shows_a_complete_candidate_and_retains_it():
    knowledge=book();knowledge.max_chars=512;engine=ComboRouteEngine(knowledge);q=comparison_question()
    text=engine.render(q,comparison_board())
    assert len(text)<=512 and engine.comparison_candidates
    route=engine.comparison_candidates[0]['route'];answer=engine.comparison_candidates[0]['shown_indices'][0]
    engine.record(q,answer,plan_id=route)
    q=comparison_question('2');text=engine.render(q,comparison_board())
    assert len(text)<=512 and engine.comparison_candidates[0]['route']==route
    assert '受阻退路' in text and '后续目标' in text


def test_returned_comparison_and_selection_evidence_are_deep_copied():
    engine=ComboRouteEngine(book());q=comparison_question()
    engine.render(q,comparison_board());trace=engine.record(q,'7',plan_id=CHAMBER)
    trace['comparison_candidates'][0]['shown_indices'].clear()
    trace['selected_plan']['route']='tamper'
    assert engine.comparison_candidates[0]['shown_indices']==['7']
    assert engine.selected_plan['route']==CHAMBER


@pytest.mark.parametrize('source_status',['activating','unknown'])
def test_comparison_does_not_expand_unknown_or_activation_selection_source(source_status):
    engine=ComboRouteEngine(book());q=select('changeover')
    q['selection_source_status']=source_status
    engine.render(q,board(monster=['chamber'],hand=['tinkhec']))
    assert not engine.comparison_candidates and not engine.recommendations
