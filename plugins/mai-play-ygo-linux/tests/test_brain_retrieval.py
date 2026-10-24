"""Rules/lessons affect the real bridge prompt, budget and evidence, not answers."""
import asyncio
import json
from pathlib import Path
import time

import pytest

from duel.brain_bridge import BrainBridge
from duel.decision_audit import read_events
from duel.decision_knowledge import RetrievalContext
from test_board_state import snapshot


def write_question(prefix, qid="19", **changes):
    question = {"id": qid, "kind": "select_effectyn", "card": "102",
                "effect_player": "0", "effect_location": "4",
                "option": "1;发动效果\n2;不发动效果", "state": json.dumps(snapshot(), ensure_ascii=False)}
    question.update(changes)
    Path(str(prefix) + ".q").write_text(
        "\n".join(f"{key}={line}" for key, value in question.items() for line in str(value).splitlines()),
        encoding="utf-8")


@pytest.mark.asyncio
async def test_successful_hybrid_injects_context_suppresses_legacy_and_records_evidence(tmp_path):
    prefix = tmp_path / "brain"
    prompts, legacy_calls, retrieval_questions = [], [], []
    audit = {"mode": "hybrid", "selected": [{"id": "ocg-effect", "score": .03}], "query_sha256": "audit-query"}
    async def retrieve(q):
        retrieval_questions.append(q)
        return RetrievalContext("规则参考 [ocg-effect]：核对发动条件。\n已核验教训 [lesson:7]：比较收益。",
                                ("ocg-effect",), (7,), audit, True)
    def legacy(q):
        legacy_calls.append(q)
        return (("旧版教训不该重复注入",), (9,))
    async def generate(prompt):
        prompts.append(prompt)
        return "2"
    bridge = BrainBridge(prefix=prefix, generate=generate, knowledge_retriever=retrieve,
                         lesson_provider=legacy, cache_size=0)
    write_question(prefix)
    await bridge._tick()
    assert len(prompts) == 1 and len(retrieval_questions) == 1 and not legacy_calls
    assert "核对发动条件" in prompts[0] and "比较收益" in prompts[0]
    assert "旧版教训" not in prompts[0]
    assert "隐藏盖卡哨兵" not in json.dumps(retrieval_questions, ensure_ascii=False)
    history = bridge.history()
    assert history[0]["answer"] == "2"  # Retriever never overrides model action.
    assert history[0]["lesson_ids"] == [7]
    assert history[0]["knowledge_retrieval"] == audit
    events = read_events(str(prefix) + ".decisions.jsonl")
    assert [event["event"] for event in events] == ["model_question", "model_answer_written"]
    assert all(event["knowledge_retrieval"] == audit for event in events)


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["timeout", "busy", "lexical", "error"])
async def test_retrieval_fallback_keeps_legacy_lessons(tmp_path, mode):
    prefix = tmp_path / "brain"
    prompts, legacy_calls = [], []
    async def retrieve(q):
        return RetrievalContext(audit={"mode": mode}, lessons_handled=False)
    def legacy(q):
        legacy_calls.append(q)
        return (("旧流程仍应提供这一条已核验教训。",), (9,))
    async def generate(prompt):
        prompts.append(prompt)
        return "1"
    bridge = BrainBridge(prefix=prefix, generate=generate, knowledge_retriever=retrieve, lesson_provider=legacy)
    write_question(prefix)
    await bridge._tick()
    assert len(legacy_calls) == 1 and "旧流程仍应提供" in prompts[0]
    assert bridge.history()[0]["lesson_ids"] == [9]
    assert bridge.history()[0]["knowledge_retrieval"]["mode"] == mode


@pytest.mark.asyncio
async def test_disabled_or_empty_retrieval_preserves_the_same_prompt_and_action(tmp_path):
    async def empty(q):
        return RetrievalContext(audit={"mode": "unavailable"})
    def legacy(q):
        return (("按当前条件使用已核验教训。",), (5,))
    prompts, answers = [], []
    for index, args in enumerate(({}, {"knowledge_retriever": None}, {"knowledge_retriever": empty})):
        async def generate(prompt):
            prompts.append(prompt)
            return "1"
        prefix = tmp_path / str(index)
        bridge = BrainBridge(prefix=prefix, generate=generate, lesson_provider=legacy, **args)
        write_question(prefix)
        await bridge._tick()
        answers.append(bridge.history()[0]["answer"])
    assert prompts[0] == prompts[1] == prompts[2]
    assert answers == ["1", "1", "1"]
    assert "检索参考资料" not in prompts[0]


