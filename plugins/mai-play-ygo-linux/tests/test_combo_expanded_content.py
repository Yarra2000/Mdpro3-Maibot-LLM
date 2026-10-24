"""Dragonmaid resource recovery uses observed arrivals and exact effect identity."""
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


PROFILE = read_document(ROOT / "knowledge/dragonmaid-basic.json")
CODES = {name: value["code"] for name, value in PROFILE["cards"].items()}
CASES = [
    ("hospitality-recover", "hospitality", 0, 8, "hand", "grave", 16),
    ("hospitality-recover", "hospitality_alt", 0, 8, "hand", "hand", 2),
    ("tidying-recover", "tidying", 918658929, 16, "grave", "grave", 16),
    ("tidying-recover", "tidying", 918658929, 16, "grave", "hand", 2),
    ("ernus-extend", "ernus", 1228524448, 2, "hand", "hand", 2),
]


def engine():
    validate_document(PROFILE)
    recipes = [
        SimpleNamespace(
            identifier=PROFILE["id"] + "/" + recipe["id"],
            title=recipe["title"], phases=frozenset(recipe["phases"]),
            turn_player=recipe["turn_player"],
            plan=compile_plan(recipe["plan"], PROFILE["cards"]),
        )
        for recipe in sorted(PROFILE["recipes"], key=lambda item: -item["priority"])
    ]
    return ComboRouteEngine(SimpleNamespace(recipes=recipes, max_recipes=3))


def card(name, zone, sequence=0):
    return {"zone": zone, "controller": 0, "sequence": sequence, "position": 1,
            "known": True, "code": CODES[name], "name": name}


def board(*, phase=4, chain=0, seq=0, events=(), **own):
    players = []
    for side in (0, 1):
        zones = {zone: [] for zone in ("hand", "monster", "spell", "grave", "banished", "extra_faceup")}
        if side == 0:
            for zone, names in own.items():
                zones[zone] = [card(name, zone, index) for index, name in enumerate(names)]
        counts = {zone: len(zones[zone]) for zone in ("hand", "monster", "spell", "grave", "banished")}
        counts.update(deck=30, extra=15)
        players.append({"side": side, "lp": 8000, "counts": counts, "zones": zones})
    return parse_board_state(json.dumps({
        "version": 1, "turn": 1, "turn_player": 0, "phase": phase,
        "chain_depth": chain, "solving_chain_index": 0, "chain": [],
        "players": players, "event_seq": seq, "events": list(events),
    }))


def idle(name, description=0, *, qid="1", operation="Activate", index=7):
    return {"id": qid, "kind": "idle_action", "option": f"{index};合法动作\n99;结束回合",
            "action_card": f"{index};{CODES[name]};{operation};{description}"}


def selection(name, source, description, source_location, *, location=16, hint=509, qid="2", status="resolving"):
    return {"id": qid, "kind": "select_card", "min": "1", "max": "1", "hint": str(hint),
            "selection_source_status": status, "selection_source_card": str(CODES[source]),
            "selection_source_description": str(description), "selection_source_player": "0",
            "selection_source_location": str(source_location), "selection_source_chain_index": "1",
            "option": f"4;{CODES[name]};候选;0;0;0;{location};0"}


def resources(source, source_zone, target_zone):
    result = {"hand": ["tinkhec"]}
    result.setdefault(source_zone, []).append(source)
    result.setdefault(target_zone, []).append("chamber")
    return result


def routes(e):
    return {item["route"].partition("/")[2] for item in e.recommendations}


def test_expanded_profile_stays_inside_loader_limits_and_retains_original_routes():
    validate_document(PROFILE)
    assert len(PROFILE["recipes"]) == 8
    assert len(PROFILE["cards"]) == 14
    assert {r["id"] for r in PROFILE["recipes"]} >= {
        "chamber-sheou", "parlor-sheou", "chamber-tidying", "laundry-battle", "sheou-standby",
    }
    assert (ROOT / "knowledge/dragonmaid-basic.json").stat().st_size <= 128 * 1024


