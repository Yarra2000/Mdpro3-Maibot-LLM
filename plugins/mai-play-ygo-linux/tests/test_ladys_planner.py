"""Resource protection uses legal identities, not a fixed opening or old indices."""
import copy
import json
from pathlib import Path
import sqlite3
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from duel.board_state import parse_board_state
from duel.cards import CardDatabase
from duel.ladys_planner import LadysPlanner, LADY, SHEOU, CHANGEOVER, KITCHEN, CHAMBER

GREEN = 88453933
WIND = 15848542
FIRE = 42055234
HOUSE = 41232647
OTHER = 123456
DATA = {
    LADY: ("贴身", 8, 16, 0x61), SHEOU: ("耀光", 10, 16, 0x61), HOUSE: ("管家", 9, 16, 0x61),
    GREEN: ("客厅", 3, 8, 0x21), WIND: ("天风", 8, 8, 0x21), KITCHEN: ("蒸馏室", 3, 4, 0x21),
    FIRE: ("赤焰", 8, 4, 0x21), CHAMBER: ("寝室", 4, 32, 0x21),
    CHANGEOVER: ("更衣", 0, 0, 2), OTHER: ("其他风龙", 8, 8, 0x21),
}


@pytest.fixture
def planner(tmp_path):
    path = tmp_path / "cards.cdb"
    with sqlite3.connect(path) as db:
        db.executescript("CREATE TABLE texts(id INTEGER PRIMARY KEY,name TEXT,desc TEXT);"
                        "CREATE TABLE datas(id INTEGER PRIMARY KEY,type INTEGER,atk INTEGER,def INTEGER,level INTEGER,attribute INTEGER,race INTEGER,setcode INTEGER);")
        for code, (name, level, attribute, typ) in DATA.items():
            db.execute("INSERT INTO texts VALUES(?,?,?)", (code, name, "测试卡文"))
            db.execute("INSERT INTO datas VALUES(?,?,?,?,?,?,?,?)", (code, typ, 1000, 1000, level, attribute, 0x2000, 0 if code in (OTHER, CHANGEOVER) else 0x133))
    database = CardDatabase(path)
    yield LadysPlanner(database)
    database.close()


def board(*, turn=2, seq=0, chain=(), droll=True, phase=4, events=(), edits=(), **own):
    players = []
    for side in (0, 1):
        zones = {zone: [] for zone in ("hand", "monster", "spell", "grave", "banished", "extra_faceup")}
        if side == 0:
            for zone, codes in own.items():
                for index, code in enumerate(codes):
                    name, level, attribute, _ = DATA[code]
                    zones[zone].append(dict(zone=zone, controller=0, sequence=index, position=1, known=True,
                                            code=code, name=name, level=level, attribute=attribute, race=0x2000))
            for zone, index, changes in edits:
                zones[zone][index].update(changes)
        counts = {zone: len(zones[zone]) for zone in ("hand", "monster", "spell", "grave", "banished")}
        counts.update(deck=30, extra=15)
        players.append(dict(side=side, lp=8000, counts=counts, zones=zones))
    raw = dict(version=1, turn=turn, turn_player=0, phase=phase, chain_depth=len(chain), solving_chain_index=len(chain),
               chain=list(chain), players=players, event_seq=seq, events=list(events),
               turn_facts=dict(version=1, turn=turn, complete=True, droll_active=droll))
    return parse_board_state(json.dumps(raw))


def idle(qid="29", rows=None):
    rows = rows or [(4, LADY, "SpSummon", 0), (6, CHANGEOVER, "Activate", CHANGEOVER * 16)]
    return dict(id=qid, kind="idle_action", option="\n".join(f"{i};任意名称" for i, *_ in rows),
                action_card="\n".join(f"{i};{c};{op};{desc}" for i, c, op, desc in rows))


