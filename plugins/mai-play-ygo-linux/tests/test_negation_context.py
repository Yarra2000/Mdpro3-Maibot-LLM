"""Offline negation-target regressions. Fixtures retain public cards only.

Two minimized, anonymized cases come from 2026-10-27 decision records: the
incorrect target at q93 and the correctly targeted Parlor at q6. No player,
room, account, prompt history, API configuration, or hidden cards are included.
"""
from pathlib import Path
import copy
import json
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from duel.brain_bridge import BrainBridge
from duel.negation_context import negation_lines
from duel.selection_context import candidates, context_lines, source


PUBLIC_CASES = {
    "wrong_sheou_q93": {
        "turn": 6, "question_id": "93", "original_answer": "1", "linked_option": 3,
        "chain_code": 16960120, "chain_sequence": 2, "chain_description": 271361920,
        "veiler_sequence": 0,
        "monsters": [(24799107, "半龙女仆·耀光龙女", 3500, 2000, 0),
                     (32600024, "半龙女仆·寝室龙女", 500, 1800, 1),
                     (16960120, "半龙女仆·蒸馏室龙女", 500, 1700, 2)],
    },
    "correct_parlor_q6": {
        "turn": 1, "question_id": "6", "original_answer": "4", "linked_option": 4,
        "chain_code": 88453933, "chain_sequence": 3, "chain_description": 1415262928,
        "veiler_sequence": 4,
        "monsters": [(99753860, "结合与乖离之无垢大艺术", 1000, 1800, 0),
                     (62368221, "净化与腐败之无垢大艺术", 1000, 2100, 1),
                     (59581480, "耀圣之波诗 狄娜", 2400, 1800, 2),
                     (88453933, "半龙女仆·客厅龙女", 500, 1700, 3),
                     (4063756, "幻狱神 米底丘利乌斯", 9000, 0, 5)],
    },
}


def public_question(case_name="wrong_sheou_q93"):
    case = PUBLIC_CASES[case_name]
    monsters = [{"zone": "monster", "controller": 1, "sequence": sequence,
                 "position": 1, "known": True, "code": code, "name": name,
                 "attack": attack, "defense": defense, "disabled": False}
                for code, name, attack, defense, sequence in case["monsters"]]
    players = []
    for side in (0, 1):
        zones = {zone: [] for zone in ("hand", "monster", "spell", "grave", "banished", "extra_faceup")}
        zones["monster"] = copy.deepcopy(monsters) if side else []
        counts = {zone: None for zone in ("hand", "deck", "extra", "monster", "spell", "grave", "banished")}
        counts["monster"] = len(monsters) if side else None
        players.append({"side": side, "lp": None, "zones": zones, "counts": counts})
    state = {"version": 1, "turn": case["turn"], "turn_player": 1, "phase": 4,
             "chain_depth": 2, "solving_chain_index": 0, "event_seq": 0, "events": [],
             "players": players, "chain": [
                 {"code": case["chain_code"], "player": 1, "location": 4,
                  "sequence": case["chain_sequence"], "description": case["chain_description"]},
                 {"code": 97268403, "player": 0, "location": 2,
                  "sequence": case["veiler_sequence"], "description": 1556294432}]}
    return {"id": case["question_id"], "kind": "select_card", "hint": "573",
            "min": "1", "max": "1", "cancelable": "0",
            "selection_source_status": "activating", "selection_source_card": "97268403",
            "selection_source_player": "0", "selection_source_location": "2",
            "selection_source_chain_index": "2", "selection_source_description": "1556294432",
            "option": "\n".join(f"{i};{code};{name};{attack};{defense};1;4;{sequence}"
                                for i, (code, name, attack, defense, sequence) in enumerate(case["monsters"], 1)),
            "state": json.dumps(state, ensure_ascii=False)}


def modify_state(q, change):
    state = json.loads(q["state"])
    change(state)
    q["state"] = json.dumps(state, ensure_ascii=False)


def rendered(q):
    return "\n".join(negation_lines(q, source(q), candidates(q)))


