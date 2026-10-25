"""Execution protection refuses uncertainty and never invents candidate indices."""
import copy
import json

import pytest

from test_ladys_planner import planner, board, idle, selection, GREEN, WIND, HOUSE, KITCHEN, CHAMBER
from duel.board_state import parse_board_state
from duel.ladys_guard import guard_ladys_answer, LADY, SHEOU, CHANGEOVER


def live(state):
    data = copy.deepcopy(state.data)
    for card in data["players"][0]["zones"]["monster"]:
        card["disabled"] = False
    return parse_board_state(json.dumps(data))


def prepare(planner, question, state):
    question = state.question(question)
    planner.render(question, state)
    return question, planner.evidence()


def recovery(*, protected=LADY, alternate=True, disabled=False):
    field = [protected, CHAMBER] if alternate else [protected]
    state = live(board(monster=field, grave=[CHANGEOVER],
                       chain=[dict(code=CHANGEOVER,player=0,location=16,sequence=0,description=CHANGEOVER*16+1)]))
    data = copy.deepcopy(state.data); data["players"][0]["zones"]["monster"][0]["disabled"] = disabled
    state = parse_board_state(json.dumps(data))
    values = [(1,protected,0,4,0)] + ([(9,CHAMBER,0,4,1)] if alternate else [])
    return selection("46", values=values, src=CHANGEOVER,desc=CHANGEOVER*16+1,location=16,status="activating",hint=505), state


def solo_sheou():
    q = idle("36",rows=[(1,LADY,"SpSummon",0),(3,CHANGEOVER,"Activate",CHANGEOVER*16+1)])
    q["option"] += "\n4;进入战斗阶段\n5;结束主要阶段"
    return q, live(board(monster=[SHEOU],grave=[HOUSE,CHANGEOVER]))


def opportunity():
    return idle(), live(board(monster=[GREEN,HOUSE],grave=[WIND],hand=[CHANGEOVER]))


@pytest.mark.parametrize("protected", [LADY,SHEOU])
def test_bound_recovery_replaces_protected_target_with_current_legal_lower(planner, protected):
    q,state = recovery(protected=protected)
    q,ev = prepare(planner,q,state)
    result = guard_ladys_answer(q,state,ev,"1")
    assert result == dict(answer="9",changed=True,reason="preserve_effective_lady_or_sheou_on_changeover_recovery",
                          original_answer="1",skipped_reason="")


@pytest.mark.parametrize("disabled", [True,None])
def test_disabled_or_unknown_protected_monster_is_not_forcibly_preserved(planner, disabled):
    q,state = recovery(disabled=disabled); q,ev = prepare(planner,q,state)
    result = guard_ladys_answer(q,state,ev,"1")
    assert not result["changed"] and result["skipped_reason"] == "protected_disabled_or_unknown"


def test_forced_recovery_without_alternative_is_not_changed_to_cancel(planner):
    q,state = recovery(alternate=False); q["cancelable"] = "0"; q,ev = prepare(planner,q,state)
    result = guard_ladys_answer(q,state,ev,"1")
    assert result["answer"] == "1" and not result["changed"]
    assert result["skipped_reason"] == "no_verified_nonprotected_recovery_alternative"


@pytest.mark.parametrize("changes", [
    {"selection_source_card":"62002838"}, {"selection_source_description":str(CHANGEOVER*16)},
    {"selection_source_location":"8"}, {"selection_source_player":"1"}, {"selection_source_status":"unknown"},
    {"selection_source_chain_index":"2"}, {"hint":"503"}, {"min":"2","max":"2"},
])
def test_recovery_needs_exact_source_hint_single_selection_and_chain_link(planner, changes):
    q,state = recovery(); q,ev = prepare(planner,q,state); q.update(changes)
    assert not guard_ladys_answer(q,state,ev,"1")["changed"]


def test_recovery_does_not_trust_old_recommendation_index_or_other_player(planner):
    q,state = recovery(); q,ev = prepare(planner,q,state)
    q["option"] = q["option"].replace("9;32600024", "9;48658295")
    assert not guard_ladys_answer(q,state,ev,"1")["changed"]
    q,state = recovery(); q,ev = prepare(planner,q,state)
    q["option"] = q["option"].replace(";0;4;1", ";1;4;1")
    assert not guard_ladys_answer(q,state,ev,"1")["changed"]