def selection(qid="30", values=(), *, src=None, desc=None, location=None, status="resolving", hint=503):
    q = dict(id=qid, kind="select_card", hint=str(hint), min="1", max="1",
             option="\n".join(f"{i};{code};任意名称;0;0;{side};{loc};{seq}" for i, code, side, loc, seq in values))
    if src is None:
        q["selection_source_status"] = "unknown"
    else:
        q.update(selection_source_status=status, selection_source_card=str(src), selection_source_description=str(desc),
                 selection_source_location=str(location), selection_source_player="0", selection_source_chain_index="1")
    return q


def indices(planner):
    return [row["index"] for row in planner.evidence()["recommendations"]]


@pytest.mark.parametrize("field,grave,attribute", [(GREEN, WIND, 8), (KITCHEN, FIRE, 4), (CHAMBER, CHAMBER, 32)])
def test_generic_attribute_pairs_are_not_bound_to_one_starting_hand(planner, field, grave, attribute):
    edits = [("grave", 0, {"level": 7})] if field == grave else ()
    state = board(monster=[field, HOUSE], grave=[grave], hand=[CHANGEOVER], edits=edits)
    text = planner.render(idle(), state)
    assert indices(planner) == ["4"]
    pair = planner.evidence()["material_pairs"][0]
    assert pair["attribute"] == attribute and pair["field"]["code"] == field and pair["grave"]["code"] == grave
    assert pair["protected_cost"] is False
    assert "保留场上管家" in text and "锁鸟已生效" in text
    assert planner.evidence()["supersedes_fixed_route"]


@pytest.mark.parametrize("edits", [[("grave", 0, {"level": 3})], [("monster", 0, {"attribute": 4})],
    [("grave", 0, {"attribute": 4})],
    [("monster", 0, {"level": None})], [("monster", 0, {"position": 8})]])
def test_wrong_current_attribute_equal_or_unknown_level_and_facedown_fail_closed(planner, edits):
    planner.render(idle(), board(monster=[GREEN, HOUSE], grave=[WIND], hand=[CHANGEOVER], edits=edits))
    assert not indices(planner)


def test_non_family_same_attribute_dragon_is_not_used(planner):
    planner.render(idle(), board(monster=[GREEN], grave=[OTHER]))
    assert not indices(planner) and not planner.evidence()["material_pairs"]


def test_ladys_material_does_not_require_dragon_race(planner):
    # The card text requires Dragonmaid identity, same attribute, different level;
    # changing its race alone does not invalidate this particular procedure.
    planner.render(idle(), board(monster=[GREEN], grave=[WIND], edits=[("monster", 0, {"race": 1})]))
    assert indices(planner) == ["4"]


def test_current_multi_attribute_intersection_and_original_fallback_label(planner):
    text = planner.render(idle(), board(monster=[GREEN], grave=[WIND], edits=[("monster", 0, {"attribute": 12})]))
    assert indices(planner) == ["4"] and "采用当前查询值" in text
    text = planner.render(idle("30"), board(monster=[GREEN], grave=[WIND], edits=[("monster", 0, {"attribute": None})]))
    assert indices(planner) == ["4"] and "卡库原始值" in text and "不能冒充当前值" in text


def test_d36_does_not_recommend_sacrificing_sheou_for_lady(planner):
    text = planner.render(idle("36"), board(monster=[SHEOU], grave=[HOUSE]))
    assert not indices(planner) and planner.evidence()["status"] == "resource_risk"
    assert "不要只因贴身合法就拆终场" in text and "保命" in text


def test_real_menu_presence_and_current_indices_are_required(planner):
    state = board(monster=[GREEN, HOUSE], grave=[WIND], hand=[CHANGEOVER])
    planner.render(idle(rows=[(77, LADY, "SpSummon", 0)]), state)
    assert indices(planner) == ["77"]
    q = idle("30", rows=[(77, LADY, "SpSummon", 0)]); q["option"] = "2;其他"
    assert planner.render(q, state) == "" and not indices(planner)


