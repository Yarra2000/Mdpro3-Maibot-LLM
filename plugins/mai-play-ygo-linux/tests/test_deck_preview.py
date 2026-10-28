"""全卡组预览覆盖计数、额外/副卡组、卡文缺失与逐步决策中的持续上下文。"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import asyncio
import os
import sys

import pytest

_PLUGIN_ROOT = Path(__file__).resolve().parent.parent
if str(_PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(_PLUGIN_ROOT))

from duel.brain_bridge import BrainBridge  # noqa: E402
from duel.cards import CardDatabaseError, CardDetail  # noqa: E402
from duel.deck_preview import load_deck_preview  # noqa: E402


class PreviewCards:
    available = True

    def card_details(self, codes):
        return {
            code: CardDetail(code, f"合成卡{code}", "怪兽 效果", "攻1000/守1000/星4", f"卡{code}的合成测试卡文。")
            for code in codes if code != 999
        }


def write_deck(path: Path, main=(101, 101, 102), extra=(201,), side=(301,)) -> Path:
    text = "\n".join(["#main", *map(str, main), "#extra", *map(str, extra), "!side", *map(str, side)])
    path.write_text(text, encoding="utf-8")
    return path


def test_all_sections_counts_and_card_texts(tmp_path):
    preview = load_deck_preview(write_deck(tmp_path / "deck.ydk"), PreviewCards())
    assert "主卡组：3 张" in preview.roster
    assert "合成卡101 [101] ×2" in preview.roster
    assert "额外卡组：1 张" in preview.roster
    assert "副卡组（赛间备用，非本局可用资源）：1 张" in preview.roster
    for code in (101, 102, 201, 301):
        assert f"卡{code}的合成测试卡文" in preview.review_prompt()
    assert "牌序未知" in preview.review_prompt()
    assert "副卡组当前局不可直接使用" in preview.decision_context()
    assert "模型草稿" in preview.decision_context()
    assert "可能误读效果" in preview.decision_context()
    assert "不能概括成被破坏或离场就自动发生" in preview.review_prompt()


def test_roster_is_order_independent_but_engine_copy_preserves_order(tmp_path):
    first = load_deck_preview(write_deck(tmp_path / "first.ydk", main=(102, 101, 101)), PreviewCards())
    other = load_deck_preview(write_deck(tmp_path / "other.ydk"), PreviewCards())
    assert first.roster == other.roster
    assert first.fingerprint == other.fingerprint
    assert first.deck_text != other.deck_text
    changed = load_deck_preview(write_deck(tmp_path / "changed.ydk", main=(101, 102)), PreviewCards())
    assert changed.fingerprint != first.fingerprint


def test_missing_card_text_never_invents_effects(tmp_path):
    path = write_deck(tmp_path / "deck.ydk", main=(101, 999))
    preview = load_deck_preview(path, PreviewCards())
    assert preview.missing_codes == (999,)
    assert "未知卡 [999] ×1" in preview.roster
    assert "[999] 卡库无资料，效果未知" in preview.card_texts
    no_database = load_deck_preview(path, None)
    assert len(no_database.missing_codes) == 4
    class BrokenCards:
        available = True

        def card_details(self, codes):
            raise CardDatabaseError("测试卡库故障")

    assert load_deck_preview(path, BrokenCards()).roster == no_database.roster


def test_long_card_text_and_summary_are_bounded_and_marked(tmp_path):
    class LongCards(PreviewCards):
        def card_details(self, codes):
            return {code: CardDetail(code, "长卡文", "怪兽", "", "合成效果" * 1000) for code in codes}

    preview = load_deck_preview(write_deck(tmp_path / "deck.ydk"), LongCards())
    assert preview.truncated_codes == (101, 102, 201, 301)
    assert "卡文过长已截断" in preview.card_texts
    reviewed = preview.with_summary("计\x00划\n" * 2000)
    assert len(reviewed.summary) == 2000
    assert "\x00" not in reviewed.summary
    assert preview.summary == ""  # 快照更新返回副本


@pytest.mark.parametrize("content", ["#main\n0\n#extra\n!side", "#main\n" + "101\n" * 61 + "#extra\n!side", "x" * (128 * 1024 + 1)], ids=["invalid-code", "too-many-cards", "too-large-file"])
def test_unusable_or_oversize_card_list_is_rejected(tmp_path, content):
    path = tmp_path / "bad.ydk"
    path.write_text(content, encoding="utf-8")
    with pytest.raises((ValueError, RuntimeError)):
        load_deck_preview(path, PreviewCards())


@pytest.mark.asyncio
async def test_deck_and_plan_persist_on_every_question_and_in_evidence(tmp_path):
    preview = load_deck_preview(write_deck(tmp_path / "deck.ydk"), PreviewCards()).with_summary("先建立核心终场，再考虑资源循环。")
    prompts = []

    async def generate(prompt):
        prompts.append(prompt)
        return "1"

    prefix = tmp_path / "brain"
    bridge = BrainBridge(prefix=prefix, generate=generate, deck_preview=preview, cache_size=0)
    for qid in (1, 2):
        Path(f"{prefix}.q").write_text(f"id={qid}\nkind=select_yesno\nturn={qid}\noption=1;发动\noption=2;不发动\n", encoding="utf-8")
        await bridge._tick()
    assert len(prompts) == 2
    assert all("合成卡201 [201] ×1" in prompt and "先建立核心终场" in prompt for prompt in prompts)
    assert bridge.stats.deck_preview_injected == 2
    assert bridge.stats.answered == 2
    assert all(row["deck_preview_fingerprint"] == preview.fingerprint for row in bridge.history())
    assert all(row["deck_preview_status"] == "completed" for row in bridge.history())


@pytest.mark.asyncio
async def test_new_question_id_is_processed_even_when_timestamp_and_size_match(tmp_path):
    prompts = []
    async def generate(prompt):
        prompts.append(prompt)
        return "1"
    prefix = tmp_path / "brain"
    path = Path(f"{prefix}.q")
    bridge = BrainBridge(prefix=prefix, generate=generate, cache_size=0)
    stamp = 1_700_000_000_000_000_000
    sizes = []
    for qid in (1, 2):
        path.write_text(f"id={qid}\nkind=select_yesno\noption=1;发动\noption=2;不发动\n", encoding="utf-8")
        os.utime(path, ns=(stamp, stamp))
        sizes.append(path.stat().st_size)
        await bridge._tick()
        await bridge._tick()  # An unchanged question must not call the model twice.
    assert sizes[0] == sizes[1]
    assert len(prompts) == bridge.stats.asked == bridge.stats.answered == 2
    assert [row["decision_id"] for row in bridge.history()] == ["D1", "D2"]


@pytest.mark.asyncio
async def test_distinct_rooms_do_not_share_deck_plans(tmp_path):
    first = load_deck_preview(write_deck(tmp_path / "first.ydk", main=(101,)), None).with_summary("计划甲")
    other = load_deck_preview(write_deck(tmp_path / "other.ydk", main=(102,)), None).with_summary("计划乙")
    seen = []

    async def generate(prompt):
        seen.append(prompt)
        return "1"

    for label, preview in (("a", first), ("b", other)):
        prefix = tmp_path / label
        bridge = BrainBridge(prefix=prefix, generate=generate, deck_preview=preview)
        Path(f"{prefix}.q").write_text("id=1\nkind=select_yesno\noption=1;发动\noption=2;不发动\n", encoding="utf-8")
        await bridge._tick()
    assert "计划甲" in seen[0] and "计划乙" not in seen[0]
    assert "计划乙" in seen[1] and "计划甲" not in seen[1]


@pytest.fixture
def preview_plugin(tmp_path):
    from test_plugin_lifecycle import make_cards_cdb, make_plugin
    from duel.cards import CardDatabase

    cdb = make_cards_cdb(tmp_path / "cards.cdb", [101, 102, 201, 301])
    # 用旧配置验证新增设置会补默认值。
    instance, context = make_plugin(tmp_path / "data", {"plugin": {"config_version": "1.8.0"}})
    instance._card_db = CardDatabase(cdb)
    yield instance, context
    for stream_id in list(instance._brains):
        instance._stop_room_brain(stream_id)
    instance._card_db.close()


@pytest.mark.asyncio
async def test_preview_uses_actual_filtered_deck_and_pins_engine_copy(tmp_path, preview_plugin):
    instance, context = preview_plugin
    original = write_deck(tmp_path / "submitted.ydk", main=(999,))
    actual = write_deck(tmp_path / "filtered.ydk", main=(102, 101, 101))
    expected = actual.read_text(encoding="utf-8")
    config = SimpleNamespace(bot_deck_file=actual)
    deck = SimpleNamespace(ydk_path=original, display_name="投稿", brain_scope="")
    prompts = []

    async def generate(prompt, **kwargs):
        prompts.append(prompt)
        # 审阅在途时修改原文件，不能让 WindBot 带着另一副牌进场。
        write_deck(actual, main=(999,))
        return {"success": True, "response": "保留启动点，使用额外终场。"}

    context.llm.generate = generate
    prefix = await instance._start_room_brain("room", deck, session_config=config)
    bridge = instance._brains["room"][0]
    assert len(prompts) == 1  # 预览同时预热，不再另问“就绪”。
    assert "测试卡101 [101] ×2" in prompts[0] and "[999]" not in prompts[0]
    assert "测试卡201" in prompts[0] and "测试卡301" in prompts[0]
    assert bridge.deck_preview.status == "completed"
    assert config.bot_deck_file == Path(f"{prefix}.deck.ydk")
    from duel.deckcode import parse_deck_code
    assert parse_deck_code(config.bot_deck_file.read_text(encoding="utf-8")) == parse_deck_code(expected)
    assert "[999]" not in bridge.deck_preview.roster


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["timeout", "refused", "empty", "exception"])
async def test_preview_failures_keep_roster_and_allow_brain_start(tmp_path, preview_plugin, mode):
    instance, context = preview_plugin
    config = SimpleNamespace(bot_deck_file=write_deck(tmp_path / "actual.ydk"))
    instance.config.llm.deck_preview_timeout_seconds = 0.1
    calls = []

    async def generate(prompt, **kwargs):
        calls.append(prompt)
        if mode == "timeout":
            await asyncio.sleep(1)
        if mode == "exception":
            raise RuntimeError("模拟模型错误")
        return {"success": mode != "refused", "response": ""}

    context.llm.generate = generate
    assert await instance._start_room_brain("room", session_config=config) is not None
    bridge = instance._brains["room"][0]
    assert bridge.deck_preview.status == ("timed_out" if mode == "timeout" else "failed")
    assert "测试卡101 [101] ×2" in bridge.deck_preview.decision_context()
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_preview_can_be_disabled_without_extra_model_call(tmp_path, preview_plugin):
    instance, context = preview_plugin
    instance.config.llm.deck_preview_enabled = False
    path = write_deck(tmp_path / "actual.ydk")
    config = SimpleNamespace(bot_deck_file=path)
    await instance._start_room_brain("room", session_config=config)
    assert context.llm.prompts == ["回复两个字：就绪"]
    assert instance._brains["room"][0].deck_preview is None
    assert config.bot_deck_file == path


@pytest.mark.asyncio
async def test_default_script_deck_is_resolved_from_active_client(tmp_path, preview_plugin):
    instance, context = preview_plugin
    active = tmp_path / "client"
    (active / "Decks").mkdir(parents=True)
    write_deck(active / "Decks/AI_BlueEyes.ydk", main=(102,))
    config = SimpleNamespace(bot_deck_file=None, remote_windbot_dir=active, windbot_dir=tmp_path / "wrong-client", windbot_deck="Blue-Eyes")
    context.llm.reply = "按此构筑判断。"
    await instance._start_room_brain("room", session_config=config)
    assert "测试卡102 [102] ×1" in context.llm.prompts[0]
    assert "[101]" not in context.llm.prompts[0]


@pytest.mark.asyncio
async def test_preview_finishes_before_decision_worker_starts(tmp_path, preview_plugin):
    instance, context = preview_plugin
    config = SimpleNamespace(bot_deck_file=write_deck(tmp_path / "actual.ydk"))
    requested, release = asyncio.Event(), asyncio.Event()

    async def generate(prompt, **kwargs):
        requested.set()
        await release.wait()
        return {"success": True, "response": "先分析全卡组再行动。"}

    context.llm.generate = generate
    task = asyncio.create_task(instance._start_room_brain("room", session_config=config))
    try:
        await asyncio.wait_for(requested.wait(), timeout=1)
        assert "room" not in instance._brains
        release.set()
        await task
        assert instance._brains["room"][0].deck_preview.status == "completed"
    finally:
        release.set()
        if not task.done():
            task.cancel()
