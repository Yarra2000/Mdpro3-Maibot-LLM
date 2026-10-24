"""Card-bound Lady's route scenarios, including interruption and source boundaries.

The complete walk proves recommendation continuity, not server execution or
optimal play. All questions are offline fixtures; no model or network calls.
"""
from pathlib import Path
import copy
import json
import sqlite3
import sys

import pytest
from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from duel.board_state import parse_board_state
from duel.cards import CardDatabase
from duel.combo_knowledge import (
    ComboKnowledge, Recipe, Requirement, card_fingerprint, compile_plan,
    file_fingerprint, load_knowledge, read_document, validate_document,
)
from duel.combo_routes import ComboRouteEngine

PATH = ROOT / 'knowledge/dragonmaid-ladys.json'
DOC = read_document(PATH)
C = {key: value['code'] for key, value in DOC['cards'].items()}
PREFIX = DOC['id'] + '/'


def book():
    recipes = []
    for r in sorted(DOC['recipes'], key=lambda row: (-row['priority'], row['id'])):
        entries = tuple(Requirement(frozenset(C[key] for key in item['cards']),
                                    tuple(item['zones']), item['min']) for item in r['entry'])
        recipes.append(Recipe(PREFIX+r['id'], r['title'], r['priority'], frozenset(r['kinds']),
                              r['turn_player'], frozenset(r['phases']), entries, tuple(r['steps']),
                              tuple(r['guards']), tuple(DOC['rules']), compile_plan(r['plan'], DOC['cards'])))
    return ComboKnowledge(tuple(recipes), 'ladys-scenario', 2, 1800)


def board(*, turn=1, phase=4, player=0, droll=False, facts_complete=True, **own):
    players = []
    for side in (0, 1):
        zones = {name: [] for name in ('hand','monster','spell','grave','banished','extra_faceup')}
        if side == 0:
            for zone, names in own.items():
                zones[zone] = [dict(zone=zone, controller=side, sequence=index, position=1,
                                    known=True, code=C[name], name=DOC['cards'][name]['name'])
                               for index, name in enumerate(names)]
        counts = {zone: len(zones[zone]) for zone in ('hand','monster','spell','grave','banished')}
        counts.update(deck=30, extra=15)
        players.append(dict(side=side, lp=8000, counts=counts, zones=zones))
    raw = dict(version=1, turn=turn, turn_player=player, phase=phase, chain_depth=0,
               solving_chain_index=0, chain=[], players=players, event_seq=0, events=[])
    if droll is not None:
        raw['turn_facts'] = dict(version=1, turn=turn, complete=facts_complete, droll_active=droll)
    return parse_board_state(json.dumps(raw))


def idle(name, operation='Activate', offset=0, *, index=7, description=None):
    description = C[name]*16+offset if description is None else description
    return dict(id='idle-'+name+str(offset), kind='idle_action',
                option=f'{index};任意标签\n99;结束回合',
                action_card=f'{index};{C[name]};{operation};{description}')


def trigger(name, offset=0, *, generic=True):
    return dict(id='trigger-'+name+str(offset), kind='select_effectyn', option='0;否\n1;是',
                card=str(C[name]), effect_description=str(221 if generic else C[name]*16+offset),
                effect_player='0', effect_location='4')


def select(names, src, hint, location, *, source_location=4, offset=0,
           status='resolving', source_description=None, extra=()):
    names = [names] if isinstance(names, str) else names
    choices = [(name, location) for name in names] + list(extra)
    q = dict(id='selection-'+str(hint), kind='select_card', hint=str(hint), min='1', max='1',
             option='\n'.join(f'{i+4};{C[name]};任意标签;0;0;0;{loc};{i}'
                              for i, (name, loc) in enumerate(choices)),
             selection_source_status=status, selection_source_card=str(C[src]),
             selection_source_player='0', selection_source_location=str(source_location),
             selection_source_description=str(C[src]*16+offset if source_description is None else source_description),
             selection_source_chain_index='1')
    return q


def check(engine, question, state, expected, *, goal=None):
    text = engine.render(question, state)
    assert [row['index'] for row in engine.recommendations] == list(expected)
    assert len(text) <= 1800
    if goal:
        assert goal in text
    if expected:
        engine.record(question, ','.join(expected))
    return text