def test_adjacent_unknown_materials_keep_intent_not_indices_or_execution_claim(planner):
    state = board(monster=[GREEN, HOUSE], grave=[WIND], hand=[CHANGEOVER])
    q = idle(); planner.render(q, state); planner.record(q, "4")
    q1 = selection(values=[(9, GREEN, 0, 4, 0), (3, HOUSE, 0, 4, 1)])
    text = planner.render(q1, state)
    assert "不是手续来源或执行确认" in text and "不推荐任何素材序号" in text
    assert not indices(planner) and planner.evidence()["pending"]["operation_id"] == "idle:29:4"
    planner.record(q1, "9")
    q2 = selection("31", values=[(7, WIND, 0, 16, 0)])
    assert "天风" in planner.render(q2, state) and not indices(planner)


@pytest.mark.parametrize("change", ["known_source", "wrong_zone", "opponent", "wrong_hint", "wrong_card", "nonadjacent", "chain"])
def test_generic_banish_hint_never_cross_binds_other_procedures(planner, change):
    state = board(monster=[GREEN, HOUSE], grave=[WIND], hand=[CHANGEOVER])
    q = idle(); planner.render(q, state); planner.record(q, "4")
    target = selection(values=[(9, GREEN, 0, 4, 0)])
    if change == "known_source":
        target.update(selection_source_status="resolving", selection_source_card="62002838", selection_source_description="992045408", selection_source_location="2", selection_source_player="0")
    elif change == "wrong_zone": target = selection(values=[(9, GREEN, 0, 64, 0)])
    elif change == "opponent": target = selection(values=[(9, GREEN, 1, 4, 0)])
    elif change == "wrong_hint": target["hint"] = "511"
    elif change == "wrong_card": target = selection(values=[(9, CHAMBER, 0, 4, 0)])
    elif change == "nonadjacent": target["id"] = "40"
    else: state = board(monster=[GREEN, HOUSE], grave=[WIND], hand=[CHANGEOVER], chain=[dict(code=OTHER,player=1,location=4,sequence=0,description=OTHER*16)])
    assert planner.render(target, state) == ""
    assert not indices(planner) and planner.pending is None


def test_reply_failure_or_other_action_does_not_create_material_context(planner):
    state = board(monster=[GREEN, HOUSE], grave=[WIND], hand=[CHANGEOVER])
    q = idle(); planner.render(q, state); planner.record(q, "4", status="failed")
    assert planner.pending is None
    planner.record(q, "6")
    assert planner.pending is None


def test_lady_recruit_prioritizes_small_red_as_material_under_droll(planner):
    state = board(monster=[LADY, HOUSE], hand=[CHANGEOVER])
    q = selection(values=[(8, KITCHEN, 0, 1, 3), (2, CHAMBER, 0, 1, 9)], src=LADY, desc=LADY*16, location=4, hint=509)
    text = planner.render(q, state)
    assert indices(planner) == ["8"] and "不能宣称还能检索" in text
    assert "管家+该下级" in text and "不把贴身当素材" in text


@pytest.mark.parametrize("change", [{"selection_source_description":str(LADY*16+1)}, {"selection_source_player":"1"},
    {"selection_source_location":"16"}, {"selection_source_status":"unknown"}])
def test_recruit_requires_exact_effect_source(planner, change):
    q = selection(values=[(8, KITCHEN, 0, 1, 3)], src=LADY, desc=LADY*16, location=4, hint=509); q.update(change)
    assert planner.render(q, board(monster=[LADY, HOUSE], hand=[CHANGEOVER])) == ""


def test_effect_usage_is_description_specific_and_resets_on_new_turn(planner):
    state = board(monster=[GREEN, HOUSE], grave=[WIND], hand=[CHANGEOVER],
                  chain=[dict(code=LADY,player=0,location=4,sequence=0,description=LADY*16+1)])
    planner.render(idle(), state)
    assert indices(planner) == ["4"]  # Lady II is not Lady I.
    used = board(monster=[GREEN, HOUSE], grave=[WIND], hand=[CHANGEOVER],
                 chain=[dict(code=LADY,player=0,location=4,sequence=0,description=LADY*16)])
    planner.render(idle("30"), used)
    assert not indices(planner) and "贴身①" in planner.render(idle("31"), used)
    planner.render(idle("32"), board(turn=3, monster=[GREEN, HOUSE], grave=[WIND], hand=[CHANGEOVER]))
    assert indices(planner) == ["4"]


