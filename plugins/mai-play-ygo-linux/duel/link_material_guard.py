"""Preserve Ladys only in a receipt-bound two-small-Dragon Spheres procedure.

A source-less Link prompt alone does not identify its summon. This module reads
the current question and bounded client receipts before linking the procedure to
the actual preceding SpSummon choice. It never rewrites unknown procedures or
claims that client submission proves server acceptance or summon completion.
"""
from __future__ import annotations

import json
from pathlib import Path

from .board_state import parse_board_state

SPHERES = 24361622
LADYS = 48658295
DISTILL = 16960120
CHAMBER = 32600024
DRAGON = 8192
MAX_TRACE_BYTES = 64 * 1024 * 1024
MAX_TAIL_BYTES = 2 * 1024 * 1024
MAX_TRACE_RECORDS = 64
MAX_QUESTION_BYTES = 256 * 1024
_FIELDS = ("id", "kind", "min", "max", "cancelable", "hint", "tribute",
           "selection_source_status", "option", "action_card")


def _result(original, *, answer=None, reason="", skipped_reason="", evidence=None):
    value = original if answer is None else str(answer)
    return {"answer": value, "original_answer": original, "changed": value != original,
            "reason": reason, "skipped_reason": skipped_reason, "evidence": evidence or {}}


def _number(raw):
    if not isinstance(raw, str) or not raw.isascii() or not raw.isdecimal():
        raise ValueError("noncanonical_index")
    value = int(raw)
    if value <= 0 or value > 0x7fffffff or str(value) != raw:
        raise ValueError("noncanonical_index")
    return value


def _question(lines):
    if not isinstance(lines, list) or not all(isinstance(line, str) for line in lines):
        raise ValueError("invalid_question_lines")
    result = {}
    for line in lines:
        key, sep, value = line.partition("=")
        if not sep:
            raise ValueError("invalid_question_line")
        if key not in _FIELDS and key != "state":
            continue
        if key in result:
            if key not in {"option", "action_card"}:
                raise ValueError("duplicate_question_field")
            result[key] += "\n" + value
        else:
            result[key] = value
    _number(result.get("id"))
    return result


def _signature(question):
    return ({key: question[key] for key in _FIELDS if key in question},
            parse_board_state(question.get("state", "")).data)


def _read_receipts(prefix, question):
    """A partial, stale, oversized, changed, or ambiguous trace fails open."""
    qpath, tpath = Path(str(prefix) + ".q"), Path(str(prefix) + ".trace.jsonl")
    if qpath.is_symlink() or tpath.is_symlink():
        raise ValueError("symlink_receipts")
    qstat = qpath.stat()
    if not 0 < qstat.st_size <= MAX_QUESTION_BYTES:
        raise ValueError("question_size")
    with qpath.open("rb") as handle:
        raw_question = handle.read(MAX_QUESTION_BYTES + 1)
    if len(raw_question) > MAX_QUESTION_BYTES:
        raise ValueError("question_size")
    current = _question(raw_question.decode("utf-8-sig").splitlines())
    if _signature(current) != _signature(question) or qpath.stat().st_mtime_ns != qstat.st_mtime_ns:
        raise ValueError("current_question_changed")
    with tpath.open("rb") as handle:
        size = tpath.stat().st_size
        if not 0 < size <= MAX_TRACE_BYTES:
            raise ValueError("trace_size")
        offset = max(0, size - MAX_TAIL_BYTES)
        handle.seek(offset)
        tail = handle.read(MAX_TAIL_BYTES)
    if tpath.stat().st_size != size or not tail.endswith(b"\n"):
        raise ValueError("trace_partial_or_changed")
    lines = tail.splitlines()
    if offset:
        lines = lines[1:]
    rows = [json.loads(line) for line in lines[-MAX_TRACE_RECORDS:]]
    if not rows or not all(isinstance(row, dict) and row.get("schema") == 1 for row in rows):
        raise ValueError("trace_schema")
    last = rows[-1]
    if last.get("event") != "question_emitted" or str(last.get("question_id")) != question["id"]:
        raise ValueError("not_current_pending_question")
    if _signature(_question(last.get("question_lines"))) != _signature(question):
        raise ValueError("trace_question_mismatch")
    stamp = last.get("created_at_ms")
    # The C# client emits this receipt immediately after atomically publishing .q.
    # Reused question IDs in a different process cannot borrow an older receipt.
    if type(stamp) is not int or abs(stamp - qstat.st_mtime_ns / 1_000_000) > 2000:
        raise ValueError("stale_question_receipt")
    return rows


