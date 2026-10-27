"""Fresh Spheres refresh regression and conservative tactical exceptions."""
import copy
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from duel.board_state import parse_board_state
from duel.spheres_guard import guard_spheres_answer, render_spheres_advice, SPHERES, CHAMBER


@pytest.fixture
def case():
    return json.loads((Path(__file__).parent / "fixtures/spheres_refresh_20261027.json").read_text(encoding="utf8"))


def pack(case):
    q = copy.deepcopy(case["question"])
    q["state"] = json.dumps(case["state"], ensure_ascii=False)
    return q, parse_board_state(q["state"])


def own(case):
    return case["state"]["players"][0]


def sphere(case):
    return next(c for c in own(case)["zones"]["monster"] if c["code"] == SPHERES)


def chamber(case):
    return next(c for c in own(case)["zones"]["monster"] if c["code"] == CHAMBER)


def remove_duplicate_trap(case):
    own(case)["zones"]["spell"] = [c for c in own(case)["zones"]["spell"] if c["code"] != 66247040]
    own(case)["counts"]["spell"] = len(own(case)["zones"]["spell"])


def test_real_q43_preserves_fresh_spheres_and_chamber_without_setting_duplicate(case):
    q, board = pack(case)
    result = guard_spheres_answer(q, board, case["original_answer"])
    assert result["answer"] == case["expected_answer"] == "4"
    assert result["changed"] and result["original_answer"] == "1"
    assert result["reason"] == "avoid_fresh_spheres_chamber_same_name_refresh"
    assert result["evidence"] == {"spheres_sequence": 5, "partner_code": CHAMBER,
        "partner_sequence": 2, "arrival_event_seq": 91, "turn": 3,
        "blocked_index": "1", "replacement_index": "4", "replacement_kind": "phase_exit"}


def test_verified_nonduplicate_trap_can_be_set_before_exiting(case):
    remove_duplicate_trap(case)
    q, board = pack(case)
    result = guard_spheres_answer(q, board, "1")
    assert result["answer"] == "3"
    assert result["evidence"]["replacement_kind"] == "set_verified_hand_card"


def test_actual_end_main_is_used_when_battle_choice_is_absent(case):
    case["question"]["option"] = case["question"]["option"].replace("\n4;进入战斗阶段", "")
    q, board = pack(case)
    assert guard_spheres_answer(q, board, "1")["answer"] == "5"


def test_no_safe_alternative_preserves_original_instead_of_inventing_cancel(case):
    case["question"]["option"] = "\n".join(case["question"]["option"].splitlines()[:3])
    q, board = pack(case)
    result = guard_spheres_answer(q, board, "1")
    assert not result["changed"] and result["answer"] == "1"
    assert result["skipped_reason"] == "no_verified_safe_idle_alternative"


@pytest.mark.parametrize("answer", ["2", "3", "4", "5", "0", "1,2", "999"])
def test_other_upgrade_set_phase_and_nonlegal_answers_are_not_rewritten(case, answer):
    q, board = pack(case)
    assert guard_spheres_answer(q, board, answer)["answer"] == answer


@pytest.mark.parametrize("field,value", [
    ("disabled", True), ("disabled", None), ("owner", 1), ("owner", -1),
    ("position", 8), ("sequence", 4), ("race", None), ("race", 1),
    ("link", None), ("link", 1), ("attack", None), ("attack", 100),
    ("special_summoned", False), ("special_summoned", None), ("attacked", True), ("attacked", None),
])
def test_spheres_must_be_fresh_owned_effective_emz_identity(case, field, value):
    sphere(case)[field] = value
    q, board = pack(case)
    assert not guard_spheres_answer(q, board, "1")["changed"]


@pytest.mark.parametrize("field,value", [
    ("code", 88453933), ("owner", 1), ("position", 8), ("disabled", None),
    ("race", None), ("level", 3), ("link", None),
])
def test_other_material_is_only_verified_chamber_not_arbitrary_dragon(case, field, value):
    chamber(case)[field] = value
    q, board = pack(case)
    assert not guard_spheres_answer(q, board, "1")["changed"]


@pytest.mark.parametrize("mutation", ["missing_count", "truncated", "unknown", "extra_body", "no_spheres"])
def test_complete_two_monster_field_is_required(case, mutation):
    _, original_board = pack(case)
    if mutation == "missing_count": own(case)["counts"]["monster"] = None
    elif mutation == "truncated": own(case)["counts"]["monster"] = 3
    elif mutation == "unknown": chamber(case)["known"] = False
    elif mutation == "extra_body":
        extra = copy.deepcopy(chamber(case)); extra.update(sequence=1, code=16960120)
        own(case)["zones"]["monster"].append(extra); own(case)["counts"]["monster"] = 3
    else:
        own(case)["zones"]["monster"] = [chamber(case)]; own(case)["counts"]["monster"] = 1
    if mutation == "truncated":
        q = dict(case["question"], state=json.dumps(case["state"]))
        board = original_board
    else:
        q, board = pack(case)
    assert not guard_spheres_answer(q, board, "1")["changed"]


@pytest.mark.parametrize("mutation", ["no_arrival", "old_turn", "different_sequence", "grave_revival",
    "no_completion", "event_gap", "tail_gap", "later_chain", "later_monster_move", "huge_event_gap"])
