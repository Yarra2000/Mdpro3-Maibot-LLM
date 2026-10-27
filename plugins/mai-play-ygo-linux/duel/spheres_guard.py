"""Explain Link costs and block one verified, fresh Spheres-for-Spheres loop.

This is deliberately not a general Link-material selector. A material request
without a summon-source identity remains advisory, and unknown state preserves
the model's choice. Only the recorded Spheres + Chamber refresh is guarded.
"""
from __future__ import annotations

from .board_state import parse_board_state
from .selection_context import candidates, integer

SPHERES = 24361622
CHAMBER = 32600024
DRAGON = 0x2000
# These ordinary traps have no replacement of an occupied Field Zone. Other
# settable cards remain the model's choice until their costs are verified.
SAFE_SET_CARDS = {66247040, 10045474}


def _result(original, answer=None, reason="", skipped_reason="", evidence=None):
    value = original if answer is None else str(answer)
    return {"answer": value, "original_answer": original, "changed": value != original,
            "reason": reason, "skipped_reason": skipped_reason, "evidence": evidence or {}}


def _current_state(question, board):
    if board is None:
        return None
    current = parse_board_state(question.get("state", ""))
    return current.data if current.data == board.data else None


def _menu(question):
    options = {}
    for line in question.get("option", "").splitlines():
        index, separator, label = line.partition(";")
        value = integer(index, 0)
        if not separator or value <= 0 or str(value) != index or index in options:
            return {}, {}
        options[index] = label
    actions = {}
    for line in question.get("action_card", "").splitlines():
        parts = line.split(";")
        if (len(parts) != 4 or parts[0] not in options or parts[0] in actions
                or integer(parts[1], 0) <= 0 or integer(parts[3]) is None or not parts[2]):
            return {}, {}
        actions[parts[0]] = {"code": int(parts[1]), "operation": parts[2],
                             "description": int(parts[3])}
    return options, actions


def _complete_zone(state, zone):
    player = state["players"][0]
    cards = player["zones"][zone]
    if (player["counts"][zone] != len(cards)
            or len({c["sequence"] for c in cards}) != len(cards)
            or any(not c["known"] or c["code"] <= 0 or c["controller"] != 0 for c in cards)):
        return None
    return cards


def _effective_spheres(card):
    return (card["code"] == SPHERES and card["controller"] == 0 and card.get("owner") == 0
            and card["sequence"] in (5, 6) and card["position"] == 1
            and card.get("disabled") is False and card.get("race") == DRAGON
            and card.get("link") == 2 and card.get("attack") == 0)


def _fresh_arrival(state, card):
    """A flag alone is not a same-turn summon/identity proof.

    Require an observed extra-deck arrival followed immediately by completion.
    After that, only ordinary own hand-to-backrow moves are covered. Chains,
    later monster moves and missing events leave room for tactical exceptions.
    """
    if card.get("special_summoned") is not True or card.get("attacked") is not False:
        return None
    events = state["events"]
    matches = [event for event in events if event["kind"] == "move"
               and event["player"] == 0 and event["turn"] == state["turn"]
               and event["phase"] == state["phase"] and event.get("from_player") == 0
               and event.get("from_zone") == "extra_faceup" and event.get("to_zone") == "monster"
               and event.get("card", {}).get("known") is True
               and event["card"].get("code") == SPHERES
               and event["card"].get("controller") == 0
               and event["card"].get("sequence") == card["sequence"]]
    if not matches:
        return None
    arrival = matches[-1]
    tail = [event for event in events if event["seq"] >= arrival["seq"]]
    if (len(tail) < 2 or len(tail) != state["event_seq"] - arrival["seq"] + 1
            or any(right["seq"] != left["seq"] + 1 for left, right in zip(tail, tail[1:]))
            or tail[1]["kind"] != "special_summoned"
            or any(e["player"] != 0 or e["turn"] != state["turn"] or e["phase"] != state["phase"] for e in tail)):
        return None
    if any(e["kind"] != "move" or e.get("from_player") != 0
           or e.get("from_zone") != "hand" or e.get("to_zone") != "spell" for e in tail[2:]):
        return None
    return arrival["seq"]


def _verified_pair(state):
    field = _complete_zone(state, "monster")
    if field is None or len(field) != 2:
        return None
    spheres = [c for c in field if _effective_spheres(c)]
    chamber = [c for c in field if c["code"] == CHAMBER and c["position"] in (1, 4)
               and c["sequence"] in range(5) and c.get("owner") == 0
               and c.get("race") == DRAGON and c.get("level") == 4
               and c.get("link") == 0 and c.get("disabled") is False]
    if len(spheres) != 1 or len(chamber) != 1:
        return None
    arrival = _fresh_arrival(state, spheres[0])
    if arrival is None:
        return None
    return {"spheres_sequence": spheres[0]["sequence"], "partner_code": CHAMBER,
            "partner_sequence": chamber[0]["sequence"], "arrival_event_seq": arrival,
            "turn": state["turn"]}