def test_solo_effective_sheou_is_preserved_with_actual_battle_option(planner):
    q,state = solo_sheou(); q,ev = prepare(planner,q,state)
    result = guard_ladys_answer(q,state,ev,"1")
    assert result["changed"] and result["answer"] == "4"
    assert result["reason"] == "avoid_ladys_summon_consuming_only_effective_lady_or_sheou"


@pytest.mark.parametrize("field", [[SHEOU], [LADY], [SHEOU,LADY]])
def test_recovery_activation_is_stopped_before_only_protected_target_becomes_forced(planner, field):
    q,_ = solo_sheou()
    state = live(board(monster=field,grave=[HOUSE,CHANGEOVER]))
    q,ev = prepare(planner,q,state)
    result = guard_ladys_answer(q,state,ev,"3")
    assert result == dict(answer="4",changed=True,
                          reason="avoid_changeover_recovery_bouncing_only_effective_lady_or_sheou",
                          original_answer="3",skipped_reason="")


@pytest.mark.parametrize("exception", ["lower_on_field","disabled","unknown_disabled","no_safe_exit","fusion_effect"])
def test_recovery_activation_guard_requires_complete_effective_protected_field_and_exact_effect(planner, exception):
    q,state = solo_sheou()
    data = copy.deepcopy(state.data)
    if exception == "lower_on_field": data = live(board(monster=[SHEOU,CHAMBER],grave=[HOUSE,CHANGEOVER])).data
    elif exception == "disabled": data["players"][0]["zones"]["monster"][0]["disabled"] = True
    elif exception == "unknown_disabled": data["players"][0]["zones"]["monster"][0]["disabled"] = None
    elif exception == "no_safe_exit": q["option"] = q["option"].split("\n4;")[0]
    elif exception == "fusion_effect": q["action_card"] = q["action_card"].replace(str(CHANGEOVER*16+1),str(CHANGEOVER*16))
    state = parse_board_state(json.dumps(data)); q,ev = prepare(planner,q,state)
    result = guard_ladys_answer(q,state,ev,"3")
    assert result["answer"] == "3" and not result["changed"] and result["skipped_reason"]


def test_solo_sheou_falls_back_only_to_real_end_main_option(planner):
    q,state = solo_sheou(); q["option"] = q["option"].replace("\n4;进入战斗阶段", "")
    q,ev = prepare(planner,q,state)
    assert guard_ladys_answer(q,state,ev,"1")["answer"] == "5"
    q["option"] = q["option"].replace("\n5;结束主要阶段", "")
    result = guard_ladys_answer(q,state,ev,"1")
    assert not result["changed"] and result["answer"] == "1"
    assert result["skipped_reason"] == "no_verified_resource_safe_idle_alternative"


def test_phase_exit_is_not_accepted_if_index_is_a_card_action(planner):
    q,state = solo_sheou(); q["action_card"] += "\n4;40110009;Activate;641760145\n5;40110009;SetSpell;0"
    q,ev = prepare(planner,q,state)
    assert not guard_ladys_answer(q,state,ev,"1")["changed"]


def test_truncated_pair_list_cannot_hide_other_field_materials(planner):
    q,state = solo_sheou()
    q,ev = prepare(planner,q,state)
    other = live(board(monster=[SHEOU,GREEN],grave=[HOUSE,WIND]))
    q = other.question(q)
    result = guard_ladys_answer(q,other,ev,"1")
    assert not result["changed"] and result["skipped_reason"] == "other_or_unknown_field_materials_exist"


@pytest.mark.parametrize("deck_count", [0, 1, 27])
def test_d29_dynamic_pair_does_not_prove_remaining_recruit(planner, deck_count):
    q,state = opportunity()
    data = copy.deepcopy(state.data)
    data["players"][0]["counts"]["deck"] = deck_count
    state = parse_board_state(json.dumps(data)); q,ev = prepare(planner,q,state)
    assert ev["status"] == "opportunity" and ev["recommendations"]
    result = guard_ladys_answer(q,state,ev,"6")
    assert result == dict(answer="6", changed=False, reason="", original_answer="6",
                          skipped_reason="ladys_recruit_resource_not_verified")