@pytest.mark.parametrize("case_name", list(PUBLIC_CASES))
def test_real_public_cases_link_the_activating_monster_without_changing_the_answer(case_name, tmp_path):
    q = public_question(case_name)
    original = copy.deepcopy(q)
    expected = PUBLIC_CASES[case_name]["linked_option"]
    text = rendered(q)
    assert "本次无效来源：我方 CL2" in text
    assert f"→ 候选 {expected}：" in text
    assert "当前在相同位置表侧可见，尚未显示无效" in text
    assert "攻击力高、名气大或排在第一项" in text
    assert "CL2：对方" not in text
    assert q == original
    # The helper exposes causality; it does not silently replace model output.
    answer = PUBLIC_CASES[case_name]["original_answer"]
    assert BrainBridge._normalize_answer("select_card", answer, q) == answer
    bridge = BrainBridge(prefix=tmp_path / "brain", generate=lambda prompt: None)
    assert f"→ 候选 {expected}：" in bridge._build_prompt(q)


@pytest.mark.parametrize("veiler", [97268402, 97268403])
def test_target_hint_requires_a_protocol_bound_known_source_and_accepts_both_veilers(veiler):
    q = public_question()
    q.update(hint="551", selection_source_card=str(veiler))
    modify_state(q, lambda s: s["chain"][1].update(code=veiler))
    assert "→ 候选 3：" in rendered(q)


def test_impermanence_target_hint_is_explicitly_supported():
    q = public_question()
    q.update(hint="551", selection_source_card="10045474", selection_source_location="8")
    modify_state(q, lambda s: s["chain"][1].update(code=10045474, location=8))
    assert "→ 候选 3：" in rendered(q)


@pytest.mark.parametrize("change", [
    {"selection_source_card": "999", "card_name": "效果遮蒙者"},
    {"selection_source_status": "unknown"},
    {"selection_source_chain_index": "1"},
    {"selection_source_description": "-1"},
    {"selection_source_player": "1"},
    {"hint": "504"},
    {"kind": "chain_action"},
    {"tribute": "1"},
])
def test_other_target_effects_and_unbound_sources_are_not_called_negation(change):
    q = public_question()
    q["hint"] = "551"
    q.update(change)
    assert rendered(q) == ""


@pytest.mark.parametrize("disabled, phrase", [(True, "当前已处于无效状态"), (None, "当前无效状态未知")])
def test_disabled_or_unknown_status_is_not_a_confirmed_fresh_negation(disabled, phrase):
    q = public_question()
    modify_state(q, lambda s: s["players"][1]["zones"]["monster"][2].update(disabled=disabled))
    text = rendered(q)
    assert "→ 候选 3：" in text and phrase in text
    assert "尚未显示无效" not in text
    assert "没有确认同时满足" in text


def test_same_name_other_position_cannot_substitute_for_chain_source():
    q = public_question()
    q["option"] += "\n4;16960120;半龙女仆·蒸馏室龙女;500;1700;1;4;3"
    text = rendered(q)
    assert "→ 候选 3：" in text and "→ 候选 4：" not in text
    q["option"] = "\n".join(row for row in q["option"].splitlines() if not row.startswith("3;"))
    text = rendered(q)
    assert "未找到卡号、控制者、区域、位置全部一致" in text
    assert "同卡号候选 4" in text and "→ 候选" not in text


def test_opponent_card_cannot_match_own_monster_with_same_code_and_position():
    q = public_question()
    q["option"] = q["option"].replace("16960120;半龙女仆·蒸馏室龙女;500;1700;1;4;2",
                                        "16960120;半龙女仆·蒸馏室龙女;500;1700;0;4;2")
    assert "未找到卡号、控制者、区域、位置全部一致" in rendered(q)
    assert "→ 候选" not in rendered(q)


@pytest.mark.parametrize("location", [2, 16, 32])
def test_non_field_activation_cannot_match_a_field_monster(location):
    q = public_question()
    modify_state(q, lambda s: s["chain"][0].update(location=location))
    assert "不是怪兽区发动" in rendered(q)
    assert "→ 候选" not in rendered(q)


@pytest.mark.parametrize("change", ["absent", "hidden", "facedown", "duplicate"])
def test_legal_candidate_does_not_prove_current_visible_state(change):
    q = public_question()
    def alter(state):
        monsters = state["players"][1]["zones"]["monster"]
        if change == "absent":
            monsters.pop()
        elif change == "hidden":
            monsters[2].update(known=False, name="HIDDEN_SENTINEL")
        elif change == "facedown":
            monsters[2].update(position=8, name="HIDDEN_SENTINEL")
        else:
            monsters.append(copy.deepcopy(monsters[2]))
        state['players'][1]['counts']['monster'] = len(monsters)
    modify_state(q, alter)
    text = rendered(q)
    assert "当前可见局面未确认" in text
    assert "尚未显示无效" not in text and "HIDDEN_SENTINEL" not in text