def seeded(route, node):
    engine = ComboRouteEngine(book())
    engine.turn = 1
    engine.progress[PREFIX+route] = node
    return engine


def finish_scene(**changes):
    values = dict(monster=['ladys','parlor','chamber'], grave=['cehrmba'],
                  hand=['dark_end','imperm'], banished=['kitchen','tinkhec'])
    values.update(changes)
    return board(**values)


def test_shipped_route_matches_schema_and_runtime_contract():
    schema = json.loads((ROOT/'knowledge/schema/combo-knowledge.schema.json').read_text(encoding='utf-8'))
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(DOC)
    validate_document(DOC)
    assert PATH.stat().st_size <= 128*1024
    assert C['kitchen'] == 16960120 and C['cehrmba'] == 12163590
    assert C['ladys'] == 48658295 and C['dark_end'] == 62002838
    assert C['hospitality_alt'] == 78231356
    assert len({c['code'] for c in DOC['cards'].values()}) == len(DOC['cards'])
    assert all(len(r['plan']['nodes']) <= 12 for r in DOC['recipes'])


@pytest.mark.parametrize('missing',['source_descriptions','source_locations'])
def test_schema_also_rejects_unbound_activating_cost(missing):
    from jsonschema.exceptions import ValidationError
    document=copy.deepcopy(DOC)
    cost=next(a for r in document['recipes'] for n in r['plan']['nodes'] for a in n['actions']
              if a.get('source_statuses')==['activating'])
    del cost[missing]
    schema=json.loads((ROOT/'knowledge/schema/combo-knowledge.schema.json').read_text(encoding='utf-8'))
    with pytest.raises(ValidationError):
        Draft202012Validator(schema).validate(document)
    with pytest.raises(ValueError):
        validate_document(document)


def test_full_normal_line_uses_current_menu_and_preserves_final_board():
    e = ComboRouteEngine(book())
    check(e, idle('kitchen','Summon'), board(hand=['kitchen','parlor','dark_end','imperm']), ['7'])
    s = board(monster=['kitchen'], hand=['parlor','dark_end','imperm'])
    check(e, trigger('kitchen'), s, ['1'])
    check(e, select('cehrmba','kitchen',506,1,extra=[('chamber',1)]), s, ['4'])
    s = board(monster=['kitchen'], hand=['cehrmba','parlor','dark_end','imperm'])
    # Actual production D6 uses HINTMSG_TOGRAVE=504, despite DiscardHand in Lua.
    check(e, select('parlor','kitchen',504,2,extra=[('cehrmba',2)]), s, ['4'])
    s = board(monster=['kitchen'], hand=['cehrmba','dark_end','imperm'], grave=['parlor'])
    check(e, idle('cehrmba'), s, ['7'])
    s = board(monster=['kitchen'], hand=['dark_end','imperm'], grave=['cehrmba','parlor'])
    check(e, select('parlor','cehrmba',509,16,source_location=2), s, ['4'])
    s = board(monster=['kitchen','parlor'], hand=['dark_end','imperm'], grave=['cehrmba'])
    check(e, trigger('parlor'), s, ['1'])
    check(e, select('tinkhec','parlor',504,1,extra=[('hospitality_alt',1)]), s, ['4'])
    s = board(monster=['kitchen','parlor'], hand=['dark_end','imperm'], grave=['cehrmba','tinkhec'])
    check(e, idle('ladys','SpSummon'), s, ['7'])
    check(e, select('kitchen','ladys',503,4,status='unknown',extra=[('tinkhec',16)]),
          s, [], goal='仅除外场上蒸馏室+墓地赤焰各1')
    s = board(monster=['ladys','parlor'], hand=['dark_end','imperm'], grave=['cehrmba'], banished=['kitchen','tinkhec'])
    check(e, trigger('ladys'), s, ['1'])
    check(e, select('chamber','ladys',509,1,extra=[('parlor',1)]), s, ['4'])
    s = finish_scene()
    check(e, trigger('chamber'), s, ['1'])
    check(e, select('hospitality_alt','chamber',506,1), s, ['4'])
    s = finish_scene(hand=['dark_end','imperm','hospitality_alt'])
    check(e, idle('hospitality_alt',description=0), s, ['7'])
    s = finish_scene(spell=['hospitality_alt'])
    check(e, select('cehrmba','hospitality_alt',509,16,source_location=8,source_description=0), s, ['4'])
    s = finish_scene(monster=['ladys','parlor','chamber','cehrmba'],grave=['hospitality_alt'])
    check(e, idle('dark_end'), s, ['7'])
    check(e, select('banish_fodder','dark_end',503,64,source_location=2,status='activating',extra=[('ladys',64)]), s, ['4'])
    s = finish_scene(monster=['ladys','parlor','chamber','cehrmba','dark_end'],hand=['imperm'],grave=['hospitality_alt'])
    check(e, idle('dark_end',offset=1), s, ['7'])
    check(e, select('sheou','dark_end',509,64,offset=1,extra=[('house',64)]), s, ['4'])
    q = select(['dark_end','chamber'],'dark_end',511,4,offset=1,extra=[('ladys',4),('parlor',4),('cehrmba',4)])
    check(e, q, s, ['4','5'])
    s = finish_scene(monster=['ladys','parlor','cehrmba','sheou'],hand=['imperm'],grave=['hospitality_alt','dark_end','chamber'])
    check(e, idle('spheres','SpSummon'), s, ['7'])
    check(e, select('parlor','spheres',533,4,status='unknown'), s, [], goal='客厅+星夜')
    s = finish_scene(monster=['ladys','sheou','spheres'],hand=['imperm'],grave=['dark_end','chamber','parlor','cehrmba'])
    check(e, idle('imperm','SetSpell'), s, ['7'])
    s = finish_scene(monster=['ladys','sheou','spheres'],hand=[],spell=['imperm'],grave=['dark_end','chamber','parlor','cehrmba'])
    check(e, idle('ladys','SpSummon'), s, [])
    assert PREFIX+'ladys-unlocked-finish' in e.completed


