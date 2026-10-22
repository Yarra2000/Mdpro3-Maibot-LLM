"""效果确认必须指明来源卡与效果提示；允许模型拒绝，不强制发动。"""
from pathlib import Path
import logging
import sqlite3
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from duel.cards import CardDatabase
from duel.brain_bridge import BrainBridge


@pytest.fixture
def database(tmp_path):
    path = tmp_path / 'cards.cdb'
    with sqlite3.connect(path) as c:
        c.execute('CREATE TABLE texts(id INTEGER PRIMARY KEY,name TEXT,desc TEXT,str1 TEXT,str2 TEXT)')
        c.execute('CREATE TABLE datas(id INTEGER PRIMARY KEY,type INTEGER,atk INTEGER,def INTEGER,level INTEGER)')
        for code in (101, 102, 200000000):
            c.execute('INSERT INTO texts VALUES(?,?,?,?,?)', (code, f'合成卡{code}', '完整测试卡文：第一效果检索，第二效果返回手牌。', '发动检索效果', '发动返回效果'))
            c.execute('INSERT INTO datas VALUES(?,?,?,?,?)', (code, 33, 500, 1500, 4))
    with CardDatabase(path) as db:
        yield db


@pytest.mark.parametrize('slot,expected', [(0, '发动检索效果'), (1, '发动返回效果')])
def test_description_resolves_correct_card_and_slot(database, slot, expected):
    assert database.effect_description(101, (101 << 4) + slot) == expected


def test_signed_description_and_unknown_descriptions(database):
    description = (200000000 << 4) - 2**32
    assert database.effect_description(200000000, description) == '发动检索效果'
    for raw in (-1, 0, 221, 102 << 4, 101 << 4 | 15, 2**40):
        assert database.effect_description(101, raw) is None


def test_minimal_card_database_without_hint_columns(tmp_path):
    path = tmp_path / 'minimal.cdb'
    with sqlite3.connect(path) as c:
        c.execute('CREATE TABLE texts(id INTEGER PRIMARY KEY,name TEXT,desc TEXT)')
        c.execute("INSERT INTO texts VALUES(101,'卡','卡文')")
    with CardDatabase(path) as db:
        assert db.effect_description(101, 101 << 4) is None


@pytest.mark.parametrize('description,expected', [(1616, '发动检索效果'), (1617, '发动返回效果'), (221, '卡库未解析')])
def test_effect_confirmation_prompt_has_source_and_specific_effect(tmp_path, database, description, expected):
    bridge = BrainBridge(prefix=tmp_path/'brain', generate=lambda p: None, card_db=database)
    q = {'kind': 'select_effectyn', 'card': '101', 'card_name': '合成卡101',
         'effect_description': str(description), 'effect_player': '0', 'effect_location': '4',
         'effect_sequence': '2', 'option': '1;发动\n2;不发动'}
    prompt = bridge._build_prompt(q)
    assert '合成卡101 [卡号 101]' in prompt and '控制者 我方' in prompt
    assert '怪兽区，区域序号 2' in prompt and expected in prompt
    assert '完整测试卡文' in prompt
    assert '1. 发动' in prompt and '2. 不发动' in prompt
    assert bridge._normalize_answer('select_effectyn', '2', q) == '2'


def test_missing_source_is_explicitly_unknown(tmp_path, database):
    bridge = BrainBridge(prefix=tmp_path/'brain', generate=lambda p: None, card_db=database)
    prompt = bridge._build_prompt({'kind': 'select_effectyn', 'option': '1;发动\n2;不发动'})
    assert '来源卡未提供' in prompt and '合成卡101' not in prompt


def test_effect_evidence_records_source_and_description(tmp_path, caplog):
    logger = logging.getLogger('test.effect-evidence')
    bridge = BrainBridge(prefix=tmp_path/'brain', generate=lambda p: None, logger=logger)
    with caplog.at_level(logging.INFO):
        bridge._log_evidence('select_effectyn', {'card': '101', 'effect_description': '1616'}, '2', '')
    assert 'card=101' in caplog.text and 'effect_description=1616' in caplog.text