@pytest.mark.parametrize("route,source,description,source_location,source_zone,target_zone,location", CASES)
def test_recovery_activation_and_selection_bind_known_resources(route, source, description, source_location, source_zone, target_zone, location):
    e = engine()
    state = resources(source, source_zone, target_zone)
    q = idle(source, description)
    e.render(q, board(**state))
    assert route in routes(e)
    e.record(q, "7")
    assert e.pending and route not in {r.partition("/")[2] for r in e.completed}

    # Source can have been paid/sent away already; select from the real resolving menu.
    state[source_zone].remove(source)
    if source == "ernus":
        state.setdefault("grave", []).append(source)
    elif source == "tidying":
        state.setdefault("banished", []).append(source)
    else:
        state.setdefault("spell", []).append(source)
    q = selection("chamber", source, description, source_location, location=location)
    e.render(q, board(chain=1, **state))
    assert route in routes(e)
    e.record(q, "4")
    assert e.pending and e.progress["dragonmaid-basic/" + route] == "restore"


@pytest.mark.parametrize("route,source,description,source_location,source_zone,target_zone,location", CASES)
@pytest.mark.parametrize("fault", ["wrong_source", "wrong_description", "wrong_source_location", "wrong_hint", "unknown_source", "activation_timing", "wrong_candidate_zone"])
def test_recovery_selection_rejects_mixed_effects(route, source, description, source_location, source_zone, target_zone, location, fault):
    e = engine()
    q = selection("chamber", source, description, source_location, location=location)
    changes = {
        "wrong_source": {"selection_source_card": str(CODES["laundry"])},
        "wrong_description": {"selection_source_description": str(description + 1)},
        "wrong_source_location": {"selection_source_location": "4"},
        "wrong_hint": {"hint": "504"},
        "unknown_source": {"selection_source_status": "unknown"},
        "activation_timing": {"selection_source_status": "activating"},
        "wrong_candidate_zone": {"option": f"4;{CODES['chamber']};候选;0;0;0;32;0"},
    }
    q.update(changes[fault])
    e.render(q, board(chain=1, **resources(source, source_zone, target_zone)))
    assert route not in routes(e)


@pytest.mark.parametrize("route,source,description,source_location,source_zone,target_zone,location", CASES)
def test_recovery_does_not_invent_missing_or_already_present_resources(route, source, description, source_location, source_zone, target_zone, location):
    q = idle(source, description)
    e = engine(); e.render(q, board(**{source_zone: [source]}))
    assert route not in routes(e)
    state = resources(source, source_zone, target_zone)
    state["monster"] = ["chamber"]
    e = engine(); e.render(q, board(**state))
    assert route not in routes(e)
    # A count without known identities cannot be used as proof of an eligible small.
    state = board(**resources(source, source_zone, target_zone)).data
    for value in state["players"][0]["zones"][target_zone]:
        if value["code"] == CODES["chamber"]:
            value.update(known=False, code=0)
    e = engine(); e.render(q, parse_board_state(json.dumps(state)))
    assert route not in routes(e)


def test_ernus_cannot_revive_a_graveyard_small_or_keep_discarded_ernus_as_fusion_material():
    e = engine(); e.render(idle("ernus", 1228524448), board(hand=["ernus"], grave=["chamber"]))
    assert "ernus-extend" not in routes(e)
    q = idle("ernus", 1228524448)
    e = engine(); e.render(q, board(hand=["ernus", "chamber"])); e.record(q, "7")
    search = selection("changeover", "chamber", 521600384, 4, location=1, hint=506)
    e.render(search, board(monster=["chamber"], grave=["ernus"]))
    assert "dragonmaid-basic/ernus-extend" in e.completed
    assert "chamber-sheou" not in routes(e)


