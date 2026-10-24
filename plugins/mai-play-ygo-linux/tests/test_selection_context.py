"""检索、定向堆墓和丢弃不能共用同一套选卡指引。"""
from pathlib import Path
import json,logging,sys
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from duel.brain_bridge import BrainBridge
from duel.cards import CardDetail
from duel.selection_context import context_lines,resource_lines,source


class Cards:
    available=True
    def name(self, code):return f'卡{code}'
    def card_details(self, codes):
        return {code:CardDetail(code,f'卡{code}','魔法','',f'效果{code}') for code in codes}


def question(hint='504',zone='1'):
    return {'id':'9','kind':'select_card','hint':hint,'min':'1','max':'1','cancelable':'0',
            'selection_source_status':'resolving','selection_source_card':'88453933',
            'selection_source_player':'0','selection_source_location':'4',
            'selection_source_description':str(88453933<<4),'selection_source_chain_index':'1',
            'option':f'1;78231356;半龙女仆的盛情;0;0;0;{zone};0\n2;40110009;半龙女仆的更衣;0;0;0;{zone};1'}


def test_deck_mill_prompt_explains_source_purpose_and_destination(tmp_path):
    bridge=BrainBridge(prefix=tmp_path/'brain',generate=lambda p:None,card_db=Cards())
    text=bridge._build_prompt(question())
    assert '送去墓地' in text and '从我方卡组定向送墓' in text
    assert '卡88453933 [卡号 88453933]' in text and '连锁项 1' in text
    assert '1. 半龙女仆的盛情（卡号 78231356，我方卡组' in text
    assert '2. 半龙女仆的更衣（卡号 40110009，我方卡组' in text
    assert '优先保留关键展开点/阻抗，丢掉多余的' not in text
    assert '效果78231356' in text and '效果40110009' in text


@pytest.mark.parametrize('hint,label',[('501','丢弃手牌'),('506','加入手卡'),('509','特殊召唤'),('511','选择融合素材'),('573','无效'),('9999','用途未知')])
def test_distinct_selection_tasks_do_not_become_deck_mill(hint,label):
    text='\n'.join(context_lines(question(hint,zone='2'),Cards()))
    assert label in text and '从我方卡组定向送墓' not in text


def test_no_stale_source_or_invented_location_for_legacy_questions():
    q=question();q.pop('selection_source_status');q['option']='1;101;旧卡;0;0'
    assert source(q)['card']==0
    text='\n'.join(context_lines(q,Cards()))
    assert '没有可靠的处理来源' in text and '未知区域' in text
    assert '卡88453933' not in text


def test_activation_target_prompt_distinguishes_setup_from_resolution(tmp_path):
    q = question('503', '16')
    q.update(selection_source_status='activating', selection_source_card='6637331',
             selection_source_location='2', selection_source_chain_index='3',
             selection_source_description='0')
    bridge = BrainBridge(prefix=tmp_path/'brain', generate=lambda p: None, card_db=Cards())
    text = bridge._build_prompt(q)
    assert source(q)['status'] == 'activating'
    assert '正在发动的来源（发动手续尚未完成）：卡6637331 [卡号 6637331]' in text
    assert '连锁项 3' in text and '效果6637331' in text
    assert '尚未开始处理该连锁项' in text
    assert '不能据此断言是代价或已执行操作' in text
    assert '处理中的来源：' not in text and '没有可靠的处理来源' not in text


@pytest.mark.parametrize('changes', [
    {'selection_source_status': 'last_activation'},
    {'selection_source_chain_index': '0'},
    {'selection_source_card': '0'},
    {'selection_source_player': '2'},
    {'selection_source_location': ''},
])
def test_unbound_activation_metadata_does_not_guess_source(changes):
    q = question('503', '16')
    q.update(selection_source_status='activating', card='88453933', chain='88453933;;0')
    q.update(changes)
    assert source(q)['status'] == 'unknown' and source(q)['card'] == 0
    assert '正在发动的来源' not in '\n'.join(context_lines(q, Cards()))