def _identity(card):
    return tuple(card.get(key) for key in ("code", "controller", "location", "sequence"))


def _candidates(question, state):
    values = []
    field = state["players"][0]["zones"]["monster"]
    for line in question.get("option", "").splitlines():
        parts = line.split(";")
        if len(parts) != 8:
            raise ValueError("material_candidate_fields")
        index, code = _number(parts[0]), _number(parts[1])
        if parts[5:7] != ["0", "4"] or not parts[7].isascii() or not parts[7].isdecimal():
            raise ValueError("material_candidate_location")
        sequence = int(parts[7])
        if str(sequence) != parts[7] or sequence not in range(5):
            raise ValueError("material_candidate_position")
        matches = [c for c in field if c["code"] == code and c["controller"] == 0
                   and c["sequence"] == sequence and c["known"]]
        if len(matches) != 1:
            raise ValueError("material_identity_not_unique")
        values.append({"index": index, "code": code, "controller": 0, "location": 4,
                       "sequence": sequence})
    if not values or len({c["index"] for c in values}) != len(values) or len({_identity(c) for c in values}) != len(values):
        raise ValueError("ambiguous_material_candidates")
    return values


def _material(question, state):
    if (question.get("kind") != "select_card" or question.get("hint") != "533"
            or question.get("tribute") != "0" or question.get("min") != "1"
            or question.get("max") != "1" or question.get("cancelable") not in {"0", "1"}
            or question.get("selection_source_status") != "unknown"):
        raise ValueError("not_unbound_single_link_material")
    if parse_board_state(question.get("state", "")).data != state:
        raise ValueError("procedure_board_changed")
    return _candidates(question, state)


def _field(state):
    if (state["turn_player"] != 0 or state["phase"] not in (4, 256)
            or state["chain_depth"] != 0 or state["solving_chain_index"] != 0 or state["chain"]):
        raise ValueError("not_idle_own_main_phase")
    player = state["players"][0]
    cards = player["zones"]["monster"]
    if player["counts"]["monster"] != 3 or len(cards) != 3:
        raise ValueError("not_verified_three_dragon_field")
    expected = {LADYS: (8, 16), DISTILL: (3, 4), CHAMBER: (4, 32)}
    if {card["code"] for card in cards} != set(expected) or len({card["sequence"] for card in cards}) != 3:
        raise ValueError("not_verified_three_dragon_field")
    for card in cards:
        if (not card["known"] or card["controller"] != 0 or card.get("owner") != 0
                or card["position"] not in (1, 4) or card["sequence"] not in range(5)
                or card.get("disabled") is not False or card.get("race") != DRAGON
                or card.get("link") != 0 or (card.get("level"), card.get("attribute")) != expected[card["code"]]):
            raise ValueError("unverified_dragon_properties")
    opponent = state["players"][1]
    opponents = opponent["zones"]["monster"]
    if (opponent["counts"]["monster"] != len(opponents)
            or any(card["sequence"] in (5, 6) for card in opponents)):
        raise ValueError("extra_zone_occupancy_uncertain")
    return cards


def _submitted(group, qid, expected_events):
    if [row.get("event") for row in group] != expected_events:
        raise ValueError("missing_or_extra_receipt")
    if any(str(row.get("question_id")) != qid for row in group[:-1]):
        raise ValueError("receipt_question_mismatch")
    wire = group[-1]
    if wire.get("question_ids") != [int(qid)] or wire.get("fallback_reasons") != []:
        raise ValueError("fallback_or_batched_response")
    return wire


