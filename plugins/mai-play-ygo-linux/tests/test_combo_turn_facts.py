"""Droll branches need explicit protocol facts; source identity remains exact."""
import copy
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from duel.board_state import parse_board_state
from duel.combo_routes import ComboRouteEngine, compile_plan, condition, legal_actions, matches, validate_condition, validate_plan
from test_combo_routes import board

CARDS = {"locked_choice": {"code": 32600024}, "open_choice": {"code": 40110009}}


def action(ref="locked_choice", **changes):
    result = {"kinds": ["idle_action"], "cards": [ref], "operation": "Summon", "source": [],
              "hints": [], "locations": [], "descriptions": [], "when": {"all": []},
              "confirm": {"any": []}, "optional": False}
    result.update(changes)
    return result


def node(identifier, actions=(), **changes):
    result = {"id": identifier, "title": identifier, "requires": {"all": []}, "complete": {"any": []},
              "actions": list(actions), "branches": [], "next": "done", "on_blocked": "stop", "protect": []}
    result.update(changes)
    return result


def plan():
    return {"entry": {"all": []}, "start": "choose", "nodes": [
        node("choose", branches=[{"when": {"droll_active": True}, "next": "locked"},
                                 {"when": {"droll_active": False}, "next": "open"}]),
        node("locked", [action()]), node("open", [action("open_choice", operation="Activate")])]}


def engine(value=None):
    value = value or plan()
    validate_plan(value, set(CARDS))
    recipe = SimpleNamespace(identifier="test/branch", phases={4}, turn_player="either", plan=compile_plan(value, CARDS))
    return ComboRouteEngine(SimpleNamespace(recipes=[recipe]))


def state(active=None, complete=True, fact_turn=1, **changes):
    value = copy.deepcopy(board(**changes).data)
    if active is not None:
        value["turn_facts"] = {"version": 1, "turn": fact_turn, "complete": complete, "droll_active": active}
    return parse_board_state(json.dumps(value))


def menu(qid="1"):
    return {"id": qid, "kind": "idle_action", "option": "1;locked\n2;open",
            "action_card": "1;32600024;Summon;0\n2;40110009;Activate;0"}


@pytest.mark.parametrize("active", [True, False])
def test_explicit_current_protocol_lock_selects_corresponding_branch(active):
    runtime = engine()
    runtime.render(menu(), state(active))
    assert runtime.current["node"] == ("locked" if active else "open")
    assert [value["index"] for value in runtime.recommendations] == (["1"] if active else ["2"])


@pytest.mark.parametrize("kwargs", [{}, {"active": True, "complete": False},
    {"active": False, "complete": False}, {"active": True, "fact_turn": 0},
    {"active": True, "fact_turn": 2}])
def test_unknown_facts_satisfy_neither_positive_negative_nor_negated_predicate(kwargs):
    value = state(**kwargs)
    for expected in (True, False):
        assert condition({"droll_active": expected}, value.data) is None
        assert condition({"not": {"droll_active": expected}}, value.data) is None
    runtime = engine()
    runtime.render(menu(), value)
    assert not runtime.recommendations


def test_persistent_protocol_fact_survives_rolling_event_window_gap():
    runtime = engine()
    runtime.render(menu(), state(False))
    runtime.render(menu("2"), state(True, seq=100))
    assert runtime.gap
    # An already selected route branch is not rewritten; a new engine/eligible
    # branch still reads the complete persistent protocol fact, not the log gap.
    fresh = engine()
    fresh.render(menu("3"), state(True, seq=100))
    assert fresh.gap and fresh.current["node"] == "locked"


def test_chain_activation_and_chain_end_cannot_prove_droll_resolution():
    events = [{"seq": 1, "turn": 1, "phase": 4, "kind": "chain_activated", "player": 1,
               "card": {"code": 94145021, "name": "锁鸟", "zone": "hand", "controller": 1,
                        "sequence": 0, "position": 8, "known": True}},
              {"seq": 2, "turn": 1, "phase": 4, "kind": "chain_solved", "player": -1},
              {"seq": 3, "turn": 1, "phase": 4, "kind": "chain_end", "player": -1}]
    runtime = engine()
    runtime.render(menu(), state(seq=3, events=events))
    assert not runtime.recommendations


def test_new_turn_does_not_keep_previous_branch_or_lock():
    runtime = engine()
    runtime.render(menu(), state(True))
    runtime.render(menu("2"), state(False, fact_turn=2, turn=2))
    assert runtime.current["node"] == "open"
    runtime.render(menu("3"), state(True, fact_turn=2, turn=3))
    assert not runtime.recommendations


@pytest.mark.parametrize("value", [0, 1, "true", None, []])
def test_droll_condition_requires_json_boolean(value):
    with pytest.raises(ValueError):
        validate_condition({"droll_active": value}, set())


def selection_action(**updates):
    value = action(cards=[24799107], kinds=["select_card"], operation="", source=[40110009], hints=[509], locations=[64])
    value.update(updates)
    return value


def selection_question(**updates):
    value = {"id": "2", "kind": "select_card", "hint": "509", "min": "1", "max": "1",
             "option": "1;24799107;耀光;3500;2000;0;64;0", "selection_source_status": "resolving",
             "selection_source_card": "40110009", "selection_source_player": "0",
             "selection_source_location": "8", "selection_source_description": "641760144",
             "selection_source_chain_index": "1"}
    value.update(updates)
    return value