def test_resolving_source_keeps_resolution_label():
    text = '\n'.join(context_lines(question(), Cards()))
    assert '处理中的来源：' in text and '正在发动的来源' not in text


def test_candidate_texts_are_deduplicated_and_not_truncated_at_twelve(tmp_path):
    q=question();q['option']='\n'.join(f'{i};{100+i};卡{100+i};0;0;0;1;{i}' for i in range(1,26))
    bridge=BrainBridge(prefix=tmp_path/'brain',generate=lambda p:None,card_db=Cards())
    text=bridge._build_prompt(q)
    assert '25. 卡125' in text and '效果125' in text
    q['option']='\n'.join(f'{i};101;同卡;0;0;0;1;{i}' for i in range(1,26))
    text=bridge._build_prompt(q)
    assert text.count('效果101')==1


def test_selection_log_identifies_candidate_and_chosen_card(tmp_path,caplog):
    bridge=BrainBridge(prefix=tmp_path/'brain',generate=lambda p:None,logger=logging.getLogger('selection-log'))
    with caplog.at_level(logging.INFO):
        bridge._log_evidence('select_card',question(),'2','',recipe_ids=['dragonmaid-basic/parlor-sheou'])
    payload=next(r.getMessage().split('【选卡明细】',1)[1] for r in caplog.records if '【选卡明细】' in r.getMessage())
    d=json.loads(payload)
    assert d['purpose']=='送去墓地' and d['source']['card']==88453933
    assert len(d['candidates'])==2 and d['selected'][0]['code']==40110009
    assert d['combo_recipe_ids']==['dragonmaid-basic/parlor-sheou']


def test_unknown_candidate_identity_is_not_echoed(tmp_path,caplog):
    q=question();q['option']='1;0;HIDDEN_IDENTITY;0;0;1;2;0'
    bridge=BrainBridge(prefix=tmp_path/'brain',generate=lambda p:None,card_db=Cards(),logger=logging.getLogger('selection-redaction'))
    assert 'HIDDEN_IDENTITY' not in bridge._build_prompt(q)
    with caplog.at_level(logging.INFO):bridge._log_evidence('select_card',q,'1','')
    assert 'HIDDEN_IDENTITY' not in caplog.text


def test_mill_resources_count_only_current_known_own_zones():
    q=question();q.update(hand='40110009;更衣;0;0',grave_mine='',grave_theirs='78231356;盛情;0;0')
    text='\n'.join(resource_lines(q))
    assert '半龙女仆的更衣 [40110009]：我方手牌1张，我方墓地0张' in text
    assert '半龙女仆的盛情 [78231356]：我方手牌0张，我方墓地0张' in text


def test_resource_summary_does_not_invent_missing_zones_or_apply_to_discard():
    assert resource_lines(question())==[]
    q=question('501','2');q['hand']='40110009;更衣;0;0'
    assert resource_lines(q)==[]


def test_resource_summary_uses_snapshot_grave_identities_instead_of_aggregate_count():
    from test_board_state import snapshot, card
    q=question();state=snapshot()
    state['players'][0]['zones']['grave']=[card(40110009,0,'grave')]
    q.update(state=json.dumps(state),grave_mine='1',hand='40110009;过时手牌;0;0')
    text='\n'.join(resource_lines(q))
    assert '半龙女仆的更衣 [40110009]：我方手牌0张，我方墓地1张' in text
    assert '过时手牌' not in text


def test_resource_summary_marks_incomplete_or_invalid_snapshot_unknown():
    from test_board_state import snapshot
    state=snapshot();state['players'][0]['counts']['grave']=None
    q=question();q['state']=json.dumps(state)
    text='\n'.join(resource_lines(q))
    assert '我方墓地同名数量未知' in text
    q.update(state='invalid',grave_mine='',hand='')
    text='\n'.join(resource_lines(q))
    assert '实时快照无效' in text and '我方墓地0张' not in text


def test_resource_summary_never_treats_legacy_total_as_card_id_or_empty_zone():
    q=question();q['grave_mine']='3'
    text='\n'.join(resource_lines(q))
    assert '我方墓地同名数量未知' in text and '我方墓地0张' not in text
