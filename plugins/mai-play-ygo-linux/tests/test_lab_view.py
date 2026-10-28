"""Visible card-table projection masks identities before local card lookup."""
import copy
import importlib
import json
from pathlib import Path
import sys
import types

import pytest

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = 'lab_view_test_package'
package = types.ModuleType(PACKAGE)
package.__path__ = [str(ROOT)]
sys.modules.setdefault(PACKAGE, package)
build_board_view = importlib.import_module(PACKAGE + '.train.lab_view').build_board_view


def question():
    fixture = json.loads((ROOT / 'tests/fixtures/dark_fusion_choice_20261028.json').read_text(encoding='utf-8'))
    return {**fixture['question'], 'state': json.dumps(fixture['state'], ensure_ascii=False)}


class Database:
    def __init__(self):
        self.requested = []

    def card_details(self, ids):
        self.requested.extend(ids)
        return {code: types.SimpleNamespace(name=f'卡 {code}', effect=f'本地卡文 {code}',
                                           type_text='怪兽', stats='卡面资料') for code in ids}


def test_real_fusion_menu_preserves_distinct_candidates_and_board_counts():
    db = Database()
    view = build_board_view(question(), db)
    assert view['available'] and view['turn'] == 2 and view['phase'] == '主要阶段 1'
    assert view['players'][0]['counts']['hand'] == 0
    assert {card['code'] for card in view['players'][0]['zones']['monster']} == {62002838, 32600024}
    assert [c['answer'] for c in view['candidates']] == ['1', '2', '3', '4', '5', '6']
    assert [c['card']['code'] for c in view['candidates'][:2]] == [24799107, 24799107]
    assert view['selection']['single']
    assert view['chain'][0]['code'] == 62002838
    assert view['candidates'][0]['card']['effect'] == '本地卡文 24799107'


@pytest.mark.parametrize('zone,location,position', [('hand', 2, 1), ('monster', 4, 8), ('spell', 8, 8), ('banished', 32, 8), ('extra_faceup', 64, 8)])
def test_hidden_opponent_identity_is_absent_from_view_and_database_requests(zone, location, position):
    q = question(); state = json.loads(q['state']); raw = copy.deepcopy(state['players'][0]['zones']['monster'][0])
    raw.update(code=123456789, name='PRIVATE_IDENTITY', known=True, controller=1, owner=1, zone=zone, position=position, sequence=0)
    state['players'][1]['zones'][zone] = [raw]
    if zone != 'extra_faceup':
        state['players'][1]['counts'][zone] = 1
    q.update(state=json.dumps(state), option=f'1;123456789;PRIVATE_IDENTITY;9999;8888;1;{location};0')
    db = Database(); view = build_board_view(q, db)
    assert view['available']
    assert 123456789 not in db.requested
    encoded = json.dumps(view, ensure_ascii=False)
    assert 'PRIVATE_IDENTITY' not in encoded and '123456789' not in encoded
    candidate = view['candidates'][0]['card']
    assert candidate['known'] is False and candidate['code'] == 0 and candidate['effect'] == ''
    assert candidate['attack'] is candidate['defense'] is candidate['level'] is None


def test_unseen_opponent_candidate_fails_closed_even_if_option_claims_a_name():
    q = question(); q['option'] = '1;123456789;PRIVATE_IDENTITY;9999;8888;1;4;99'
    view = build_board_view(q, Database())
    assert view['candidates'][0]['label'] == '未知卡'
    assert view['candidates'][0]['card']['code'] == 0


def test_card_database_failure_leaves_visible_identity_and_no_effect_guess():
    class Broken:
        def card_details(self, ids):
            raise RuntimeError('private connection details')
    view = build_board_view(question(), Broken())
    assert view['available'] and view['candidates'][0]['card']['code'] == 24799107
    assert 'private connection' not in json.dumps(view)
    assert '暂缺' in view['candidates'][0]['card']['effect']


@pytest.mark.parametrize('value', [None, {}, {'kind': 'select_card', 'state': 'broken'}])
def test_invalid_state_never_falls_back_to_unmasked_legacy_fields(value):
    view = build_board_view(value, Database())
    assert not view['available'] and not view['players'] and not view['candidates']


def test_pregame_has_no_card_table_or_invented_opening_hand():
    q = question(); q['kind'] = 'select_turn_order'
    view = build_board_view(q, Database())
    assert not view['available'] and view['players'] == []
    assert [c['label'] for c in view['candidates']] == ['先攻', '后攻']


def test_multi_selection_candidates_remain_plain_annotation_not_single_teaching():
    q = question(); q['max'] = '2'
    assert build_board_view(q)['selection'] == {'kind': 'select_card', 'min': 1, 'max': 2, 'single': False}
