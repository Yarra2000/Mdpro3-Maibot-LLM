"""Narrow, auditable protection against verified resource-loss decisions.

This is not a general tactical solver. Incomplete state, active opposing chains,
disabled protected monsters and missing legal alternatives preserve the answer.
"""
from __future__ import annotations

from .board_state import parse_board_state
from .combo_routes import legal_actions
from .selection_context import candidates, integer, source

LADY = 48658295
SHEOU = 24799107
CHANGEOVER = 40110009
HOUSES = {41232647, 41232648}
PROTECTED = {LADY, SHEOU, *HOUSES}
# Bound to the released card database's 0x133 monster family. A new card is
# advice-only until the allowlist and its tests are deliberately extended.
FAMILY = {12163590, 13171876, 13171877, 15848542, 16960120, 24799107,
          32600024, 40398073, 41232647, 41232648, 42055234, 48658295,
          49575521, 76782778, 88453933}


def _result(original, answer=None, reason="", skipped_reason=""):
    answer = original if answer is None else str(answer)
    return {"answer": answer, "changed": answer != original, "reason": reason,
            "original_answer": original, "skipped_reason": skipped_reason}


def _options(question):
    result = {}
    for line in question.get("option", "").splitlines():
        index, separator, label = line.partition(";")
        if not separator or not index.isdecimal() or int(index) <= 0 or index in result:
            return {}
        result[index] = label
    return result



def _lookup(state, identity):
    zone = {2: "hand", 4: "monster", 16: "grave"}.get(identity.get("location"))
    if zone is None or identity.get("controller") != 0:
        return None
    matches = [card for card in state["players"][0]["zones"][zone]
               if card["known"] and card["controller"] == 0
               and card["code"] == identity.get("code") and card["sequence"] == identity.get("sequence")]
    return matches[0] if len(matches) == 1 else None


def _complete_monsters(state):
    player = state["players"][0]
    cards = player["zones"]["monster"]
    return cards if player["counts"]["monster"] == len(cards) and all(
        card["known"] and card["controller"] == 0 and card["code"] > 0 for card in cards) else None


def _effective(card):
    return card is not None and card.get("disabled") is False and card["position"] in (1, 4)


def _recycle(question, state, evidence, original, options):
    src = source(question)
    if not (src["status"] in {"activating", "resolving"} and src["card"] == CHANGEOVER
            and src["player"] == 0 and src["location"] == 16 and src["description"] == CHANGEOVER * 16 + 1
            and integer(question.get("hint")) == 505 and integer(question.get("min")) == 1
            and integer(question.get("max")) == 1):
        return _result(original, skipped_reason="not_bound_changeover_recovery")
    link = src["chain_index"]
    chain = state["chain"]
    if len(chain) != 1 or link != 1 or any(chain[0].get(key) != expected for key, expected in
        (("code", CHANGEOVER), ("player", 0), ("location", 16), ("description", CHANGEOVER * 16 + 1))):
        return _result(original, skipped_reason="recovery_chain_context_incomplete")
    rows = {str(row["index"]): row for row in candidates(question)}
    selected = rows.get(original)
    if not selected or selected["code"] not in {LADY, SHEOU} or selected["controller"] != 0 or selected["location"] != 4:
        return _result(original, skipped_reason="original_not_protected_recovery_target")
    protected = _lookup(state, selected)
    if not _effective(protected):
        return _result(original, skipped_reason="protected_disabled_or_unknown")
    if evidence.get("status") != "recycle":
        return _result(original, skipped_reason="planner_does_not_confirm_recovery")
    for recommendation in evidence.get("recommendations", []):
        index = str(recommendation.get("index"))
        row = rows.get(index)
        if index == original or index not in options or not row:
            continue
        if (row["code"] != recommendation.get("code") or row["code"] not in FAMILY - PROTECTED
                or row["controller"] != 0 or row["location"] != 4 or _lookup(state, row) is None):
            continue
        return _result(original, index, "preserve_effective_lady_or_sheou_on_changeover_recovery")
    return _result(original, skipped_reason="no_verified_nonprotected_recovery_alternative")


