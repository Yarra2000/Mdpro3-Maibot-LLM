"""实时局面测试不使用真实聊天或对局数据，也不调用模型服务。"""

from pathlib import Path
from typing import Optional

import copy
import json
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from duel.board_state import parse_board_state  # noqa: E402
from duel.brain_bridge import BrainBridge  # noqa: E402
from duel.cards import CardDetail  # noqa: E402


def card(code, side, zone, position=1, **extra):
    return {"zone": zone, "controller": side, "sequence": 0, "position": position, "known": True, "code": code, "name": f"合成卡{code}", **extra}


def snapshot():
    players = []
    for side in (0, 1):
        offset = 100 + side * 100
        zones = {"hand": [card(offset + 1, side, "hand", 8)] if side == 0 else [], "monster": [card(offset + 2, side, "monster", attack=2300, defense=1200, level=4, disabled=True, attacked=False, counters=[{"type": 17, "count": 3}], overlays=[900])], "spell": [card(offset + 3, side, "spell", 8, name="隐藏盖卡哨兵" if side else "我方盖卡")], "grave": [card(offset + 4, side, "grave")], "banished": [card(offset + 5, side, "banished", 8, name="隐藏除外哨兵" if side else "我方里侧除外")], "extra_faceup": [card(offset + 6, side, "extra_faceup")]}
        counts = {"hand": 1 if side == 0 else 4, "deck": 33 - side, "extra": 15 - side, "monster": 1, "spell": 1, "grave": 1, "banished": 1}
        players.append({"side": side, "lp": 8000 - side * 1000, "counts": counts, "zones": zones})
    return {"version": 1, "turn": 3, "turn_player": 1, "phase": 4, "chain_depth": 1, "solving_chain_index": 1, "chain": [{"code": 300, "player": 1, "location": 2, "sequence": 0, "description": -1}], "players": players, "event_seq": 2, "events": [{"seq": 1, "kind": "chain_activated", "player": 1, "turn": 3, "phase": 4, "card": card(300, 1, "hand", 8)}, {"seq": 2, "kind": "move", "player": 1, "turn": 3, "phase": 4, "card": card(777, 1, "hand", 8, name="隐藏移动哨兵"), "from_player": 1, "from_zone": "deck", "to_zone": "hand"}]}


class Cards:
    available = True

    def __init__(self):
        self.queried = []

    def card_details(self, codes):
        self.queried.extend(codes)
        return {code: CardDetail(code, f"卡库名{code}", "怪兽 效果", "攻1000/守1000/星4", f"合成卡文{code}") for code in codes}


def parsed(data=None):
    return parse_board_state(json.dumps(data if data is not None else snapshot(), ensure_ascii=False))


def test_complete_snapshot_counts_zones_and_current_stats():
    state = parsed()
    text = state.render(Cards())
    for expected in ("手牌 1｜卡组 33｜额外 15", "手牌 4｜卡组 32｜额外 14", "[104]", "[204]", "[105]", "[106]", "[206]", "当前攻2300/守1200", "类型17×3", "CL1", "处理中的连锁项 1", "合成卡文204", "合成卡文900"):
        assert expected in text


def test_battle_phase_broadcast_is_not_current_priority_or_substep():
    data = snapshot()
    data.update(phase=8, turn_player=1)
    state = parsed(data)
    text = state.render(None)
    assert "回合方 对手" in text
    assert "最近广播阶段 战斗开始" in text
    assert "回合方不代表当前响应方" in text
    assert "当前操作时点以本次合法候选与效果提示为准" in text
    assert state.question({})["phase"] == "8"
    assert state.question({})["my_phase"] == "0"


@pytest.mark.parametrize("first,expected", [(0, "我方先攻，对手后攻"), (1, "我方后攻，对手先攻")])
def test_confirmed_turn_order_is_independent_of_current_player(first, expected):
    data = snapshot()
    data.update(first_player=first, turn_player=1-first)
    state = parsed(data)
    assert expected in state.render(None)
    assert state.question({"first_player": "stale"})["first_player"] == str(first)


def test_older_snapshots_do_not_guess_turn_order():
    state = parsed()
    assert state.data["first_player"] is None
    assert "未知；不能用房间座位或当前行动方代替" in state.render(None)
    assert "first_player" not in state.question({"first_player": "0"})
    for value in (True, -1, 2, "0"):
        data = snapshot()
        data["first_player"] = value
        with pytest.raises(ValueError):
            parsed(data)