@pytest.mark.parametrize('droll,complete,expected',[(False,True,['1']),(True,True,[]),(None,True,[]),(False,False,[])])
def test_chamber_search_requires_confirmed_current_unlocked_state(droll, complete, expected):
    check(ComboRouteEngine(book()), trigger('chamber'), finish_scene(droll=droll,facts_complete=complete), expected)


def test_resolved_droll_branch_skips_hospitality_and_keeps_parlor():
    e = ComboRouteEngine(book())
    s = finish_scene(droll=True)
    check(e, trigger('chamber'), s, [])
    check(e, idle('dark_end'), s, ['7'])
    assert e.current['route'] == PREFIX+'ladys-droll-finish'
    s = finish_scene(droll=True,monster=['ladys','parlor','chamber','dark_end'],hand=['imperm'])
    check(e, idle('dark_end',offset=1), s, ['7'])
    check(e, select('sheou','dark_end',509,64,offset=1,extra=[('house',64)]), s, ['4'])
    s = finish_scene(droll=True,monster=['ladys','parlor','sheou'],hand=['imperm'],grave=['cehrmba','chamber','dark_end'])
    check(e, idle('spheres','SpSummon'), s, [])
    check(e, idle('imperm','SetSpell'), s, ['7'])
    assert e.current['node'] == 'set-imperm'


def test_new_droll_fact_blocks_a_previously_selected_search_branch():
    e = ComboRouteEngine(book())
    check(e, trigger('chamber'), finish_scene(), ['1'])
    check(e, trigger('chamber'), finish_scene(droll=True), [])
    check(e, idle('dark_end'), finish_scene(droll=True), ['7'])
    assert e.current['route'] == PREFIX+'ladys-droll-finish'


@pytest.mark.parametrize('changes',[{'card':str(C['ladys'])},{'effect_player':'1'},
    {'effect_location':'16'},{'effect_location':'2'},{'effect_description':'222'},
    {'effect_description':str(C['chamber']*16+1)}])
def test_real_generic_221_chamber_confirmation_requires_card_player_location(changes):
    q=trigger('chamber');q.update(changes)
    check(ComboRouteEngine(book()),q,finish_scene(),[])


@pytest.mark.parametrize('phase,player,missing',[(2,0,False),(4,1,False),(4,0,True)])
def test_real_generic_221_does_not_override_phase_turn_or_resource_gate(phase,player,missing):
    resources={'monster':['ladys','parlor','chamber'],'grave':['cehrmba'],'hand':['dark_end']}
    if missing:resources['grave']=[]
    check(ComboRouteEngine(book()),trigger('chamber'),board(phase=phase,player=player,**resources),[])


