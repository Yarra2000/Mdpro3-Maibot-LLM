"""原始属性/种族来自只读卡库；缺列、复合位及未知值必须可区分。"""
import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from duel.cards import CardDatabase, decode_attribute, decode_race, format_static_identity


def database(tmp_path, metadata=True):
    path = tmp_path / 'cards.cdb'
    with sqlite3.connect(path) as db:
        db.execute('CREATE TABLE texts(id INTEGER PRIMARY KEY, name TEXT, desc TEXT)')
        db.execute('CREATE TABLE datas(id INTEGER PRIMARY KEY,type INTEGER,atk INTEGER,def INTEGER,level INTEGER'
                   + (',attribute INTEGER,race INTEGER' if metadata else '') + ')')
        db.execute('INSERT INTO texts VALUES(1,?,?)', ('合成风龙', '合成效果'))
        row = (1, 33, 500, 1700, 3) + ((8, 8192) if metadata else ())
        db.execute('INSERT INTO datas VALUES(' + ','.join('?' for _ in row) + ')', row)
    return CardDatabase(path)


def test_static_database_metadata_and_old_stats_remain_separate(tmp_path):
    with database(tmp_path) as db:
        detail = db.card_details([1])[1]
        assert (detail.attribute, detail.race) == (8, 8192)
        assert (detail.attribute_text, detail.race_text) == ('风', '龙族')
        assert format_static_identity(detail) == '卡库原始属性风／种族龙族'
        assert detail.stats == '攻500/守1700/星3'
        assert detail.effect == '合成效果'


def test_legacy_database_without_optional_columns_is_explicitly_unknown(tmp_path):
    with database(tmp_path, metadata=False) as db:
        detail = db.card_details([1])[1]
        assert detail.attribute is None and detail.race is None
        assert format_static_identity(detail) == '卡库原始属性未知／种族未知'
        assert detail.level == 3 and detail.name == '合成风龙'


def test_zero_and_null_columns_do_not_invent_metadata(tmp_path):
    db = database(tmp_path)
    with sqlite3.connect(db.path) as write:
        write.execute('UPDATE datas SET attribute=0, race=NULL')
    with db:
        detail = db.card_details([1])[1]
        assert detail.attribute is None and detail.race is None


@pytest.mark.parametrize('missing', ['attribute', 'race'])
def test_one_optional_column_can_be_absent_independently(tmp_path, missing):
    db = database(tmp_path)
    with sqlite3.connect(db.path) as write:
        write.execute(f'ALTER TABLE datas RENAME COLUMN {missing} TO legacy_{missing}')
    with db:
        detail = db.card_details([1])[1]
        assert getattr(detail, missing) is None
        assert (detail.race if missing == 'attribute' else detail.attribute) == (8192 if missing == 'attribute' else 8)


@pytest.mark.parametrize('mask,text', [(8, '风'), (0x18, '风／光'), (0x80, '未知位0x80'),
                                       (0x88, '风／未知位0x80'), (0, '未知'), (None, '未知')])
def test_attribute_bitmask_keeps_all_bits(mask, text):
    assert decode_attribute(mask) == text


@pytest.mark.parametrize('mask,text', [(8192, '龙族'), (8193, '战士族／龙族'),
                                       (0x2000000, '幻想魔族'), (0x80002000, '龙族／未知位0x80000000'),
                                       (0, '未知'), (None, '未知')])
def test_race_bitmask_keeps_all_bits(mask, text):
    assert decode_race(mask) == text