def test_fusion_after_lady_preserves_lady_and_maps_current_material_identities(planner):
    state = board(monster=[LADY, HOUSE, KITCHEN], hand=[CHANGEOVER])
    q = idle(rows=[(12, CHANGEOVER, "Activate", CHANGEOVER*16)])
    assert "没有卡名一回合一次" in planner.render(q, state)
    assert indices(planner) == ["12"]
    target = selection(values=[(31, SHEOU, 0, 64, 8), (11, HOUSE, 0, 64, 7)], src=CHANGEOVER, desc=CHANGEOVER*16, location=8, hint=509)
    planner.render(target, state); assert indices(planner) == ["31"]
    material = selection("31", values=[(77, LADY, 0, 4, 0), (52, HOUSE, 0, 4, 1), (19, KITCHEN, 0, 4, 2), (66, HOUSE, 1, 4, 1)],
                         src=CHANGEOVER, desc=CHANGEOVER*16, location=8, hint=511)
    planner.render(material, state)
    assert indices(planner) == ["52", "19"]


@pytest.mark.parametrize("edits", [[("monster", 1, {"level": 4})], [("monster", 1, {"race": 1})]])
def test_sheou_host_needs_actual_five_plus_dragon(planner, edits):
    state = board(monster=[LADY, HOUSE, KITCHEN], hand=[CHANGEOVER], edits=edits)
    assert planner.render(idle(rows=[(12, CHANGEOVER, "Activate", CHANGEOVER*16)]), state) == ""


def test_existing_sheou_is_not_replaced_by_repeat_fusion(planner):
    state = board(monster=[LADY, HOUSE, KITCHEN, SHEOU], hand=[CHANGEOVER])
    text = planner.render(idle(rows=[(12, CHANGEOVER, "Activate", CHANGEOVER*16)]), state)
    assert not indices(planner) and "场上已有耀光和贴身" in text


def test_changeover_recovery_prefers_lower_monster_not_lady(planner):
    state = board(monster=[LADY, CHAMBER], grave=[CHANGEOVER])
    q = selection("46", values=[(1, LADY, 0, 4, 0), (9, CHAMBER, 0, 4, 1)],
                  src=CHANGEOVER, desc=CHANGEOVER*16+1, location=16, status="activating", hint=505)
    assert "不要把贴身弹回额外" in planner.render(q, state)
    assert indices(planner) == ["9"]
    q["selection_source_description"] = str(CHANGEOVER*16)
    assert planner.render(q, state) == ""


def test_own_hidden_identity_invalid_state_and_missing_database_do_not_guess(planner):
    assert planner.render(idle(), None) == ""
    state = board(monster=[GREEN], grave=[WIND], edits=[("monster",0,{"known":False,"code":0})])
    planner.render(idle(), state); assert not indices(planner)
    missing = LadysPlanner(CardDatabase(None)); missing.render(idle(), board(monster=[GREEN],grave=[WIND]))
    assert not missing.evidence()["recommendations"]


def test_output_is_bounded_and_evidence_is_not_mutable(planner):
    text = planner.render(idle(), board(monster=[GREEN,HOUSE],grave=[WIND],hand=[CHANGEOVER]))
    assert len(text) <= 2200
    snapshot = planner.evidence(); snapshot["recommendations"].clear()
    assert indices(planner) == ["4"]


def test_real_generic_221_trigger_can_start_lady_followup(planner):
    state = board(monster=[LADY, HOUSE], hand=[CHANGEOVER])
    q = dict(id="41", kind="select_effectyn", card=str(LADY), effect_description="221",
             effect_player="0", effect_location="4", option="1;发动\n2;不发动")
    assert "通用确认描述221不单独识别效果" in planner.render(q, state)
    assert indices(planner) == ["1"]
    q["effect_description"] = str(LADY * 16 + 1)
    assert planner.render(q, state) == ""