def test_hidden_opponent_attributes_are_redacted_twice():
    data = snapshot()
    data["players"][1]["zones"]["hand"] = [card(888, 1, "hand", 8, name="隐藏手卡哨兵")]
    data["players"][1]["zones"]["spell"][0].update(attack=99999, counters=[{"type": 9, "count": 99}], overlays=[889])
    database = Cards()
    state = parsed(data)
    text = state.render(database)
    safe_json = json.dumps(state.data, ensure_ascii=False)
    for hidden in ("隐藏盖卡哨兵", "隐藏除外哨兵", "隐藏手卡哨兵", "隐藏移动哨兵", "99999", "889"):
        assert hidden not in text and hidden not in safe_json
    assert not set(database.queried) & {203, 205, 777, 888, 889}
    assert "当时身份未知" in text and "未知卡" in text
    assert 300 in database.queried  # 已公开发动的手坑可以出现在历史和连锁中。


def test_unknown_values_are_distinct_from_zero_and_empty():
    data = snapshot()
    data["players"][0]["counts"]["deck"] = None
    data["players"][0]["counts"]["extra"] = None
    data["players"][0]["zones"]["extra_faceup"] = []
    data["players"][0]["lp"] = None
    state = parsed(data)
    text = state.render(None)
    assert "LP 未知｜手牌 1｜卡组 未知｜额外 未知" in text
    assert "素材未知" in text
    assert "卡库无资料，效果未知" in text
    question = state.question({"id": "1", "kind": "select_yesno", "my_lp": "123456", "hand": "999;伪造手牌", "state": "raw"})
    assert "my_lp" not in question and "999" not in question["hand"]


def test_schema_validation_and_event_order():
    for mutate in (
        lambda d: d.update(version=2),
        lambda d: d.update(turn=True),
        lambda d: d["players"][0]["counts"].update(monster=2),
        lambda d: d["events"][0].update(seq=3),
        lambda d: d["events"][1].update(turn=4),
        lambda d: d["players"][0]["zones"]["monster"][0].update(controller=True),
    ):
        data = snapshot()
        mutate(data)
        with pytest.raises(ValueError):
            parsed(data)
    with pytest.raises(ValueError):
        parse_board_state('{"version":1,"version":1}')
    with pytest.raises(ValueError):
        parse_board_state(" " * (1024 * 1024 + 1))


def test_card_text_is_not_limited_to_first_twelve_visible_cards():
    data = snapshot()
    data["players"][1]["zones"]["grave"] = [card(code, 1, "grave", sequence=i) for i, code in enumerate(range(400, 425))]
    data["players"][1]["counts"]["grave"] = 25
    text = parsed(data).render(Cards())
    assert "合成卡文400" in text and "合成卡文424" in text


def test_snapshot_digest_changes_with_current_state_but_input_is_not_mutated():
    source = snapshot()
    original = copy.deepcopy(source)
    first = parsed(source)
    assert source == original
    source["players"][0]["counts"]["deck"] -= 1
    assert parsed(source).digest != first.digest


def test_current_identity_preserves_changed_and_composite_values_over_static_database():
    from dataclasses import replace

    class IdentityCards(Cards):
        def card_details(self, codes):
            return {code: replace(detail, attribute=8, race=8192)
                    for code, detail in super().card_details(codes).items()}

    data = snapshot()
    data['players'][0]['zones']['monster'][0].update(attribute=0x30, race=8193)
    state = parsed(data)
    current = state.data['players'][0]['zones']['monster'][0]
    assert current['attribute'] == 0x30 and current['race'] == 8193
    text = state.render(IdentityCards())
    line = next(line for line in text.splitlines() if line.startswith('- 位置0：卡库名102'))
    assert '当前属性光／暗/种族战士族／龙族' in line
    assert '当前属性风' not in line
    assert '卡库原始属性风／种族龙族' in text
    assert parsed(json.loads(state.question({})['state'])).digest == state.digest


@pytest.mark.parametrize('metadata', [{}, {'attribute': None, 'race': None}, {'attribute': 0, 'race': 0}])
def test_missing_or_zero_current_identity_never_becomes_static_current_value(metadata):
    from dataclasses import replace

    class IdentityCards(Cards):
        def card_details(self, codes):
            return {code: replace(detail, attribute=8, race=8192)
                    for code, detail in super().card_details(codes).items()}

    data = snapshot()
    data['players'][0]['zones']['monster'][0].update(metadata)
    state = parsed(data)
    current = state.data['players'][0]['zones']['monster'][0]
    assert current['attribute'] is None and current['race'] is None
    line = next(line for line in state.render(IdentityCards()).splitlines()
                if line.startswith('- 位置0：卡库名102'))
    assert '当前属性未知/种族未知（缺少部分协议当前值）' in line
    assert '卡库原始属性风／种族龙族（仅静态，不代表当前值）' in line
    assert '当前属性风' not in line


def test_hidden_identity_is_redacted_and_visible_identity_changes_digest():
    data = snapshot()
    hidden = data['players'][1]['zones']['spell'][0]
    hidden.update(attribute=0x80000000, race=0x80000000)
    state = parsed(data)
    safe = state.data['players'][1]['zones']['spell'][0]
    assert 'attribute' not in safe and 'race' not in safe
    assert '0x80000000' not in state.render(Cards())
    data['players'][0]['zones']['monster'][0].update(attribute=8, race=8192)
    assert parsed(data).digest != state.digest