def test_unknown_candidate_identity_is_never_filled_from_chain_name():
    q = public_question()
    q["option"] = "1;0;HIDDEN_SENTINEL;0;0;1;4;2"
    text = rendered(q)
    assert "HIDDEN_SENTINEL" not in text
    assert "未找到卡号、控制者、区域、位置全部一致" in text


def test_duplicate_candidate_coordinates_are_not_treated_as_unique():
    q = public_question()
    q["option"] += "\n4;16960120;重复候选;500;1700;1;4;2"
    text = rendered(q)
    assert "关联不唯一" in text and "→ 候选" not in text


def test_partial_legacy_candidate_cannot_be_joined_by_card_code_only():
    q = public_question()
    q["option"] = "3;16960120;半龙女仆·蒸馏室龙女;500;1700"
    assert "未找到卡号、控制者、区域、位置全部一致" in rendered(q)


def test_recorded_departure_then_return_does_not_prove_same_activation_entity():
    q = public_question()
    def alter(state):
        card = copy.deepcopy(state["players"][1]["zones"]["monster"][2])
        moved = {**card, "zone": "grave", "sequence": 0}
        state["events"] = [
            {"seq": 1, "kind": "chain_activated", "player": 1, "turn": 6, "phase": 4, "card": card},
            {"seq": 2, "kind": "move", "player": 1, "turn": 6, "phase": 4, "card": moved,
             "from_player": 1, "from_zone": "monster", "to_zone": "grave"},
        ]
        state["event_seq"] = 2
    modify_state(q, alter)
    text = rendered(q)
    assert "不能确认仍是同一发动实体" in text
    assert "尚未显示无效" not in text


@pytest.mark.parametrize("current_activation", [True, False])
def test_previous_chain_departure_does_not_taint_current_target(current_activation):
    q = public_question()
    def alter(state):
        card = copy.deepcopy(state["players"][1]["zones"]["monster"][2])
        base = {"player": 1, "turn": 6, "phase": 4}
        state["events"] = [
            {**base, "seq": 1, "kind": "chain_activated", "card": card},
            {**base, "seq": 2, "kind": "move", "card": {**card, "zone": "grave", "sequence": 0},
             "from_player": 1, "from_zone": "monster", "to_zone": "grave"},
            {**base, "seq": 3, "kind": "chain_end"},
            {**base, "seq": 4, "kind": "move", "card": card,
             "from_player": 1, "from_zone": "grave", "to_zone": "monster"},
        ]
        if current_activation:
            state["events"].append({**base, "seq": 5, "kind": "chain_activated", "card": card})
        state["event_seq"] = len(state["events"])
    modify_state(q, alter)
    text = rendered(q)
    assert "→ 候选 3：" in text and "尚未显示无效" in text
    assert "不能确认仍是同一发动实体" not in text


@pytest.mark.parametrize("previous_chain", [True, False])
def test_same_chain_return_and_reactivation_remains_ambiguous(previous_chain):
    q = public_question()
    def alter(state):
        card = copy.deepcopy(state["players"][1]["zones"]["monster"][2])
        base = {"player": 1, "turn": 6, "phase": 4}
        events = [{**base, "kind": "chain_end"}] if previous_chain else []
        events += [
            {**base, "kind": "chain_activated", "card": card},
            {**base, "kind": "move", "card": {**card, "zone": "grave", "sequence": 0},
             "from_player": 1, "from_zone": "monster", "to_zone": "grave"},
            {**base, "kind": "move", "card": card,
             "from_player": 1, "from_zone": "grave", "to_zone": "monster"},
            {**base, "kind": "chain_activated", "card": card},
        ]
        state["events"] = [{**event, "seq": index} for index, event in enumerate(events, 1)]
        state["event_seq"] = len(events)
    modify_state(q, alter)
    text = rendered(q)
    assert "不能确认仍是同一发动实体" in text
    assert "尚未显示无效" not in text


def test_resolving_source_does_not_treat_higher_resolved_links_as_pending():
    q = public_question()
    q["selection_source_status"] = "resolving"
    def alter(state):
        state["solving_chain_index"] = 2
        state["chain_depth"] = 3
        state["chain"].append({"code": 24799107, "player": 1, "location": 4, "sequence": 0, "description": 0})
    modify_state(q, alter)
    text = rendered(q)
    assert "→ 候选 3：" in text
    assert "CL3：" not in text and "→ 候选 1：" not in text