@pytest.mark.parametrize("small,source_description,hint", [("chamber", 521600384, 506), ("parlor", 1415262928, 504)])
def test_actual_recovery_hands_off_to_search_or_mill_then_fusion(small, source_description, hint):
    e = engine(); q = idle("hospitality", 0)
    e.render(q, board(hand=["hospitality", "tinkhec"], grave=[small])); e.record(q, "7")
    # Sending the answer or moving Hospitality is not an arrival.
    e.render(idle("hospitality", 0, qid="wait"), board(chain=1, hand=["tinkhec"], grave=[small], spell=["hospitality"]))
    assert e.progress["dragonmaid-basic/hospitality-recover"] == "restore"
    q = selection("changeover", small, source_description, 4, location=1, hint=hint)
    e.render(q, board(monster=[small], hand=["tinkhec"], grave=["hospitality"]))
    assert "dragonmaid-basic/hospitality-recover" in e.completed
    assert small + "-sheou" in routes(e)
    e.record(q, "4")
    q = idle("changeover", 641760144, qid="fusion")
    e.render(q, board(monster=[small], hand=["tinkhec", "changeover"], grave=["hospitality"]))
    assert small + "-sheou" in routes(e)
    assert e.current["node"] == "fuse"


def test_failed_restoration_does_not_block_an_independent_live_route():
    e = engine(); q = idle("tidying", 918658929)
    e.render(q, board(hand=["tinkhec"], grave=["tidying", "chamber"])); e.record(q, "7")
    events = [
        {"seq": 1, "turn": 1, "phase": 4, "kind": "chain_activated", "player": 0, "card": card("tidying", "grave")},
        {"seq": 2, "turn": 1, "phase": 4, "kind": "chain_end", "player": -1},
    ]
    q = idle("parlor", operation="Summon", qid="next")
    e.render(q, board(seq=2, events=events, hand=["parlor", "tinkhec"], grave=["chamber"], banished=["tidying"]))
    assert e.progress["dragonmaid-basic/tidying-recover"] == "stop"
    assert "parlor-sheou" in routes(e)
    assert any(item["event"] == "expected_resource_not_observed" for item in e.journal)


def test_chamber_with_changeover_suggests_tidying_and_retains_fusion_after_optional_failure():
    e = engine(); q = selection("tidying", "chamber", 521600384, 4, location=1, hint=506)
    state = {"hand": ["changeover", "tinkhec"], "monster": ["chamber"]}
    e.render(q, board(**state)); assert "chamber-sheou" in routes(e)
    e.record(q, "4"); assert e.pending["optional"]
    events = [
        {"seq": 1, "turn": 1, "phase": 4, "kind": "chain_activated", "player": 0, "card": card("chamber", "monster")},
        {"seq": 2, "turn": 1, "phase": 4, "kind": "chain_end", "player": -1},
    ]
    e.render(idle("changeover", 641760144, qid="fusion"), board(seq=2, events=events, **state))
    assert "chamber-sheou" in routes(e)
    assert not e.blocked
    repeat = engine(); repeat.render(selection("changeover", "chamber", 521600384, 4, location=1, hint=506), board(**state))
    assert not repeat.recommendations


def test_standby_search_with_existing_changeover_still_recommends_tidying():
    e = engine()
    revive = selection("chamber", "sheou", 396785712, 4, location=16, qid="revive")
    e.render(revive, board(phase=2, monster=["sheou"], hand=["changeover"], grave=["chamber"]))
    assert "sheou-standby" in routes(e)
    e.record(revive, "4")
    q = selection("tidying", "chamber", 521600384, 4, location=1, hint=506)
    state = board(phase=2, monster=["sheou", "chamber"], hand=["changeover"])
    e.render(q, state)
    assert "sheou-standby" in routes(e)
    e.record(q, "4")
    e.render(q, state)
    assert "dragonmaid-basic/sheou-standby" not in e.completed
    e.render(idle("changeover", qid="after"), board(phase=2, monster=["sheou", "chamber"], hand=["changeover", "tidying"]))
    assert "dragonmaid-basic/sheou-standby" in e.completed


def test_changeover_target_is_bound_to_activating_grave_effect():
    e = engine()
    q = selection("parlor", "changeover", 641760145, 16, location=4, hint=505, status="activating")
    e.render(q, board(hand=["tinkhec"], monster=["parlor"], grave=["changeover"]))
    assert "parlor-sheou" in routes(e)
    e.record(q, "4")
    assert not e.pending["optional"]
    q["selection_source_description"] = "641760144"
    e = engine(); e.render(q, board(hand=["tinkhec"], monster=["parlor"], grave=["changeover"]))
    assert not e.recommendations