def _safe_alternative(state, options, actions):
    hand = _complete_zone(state, "hand")
    spells = _complete_zone(state, "spell")
    if hand is not None and spells is not None and all(c["sequence"] in range(8) for c in spells):
        occupied = {card["sequence"] for card in spells if card["sequence"] in range(5)}
        # Do not spend another slot merely to set a duplicate already on field.
        on_field = {card["code"] for card in spells}
        if len(occupied) < 5:
            for index, row in actions.items():
                matches = [card for card in hand if card["code"] == row["code"]
                           and card.get("owner") == 0]
                if (row["operation"] == "SetSpell" and row["code"] in SAFE_SET_CARDS
                        and len(matches) == 1 and row["code"] not in on_field):
                    return index, "set_verified_hand_card"
    labels = ("进入战斗阶段", "结束主要阶段") if state["phase"] == 4 else ("结束主要阶段",)
    for label in labels:
        matches = [index for index, text in options.items() if text == label and index not in actions]
        if len(matches) == 1:
            return matches[0], "phase_exit"
    return None, ""


def render_spheres_advice(question, board):
    """Return bounded advice only; unbound material selections are never rewritten."""
    kind = question.get("kind")
    link_material = (kind == "select_card" and integer(question.get("hint")) == 533
                     and question.get("tribute") != "1")
    lines = []
    try:
        state = _current_state(question, board)
        if link_material and state is not None:
            field = state["players"][0]["zones"]["monster"]
            protected = []
            names = {48658295: "贴身", 24799107: "耀光", SPHERES: "天球"}
            for row in candidates(question):
                matching = [card for card in field if card["known"] and card["controller"] == 0
                            and card["code"] == row["code"] and card["sequence"] == row["sequence"]
                            and card["position"] in (1, 4) and card.get("disabled") is False]
                if (row["controller"] != 0 or row["location"] != 4 or row["code"] not in names
                        or len(matching) != 1 or row["code"] == SPHERES and not _effective_spheres(matching[0])):
                    continue
                protected.append(f"候选{row['index']}：有效{names[row['code']]}，位置{row['sequence']}")
            if protected:
                lines += ["【本次连接候选中的已成型资源】", "；".join(protected),
                          "这些卡是当前素材成本提示，不是要求选择它们。比较保留这些资源的合法组合；本次召唤对象未知时不擅自指定素材序号。"]
        if kind == "idle_action" and state is not None:
            _, actions = _menu(question)
            if (any(a["code"] == SPHERES and a["operation"] == "SpSummon" for a in actions.values())
                    and any(c["known"] and _effective_spheres(c) for c in state["players"][0]["zones"]["monster"])):
                lines += ["【已有天球：先比较是否真的升级】",
                          "场上已有额外怪兽区中有效的天球。再出同名通常不能增加这份场面干扰；尤其不要把已有天球和另一只怪送墓，只换回一只天球。",
                          "连接送墓不是解放，不触发天球的被解放拉怪效果。只有已知的换区、状态恢复或其他实际收益才重新比较；旧天球失效或不在额外怪兽区须另算。"]
    except (ValueError, TypeError, KeyError, AttributeError, IndexError):
        pass
    return "\n".join(lines)


def guard_spheres_answer(question, board, answer, *, enabled=True):
    """Guard only a freshly summoned, effective EMZ Spheres + Chamber refresh."""
    original = str(answer)
    if not enabled:
        return _result(original, skipped_reason="disabled")
    try:
        if question.get("kind") != "idle_action":
            return _result(original, skipped_reason="not_guarded_idle_action")
        state = _current_state(question, board)
        if state is None:
            return _result(original, skipped_reason="question_board_unavailable_or_mismatch")
        if state["turn_player"] != 0 or state["phase"] not in (4, 256):
            return _result(original, skipped_reason="not_self_main_phase")
        if state["chain_depth"] != 0 or state["chain"] or state["solving_chain_index"] != 0:
            return _result(original, skipped_reason="active_or_incomplete_chain")
        options, actions = _menu(question)
        if not options or original not in options:
            return _result(original, skipped_reason="original_not_single_current_legal_option")
        selected = actions.get(original)
        if not selected or selected["code"] != SPHERES or selected["operation"] != "SpSummon" or selected["description"] != 0:
            return _result(original, skipped_reason="not_spheres_summon")
        evidence = _verified_pair(state)
        if evidence is None:
            return _result(original, skipped_reason="fresh_spheres_chamber_pair_not_verified")
        replacement, operation = _safe_alternative(state, options, actions)
        if replacement is None:
            return _result(original, skipped_reason="no_verified_safe_idle_alternative", evidence=evidence)
        evidence.update(blocked_index=original, replacement_index=replacement, replacement_kind=operation)
        return _result(original, replacement, "avoid_fresh_spheres_chamber_same_name_refresh", evidence=evidence)
    except (ValueError, TypeError, KeyError, AttributeError, IndexError):
        return _result(original, skipped_reason="malformed_or_incomplete_guard_input")