def test_lady_first_effect_use_and_other_effect_use_do_not_mix(planner):
    q = selection(values=[(8,KITCHEN,0,1,3),(2,CHAMBER,0,1,9)], src=LADY,desc=LADY*16,location=4,hint=509)
    state = board(monster=[LADY,HOUSE],hand=[CHANGEOVER],
                  chain=[dict(code=KITCHEN,player=0,location=4,sequence=0,description=KITCHEN*16+1)])
    planner.render(q,state); assert indices(planner) == ["8"]
    state = board(monster=[LADY,HOUSE],hand=[CHANGEOVER],
                  chain=[dict(code=KITCHEN,player=0,location=4,sequence=0,description=KITCHEN*16)])
    planner.render(q,state); assert indices(planner) == ["2"]


def test_same_turn_changeover_fusion_is_not_incorrectly_once_per_turn(planner):
    state = board(monster=[LADY,HOUSE,KITCHEN],hand=[CHANGEOVER],
                  chain=[dict(code=CHANGEOVER,player=0,location=8,sequence=0,description=CHANGEOVER*16)])
    planner.render(idle(rows=[(12,CHANGEOVER,"Activate",CHANGEOVER*16)]),state)
    assert indices(planner) == ["12"]


def test_fusion_current_race_missing_is_explicitly_static(planner):
    state = board(monster=[LADY,HOUSE,KITCHEN],hand=[CHANGEOVER],edits=[("monster",1,{"race":None})])
    text = planner.render(idle(rows=[(12,CHANGEOVER,"Activate",CHANGEOVER*16)]),state)
    assert indices(planner) == ["12"] and "卡库原始龙族" in text


def test_sheou_alone_gets_recovery_warning_before_effect_activation(planner):
    state = board(monster=[SHEOU], grave=[CHANGEOVER])
    q = idle(rows=[(8, CHANGEOVER, "Activate", CHANGEOVER*16+1)])
    text = planner.render(q, state)
    assert planner.evidence()["status"] == "resource_risk" and not indices(planner)
    assert "弹走贴身或耀光" in text and "保命" in text


@pytest.mark.parametrize("has_lower", [True, False])
def test_sheou_recovery_targets_use_real_alternative_or_warn_without_fake_cancel(planner, has_lower):
    state = board(monster=[SHEOU, CHAMBER] if has_lower else [SHEOU], grave=[CHANGEOVER])
    values = [(5, SHEOU, 0, 4, 0)] + ([(17, CHAMBER, 0, 4, 1)] if has_lower else [])
    q = selection("46", values=values, src=CHANGEOVER, desc=CHANGEOVER*16+1,
                  location=16, status="activating", hint=505)
    text = planner.render(q, state)
    assert indices(planner) == (["17"] if has_lower else [])
    assert "弹走耀光" in text and "不能虚构取消选项" in text and "保命" in text


@pytest.mark.parametrize("selection_window", [True, False])
def test_sheou_without_lady_is_protected_from_unprofitable_repeat_fusion(planner, selection_window):
    state = board(monster=[SHEOU, KITCHEN], hand=[CHANGEOVER])
    q = (selection(values=[(7, SHEOU, 0, 4, 0), (3, KITCHEN, 0, 4, 1)], src=CHANGEOVER,
                   desc=CHANGEOVER*16, location=8, hint=511) if selection_window
         else idle(rows=[(8, CHANGEOVER, "Activate", CHANGEOVER*16)]))
    text = planner.render(q, state)
    assert planner.evidence()["status"] == "resource_risk" and not indices(planner)
    assert "场上已有耀光；" in text and "必要解场/保命或明确升级" in text


def test_free_lady_opportunity_can_coexist_with_sheou_repeat_fusion_risk(planner):
    state = board(monster=[SHEOU,GREEN],grave=[WIND],hand=[CHANGEOVER])
    text = planner.render(idle(),state)
    assert planner.evidence()["status"] == "opportunity" and indices(planner) == ["4"]
    assert "无收益消耗耀光" in text