def test_generic_confirmation_does_not_relax_later_exact_source_description():
    e=ComboRouteEngine(book())
    check(e,trigger('chamber'),finish_scene(),['1'])
    q=select('hospitality_alt','chamber',506,1,source_description=221)
    check(e,q,finish_scene(),[])
    q['selection_source_description']=str(C['chamber']*16)
    check(e,q,finish_scene(),['4'])


def test_real_generic_221_cannot_be_treated_as_an_effect_id_in_chain_menu():
    e=ComboRouteEngine(book())
    q={'id':'chain-chamber','kind':'chain_action',
       'option':f'1;{C["chamber"]};任意标签;0;0;desc=221;controller=0;location=4;sequence=0'}
    check(e,q,finish_scene(),[])
    q['option']=q['option'].replace('desc=221;',f'desc={C["chamber"]*16};')
    check(e,q,finish_scene(),['1'])


def test_preexisting_hospitality_can_still_revive_under_droll():
    e = seeded('ladys-unlocked-finish','revive-cehrmba')
    s = finish_scene(droll=True,hand=['dark_end','imperm','hospitality_alt'])
    check(e, idle('hospitality_alt',description=0), s, ['7'])
    assert e.current['route'] == PREFIX+'ladys-unlocked-finish'


@pytest.mark.parametrize('changes',[{'hint':'501'}, {'selection_source_status':'unknown'},
    {'selection_source_card':str(C['parlor'])}, {'selection_source_description':str(C['kitchen']*16+1)},
    {'selection_source_location':'16'}, {'selection_source_player':'1'}])
def test_kitchen_send_to_grave_requires_actual_effect_and_hint(changes):
    e = seeded('kitchen-cehrmba-ladys','discard-parlor')
    q = select('parlor','kitchen',504,2); q.update(changes)
    check(e, q, board(monster=['kitchen'],hand=['parlor','cehrmba','dark_end']), [])


@pytest.mark.parametrize('changes',[{'selection_source_status':'unknown'},
    {'selection_source_description':str(C['dark_end']*16+1)}, {'selection_source_location':'4'},
    {'selection_source_chain_index':'0'}, {'hint':'511'}])
def test_dark_end_banish_cost_requires_exact_activating_hand_effect(changes):
    e = seeded('ladys-unlocked-finish','summon-dark')
    q = select('banish_fodder','dark_end',503,64,source_location=2,status='activating'); q.update(changes)
    s = finish_scene(monster=['ladys','parlor','chamber','cehrmba'])
    check(e, q, s, [])


@pytest.mark.parametrize('target,location',[('ladys',4),('sheou',4),('parlor',4),('cehrmba',4),('dark_end',16),('chamber',2)])
def test_sheou_fusion_materials_do_not_consume_preserved_or_wrong_zone_cards(target,location):
    e = seeded('ladys-unlocked-finish','fuse-sheou')
    s = finish_scene(monster=['ladys','parlor','chamber','cehrmba','dark_end'],hand=['imperm'])
    check(e, select(target,'dark_end',511,location,offset=1), s, [])


def test_dark_end_destroy_description_does_not_match_fusion():
    e = seeded('ladys-unlocked-finish','fuse-sheou')
    s = finish_scene(monster=['ladys','parlor','chamber','dark_end'])
    check(e, idle('dark_end',offset=2), s, [])
    check(e, select('sheou','dark_end',509,64,offset=2), s, [])


def test_already_controlled_sheou_is_not_fused_into_another_sheou():
    e = seeded('ladys-unlocked-finish','fuse-sheou')
    s = finish_scene(monster=['ladys','sheou','dark_end','chamber','parlor','cehrmba'])
    check(e, idle('dark_end',offset=1), s, [])
    assert e.progress[PREFIX+'ladys-unlocked-finish'] == 'link-spheres'


def test_standby_recycles_only_banished_red_pair_and_revives_grave_chamber():
    e = ComboRouteEngine(book())
    s = board(turn=2,phase=2,player=1,monster=['ladys','sheou','spheres'],
              banished=['kitchen','tinkhec'],grave=['chamber','dark_end'])
    check(e, trigger('ladys',1), s, ['1'])
    check(e, select('house_alt','ladys',509,64,offset=1,extra=[('sheou',64)]), s, ['4'])
    check(e, select(['kitchen','tinkhec'],'ladys',511,32,offset=1,extra=[('ladys',4),('sheou',4)]), s, ['4','5'])
    check(e, trigger('sheou'), s, ['1'])
    check(e, select('chamber','sheou',509,16,extra=[('dark_end',16)]), s, ['4'])


