"""Route progress follows observed resources, never model replies or labels alone."""
from pathlib import Path
from types import SimpleNamespace
import copy
import json
import sys

import pytest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from duel.board_state import parse_board_state
from duel.brain_bridge import BrainBridge
from duel.combo_knowledge import compile_plan, validate_document
from duel.combo_routes import ComboRouteEngine, condition

PROFILE=json.loads((ROOT/'knowledge/dragonmaid-basic.json').read_text(encoding='utf-8'))
CODES={k:v['code'] for k,v in PROFILE['cards'].items()}


def book(profile=None):
    document=copy.deepcopy(profile or PROFILE);validate_document(document)
    recipes=[]
    for r in sorted(document['recipes'],key=lambda r:-r['priority']):
        recipes.append(SimpleNamespace(identifier=document['id']+'/'+r['id'],title=r['title'],phases=frozenset(r['phases']),turn_player=r['turn_player'],plan=compile_plan(r['plan'],document['cards'])))
    return SimpleNamespace(recipes=recipes)


def card(name,zone='hand',side=0,known=True):
    return {'zone':zone,'controller':side,'sequence':0,'position':1,'known':known,'code':CODES[name] if known else 0,'name':name}


def board(turn=1,phase=4,player=0,seq=0,events=(),**own):
    players=[]
    for side in (0,1):
        zones={z:[] for z in ['hand','monster','spell','grave','banished','extra_faceup']}
        if side==0:
            for z,names in own.items():zones[z]=[card(name,z,side) for name in names]
        counts={z:len(zones[z]) for z in ['hand','monster','spell','grave','banished']};counts.update(deck=30,extra=15)
        players.append({'side':side,'lp':8000,'counts':counts,'zones':zones})
    raw={'version':1,'turn':turn,'turn_player':player,'phase':phase,'chain_depth':0,'solving_chain_index':0,'chain':[],'players':players,'event_seq':seq,'events':list(events)}
    return parse_board_state(json.dumps(raw))


def idle(qid='1',action='Summon',name='chamber',index=7,desc=0):
    return {'id':qid,'kind':'idle_action','option':f'{index};随便什么卡名\n99;结束回合','action_card':f'{index};{CODES[name]};{action};{desc}'}


def select(name,source='chamber',hint=506,location=1,index=4):
    offset = 1 if source == 'laundry' or source == 'changeover' and hint == 505 or source == 'tidying' else 0
    source_location = 16 if source == 'tidying' or source == 'changeover' and hint == 505 else 8 if source == 'changeover' else 4
    return {'id':'2','kind':'select_card','hint':str(hint),'min':'1','max':'1','option':f'{index};{CODES[name]};任意显示名;0;0;0;{location};0',
            'selection_source_status':'resolving','selection_source_card':str(CODES[source]),'selection_source_player':'0',
            'selection_source_description':str(CODES[source]*16+offset),'selection_source_location':str(source_location),
            'selection_source_chain_index':'1'}


def test_written_answer_does_not_complete_step_and_real_board_does():
    engine=ComboRouteEngine(book());state=board(hand=['chamber','tinkhec'])
    q=idle();text=engine.render(q,state)
    assert 'deploy' in text and engine.recommendations[0]['index']=='7'
    evidence=engine.record(q,'7');assert evidence['status']=='awaiting_confirmation'
    assert engine.progress['dragonmaid-basic/chamber-sheou']=='deploy'
    engine.render(idle('2'),state)
    assert engine.progress['dragonmaid-basic/chamber-sheou']=='deploy'
    text=engine.render(select('changeover'),board(hand=['tinkhec'],monster=['chamber']))
    assert engine.current['node']=='obtain' and engine.recommendations[0]['index']=='4'
    assert any(v['event']=='checkpoint_observed' for v in engine.journal)


def test_successful_search_then_fusion_does_not_finish_until_sheou_observed():
    engine=ComboRouteEngine(book());q=select('changeover')
    engine.render(q,board(hand=['tinkhec'],monster=['chamber']));engine.record(q,'4')
    fusion=idle('3','Activate','changeover',12,CODES['changeover']*16)
    engine.render(fusion,board(hand=['tinkhec','changeover'],monster=['chamber']))
    assert engine.current['node']=='fuse' and engine.recommendations[0]['index']=='12'
    engine.record(fusion,'12');assert 'dragonmaid-basic/chamber-sheou' not in engine.completed
    engine.render(idle('4'),board(monster=['sheou'],grave=['chamber','tinkhec','changeover']))
    assert 'dragonmaid-basic/chamber-sheou' in engine.completed


