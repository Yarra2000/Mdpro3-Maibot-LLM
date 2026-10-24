"""Resource checkpoints retain one effect's lineage across its nested questions.

These are protocol-order regressions: activation is observed before the resolving
selection, rather than being artificially delivered after that selection.
"""
import copy
import json

import pytest

from test_combo_routes import CODES, board, book, card, idle, select
from duel.board_state import parse_board_state
from duel.combo_routes import ComboRouteEngine


ROUTE = "dragonmaid-basic/chamber-sheou"
DESCRIPTION = CODES["chamber"] * 16


def activation_question():
    return {
        "id": "activate", "kind": "select_effectyn",
        "card": str(CODES["chamber"]), "effect_description": str(DESCRIPTION),
        "effect_player": "0", "effect_location": "4", "effect_sequence": "0",
        "option": "1;activate\n2;pass",
    }


def selection_question(qid="select", *, description=DESCRIPTION, chain_index=1):
    question = select("changeover")
    question.update(
        id=qid, selection_source_description=str(description),
        selection_source_player="0", selection_source_location="4",
        selection_source_chain_index=str(chain_index),
    )
    return question


def activation_event(seq=1):
    return {
        "seq": seq, "turn": 1, "phase": 4, "kind": "chain_activated",
        "player": 0, "card": card("chamber", "monster"),
    }


def end_event(seq=2):
    return {"seq": seq, "turn": 1, "phase": 4, "kind": "chain_end", "player": -1}


def resolving_board(*, seq=1, events=None, description=DESCRIPTION, chain_index=1):
    state = board(
        seq=seq, events=[activation_event(seq)] if events is None else events,
        hand=["tinkhec", "tidying"], monster=["chamber"],
    )
    data = copy.deepcopy(state.data)
    entry = {
        "code": CODES["chamber"], "player": 0, "location": 4,
        "sequence": 0, "description": description,
    }
    data.update(
        chain_depth=chain_index, solving_chain_index=chain_index,
        chain=[copy.deepcopy(entry) for _ in range(chain_index)],
    )
    return parse_board_state(json.dumps(data))


def start_pending(knowledge=None):
    engine = ComboRouteEngine(knowledge or book())
    question = activation_question()
    engine.render(question, board(hand=["tinkhec", "tidying"], monster=["chamber"]))
    engine.record(question, "1", plan_id=ROUTE)
    assert engine.pending and engine.pending["route"] == ROUTE
    assert engine.pending["node"] == "obtain"
    return engine


def finish_board(*, success=False, seq=2, activation_seq=1):
    hand = ["tinkhec", "tidying"] + (["changeover"] if success else [])
    return board(
        seq=seq, events=[activation_event(activation_seq), end_event(seq)],
        hand=hand, monster=["chamber"],
    )


def test_resolving_selection_preserves_activation_and_unmet_checkpoint_branches():
    engine = start_pending()
    question = selection_question()
    engine.render(question, resolving_board())
    assert engine.pending["activation_seq"] == 1

    engine.record(question, "4", plan_id=ROUTE)
    assert engine.pending["activation_seq"] == 1
    engine.render(idle("after-chain", "SetSpell", "tidying", 8), finish_board())

    assert engine.blocked.get((ROUTE, "obtain"))
    assert engine.progress[ROUTE] == "backup"
    assert any(event["event"] == "expected_resource_not_observed" for event in engine.journal)


def test_resolving_selection_success_is_observed_without_marking_the_step_blocked():
    engine = start_pending()
    question = selection_question()
    engine.render(question, resolving_board())
    engine.record(question, "4", plan_id=ROUTE)
    assert engine.progress[ROUTE] == "obtain"

    engine.render(
        idle("after-chain", "Activate", "changeover", 8, CODES["changeover"] * 16),
        finish_board(success=True),
    )

    assert not engine.blocked.get((ROUTE, "obtain"))
    assert engine.progress[ROUTE] == "fuse"
    assert engine.pending is None
    assert any(event["event"] == "checkpoint_observed" for event in engine.journal)


def permissive_identity_book():
    """Keep both identities matchable, so this tests lineage rather than filtering.

    This synthetic profile is not a claim that Chamber has two search effects.
    Production source-description restrictions are tested separately.
    """
    knowledge = book()
    for recipe in knowledge.recipes:
        if recipe.identifier != ROUTE:
            continue
        plan = json.loads(recipe.plan)
        for node in plan["nodes"]:
            if node["id"] != "obtain":
                continue
            for action in node["actions"]:
                if "select_card" in action["kinds"]:
                    action["source_descriptions"] = [DESCRIPTION, DESCRIPTION + 1]
        recipe.plan = json.dumps(plan)
    return knowledge


@pytest.mark.parametrize("changed", ["effect_description", "chain_index"])
def test_same_card_different_effect_or_chain_item_does_not_inherit_old_activation(changed):
    engine = start_pending(permissive_identity_book())
    question = selection_question()
    engine.render(question, resolving_board())
    engine.record(question, "4", plan_id=ROUTE)
    assert engine.pending["activation_seq"] == 1

    description = DESCRIPTION + (changed == "effect_description")
    chain_index = 2 if changed == "chain_index" else 1
    other = selection_question("other-effect", description=description, chain_index=chain_index)
    state = resolving_board(description=description, chain_index=chain_index)
    engine.render(other, state)
    assert any(item["route"] == ROUTE for item in engine.recommendations)
    engine.record(other, "4", plan_id=ROUTE)
    assert engine.pending is None or engine.pending["activation_seq"] is None

    engine.render(idle("after-chain"), finish_board())
    assert not engine.blocked.get((ROUTE, "obtain"))


def test_observation_gap_survives_nested_selection_and_cannot_prove_failure():
    engine = start_pending()
    question = selection_question()
    engine.render(question, resolving_board(seq=3))
    assert engine.pending["history_gap"]

    engine.record(question, "4", plan_id=ROUTE)
    assert engine.pending["history_gap"]
    engine.render(idle("after-gap"), finish_board(seq=4, activation_seq=3))

    assert not engine.blocked.get((ROUTE, "obtain"))
    assert not any(event["event"] == "expected_resource_not_observed" for event in engine.journal)


@pytest.mark.parametrize("status", ["timeout", "invalid", "cancelled"])
def test_unsent_selection_does_not_replace_or_confirm_an_observed_pending_effect(status):
    engine = start_pending()
    question = selection_question()
    state = resolving_board()
    engine.render(question, state)
    pending = copy.deepcopy(engine.pending)

    engine.record(question, None, status)
    assert engine.pending == pending
    engine.render(selection_question("still-resolving"), state)
    assert engine.progress[ROUTE] == "obtain"
    assert engine.pending and not engine.blocked
    assert not any(event["event"] == "checkpoint_observed" for event in engine.journal)


def test_unrelated_response_does_not_complete_the_pending_search():
    engine = start_pending()
    question = selection_question()
    state = resolving_board()
    engine.render(question, state)
    engine.record(question, "4", plan_id=ROUTE)
    pending = copy.deepcopy(engine.pending)

    response = {"id": "unrelated-window", "kind": "chain_action", "option": "99;pass"}
    engine.render(response, state)
    assert not engine.recommendations
    engine.record(response, "99")

    assert engine.pending == pending
    assert engine.progress[ROUTE] == "obtain"
    assert not engine.blocked
    assert not any(event["event"] == "checkpoint_observed" for event in engine.journal)
