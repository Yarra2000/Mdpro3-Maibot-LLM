from pathlib import Path
import json,logging,sqlite3,sys
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from duel.cards import CardDatabase
from duel.brain_bridge import BrainBridge
from duel.activation_context import menu_descriptions

@pytest.fixture
def database(tmp_path):
    p=tmp_path/'cards.cdb'
    with sqlite3.connect(p) as c:
        c.execute('CREATE TABLE texts(id INTEGER,name TEXT,desc TEXT,str1 TEXT,str2 TEXT,str3 TEXT)')
        c.execute('CREATE TABLE datas(id INTEGER,type INTEGER,atk INTEGER,def INTEGER,level INTEGER)')
        c.execute('INSERT INTO texts VALUES(25311006,?,?,?,?,?)',('三战之才','真实卡文用于比较','自己抽2张','夺取怪兽控制权','确认对方手牌'))
        c.execute('INSERT INTO datas VALUES(25311006,2,0,0,0)')
    db=CardDatabase(p);yield db;db.close()

def chain(cancelable='1'):
    return {'id':'1','kind':'chain_action','cancelable':cancelable,
            'option':'1;25311006;三战之才;0;0;desc=404976096;controller=0;location=8;sequence=0;forced=0\n2;25311006;三战之才;0;0;desc=404976097;controller=0;location=8;sequence=0;forced=1'}

def test_open_chain_window_has_effects_area_and_explicit_pass(tmp_path,database):
    b=BrainBridge(prefix=tmp_path/'brain',generate=lambda p:None,card_db=database)
    text=b._build_prompt(chain())
    assert '空连锁' in text and '我方魔陷区' in text and '自己抽2张' in text and '夺取怪兽控制权' in text
    assert '不会交回脚本擅自发动' in text and '真实卡文用于比较' in text
    assert '空连锁不代表没有威胁' in text and '致命伤害' in text

@pytest.mark.parametrize('raw,expected',[('0','0'),('不发动','0'),('2;按当前局面选择','2'),('99',None),('-1',None),('选第二张',None)])
def test_chain_answer_is_validated(raw,expected):
    assert BrainBridge._normalize_answer('chain_action',raw,chain())==expected

def test_mandatory_window_rejects_pass_and_optional_choice(tmp_path):
    q=chain('0');b=BrainBridge(prefix=tmp_path/'brain',generate=lambda p:None)
    assert '必须选择标记为强制' in b._build_prompt(q)
    assert BrainBridge._normalize_answer('chain_action','0',q) is None
    assert BrainBridge._normalize_answer('chain_action','1',q) is None
    assert BrainBridge._normalize_answer('chain_action','2',q)=='2'

def test_menu_descriptions_follow_wire_ids_even_when_reordered(tmp_path,database):
    q={'kind':'select_option','option':'1;编号404976097\n2;编号404976096',
       'option_description':'1;404976097\n2;404976096'}
    b=BrainBridge(prefix=tmp_path/'brain',generate=lambda p:None,card_db=database)
    text=b._build_prompt(q)
    assert '1. 夺取怪兽控制权' in text and '2. 自己抽2张' in text and '真实卡文用于比较' in text
    assert BrainBridge._normalize_answer('select_option','1',q)=='1'

def test_unknown_menu_descriptions_do_not_guess_order(database):
    labels,codes=menu_descriptions({'option_description':'1;221\n2;999999999\n3;invalid'},database)
    assert '未解析' in labels['1'] and '未解析' in labels['2'] and '3' not in labels

def test_all_idle_actions_and_effect_descriptions_are_rendered(tmp_path,database):
    q={'kind':'idle_action','option':'\n'.join(f'{i};动作{i}' for i in range(1,27)),
       'action_card':'25;25311006;Activate;404976097\n26;25311006;Repos;0'}
    text=BrainBridge(prefix=tmp_path/'brain',generate=lambda p:None,card_db=database)._build_prompt(q)
    assert '26. 动作26' in text and '动作 25 的效果：夺取怪兽控制权' in text and '真实卡文用于比较' in text

def test_activation_and_menu_logs_keep_choices(tmp_path,caplog,database):
    b=BrainBridge(prefix=tmp_path/'brain',generate=lambda p:None,card_db=database,logger=logging.getLogger('activation-audit'))
    with caplog.at_level(logging.INFO):
        b._log_evidence('chain_action',chain(),'0','')
        b._log_evidence('select_option',{'id':'2','option_description':'1;404976097'},'1','')
    logs=[r.getMessage() for r in caplog.records]
    d=json.loads(next(s.split('【发动窗口】')[1] for s in logs if '【发动窗口】' in s))
    assert d['answer']=='0' and d['selected']==[] and len(d['candidates'])==2
    assert any('【效果菜单】' in s and '夺取怪兽控制权' in s for s in logs)