def _idle_receipts(group, state):
    question = _question(group[0].get("question_lines"))
    if question.get("kind") != "idle_action" or _signature(question)[1] != state:
        raise ValueError("summon_intent_not_same_idle_board")
    wire = _submitted(group, question["id"], ["question_emitted", "answer_read", "wire_response_queued"])
    answer = str(group[1].get("answer", ""))
    _number(answer)
    options, actions = {}, {}
    for line in question.get("option", "").splitlines():
        index, sep, label = line.partition(";")
        _number(index)
        if not sep or index in options:
            raise ValueError("idle_option_ambiguity")
        options[index] = label
    for line in question.get("action_card", "").splitlines():
        parts = line.split(";")
        if len(parts) != 4 or parts[0] not in options or parts[0] in actions:
            raise ValueError("idle_action_ambiguity")
        actions[parts[0]] = parts[1:]
    if actions.get(answer) != [str(SPHERES), "SpSummon", "0"]:
        raise ValueError("not_verified_spheres_summon")
    payload = bytes.fromhex(wire.get("payload_hex", ""))
    # MainPhaseAction.ToValue = (ActionIndex << 16) + MainAction.SpSummon(1).
    # GameBehavior assigns ActionIndex from the SpecialSummonableCards order;
    # CollectIdleOptions keeps that same order. Verify the slot as well as kind,
    # so a wire for a different summon cannot borrow the model's textual answer.
    special_slots = [key for key in sorted(actions, key=int) if actions[key][1] == "SpSummon"]
    expected_value = (special_slots.index(answer) << 16) + 1
    if len(payload) != 4 or int.from_bytes(payload, "little") != expected_value:
        raise ValueError("not_special_summon_wire")
    return question


def _material_receipts(group, state, expected_candidates):
    question = _question(group[0].get("question_lines"))
    values = _material(question, state)
    if {_identity(c) for c in values} != expected_candidates:
        raise ValueError("material_candidate_set_changed")
    wire = _submitted(group, question["id"], ["question_emitted", "answer_read", "selection_decoded",
                                             "selection_final", "wire_response_queued"])
    answer = _number(str(group[1].get("answer", "")))
    chosen = [c for c in values if c["index"] == answer]
    if len(chosen) != 1:
        raise ValueError("material_answer_not_candidate")
    chosen = chosen[0]
    for row in group[2:4]:
        selected = row.get("selected")
        if (row.get("repaired_by_script") is not False or not isinstance(selected, list)
                or len(selected) != 1 or not isinstance(selected[0], dict)
                or selected[0].get("index") != answer or _identity(selected[0]) != _identity(chosen)):
            raise ValueError("material_not_consumed_as_answered")
    wire_index = group[3]["selected"][0].get("wire_index")
    # Both ordinary SelectCard and the exposed first SelectUnselect group append
    # every candidate in packet order with candidateIndexes.Add(i). Undo entries
    # are not exposed. Thus matching a payload alone is insufficient: it must
    # also name the selected candidate's actual zero-based position in this menu.
    expected_wire_index = values.index(chosen)
    if (type(wire_index) is not int or wire_index != expected_wire_index
            or not 0 <= wire_index <= 255 or wire.get("payload_hex") != bytes([1, wire_index]).hex()):
        raise ValueError("material_wire_mismatch")
    return chosen