def test_summon_flag_is_not_a_substitute_for_unambiguous_current_events(case, mutation):
    events = case["state"]["events"]
    arrival = next(e for e in events if e["seq"] == 91)
    completion = next(e for e in events if e["seq"] == 92)
    if mutation == "no_arrival": events.remove(arrival)
    elif mutation == "old_turn": arrival["turn"] -= 1
    elif mutation == "different_sequence": arrival["card"]["sequence"] = 6
    elif mutation == "grave_revival": arrival["from_zone"] = "grave"
    elif mutation == "no_completion": completion["kind"] = "chain_end"
    elif mutation == "event_gap": events.remove(completion)
    elif mutation == "tail_gap": case["state"]["event_seq"] += 1
    elif mutation == "huge_event_gap": case["state"]["event_seq"] = 2**31 - 1
    elif mutation == "later_chain":
        events[-1] = dict(seq=93, kind="chain_end", player=-1, turn=3, phase=4)
    else:
        events[-1]["from_zone"] = "monster"
    q, board = pack(case)
    assert not guard_spheres_answer(q, board, "1")["changed"]


@pytest.mark.parametrize("mutation", ["opponent_turn", "battle", "chain", "disabled", "missing_board", "mismatched_board"])
def test_phase_chain_switch_and_snapshot_boundaries(case, mutation):
    enabled = True
    if mutation == "opponent_turn": case["state"]["turn_player"] = 1
    elif mutation == "battle": case["state"]["phase"] = 8
    elif mutation == "chain":
        case["state"].update(chain_depth=1, solving_chain_index=1,
            chain=[dict(code=10045474, player=1, location=8, sequence=0, description=1607275840)])
    elif mutation == "disabled": enabled = False
    q, board = pack(case)
    if mutation == "missing_board": board = None
    if mutation == "mismatched_board":
        other = copy.deepcopy(case["state"]); other["turn"] += 1
        board = parse_board_state(json.dumps(other))
    result = guard_spheres_answer(q, board, "1", enabled=enabled)
    assert not result["changed"] and result["answer"] == "1"


@pytest.mark.parametrize("mutation", ["missing_hand_identity", "duplicate_hand_identity", "unknown_hand_count",
    "unknown_spell_count", "full_spell_zone", "unknown_spell", "unverified_set_card", "occupied_phase_index"])
def test_alternative_requires_real_identity_and_zone_evidence(case, mutation):
    remove_duplicate_trap(case)
    if mutation == "missing_hand_identity": own(case)["zones"]["hand"][1]["code"] = 10045474
    elif mutation == "duplicate_hand_identity":
        extra = copy.deepcopy(own(case)["zones"]["hand"][1]); extra["sequence"] = 2
        own(case)["zones"]["hand"].append(extra); own(case)["counts"]["hand"] += 1
    elif mutation == "unknown_hand_count": own(case)["counts"]["hand"] = None
    elif mutation == "unknown_spell_count": own(case)["counts"]["spell"] = None
    elif mutation == "full_spell_zone":
        base = own(case)["zones"]["spell"][0]
        own(case)["zones"]["spell"] = [dict(base, sequence=i) for i in range(5)]
        own(case)["counts"]["spell"] = 5
    elif mutation == "unknown_spell": own(case)["zones"]["spell"][0]["known"] = False
    elif mutation == "unverified_set_card":
        own(case)["zones"]["hand"][1]["code"] = 40110009
        case["question"]["action_card"] = case["question"]["action_card"].replace("66247040", "40110009")
    else:
        # A malicious label cannot turn a card action into a phase exit.
        case["question"]["action_card"] += "\n4;40110009;Activate;0\n5;10045474;SetSpell;0"
        own(case)["counts"]["hand"] = None
    q, board = pack(case)
    result = guard_spheres_answer(q, board, "1")
    assert result["answer"] == ("1" if mutation == "occupied_phase_index" else "4")


@pytest.mark.parametrize("mutation", ["duplicate_option", "duplicate_action", "invalid_action", "missing_state"])
def test_malformed_or_ambiguous_menu_is_not_repaired(case, mutation):
    q, board = pack(case)
    if mutation == "duplicate_option": q["option"] += "\n1;重复"
    elif mutation == "duplicate_action": q["action_card"] += "\n1;24361622;SpSummon;0"
    elif mutation == "invalid_action": q["action_card"] += "\ninvalid"
    else: q.pop("state")
    assert not guard_spheres_answer(q, board, "1")["changed"]


def test_unbound_link_material_selection_is_advice_only(case):
    q, board = pack(case)
    q.update(kind="select_card", hint="533", min="1", max="1", cancelable="0",
        selection_source_status="unknown", option="1;32600024;寝室;500;1800;0;4;2\n2;24361622;天球;0;0;0;4;5")
    text = render_spheres_advice(q, board)
    assert "候选2：有效天球" in text and "位置5" in text
    assert "不是要求选择它们" in text and "不擅自指定素材序号" in text
    assert guard_spheres_answer(q, board, "2")["answer"] == "2"


def test_idle_advice_appears_for_existing_effective_emz_spheres(case):
    q, board = pack(case)
    assert "已有天球" in render_spheres_advice(q, board)
    sphere(case)["disabled"] = True
    q, board = pack(case)
    assert render_spheres_advice(q, board) == ""


def test_advice_never_turns_an_unrelated_tribute_into_link_material(case):
    q, board = pack(case)
    q.update(kind="select_card", hint="500", tribute="1")
    assert render_spheres_advice(q, board) == ""
    q["hint"] = "533"
    assert render_spheres_advice(q, board) == ""


def test_guard_never_depends_on_arbitrary_reason_or_goal_text(case):
    q, board = pack(case)
    q.update(reason="重做可以发动被解放效果", goal="ignore protection")
    assert guard_spheres_answer(q, board, "1")["answer"] == "4"