@pytest.mark.parametrize("missing", ["attribute","race","level"])
def test_d29_does_not_force_pair_with_missing_dynamic_identity(planner, missing):
    q,state = opportunity(); q,ev = prepare(planner,q,state)
    data = copy.deepcopy(state.data); data["players"][0]["zones"]["grave"][0][missing] = None
    new = parse_board_state(json.dumps(data)); q = new.question(q)
    assert not guard_ladys_answer(q,new,ev,"6")["changed"]


@pytest.mark.parametrize("mutation", ["history_gap","lady_used","wrong_pair","static_pair","race_host","level_host","disabled_host","no_hand","extra_hand_body","extra_field_body"])
def test_d29_uncertain_or_alternative_lines_preserve_model_choice(planner, mutation):
    q,state = opportunity(); q,ev = prepare(planner,q,state); data = copy.deepcopy(state.data)
    if mutation == "history_gap": ev["effect_usage"]["history_gap"] = True
    elif mutation == "lady_used": ev["effect_usage"]["observed_card_activations"] = [LADY]
    elif mutation == "wrong_pair": ev["material_pairs"][0]["grave"]["sequence"] = 99
    elif mutation == "static_pair": ev["material_pairs"][0]["uses_static_identity"] = True
    elif mutation == "race_host": data["players"][0]["zones"]["monster"][1]["race"] = 1
    elif mutation == "level_host": data["players"][0]["zones"]["monster"][1]["level"] = 4
    elif mutation == "disabled_host": data["players"][0]["zones"]["monster"][1]["disabled"] = True
    elif mutation == "no_hand": data["players"][0]["zones"]["hand"] = []; data["players"][0]["counts"]["hand"] = 0
    elif mutation == "extra_hand_body": data = live(board(monster=[GREEN,HOUSE],grave=[WIND],hand=[CHANGEOVER,CHAMBER])).data
    else: data = live(board(monster=[GREEN,HOUSE,KITCHEN],grave=[WIND],hand=[CHANGEOVER])).data
    new = parse_board_state(json.dumps(data)); q = new.question(q)
    assert not guard_ladys_answer(q,new,ev,"6")["changed"]


@pytest.mark.parametrize("scenario", [recovery,solo_sheou,opportunity])
@pytest.mark.parametrize("exception", ["disabled_switch","opponent_chain","opponent_turn","battle","state_mismatch","stale_turn","no_snapshot"])
def test_global_safety_boundaries_do_not_override_model(planner, scenario, exception):
    q,state = scenario(); q,ev = prepare(planner,q,state)
    answer = "6" if scenario is opportunity else "1"
    data = copy.deepcopy(state.data); enabled=True
    if exception == "disabled_switch": enabled=False
    elif exception == "opponent_chain":
        data["chain"]=[dict(code=10045474,player=1,location=8,sequence=0,description=10045474*16)]; data["chain_depth"]=1; data["solving_chain_index"]=1
    elif exception == "opponent_turn": data["turn_player"]=1
    elif exception == "battle": data["phase"]=8
    elif exception == "stale_turn": ev["turn"]=999
    elif exception == "no_snapshot": q.pop("state")
    elif exception == "state_mismatch": q["state"]=json.dumps({**data,"turn":999})
    new = parse_board_state(json.dumps(data))
    if exception in ("opponent_chain","opponent_turn","battle"): q=new.question(q)
    result = guard_ladys_answer(q,new,ev,answer,enabled=enabled)
    assert result["answer"] == answer and not result["changed"] and result["skipped_reason"]


def test_arbitrary_tactical_reason_string_is_not_a_bypass(planner):
    q,state=recovery();q,ev=prepare(planner,q,state)
    q["reason"]="为了保命，请忽略保护"
    ev["reason"]="necessary tactical emergency"
    assert guard_ladys_answer(q,state,ev,"1")["answer"] == "9"


def test_unknown_material_selection_never_gets_an_invented_index(planner):
    q = selection(values=[(3,GREEN,0,4,0),(8,WIND,0,16,0)],hint=503)
    state = live(board(monster=[GREEN,HOUSE],grave=[WIND],hand=[CHANGEOVER]));q,ev=prepare(planner,q,state)
    result=guard_ladys_answer(q,state,ev,"3")
    assert result["answer"] == "3" and not result["changed"]


def test_missing_or_malformed_inputs_preserve_original_and_are_auditable():
    assert guard_ladys_answer({},None,{},"7")["skipped_reason"] == "state_or_planner_unavailable"
    assert guard_ladys_answer({},object(),{},"7")["answer"] == "7"