@pytest.mark.parametrize('value', [True, -1, '8', 1.0, 2**32])
@pytest.mark.parametrize('field', ['attribute', 'race'])
def test_current_identity_rejects_invalid_protocol_mask(field, value):
    data = snapshot()
    data['players'][0]['zones']['monster'][0][field] = value
    with pytest.raises(ValueError):
        parsed(data)


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["idle_action", "select_yesno", "chain_choice", "disable_target"])
async def test_every_decision_receives_snapshot_and_evidence(tmp_path, kind):
    prompts = []
    database = Cards()

    async def generate(prompt):
        prompts.append(prompt)
        return "1"

    prefix = tmp_path / "brain"
    bridge = BrainBridge(prefix=prefix, generate=generate, card_db=database)
    body = "id=1\nkind=" + kind + "\noption=1;102;合成候选;2300;1200\noption=2;103;其他候选;0;0\nstate=" + json.dumps(snapshot(), ensure_ascii=False) + "\n"
    Path(f"{prefix}.q").write_text(body, encoding="utf-8")
    await bridge._tick()
    assert len(prompts) == 1 and "【当前实时局面" in prompts[0]
    assert "[204]" in prompts[0] and "隐藏盖卡哨兵" not in prompts[0]
    assert bridge.stats.state_snapshots == 1 and bridge.stats.answered == 1
    row = bridge.history()[0]
    assert row["state_snapshot_digest"] == parsed().digest
    assert "隐藏移动哨兵" not in row["question"]["state"]


@pytest.mark.asyncio
async def test_invalid_snapshot_cannot_fall_back_to_poisoned_legacy_zones(tmp_path):
    prompts = []

    async def generate(prompt):
        prompts.append(prompt)
        return "1"

    prefix = tmp_path / "brain"
    bridge = BrainBridge(prefix=prefix, generate=generate)
    Path(f"{prefix}.q").write_text("id=1\nkind=select_yesno\noption=1;发动\noption=2;不发动\nstate=invalid\ntheirs=123;隐藏旧卡哨兵;999;999;8\n", encoding="utf-8")
    await bridge._tick()
    assert "隐藏旧卡哨兵" not in prompts[0]
    assert "局面资料不完整" in prompts[0]
    assert bridge.stats.state_invalid == 1 and bridge.stats.answered == 1


@pytest.mark.asyncio
async def test_legacy_client_is_usable_but_does_not_claim_full_snapshot(tmp_path):
    prompts = []

    async def generate(prompt):
        prompts.append(prompt)
        return "1"

    prefix = tmp_path / "brain"
    bridge = BrainBridge(prefix=prefix, generate=generate)
    Path(f"{prefix}.q").write_text("id=1\nkind=select_yesno\noption=1;发动\noption=2;不发动\n", encoding="utf-8")
    await bridge._tick()
    assert bridge.stats.state_missing == 1 and bridge.stats.answered == 1
    assert "局面资料不完整" in prompts[0]


@pytest.mark.asyncio
async def test_live_changes_invalidate_cache_and_keep_opening_plan(tmp_path):
    from duel.deck_preview import DeckPreview

    prompts = []

    async def generate(prompt):
        prompts.append(prompt)
        return "1"

    prefix = tmp_path / "brain"
    preview = DeckPreview("test-deck", "开局主卡组：40张", "合成卡文").with_summary("保留后续启动点")
    bridge = BrainBridge(prefix=prefix, generate=generate, deck_preview=preview)
    data = snapshot()
    # The real writer and poller run in separate processes. Give synthetic
    # questions distinct filesystem ticks even when a mock replies immediately.
    import os
    import time
    written_ns = time.time_ns()
    for qid in (1, 2, 3):
        if qid == 2:
            data["players"][0]["counts"]["deck"] -= 1
        body = f"id={qid}\nkind=select_yesno\noption=1;发动\noption=2;不发动\nstate=" + json.dumps(data, ensure_ascii=False) + "\n"
        Path(f"{prefix}.q").write_text(body, encoding="utf-8")
        written_ns += 10_000_000
        os.utime(Path(f"{prefix}.q"), ns=(written_ns, written_ns))
        await bridge._tick()
    assert len(prompts) == 2 and bridge.stats.cached == 1
    assert all("保留后续启动点" in prompt and "【当前实时局面" in prompt for prompt in prompts)
    history = bridge.history()
    assert history[0]["state_snapshot_digest"] != history[1]["state_snapshot_digest"]
    assert history[1]["state_snapshot_digest"] == history[2]["state_snapshot_digest"]