@pytest.mark.asyncio
async def test_retrieval_exception_keeps_legacy_and_omits_private_exception_text(tmp_path):
    prefix = tmp_path / "brain"
    prompts = []
    async def retrieve(q):
        raise RuntimeError("private error input or token")
    async def generate(prompt):
        prompts.append(prompt)
        return "1"
    bridge = BrainBridge(prefix=prefix, generate=generate, knowledge_retriever=retrieve,
                         lesson_provider=lambda q: (("仍采用经过核验的旧教训。",), (5,)))
    write_question(prefix)
    await bridge._tick()
    assert "仍采用经过核验" in prompts[0]
    assert "private error" not in json.dumps(bridge.history(), ensure_ascii=False)
    assert bridge.history()[0]["knowledge_retrieval"]["mode"] == "error"


@pytest.mark.asyncio
async def test_retrieval_time_is_subtracted_from_model_budget(tmp_path):
    prefix = tmp_path / "brain"
    budgets = []
    async def retrieve(q):
        await asyncio.sleep(.05)
        return RetrievalContext(audit={"mode": "hybrid"})
    async def generate(prompt):
        return "1"
    bridge = BrainBridge(prefix=prefix, generate=generate, knowledge_retriever=retrieve, timeout=.3)
    async def capture_ask(prompt, remaining=None):
        budgets.append(remaining)
        return "1"
    bridge._ask_model = capture_ask
    write_question(prefix)
    await bridge._tick()
    assert len(budgets) == 1 and 0 <= budgets[0] <= .26


@pytest.mark.asyncio
async def test_model_timeout_preserves_retrieval_evidence_in_failure_records(tmp_path):
    prefix = tmp_path / "brain"
    audit = {"mode": "hybrid", "selected": [{"id": "ocg-timing"}]}
    async def retrieve(q):
        await asyncio.sleep(.1)
        return RetrievalContext("本步相关规则", ("ocg-timing",), (), audit)
    async def generate(prompt):
        await asyncio.sleep(.15)
        return "1"
    bridge = BrainBridge(prefix=prefix, generate=generate, knowledge_retriever=retrieve, timeout=.2)
    write_question(prefix)
    await bridge._tick()
    assert bridge.stats.timed_out == 1
    assert not Path(str(prefix) + ".a").exists()
    assert bridge.history()[0]["status"] == "timeout"
    assert bridge.history()[0]["knowledge_retrieval"] == audit
    events = read_events(str(prefix) + ".decisions.jsonl")
    assert [event["event"] for event in events] == ["model_question", "model_failed"]
    assert all(event["knowledge_retrieval"] == audit for event in events)


@pytest.mark.asyncio
async def test_retrieval_itself_cannot_overrun_entire_decision_budget(tmp_path):
    prefix = tmp_path / "brain"
    generated = []
    async def retrieve(q):
        await asyncio.sleep(.6)
        return RetrievalContext("迟到资料不该使用", audit={"mode": "hybrid"})
    async def generate(prompt):
        generated.append(prompt)
        return "1"
    bridge = BrainBridge(prefix=prefix, generate=generate, knowledge_retriever=retrieve, timeout=.2)
    write_question(prefix)
    started = time.monotonic()
    await bridge._tick()
    assert time.monotonic() - started < .45
    assert not generated
    assert bridge.stats.timed_out == 1
    assert bridge.history()[0]["knowledge_retrieval"]["mode"] == "timeout"


@pytest.mark.asyncio
async def test_pregame_turn_order_does_not_use_old_board_rule_retrieval(tmp_path):
    prefix = tmp_path / "brain"
    retrieval_calls = []
    async def retrieve(q):
        retrieval_calls.append(q)
        return RetrievalContext("不该注入上局规则")
    async def generate(prompt):
        return "1"
    bridge = BrainBridge(prefix=prefix, generate=generate, knowledge_retriever=retrieve)
    write_question(prefix, kind="select_turn_order", stage="pregame", option="1;我方先攻\n2;我方后攻")
    await bridge._tick()
    assert not retrieval_calls
    assert "不该注入上局规则" not in bridge.history()[0]["prompt"]


@pytest.mark.asyncio
async def test_unsupported_next_question_does_not_inherit_previous_retrieval_audit(tmp_path):
    prefix = tmp_path / "brain"
    async def retrieve(q):
        return RetrievalContext("首题参考资料", audit={"mode": "hybrid", "selected": [{"id": "ocg-first"}]})
    async def generate(prompt):
        return "1"
    bridge = BrainBridge(prefix=prefix, generate=generate, knowledge_retriever=retrieve)
    write_question(prefix)
    await bridge._tick()
    write_question(prefix, qid="20", kind="unsupported_test_kind")
    await bridge._tick()
    history = bridge.history()
    assert history[0]["knowledge_retrieval"]["selected"] == [{"id": "ocg-first"}]
    assert history[1]["status"] == "unsupported_kind"
    assert history[1]["knowledge_retrieval"] == {}