def test_legacy_source_binding_is_still_accepted_without_new_fields():
    value = selection_question()
    assert matches(selection_action(), legal_actions(value)[0], value, state().data)
    value["selection_source_status"] = "activating"
    assert not matches(selection_action(), legal_actions(value)[0], value, state().data)


@pytest.mark.parametrize("key,value", [("selection_source_description", "641760145"),
    ("selection_source_location", "16"), ("selection_source_status", "unknown"),
    ("selection_source_player", "1"), ("selection_source_card", "62002838")])
def test_new_source_constraints_do_not_confuse_effects_or_players(key, value):
    bound = selection_action(source_descriptions=[641760144], source_locations=[8], source_statuses=["resolving"])
    q = selection_question()
    assert matches(bound, legal_actions(q)[0], q, state().data)
    q[key] = value
    assert not matches(bound, legal_actions(q)[0], q, state().data)


def test_explicit_activating_source_binding_works_without_claiming_resolution():
    bound = selection_action(source_descriptions=[641760144], source_locations=[8], source_statuses=["activating"])
    q = selection_question(selection_source_status="activating")
    assert matches(bound, legal_actions(q)[0], q, state().data)
    q["selection_source_status"] = "resolving"
    assert not matches(bound, legal_actions(q)[0], q, state().data)


@pytest.mark.parametrize("changes", [
    {"source_statuses": ["unknown"]}, {"source_statuses": ["activating"]},
    {"source_statuses": ["activating"], "source_descriptions": [641760144]},
    {"source_statuses": ["activating"], "source_locations": [8]},
    {"source_locations": [0]}, {"source_descriptions": [-1]}, {"source_descriptions": [True]},
    {"source_descriptions": []}, {"source_location": [8]},
])
def test_invalid_or_loose_source_extensions_are_rejected(changes):
    value = selection_action(**changes)
    candidate = {"entry": {"all": []}, "start": "step", "nodes": [node("step", [value])]}
    with pytest.raises(ValueError):
        validate_plan(candidate, {24799107, 40110009})


def test_valid_source_extensions_and_legacy_action_schema_compile():
    for value in [selection_action(), selection_action(source_statuses=["activating"], source_locations=[8], source_descriptions=[641760144])]:
        candidate = {"entry": {"all": []}, "start": "step", "nodes": [node("step", [value])]}
        validate_plan(candidate, {24799107, 40110009})


def test_unknown_contact_material_source_keeps_goal_but_never_invents_choice():
    value = {"entry": {"all": []}, "start": "contact", "nodes": [
        node("contact", title="场上红龙女与墓地大红除外，特殊召唤贴身；保留绿龙女", protect=["locked_choice"]) ]}
    runtime = engine(value)
    q = selection_question(selection_source_status="unknown", hint="503")
    text = runtime.render(q, state())
    assert runtime.status == "no_matching_action" and not runtime.recommendations
    assert "场上红龙女与墓地大红除外" in text
    assert "无法可靠绑定" in text and "未推荐素材序号" in text
    assert runtime.evidence()["goals"][0]["node"] == "contact"
    assert "32600024" in text


def test_pending_summon_goal_survives_materials_leaving_before_placement():
    cards = {"material": {"code": 32600024}, "target": {"code": 24361622}}
    expected = {"cards": {"refs": ["target"], "zones": ["monster"], "min": 1, "max": 100}}
    value = {"entry": {"all": []}, "start": "link", "nodes": [node(
        "link", [action("target", operation="SpSummon", confirm=expected)],
        title="将天球连接召唤到合法的额外怪兽区", complete=expected,
        requires={"cards": {"refs": ["material"], "zones": ["monster"], "min": 1, "max": 100}})]}
    validate_plan(value, set(cards))
    recipe = SimpleNamespace(identifier="test/placement", phases={4}, turn_player="either", plan=compile_plan(value, cards))
    runtime = ComboRouteEngine(SimpleNamespace(recipes=[recipe]))
    question = {"id": "summon", "kind": "idle_action", "option": "7;天球",
                "action_card": "7;24361622;SpSummon;0"}
    runtime.render(question, board(monster=["chamber"]))
    assert [row["index"] for row in runtime.recommendations] == ["7"]
    runtime.record(question, "7")
    # The actual material has moved, but the summon checkpoint is not met yet.
    placement = {"id": "place", "kind": "select_place", "option": "1;合法区域"}
    text = runtime.render(placement, board(grave=["chamber"]))
    assert runtime.pending and runtime.goals == [] and runtime.recommendations == []
    assert "待验证目标：将天球连接召唤到合法的额外怪兽区" in text
    assert "此前选择的意图" in text and "不代表引擎已执行" in text
    # Real observation, not the prior reply, completes the pending checkpoint.
    result = copy.deepcopy(board(monster=["chamber"]).data)
    result["players"][0]["zones"]["monster"][0]["code"] = cards["target"]["code"]
    text = runtime.render(placement, parse_board_state(json.dumps(result)))
    assert runtime.pending is None and "待验证目标" not in text
    assert "test/placement" in runtime.completed
