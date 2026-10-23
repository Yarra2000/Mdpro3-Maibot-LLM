from pathlib import Path
import json,logging,sys
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from duel.brain_bridge import BrainBridge,SUPPORTED_KINDS

def question():
    return {'id':'1','kind':'sort_chain','order_semantics':'chain_link_ascending',
            'option':'1;同名诱发\n2;同名诱发\n3;身份未知',
            'ordering_card':'1;1001;0;4;0\n2;1001;0;4;3\n3;0;0;16;1'}

def test_chain_ordering_is_supported_and_explains_reverse_resolution(tmp_path):
    assert 'sort_chain' in SUPPORTED_KINDS
    q=question();b=BrainBridge(prefix=tmp_path/'brain',generate=lambda p:None)
    prompt=b._build_prompt(q)
    assert '同时诱发' in prompt and '结算顺序相反' in prompt
    assert '按 B,A 加入' in prompt and '不能回复 0' in prompt
    assert '位置 0' in prompt and '位置 3' in prompt and '3. 身份未知' in prompt
    assert '没有具体效果描述编号' in prompt and '强制/任意' in prompt
    assert '抽到的先后' not in prompt

@pytest.mark.parametrize('raw,expected',[
    ('2,3,1','2,3,1'),('2，3，1','2,3,1'),('3 1 2','3,1,2'),
    ('1,1,3',None),('1,2',None),('0',None),('2,3,4',None),
    ('2,x,3,1',None),('2,3,1;因为',None),('-2,3,1',None),
])
def test_chain_order_requires_exact_full_permutation(raw,expected):
    assert BrainBridge._normalize_answer('sort_chain',raw,question())==expected

def test_single_candidate_does_not_call_model(tmp_path):
    q=question();q['option']='1;唯一候选'
    assert BrainBridge(prefix=tmp_path/'brain',generate=lambda p:None)._build_prompt(q) is None

def test_chain_order_log_records_both_directions(tmp_path,caplog):
    b=BrainBridge(prefix=tmp_path/'brain',generate=lambda p:None,logger=logging.getLogger('chain-order-test'))
    with caplog.at_level(logging.INFO):b._log_evidence('sort_chain',question(),'2,3,1','')
    text=next(x.getMessage().split('【连锁排序】')[1] for x in caplog.records if '【连锁排序】' in x.getMessage())
    payload=json.loads(text)
    assert payload['chain_link_order']==['2','3','1'] and payload['resolution_order']==['1','3','2']

def test_sequential_activation_prompt_covers_own_chains(tmp_path):
    q={'kind':'chain_action','cancelable':'1','option':'1;1001;我方诱发;0;0;desc=-1;controller=0;location=16;sequence=0;forced=0'}
    text=BrainBridge(prefix=tmp_path/'brain',generate=lambda p:None)._build_prompt(q)
    assert '可以接在自己的效果后继续连锁' in text
    assert '其余合法效果由引擎继续询问' in text and '唯一的诱发窗口' in text
