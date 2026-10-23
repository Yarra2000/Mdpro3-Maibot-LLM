"""Pregame model choice uses the complete deck, without inventing a board or hand."""
import asyncio
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from duel.brain_bridge import BrainBridge
from duel.deck_preview import DeckPreview


QUESTION = "id=1\nkind=select_turn_order\nstage=pregame\noption=1;我方先攻\noption=2;我方后攻\n"


@pytest.mark.parametrize("answer", ["1", "2"])
async def test_pregame_roundtrip_full_deck_no_fabricated_state(tmp_path, answer):
    prefix = tmp_path / "brain"
    Path(str(prefix)+".q").write_text(QUESTION + "state=invalid old game\nhand=SECRET_OLD_HAND\nfirst_player=0\n", encoding="utf-8")
    preview = DeckPreview(fingerprint="x", roster="主卡组：40 张\n额外卡组：15 张", card_texts="FULL_CARD_TEXT_SENTINEL", summary="DECK_STRATEGY_SENTINEL")
    prompts = []
    async def generate(prompt):
        prompts.append(prompt)
        return answer
    bridge = BrainBridge(prefix=prefix, generate=generate, deck_preview=preview)
    await bridge._tick()
    assert Path(str(prefix)+".a").read_text().strip() == f"id=1\nanswer={answer}"
    assert bridge.stats.answered == 1
    assert bridge.stats.state_missing == bridge.stats.state_invalid == bridge.stats.state_snapshots == 0
    assert bridge.stats.deck_preview_injected == 1
    prompt = prompts[0]
    for expected in ("主卡组：40 张", "额外卡组：15 张", "FULL_CARD_TEXT_SENTINEL", "DECK_STRATEGY_SENTINEL", "尚未发起手牌", "1. 我方先攻", "2. 我方后攻"):
        assert expected in prompt
    for forbidden in ("SECRET_OLD_HAND", "当前实时局面", "局面资料不完整"):
        assert forbidden not in prompt
    assert "state" not in bridge.history()[0]["question"]


@pytest.mark.parametrize("raw", ["0", "3", "-1", "yes", "", "我想先攻"])
def test_only_two_turn_order_verdicts_are_accepted(raw):
    assert BrainBridge._normalize_answer("select_turn_order", raw, {}) is None


async def test_failed_pregame_model_does_not_write_a_fake_choice(tmp_path):
    prefix = tmp_path / "brain"
    Path(str(prefix)+".q").write_text(QUESTION, encoding="utf-8")
    async def generate(prompt):
        return None
    bridge = BrainBridge(prefix=prefix, generate=generate)
    await bridge._tick()
    assert not Path(str(prefix)+".a").exists()
    assert bridge.stats.answered == 0
    assert bridge.history()[0]["status"] == "model_unavailable"


async def test_pregame_model_timeout_remains_bounded(tmp_path):
    prefix = tmp_path / "brain"
    Path(str(prefix)+".q").write_text(QUESTION, encoding="utf-8")
    async def generate(prompt):
        await asyncio.sleep(1)
        return "1"
    bridge = BrainBridge(prefix=prefix, generate=generate, timeout=0.01)
    await bridge._tick()
    assert not Path(str(prefix)+".a").exists()
    assert bridge.stats.timed_out == 1


def test_pregame_schema_and_preview_request():
    bridge = BrainBridge(prefix=Path("unused"), generate=None)
    assert bridge._build_prompt({"kind": "select_turn_order", "option": "1;first\n2;second"}) is None
    preview = DeckPreview(fingerprint="x", roster="cards", card_texts="texts")
    assert "先攻与后攻的适性" in preview.review_prompt()
