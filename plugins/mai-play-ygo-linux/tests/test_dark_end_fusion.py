"""Observed Dark End fusion menus guide Sheou without forcing the model's choice."""
from copy import deepcopy
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from duel.board_state import parse_board_state
from duel.combo_knowledge import compile_plan, read_document, validate_document
from duel.combo_routes import ComboRouteEngine


DARK_END = 62002838
SHEOU = 24799107
HOUSE = 41232647
HOUSE_ALT = 41232648
CHAMBER = 32600024
KITCHEN = 16960120
CHANGEOVER = 40110009
FUSION_EFFECT = 992045409
DESTROY_EFFECT = 992045410


def engine():
    profile = read_document(ROOT / "knowledge/dragonmaid-dark-end.json")
    validate_document(profile)
    recipes = [
        SimpleNamespace(
            identifier=profile["id"] + "/" + recipe["id"],
            title=recipe["title"], phases=frozenset(recipe["phases"]),
            turn_player=recipe["turn_player"],
            plan=compile_plan(recipe["plan"], profile["cards"]),
        )
        for recipe in sorted(profile["recipes"], key=lambda value: -value["priority"])
    ]
    return ComboRouteEngine(SimpleNamespace(recipes=recipes))


def card(code, zone, sequence=0):
    return {"zone": zone, "controller": 0, "sequence": sequence, "position": 1,
            "known": True, "code": code, "name": "card-" + str(code)}


def board(*, phase=4, player=0, chain=1, **own):
    players = []
    for side in (0, 1):
        zones = {zone: [] for zone in ("hand", "monster", "spell", "grave", "banished", "extra_faceup")}
        if side == 0:
            for zone, codes in own.items():
                zones[zone] = [card(code, zone, index) for index, code in enumerate(codes)]
        counts = {zone: len(zones[zone]) for zone in ("hand", "monster", "spell", "grave", "banished")}
        counts.update(deck=30, extra=14)
        players.append({"side": side, "lp": 8000, "counts": counts, "zones": zones})
    return parse_board_state(json.dumps({
        "version": 1, "turn": 1, "turn_player": player, "phase": phase,
        "chain_depth": chain, "solving_chain_index": 1 if chain else 0, "chain": [],
        "players": players, "event_seq": 0, "events": [],
    }))


def live_board(**changes):
    own = {"hand": [KITCHEN, 14558127, 78231356], "monster": [CHAMBER, DARK_END]}
    own.update(changes)
    return board(**own)


def idle(description=FUSION_EFFECT, *, index=5, code=DARK_END):
    return {"id": "9", "kind": "idle_action", "option": f"{index};legal activation\n99;end phase",
            "action_card": f"{index};{code};Activate;{description}"}


def selection(*, source=DARK_END, description=FUSION_EFFECT, location=4, indices=(1, 2)):
    # Keep the live case's two Sheou, two House, alt-art House and Borreload.
    options = [(indices[0], SHEOU), (indices[1], SHEOU), (3, HOUSE),
               (4, HOUSE), (5, HOUSE_ALT), (6, 92892239)]
    return {"id": "10", "kind": "select_card", "hint": "509", "min": "1", "max": "1",
            "selection_source_status": "resolving", "selection_source_card": str(source),
            "selection_source_player": "0", "selection_source_description": str(description),
            "selection_source_location": str(location), "selection_source_chain_index": "1",
            "option": "\n".join(f"{index};{code};candidate;0;0;0;64;{sequence}"
                                  for sequence, (index, code) in enumerate(options))}


def test_live_fusion_choice_exposes_both_legal_sheou_copies_in_the_current_menu():
    e = engine()
    e.render(selection(), live_board())
    assert {(r["index"], r["code"]) for r in e.recommendations} == {("1", SHEOU), ("2", SHEOU)}


def test_shuffled_fusion_menu_uses_current_indices_not_the_recorded_answer_number():
    e = engine()
    e.render(selection(indices=(17, 23)), live_board())
    assert {r["index"] for r in e.recommendations} == {"17", "23"}


def test_dark_end_activation_uses_its_fusion_branch_and_never_its_destroy_branch():
    e = engine()
    q = idle(index=19)
    q["option"] += "\n6;destroy attack-position monsters"
    q["action_card"] += f"\n6;{DARK_END};Activate;{DESTROY_EFFECT}"
    e.render(q, live_board(chain=0))
    assert {(r["index"], r["code"]) for r in e.recommendations} == {("19", DARK_END)}
    e = engine()
    e.render(idle(DESTROY_EFFECT), live_board(chain=0))
    assert not e.recommendations