def test_preemptive_negation_does_not_invent_an_opponent_effect():
    q = public_question()
    q["selection_source_chain_index"] = "1"
    def alter(state):
        state["chain"] = state["chain"][1:]
        state["chain_depth"] = 1
    modify_state(q, alter)
    text = rendered(q)
    assert "未见可对应的待处理对方连锁项" in text
    assert "比较预防性无效" in text and "→ 候选" not in text


def test_missing_source_is_explained_without_using_stale_legacy_chain():
    q = public_question()
    q["selection_source_status"] = "unknown"
    q["chain"] = "24799107;过时来源哨兵;1"
    text = rendered(q)
    assert "本题来源未与实时连锁可靠绑定" in text
    assert "→ 候选 3：" in text and "→ 候选 1：" not in text
    assert "过时来源哨兵" not in text


@pytest.mark.parametrize("hint", ["551", "573"])
@pytest.mark.parametrize("change", [
    {"selection_source_card": "999"},
    {"selection_source_chain_index": "1"},
    {"selection_source_description": "-1"},
    {"selection_source_status": "resolving"},
])
def test_unbound_source_label_is_not_presented_as_current_fact(hint, change):
    q = public_question()
    q.update(hint=hint, **change)
    text = "\n".join(context_lines(q))
    assert "协议提供的来源字段（未与实时连锁核实）" in text
    assert "不能按它们认定哪张卡正在发动或处理效果" in text
    assert "正在发动的来源（发动手续尚未完成）" not in text
    assert "处理中的来源：" not in text
    assert "当前处于发动手续阶段" not in text


def test_incomplete_chain_does_not_assert_a_verified_source_label():
    q = public_question()
    modify_state(q, lambda state: state.update(chain_depth=3))
    text = "\n".join(context_lines(q))
    assert "协议提供的来源字段（未与实时连锁核实）" in text
    assert "当前处于发动手续阶段" not in text


def test_source_label_retains_legacy_compatibility_without_snapshot():
    q = public_question()
    q.pop("state")
    text = "\n".join(context_lines(q))
    assert "正在发动的来源（发动手续尚未完成）" in text
    assert "协议提供的来源字段" not in text


@pytest.mark.parametrize("bad_state", ["", "not-json", "{}"])
def test_invalid_snapshot_does_not_invent_a_chain_link(bad_state):
    q = public_question()
    q["state"] = bad_state
    assert "快照缺失或无效" in rendered(q)
    assert "→ 候选" not in rendered(q)


def test_partial_chain_snapshot_does_not_assign_unreliable_cl_numbers():
    q = public_question()
    modify_state(q, lambda s: s.update(chain_depth=3))
    assert "连锁快照不完整" in rendered(q)
    assert "→ 候选" not in rendered(q)


@pytest.mark.parametrize('change', [{'code': 0}, {'sequence': -1}])
def test_unknown_chain_identity_or_position_is_not_guessed(change):
    q = public_question()
    modify_state(q, lambda s: s['chain'][0].update(change))
    text = rendered(q)
    assert '身份或位置不足' in text and '→ 候选' not in text


def test_multiple_opposing_links_are_distinct_and_ordered_before_our_source():
    q = public_question()
    q['selection_source_chain_index'] = '3'
    def alter(state):
        state['chain'].insert(1, {'code': 24799107, 'player': 1, 'location': 4, 'sequence': 0, 'description': 0})
        state['chain_depth'] = 3
    modify_state(q, alter)
    text = rendered(q)
    assert '本次无效来源：我方 CL3' in text
    assert text.index('- CL2：') < text.index('- CL1：')
    assert '→ 候选 1：' in text and '→ 候选 3：' in text
    assert '- CL3：' not in text


def test_prompt_retains_immunity_and_scope_exceptions_and_never_filters_candidates():
    q = public_question()
    before = candidates(q)
    text = "\n".join(context_lines(q))
    assert "合法可选不等于无效一定生效" in text
    assert "有效抗性" in text and "按来源卡文核对无效范围" in text
    assert candidates(q) == before


def test_link_material_advice_does_not_treat_sending_as_tribute_or_invent_summon_target():
    q = public_question()
    q['hint'] = '533'
    text = '\n'.join(context_lines(q))
    assert '连接素材送墓不等于解放' in text
    assert '有明确升级或其他实际收益时仍可使用它们' in text
    assert '不猜测尚未提供的召唤目标' in text
    assert '【无效目标与当前连锁】' not in text