@pytest.mark.parametrize('location',[2,4,16])
def test_standby_materials_cannot_be_taken_from_hand_field_or_grave(location):
    e = ComboRouteEngine(book())
    s = board(turn=2,phase=2,player=1,monster=['ladys'],banished=['kitchen','tinkhec'])
    check(e, select('kitchen','ladys',511,location,offset=1), s, [])


def test_wrong_ladys_effect_cannot_supply_standby_fusion_target():
    s = board(turn=2,phase=2,player=1,monster=['ladys'],banished=['kitchen','tinkhec'])
    check(ComboRouteEngine(book()), select('house','ladys',509,64,offset=0), s, [])


def test_no_repeated_standby_trigger_when_checkpoint_already_reached():
    s = board(turn=2,phase=2,player=1,monster=['ladys','house','sheou','chamber'],banished=['kitchen','tinkhec'])
    e = ComboRouteEngine(book())
    check(e, trigger('ladys',1), s, [])
    check(e, trigger('sheou'), s, [])


def test_talents_unknown_option_source_gets_conditional_goal_without_invented_index():
    q = dict(id='talents',kind='select_option',option='4;查看手牌\n9;得到控制权')
    text = check(ComboRouteEngine(book()),q,board(hand=['talents'],droll=True),[],goal='不能抽2')
    assert '固定选项序号' in text
    assert '不能抽2' not in ComboRouteEngine(book()).render(q,board(hand=['talents'],droll=None))


@pytest.mark.parametrize('zone,refs,phase,player',[
    ('hand',['kitchen','parlor','dark_end'],4,0),
    ('monster',['ladys','parlor','chamber'],4,0),
    ('monster',['ladys','sheou'],2,1),
    ('hand',['talents'],4,0),
])
def test_static_guidance_budget_and_relevant_new_recipe(zone,refs,phase,player):
    q = {'kind':'select_card','phase':str(phase),'my_phase':'1' if player==0 else '0',
         'hand':'（空）','mine':'（空）','my_spell':'（空）'}
    q['hand' if zone=='hand' else 'mine'] = '\n'.join(f'{C[name]};标签' for name in refs)
    text, selected = book().render(q)
    assert text and all(value.startswith(PREFIX) for value in selected)
    assert len(text) <= 1800 and len(selected) <= 2
    if phase == 2:
        assert '除外' in text and '耀光不是被解就变管家' in text


def test_loader_fails_closed_when_bound_new_card_text_changes(tmp_path):
    database_path = tmp_path/'cards.cdb'
    document = copy.deepcopy(DOC)
    with sqlite3.connect(database_path) as db:
        db.executescript('CREATE TABLE texts(id INTEGER PRIMARY KEY,name TEXT,desc TEXT); '
                         'CREATE TABLE datas(id INTEGER PRIMARY KEY,type INTEGER,atk INTEGER,def INTEGER,level INTEGER);')
        for value in document['cards'].values():
            db.execute('INSERT INTO texts VALUES(?,?,?)',(value['code'],value['name'],'合成测试卡文，不代表真实效果'))
            db.execute('INSERT INTO datas VALUES(?,?,?,?,?)',(value['code'],33,0,0,4))
    with_db = CardDatabase(database_path)
    try:
        details = with_db.card_details([value['code'] for value in document['cards'].values()])
        for value in document['cards'].values():
            value['fingerprint'] = card_fingerprint(details[value['code']])
        document['card_database_sha256'] = file_fingerprint(database_path)
        (tmp_path/'profile.json').write_text(json.dumps(document,ensure_ascii=False),encoding='utf-8')
        assert len(load_knowledge(tmp_path,with_db).recipes) == 6
        document['cards']['ladys']['fingerprint'] = '0'*64
        (tmp_path/'profile.json').write_text(json.dumps(document,ensure_ascii=False),encoding='utf-8')
        assert load_knowledge(tmp_path,with_db) is None
    finally:
        with_db.close()