def _safe_phase_exit(question, state, options, actions, evidence):
    # Setting a genuinely recommended spell cannot tribute or fuse the protected
    # monsters. Other unexamined action kinds are not presumed resource-safe.
    for recommendation in evidence.get("recommendations", []):
        matching = [row for row in actions if row["index"] == str(recommendation.get("index"))
                    and row["code"] == recommendation.get("code") and row["operation"] == "SetSpell"]
        if len(matching) == 1:
            return matching[0]["index"]
    action_indices = {row["index"] for row in actions}
    labels = ("进入战斗阶段", "结束主要阶段") if state["phase"] == 4 else ("结束主要阶段",)
    for label in labels:
        matches = [index for index, text in options.items() if text == label and index not in action_indices]
        if len(matches) == 1:
            return matches[0]
    return None


def _protect_field(question, state, evidence, original, options, actions, reason):
    if evidence.get("status") != "resource_risk":
        return _result(original, skipped_reason="planner_does_not_confirm_resource_risk")
    field = _complete_monsters(state)
    # Do not extrapolate from the planner's bounded top-four material pairs.
    # Every available material or recovery target is an effective protected card.
    if not field or any(card["code"] not in {LADY, SHEOU} for card in field):
        return _result(original, skipped_reason="other_or_unknown_field_materials_exist")
    if not all(_effective(card) for card in field):
        return _result(original, skipped_reason="protected_disabled_or_unknown")
    replacement = _safe_phase_exit(question, state, options, actions, evidence)
    if replacement is None:
        return _result(original, skipped_reason="no_verified_resource_safe_idle_alternative")
    return _result(original, replacement, reason)



def guard_ladys_answer(question, board, evidence, answer, *, enabled=True):
    """Return an auditable replacement or preserve the normalized model answer."""
    original = str(answer)
    if not enabled:
        return _result(original, skipped_reason="disabled")
    try:
        if board is None or not isinstance(evidence, dict):
            return _result(original, skipped_reason="state_or_planner_unavailable")
        current = parse_board_state(question.get("state", ""))
        if current.data != board.data:
            return _result(original, skipped_reason="question_board_mismatch")
        state = current.data
        if evidence.get("turn") != state["turn"]:
            return _result(original, skipped_reason="planner_turn_mismatch")
        if state["turn_player"] != 0 or state["phase"] not in (4, 256):
            return _result(original, skipped_reason="not_self_main_phase")
        if state["chain_depth"] != len(state["chain"]) or any(row["player"] != 0 for row in state["chain"]):
            return _result(original, skipped_reason="opponent_or_incomplete_chain_context")
        options = _options(question)
        if not options or original not in options:
            return _result(original, skipped_reason="original_not_single_current_legal_option")
        if question.get("kind") == "select_card":
            return _recycle(question, state, evidence, original, options)
        if question.get("kind") != "idle_action" or state["chain_depth"] != 0:
            return _result(original, skipped_reason="not_guarded_idle_action")
        actions = legal_actions(question)
        selected = [row for row in actions if row["index"] == original]
        if len(selected) != 1:
            return _result(original, skipped_reason="original_action_identity_ambiguous")
        action = selected[0]
        if action["code"] == LADY and action["operation"] == "SpSummon":
            return _protect_field(question, state, evidence, original, options, actions,
                                  "avoid_ladys_summon_consuming_only_effective_lady_or_sheou")
        if action["code"] == CHANGEOVER and action["operation"] == "Activate" and action["description"] == CHANGEOVER * 16 + 1:
            return _protect_field(question, state, evidence, original, options, actions,
                                  "avoid_changeover_recovery_bouncing_only_effective_lady_or_sheou")
        if action["code"] == CHANGEOVER and action["operation"] == "Activate" and action["description"] == CHANGEOVER * 16:
            # Initial deck composition and a legal contact summon do not prove
            # a recruitable lower remains in the deck. Keep this line advisory.
            return _result(original, skipped_reason="ladys_recruit_resource_not_verified")
        return _result(original, skipped_reason="not_protected_resource_action")
    except (ValueError, TypeError, KeyError, AttributeError, IndexError):
        return _result(original, skipped_reason="malformed_or_incomplete_guard_input")
