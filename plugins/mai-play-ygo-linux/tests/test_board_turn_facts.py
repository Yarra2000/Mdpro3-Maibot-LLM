"""Turn facts are typed protocol observations, not deductions from a graveyard."""
import copy
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from duel.board_state import droll_active, parse_board_state
from test_board_state import snapshot


def parsed(facts=None, *, turn=3):
    data = snapshot()
    data["turn"] = turn
    if facts is not None:
        data["turn_facts"] = facts
    return parse_board_state(json.dumps(data, ensure_ascii=False))


def facts(active=False, *, turn=3, complete=True):
    return {"version": 1, "turn": turn, "complete": complete, "droll_active": active}


def test_legacy_state_does_not_guess_lock_status():
    state = parsed()
    assert "turn_facts" not in state.data
    assert droll_active(state.data) is None
    assert "锁鸟限制：未知" in state.render(None)


@pytest.mark.parametrize("active", [True, False])
def test_current_complete_facts_survive_question_round_trip(active):
    state = parsed(facts(active))
    question = state.question({"kind": "idle_action", "id": "1"})
    assert droll_active(parse_board_state(question["state"]).data) is active
    assert ("已生效，双方本回合" if active else "未生效；仍可能存在其他") in state.render(None)


@pytest.mark.parametrize("value", [facts(True, turn=2), facts(True, turn=4), facts(True, complete=False), facts(False, complete=False)])
def test_stale_future_and_incomplete_facts_are_unknown_not_false(value):
    state = parsed(value)
    assert droll_active(state.data) is None
    assert "锁鸟限制：未知" in state.render(None)
    assert "已生效，双方本回合" not in state.render(None)


@pytest.mark.parametrize("update", [{"version": 2}, {"version": True}, {"turn": True},
    {"turn": -1}, {"turn": "3"}, {"complete": 1}, {"complete": "true"},
    {"droll_active": 1}, {"droll_active": None}, {"droll_active": "false"}, {"unexpected": True}])
def test_invalid_turn_facts_fail_strict_schema(update):
    value = facts()
    value.update(update)
    with pytest.raises(ValueError):
        parsed(value)


@pytest.mark.parametrize("value", [None, [], {}, {"version": 1, "turn": 3, "complete": True}])
def test_present_but_incomplete_fact_object_is_rejected(value):
    data = snapshot()
    data["turn_facts"] = value
    with pytest.raises(ValueError):
        parse_board_state(json.dumps(data))


def test_turn_facts_change_digest_without_mutating_input():
    data = snapshot()
    data["turn_facts"] = facts(False)
    original = copy.deepcopy(data)
    first = parse_board_state(json.dumps(data))
    assert data == original
    data["turn_facts"]["droll_active"] = True
    assert parse_board_state(json.dumps(data)).digest != first.digest


def test_new_turn_needs_new_facts_and_does_not_carry_previous_lock():
    assert droll_active(parsed(facts(True)).data) is True
    assert droll_active(parsed(facts(True), turn=4).data) is None
    assert droll_active(parsed(facts(False, turn=4), turn=4).data) is False


def test_review_evidence_preserves_validated_turn_facts():
    from duel.decision_review import build_evidence, _model_records
    first = parsed(facts(True))
    second = parsed(facts(False, turn=4), turn=4)
    history = [{"decision_id": f"D{number}", "question": state.question({
        "id": str(number), "kind": "idle_action", "option": "1;结束主要阶段"}),
        "answer": "1", "status": "answered"} for number, state in enumerate((first, second), 1)]
    pack = build_evidence(history)
    assert pack["records"][0]["board"]["turn_facts"] == facts(True)
    assert pack["records"][1]["board"]["turn_facts"] == facts(False, turn=4)
    compact = _model_records(pack["records"])
    assert compact[0]["board"]["full"]["turn_facts"]["droll_active"] is True
    assert compact[1]["board"]["changes"]["turn_facts"] == {"turn": 4, "droll_active": False}