@pytest.mark.parametrize("changes", [
    {"selection_source_card": str(CHAMBER)},
    {"selection_source_description": str(DESTROY_EFFECT)},
    {"selection_source_description": str(DARK_END * 16)},
    {"selection_source_location": "2"},
    {"selection_source_player": "1"},
    {"selection_source_status": "unknown"},
    {"selection_source_status": "activating"},
    {"hint": "511"},
])
def test_sheou_guidance_does_not_cross_effect_or_selection_boundaries(changes):
    e = engine()
    q = selection()
    q.update(changes)
    e.render(q, live_board())
    assert not e.recommendations


@pytest.mark.parametrize("fault", ["not_offered", "opponent", "wrong_zone"])
def test_sheou_must_be_an_own_extra_deck_candidate(fault):
    e = engine()
    q = selection()
    rows = q["option"].splitlines()
    if fault == "not_offered":
        rows = rows[2:]
    else:
        for index in (0, 1):
            parts = rows[index].split(";")
            parts[5 if fault == "opponent" else 6] = "1" if fault == "opponent" else "16"
            rows[index] = ";".join(parts)
    q["option"] = "\n".join(rows)
    e.render(q, live_board())
    assert not e.recommendations


@pytest.mark.parametrize("resources", [
    {"monster": [CHAMBER], "grave": [DARK_END]},
    {"monster": [DARK_END], "grave": [CHAMBER]},
    {"monster": [CHAMBER], "hand": [DARK_END]},
    {"monster": [CHAMBER, DARK_END, SHEOU]},
])
def test_own_fusion_requires_dark_end_on_field_and_accessible_small_without_existing_sheou(resources):
    e = engine()
    e.render(selection(), board(**resources))
    assert not e.recommendations


@pytest.mark.parametrize("unknown_code", [DARK_END, CHAMBER])
def test_unknown_material_identity_does_not_establish_sheou_resources(unknown_code):
    state = board(monster=[CHAMBER, DARK_END]).data
    for item in state["players"][0]["zones"]["monster"]:
        if item["code"] == unknown_code:
            item.update(known=False, code=0)
    e = engine()
    e.render(selection(), parse_board_state(json.dumps(state)))
    assert not e.recommendations


@pytest.mark.parametrize("phase,player", [(2, 0), (4, 1), (16, 0)])
def test_route_does_not_claim_another_turn_or_phase(phase, player):
    e = engine()
    e.render(selection(), live_board(phase=phase, player=player))
    assert not e.recommendations


def test_invalid_snapshot_pauses_even_after_a_valid_recommendation():
    e = engine()
    q = selection()
    e.render(q, live_board())
    e.record(q, "1")
    e.render(q, None)
    assert not e.recommendations and e.pending is None and not e.completed


def test_model_may_choose_house_and_following_materials_are_not_forced_to_sheou():
    e = engine()
    q = selection()
    original = deepcopy(q)
    e.render(q, live_board())
    e.record(q, "5")
    assert q == original
    assert e.pending is None and not e.completed
    assert e.journal[-1]["event"] == "model_chose_other"
    materials = selection()
    materials.update(id="11", hint="511", option="\n".join([
        f"1;{KITCHEN};kitchen;500;1700;0;2;0",
        f"2;{CHAMBER};chamber;500;1800;0;4;0",
        f"3;{DARK_END};dark end;2600;2100;0;4;1",
    ]))
    e.render(materials, live_board())
    assert not e.recommendations


def test_a_selected_sheou_is_not_a_completed_summon_until_it_is_observed():
    e = engine()
    q = selection()
    e.render(q, live_board())
    route = e.recommendations[0]["route"]
    e.record(q, "1")
    e.render(q, live_board())
    assert route not in e.completed
    e.render(idle(), board(chain=0, monster=[SHEOU], grave=[CHAMBER, DARK_END]))
    assert route in e.completed


@pytest.mark.parametrize("dark_zone", ["hand", "monster"])
def test_changeover_can_use_dark_end_as_the_high_level_material(dark_zone):
    e = engine()
    resources = {"monster": [CHAMBER], "spell": [CHANGEOVER]}
    resources.setdefault(dark_zone, []).append(DARK_END)
    q = selection(source=CHANGEOVER, description=641760144, location=8)
    e.render(q, board(**resources))
    assert {r["code"] for r in e.recommendations} == {SHEOU}
    assert {r["index"] for r in e.recommendations} == {"1", "2"}


def test_changeover_recovery_effect_does_not_select_a_fusion_monster():
    e = engine()
    q = selection(source=CHANGEOVER, description=641760145, location=16)
    e.render(q, board(monster=[CHAMBER, DARK_END], grave=[CHANGEOVER]))
    assert not e.recommendations