@pytest.mark.parametrize('changes',[{'hint':'501'},{'selection_source_status':'unknown'},{'selection_source_player':'1'},{'selection_source_card':str(CODES['laundry'])}])
def test_selection_requires_exact_source_and_purpose(changes):
    engine=ComboRouteEngine(book());q=select('changeover');q.update(changes)
    engine.render(q,board(hand=['tinkhec'],monster=['chamber']))
    assert not engine.recommendations


def test_selection_requires_candidate_controller_and_location():
    for controller,location in [(1,1),(0,2),(0,16)]:
        engine=ComboRouteEngine(book());q=select('changeover');q['option']=f'4;{CODES["changeover"]};更衣;0;0;{controller};{location};0'
        engine.render(q,board(hand=['tinkhec'],monster=['chamber']))
        assert not engine.recommendations


def test_action_description_and_current_menu_index_are_authoritative():
    engine=ComboRouteEngine(book());state=board(hand=['changeover','tinkhec'],monster=['chamber'])
    q=idle(action='Activate',name='changeover',desc=CODES['changeover']*16+1)
    engine.render(q,state);assert not engine.recommendations
    q=idle(action='Activate',name='changeover',index=23,desc=CODES['changeover']*16)
    engine.render(q,state);assert [r['index'] for r in engine.recommendations]==['23']
    q['action_card']=q['action_card'].replace('23;','24;');engine.render(q,state);assert not engine.recommendations


def test_parlor_selects_changeover_only_when_missing_and_tidying_when_present():
    for owned,target in [({},'changeover'),({'hand':['changeover','tinkhec']},'tidying'),({'grave':['changeover'],'hand':['tinkhec']},'tidying')]:
        engine=ComboRouteEngine(book());resources={'hand':['tinkhec'],'monster':['parlor']};resources.update(owned)
        q=select(target,'parlor',504);engine.render(q,board(**resources))
        assert engine.current['route']=='dragonmaid-basic/parlor-sheou'
        assert engine.recommendations[0]['code']==CODES[target]


def test_existing_tidying_in_grave_does_not_trigger_duplicate_dump():
    engine=ComboRouteEngine(book());q=select('tidying','parlor',504)
    engine.render(q,board(hand=['changeover','tinkhec'],monster=['parlor'],grave=['tidying']))
    assert not engine.recommendations


def test_observed_failed_checkpoint_branches_to_set_existing_trap():
    engine=ComboRouteEngine(book());q={'id':'1','kind':'select_effectyn','card':str(CODES['chamber']),'effect_description':str(CODES['chamber']*16),'effect_player':'0','effect_location':'4','option':'1;发动\n2;不发动'}
    state=board(hand=['tinkhec','tidying'],monster=['chamber']);engine.render(q,state);engine.record(q,'1')
    events=[{'seq':1,'turn':1,'phase':4,'kind':'chain_activated','player':0,'card':card('chamber','monster')}, {'seq':2,'turn':1,'phase':4,'kind':'chain_end','player':-1}]
    nextq=idle('2','SetSpell','tidying',8)
    text=engine.render(nextq,board(seq=2,events=events,hand=['tinkhec','tidying'],monster=['chamber']))
    assert engine.current['node']=='backup' and engine.recommendations[0]['index']=='8'
    assert engine.activations[str(CODES['chamber'])]==1
    assert '原因未知' in text and 'expected_resource_not_observed' in text


def test_event_gap_never_proves_effect_was_negated():
    engine=ComboRouteEngine(book());q=select('changeover');engine.render(q,board(hand=['tinkhec'],monster=['chamber']));engine.record(q,'4')
    events=[{'seq':9,'turn':1,'phase':4,'kind':'chain_activated','player':0,'card':card('chamber','monster')},{'seq':10,'turn':1,'phase':4,'kind':'chain_end','player':-1}]
    engine.render(idle('3'),board(seq=10,events=events,hand=['tinkhec'],monster=['chamber']))
    assert not engine.blocked and engine.pending['history_gap']


def test_optional_tidying_dump_failure_does_not_abandon_available_fusion():
    engine=ComboRouteEngine(book());q=select('tidying','parlor',504)
    engine.render(q,board(hand=['changeover','tinkhec'],monster=['parlor']));engine.record(q,'4')
    assert engine.pending['optional']
    events=[{'seq':1,'turn':1,'phase':4,'kind':'chain_activated','player':0,'card':card('parlor','monster')},{'seq':2,'turn':1,'phase':4,'kind':'chain_end','player':-1}]
    q=idle('3','Activate','changeover',8,CODES['changeover']*16)
    engine.render(q,board(seq=2,events=events,hand=['changeover','tinkhec'],monster=['parlor']))
    assert not engine.blocked and engine.current['node']=='fuse' and engine.recommendations[0]['index']=='8'