def _verified(question, board, prefix):
    if board is None or prefix is None or _signature(question)[1] != board.data:
        raise ValueError("missing_or_mismatched_current_board")
    state = board.data
    field = _field(state)
    candidates = _material(question, state)
    rows = _read_receipts(prefix, question)
    # The current pending selection must immediately follow either the summon
    # response, or exactly one fully submitted material selection.
    emitted = [index for index, row in enumerate(rows) if row.get("event") == "question_emitted"]
    if len(emitted) < 2:
        raise ValueError("missing_summon_receipt")
    start = None
    for index in reversed(emitted[:-1][-2:]):
        previous = _question(rows[index].get("question_lines"))
        if previous.get("kind") == "idle_action":
            start = index
            break
    if start is None:
        raise ValueError("missing_recent_summon_receipt")
    rows = rows[start:]
    for row in rows:
        if type(row.get("sequence")) is not int or type(row.get("created_at_ms")) is not int:
            raise ValueError("unsequenced_receipt")
    if any(right["sequence"] != left["sequence"] + 1 or right["created_at_ms"] < left["created_at_ms"]
           for left, right in zip(rows, rows[1:])):
        raise ValueError("receipt_gap_or_session_reset")
    boundaries = [index for index, row in enumerate(rows) if row.get("event") == "question_emitted"]
    if len(boundaries) not in (2, 3):
        raise ValueError("unexpected_procedure_length")
    ids = [_number(str(rows[index].get("question_id", ""))) for index in boundaries]
    if ids[-1] != _number(question["id"]) or any(b != a + 1 for a, b in zip(ids, ids[1:])):
        raise ValueError("nonconsecutive_question_ids")
    idle = _idle_receipts(rows[:boundaries[1]], state)
    all_identities = {(c["code"], 0, 4, c["sequence"]) for c in field}
    consumed = None
    if len(boundaries) == 3:
        consumed = _material_receipts(rows[boundaries[1]:boundaries[2]], state, all_identities)
    remaining = all_identities - ({_identity(consumed)} if consumed else set())
    if {_identity(c) for c in candidates} != remaining:
        raise ValueError("current_candidates_not_expected_remaining_materials")
    evidence = {"summon_question_id": idle["id"], "summon_code": SPHERES,
                "material_question_id": question["id"], "material_number": 2 if consumed else 1,
                "turn": state["turn"], "event_seq": state["event_seq"],
                "consumed_material": consumed, "server_acceptance_confirmed": False}
    return candidates, consumed, evidence


def guard_link_material_answer(question, board, answer, *, prefix=None, enabled=True):
    """Replace only a verified Ladys choice with a current legal small Dragon."""
    if not enabled:
        return _result(answer, skipped_reason="disabled")
    if question.get("kind") != "select_card" or question.get("hint") != "533":
        return _result(answer, skipped_reason="not_link_material")
    try:
        values, consumed, evidence = _verified(question, board, prefix)
        if consumed and consumed["code"] == LADYS:
            return _result(answer, skipped_reason="cannot_restore_consumed_core", evidence=evidence)
        chosen = next((card for card in values if str(card["index"]) == answer), None)
        if chosen is None or chosen["code"] != LADYS:
            return _result(answer, skipped_reason="model_already_preserves_core", evidence=evidence)
        alternatives = [card for card in values if card["code"] in {DISTILL, CHAMBER}]
        required = 1 if consumed else 2
        if len(alternatives) != required or consumed and consumed["code"] not in {DISTILL, CHAMBER}:
            return _result(answer, skipped_reason="no_verified_noncore_completion", evidence=evidence)
        # Preference is attached to a verified identity, never to menu order.
        alternative = next((card for card in alternatives if card["code"] == DISTILL), alternatives[0])
        evidence = {**evidence, "protected_code": LADYS, "replacement": alternative}
        return _result(answer, answer=alternative["index"], reason="preserve_ladys_in_verified_spheres_materials", evidence=evidence)
    except (OSError, ValueError, TypeError, KeyError, UnicodeError, OverflowError, RecursionError):
        return _result(answer, skipped_reason="unverified_link_procedure")


def render_link_material_advice(question, board, *, prefix=None):
    """Explain only the procedure confirmed by current client receipts."""
    if question.get("kind") != "select_card" or question.get("hint") != "533":
        return ""
    try:
        values, consumed, evidence = _verified(question, board, prefix)
    except (OSError, ValueError, TypeError, KeyError, UnicodeError, OverflowError, RecursionError):
        return ""
    if consumed and consumed["code"] == LADYS:
        return "【已核验的连接手续】客户端已提交贴身龙女作为前一张素材；当前候选无法撤回该选择。不要声称现在仍能保住贴身。按剩余合法候选完成本次天球手续。"
    alternatives = [c for c in values if c["code"] in {DISTILL, CHAMBER}]
    labels = "、".join(f"候选{c['index']}（卡号{c['code']}，我方怪兽区位置{c['sequence']}）" for c in alternatives)
    return ("【已核验的连接手续】客户端回执确认本次先选择特殊召唤天球之圣刻印；这不是按上次召唤名称猜测。"
            f"当前第{evidence['material_number']}张素材，可选择{labels}，完成两只非连接龙族的素材组合并保留仍有效的贴身龙女。"
            "贴身后续准备阶段的融合能力仍有价值；不要仅因它排在前面就拆掉。回执只证明客户端提交，不证明召唤已经成功。")