def test_unknown_own_zone_does_not_satisfy_absence_or_fallback():
    state=board(hand=['chamber']);data=copy.deepcopy(state.data);data['players'][0]['counts']['hand']=None
    absent={'cards':{'refs':[CODES['tinkhec']],'zones':['hand'],'min':0,'max':0}}
    assert condition(absent,data) is None and condition({'not':absent},data) is None
    engine=ComboRouteEngine(book());engine.render(idle(),parse_board_state(json.dumps(data)))
    assert not engine.recommendations


def test_missing_state_pauses_and_pregame_and_new_turn_reset():
    engine=ComboRouteEngine(book());q=idle();state=board(hand=['chamber','tinkhec'])
    engine.render(q,state);engine.record(q,'7')
    assert '暂停路线推进' in engine.render(q,None) and engine.pending is None
    engine.render(q,state);engine.record(q,'7');engine.render(idle('3'),board(turn=2,player=1))
    assert engine.pending is None and not engine.progress
    engine.render({'id':'4','kind':'select_turn_order'},None)
    assert engine.turn is None and not engine.activations and not engine.progress


def test_other_llm_choice_is_recorded_without_forcing_or_advancing():
    engine=ComboRouteEngine(book());q=idle();engine.render(q,board(hand=['chamber','tinkhec']));engine.record(q,'99')
    assert engine.pending is None and engine.progress['dragonmaid-basic/chamber-sheou']=='deploy'
    assert engine.journal[-1]['event']=='model_chose_other'


def test_material_protection_remains_visible_in_an_unrelated_chain_window():
    engine=ComboRouteEngine(book());q={'id':'1','kind':'chain_action','option':f'1;{CODES["tinkhec"]};赤焰;2700;1700;desc={CODES["tinkhec"]*16};controller=0;location=2;sequence=0;forced=0'}
    text=engine.render(q,board(hand=['changeover','tinkhec'],monster=['chamber']))
    assert not engine.recommendations and engine.reservations[0]['potential_hand_effects']==['1']
    assert '是否会切断融合' in text


def test_failed_answer_does_not_create_pending():
    engine=ComboRouteEngine(book());q=idle();engine.render(q,board(hand=['chamber','tinkhec']));engine.record(q,None,'timeout')
    assert engine.pending is None and engine.progress['dragonmaid-basic/chamber-sheou']=='deploy'


def test_room_instances_and_returned_evidence_are_isolated():
    a,b=ComboRouteEngine(book()),ComboRouteEngine(book());q=idle();a.render(q,board(hand=['chamber','tinkhec']));a.record(q,'7')
    assert b.pending is None and not b.progress
    evidence=a.evidence();evidence['pending']['node']='tamper'
    assert a.pending['node']=='deploy'


def test_route_hint_budget_does_not_truncate_audit_data():
    knowledge=book();knowledge.max_chars=512;engine=ComboRouteEngine(knowledge)
    q=idle();q['option']='\n'.join(f'{i};召唤候选{i}' for i in range(1,21));q['action_card']='\n'.join(f'{i};{CODES["chamber"]};Summon;0' for i in range(1,21))
    text=engine.render(q,board(hand=['chamber','tinkhec']))
    assert len(text)<=512
    assert engine.comparison_candidates[0]['shown_indices']==[str(i) for i in range(1,21)]
    assert engine.evidence()['recommendations'][0]['code']==CODES['chamber']
    assert len(engine.evidence()['recommendations'])==20


def test_laundry_only_targets_seven_star_in_battle_start():
    for phase,monster,target,expected in [(4,'laundry','ernus',False),(8,'laundry','ernus',True),(8,'laundry','tinkhec',False)]:
        engine=ComboRouteEngine(book());q=select(target,'laundry',509,2)
        engine.render(q,board(phase=phase,hand=['ernus','tinkhec'],monster=[monster]))
        assert bool(engine.recommendations)==expected


def test_standby_resurrection_only_uses_sheou_effect_identity():
    engine=ComboRouteEngine(book());q={'id':'1','kind':'chain_action','option':f'3;{CODES["sheou"]};耀光;3500;2000;desc={CODES["sheou"]*16};controller=0;location=4;sequence=0;forced=0'}
    engine.render(q,board(phase=2,monster=['sheou'],grave=['chamber']));assert engine.recommendations[0]['index']=='3'
    q['option']=q['option'].replace(str(CODES['sheou']*16),str(CODES['sheou']*16+1))
    engine.render(q,board(phase=2,monster=['sheou'],grave=['chamber']));assert not engine.recommendations


@pytest.mark.parametrize('mutation',['cycle','reference','unknown','depth','bad_source'])
def test_bad_plans_rejected(mutation):
    document=copy.deepcopy(PROFILE);plan=document['recipes'][0]['plan'];node=plan['nodes'][0]
    if mutation=='cycle':node['next']=node['id']
    elif mutation=='reference':node['next']='missing'
    elif mutation=='unknown':node['requires']={'python':'execute()'}
    elif mutation=='depth':
        value={'all':[]}
        for _ in range(7):value={'not':value}
        node['requires']=value
    else:plan['nodes'][1]['actions'][-1]['source']=[]
    with pytest.raises(ValueError):validate_document(document)


@pytest.mark.parametrize('mutation', ['unknown_field', 'unknown_status', 'missing_description', 'missing_location', 'non_selection'])
def test_activating_source_constraints_require_explicit_effect_and_location(mutation):
    document=copy.deepcopy(PROFILE)
    node=next(n for n in document['recipes'][0]['plan']['nodes'] if n['id']=='recover')
    action=next(a for a in node['actions'] if a['kinds']==['select_card'])
    if mutation=='unknown_field':action['source_python']='unsafe'
    elif mutation=='unknown_status':action['source_statuses']=['last_summon']
    elif mutation=='missing_description':action['source_descriptions']=[]
    elif mutation=='missing_location':action.pop('source_locations')
    else:action['kinds']=['idle_action']
    with pytest.raises(ValueError):validate_document(document)


def test_old_profiles_without_source_extensions_keep_resolving_only_semantics():
    document=copy.deepcopy(PROFILE)
    for recipe in document['recipes']:
        for node in recipe['plan']['nodes']:
            for action in node['actions']:
                for field in ('source_descriptions', 'source_statuses', 'source_locations'):
                    action.pop(field, None)
    engine=ComboRouteEngine(book(document));q=select('changeover')
    state=board(hand=['tinkhec'],monster=['chamber'])
    q.pop('selection_source_description');q.pop('selection_source_location')
    engine.render(q,state)
    assert engine.recommendations
    q.update(selection_source_status='activating',selection_source_location='4')
    engine.render(q,state)
    assert not engine.recommendations


async def test_real_bridge_routes_in_prompt_and_saved_history(tmp_path):
    # Bind the actual profile against a temporary fake book through the existing
    # tested knowledge loader shape; this test exercises .q/.a, not a provider.
    from duel.combo_knowledge import Recipe, ComboKnowledge
    recipes=[]
    for original,compiled in zip(sorted(PROFILE['recipes'],key=lambda r:-r['priority']),book().recipes):
        recipes.append(Recipe(compiled.identifier,original['title'],original['priority'],frozenset(original['kinds']),original['turn_player'],compiled.phases,(),tuple(original['steps']),tuple(original['guards']),(),compiled.plan))
    knowledge=ComboKnowledge(tuple(recipes),'test')
    q=idle(index=1);q['state']=json.dumps(board(hand=['chamber','tinkhec']).data);prefix=tmp_path/'brain';prompts=[]
    async def generate(prompt):prompts.append(prompt);return '1'
    bridge=BrainBridge(prefix=prefix,generate=generate,combo_knowledge=knowledge)
    Path(str(prefix)+'.q').write_text('\n'.join(f'{k}={line}' for k,v in q.items() for line in v.splitlines()),encoding='utf-8')
    await bridge._tick()
    assert Path(str(prefix)+'.a').read_text()=='id=1\nanswer=1\n'
    assert '【Combo路线引擎：当前步骤】' in prompts[0] and '【当前实时局面' in prompts[0]
    trace=bridge.history()[0]['combo_route'];assert trace['pending']['node']=='deploy' and trace['status']=='awaiting_confirmation'
    off=BrainBridge(prefix=tmp_path/'off',generate=generate,combo_knowledge=knowledge,route_engine_enabled=False)
    assert off._route_engine is None


def test_v1_text_only_profiles_remain_supported():
    document=copy.deepcopy(PROFILE);document['schema_version']='1.0.0'
    for recipe in document['recipes']:recipe.pop('plan')
    validate_document(document)


@pytest.mark.parametrize('failure',['render','record'])
async def test_route_engine_failure_never_blocks_the_model_channel(tmp_path,failure):
    class Broken:
        def render(self,*args):
            if failure=='render':raise ValueError('injected')
            return 'route context'
        def record(self,*args):raise ValueError('injected')
    async def generate(prompt):return '1'
    prefix=tmp_path/'brain';bridge=BrainBridge(prefix=prefix,generate=generate);bridge._route_engine=Broken()
    q=idle(index=1);q['state']=json.dumps(board(hand=['chamber','tinkhec']).data)
    Path(str(prefix)+'.q').write_text('\n'.join(f'{k}={line}' for k,v in q.items() for line in v.splitlines()),encoding='utf-8')
    await bridge._tick()
    assert Path(str(prefix)+'.a').read_text()=='id=1\nanswer=1\n'
    assert bridge._route_engine is None and bridge.history()[0]['combo_route']['status']=='route_engine_error'
