"""Decision retrieval uses only applicable, public evidence and a bounded worker."""
import asyncio
from dataclasses import replace
import json
import threading

import pytest

from duel.decision_knowledge import DecisionKnowledge, build_retrieval_query
from duel.knowledge_retrieval import HybridRetriever, RetrievalDocument
from duel.lessons import Lesson, LessonStore
from test_board_state import Cards, card, snapshot


def question(**changes):
    result = {
        "id": "987654321", "kind": "select_card", "hint": "504", "min": "1", "max": "1",
        "selection_source_status": "resolving", "selection_source_card": "102",
        "selection_source_player": "0",
        "option": "654321;104;已有墓地资源;0;0;0;1;0\n654322;105;可用墓地启动点;0;0;0;1;1",
        "state": json.dumps(snapshot(), ensure_ascii=False),
    }
    result.update(changes)
    return result


def rule(identifier="ocg-eligible", text="送去墓地时核对当前效果与代价。", **metadata):
    values = {
        "source_type": "rule", "ruleset": "ocg", "title": "测试规则",
        "revision": "test-1", "source_url": "https://www.yugioh-card.com/japan/howto/rule_book/",
        "source_section": "test section", "kinds": ["select_card"], "phases": [4],
        "hints": [504], "source_card_ids": [102], "tags": ["墓地"],
    }
    values.update(metadata)
    return RetrievalDocument(identifier, text, values)


class RecordingProvider:
    identity = "integration-provider:v1"
    dimension = 2

    def __init__(self):
        self.documents = []
        self.queries = []

    def embed_documents(self, texts):
        self.documents.extend(texts)
        return [(1, 0)] * len(texts)

    def embed_query(self, query):
        self.queries.append(query)
        return (1, 0)


@pytest.mark.asyncio
async def test_only_exactly_eligible_rules_and_validated_lessons_are_embedded(tmp_path):
    provider = RecordingProvider()
    store = LessonStore(tmp_path / "lessons.sqlite")
    good = Lesson(lesson="核对当前送墓动作增加的资源收益。", deck="龙女仆", confidence=.9,
                  validated=True, kind="select_card", source_card=102, hint="504", phase="4",
                  required_codes=(102,), deck_fingerprint="deck-a")
    bad_lessons = [
        replace(good, lesson="未验证建议不应进入向量检索。", validated=False),
        replace(good, lesson="低置信建议不应进入向量检索。", confidence=.5),
        replace(good, lesson="不同卡组建议不应进入向量检索。", deck="青眼"),
        replace(good, lesson="不同牌表建议不应进入向量检索。", deck_fingerprint="deck-b"),
        replace(good, lesson="不同来源建议不应进入向量检索。", source_card=999),
        replace(good, lesson="不同用途建议不应进入向量检索。", hint="501"),
        replace(good, lesson="不同阶段建议不应进入向量检索。", phase="256"),
        replace(good, lesson="隐藏卡片建议不应进入向量检索。", required_codes=(203,)),
    ]
    store.add_many([good, *bad_lessons])
    rules = [rule(),
             rule("ocg-wrong-phase", "不同阶段的规则不能送入检索。", phases=[256]),
             rule("ocg-wrong-hint", "不同用途的规则不能送入检索。", hints=[501]),
             rule("ocg-wrong-source", "不同来源的规则不能送入检索。", source_card_ids=[999]),
             rule("ocg-wrong-kind", "不同题型的规则不能送入检索。", kinds=["battle_action"]),
             rule("ocg-wrong-ruleset", "不同规则集不能送入检索。", ruleset="tcg")]
    service = DecisionKnowledge(HybridRetriever(provider), rules, lesson_store=store, top_k=3)
    try:
        context = await service.context(question(), deck="龙女仆", fingerprint="deck-a", card_db=Cards())
        assert context.rule_ids == ("ocg-eligible",)
        assert context.lesson_ids == (1,)
        assert context.lessons_handled
        assert good.lesson in context.text and rules[0].text in context.text
        embedded = "\n".join(provider.documents)
        assert good.lesson in embedded and rules[0].text in embedded
        assert not any(item.lesson in embedded for item in bad_lessons)
        assert not any(item.text in embedded for item in rules[1:])
        assert len(provider.queries) == 1
    finally:
        service.close()


def test_query_excludes_answers_option_indices_and_hidden_identity():
    data = snapshot()
    data["players"][1]["zones"]["hand"] = [card(888, 1, "hand", 8, name="隐藏手卡哨兵")]
    q = question(state=json.dumps(data, ensure_ascii=False),
                 expected={"answer": "答案标签哨兵"}, answer="历史答案哨兵",
                 accepted_answers=["正确标签哨兵"], lesson="未核验教训哨兵",
                 hand="999999;伪造旧手牌哨兵", theirs="999998;伪造旧场面哨兵")
    cards = Cards()
    query = build_retrieval_query(q, card_db=cards)
    for hidden in ("答案标签哨兵", "历史答案哨兵", "正确标签哨兵", "未核验教训哨兵",
                   "隐藏盖卡哨兵", "隐藏除外哨兵", "隐藏手卡哨兵", "隐藏移动哨兵",
                   "伪造旧手牌哨兵", "伪造旧场面哨兵", "987654321", "654321", "654322"):
        assert hidden not in query
    assert "送去墓地" in query
    assert "102" in query
    assert "合成卡文102" in query
    assert 102 in cards.queried
    assert not set(cards.queried) & {203, 205, 777, 888, 999998, 999999}


@pytest.mark.asyncio
@pytest.mark.parametrize("state", ["broken-json", "{}", "[]", None])
async def test_invalid_state_omits_context_without_embedding_or_old_fields(state):
    provider = RecordingProvider()
    service = DecisionKnowledge(HybridRetriever(provider), [rule()])
    try:
        context = await service.context(question(state=state, hand="888;隐藏手卡哨兵"))
        assert not context.text and not context.rule_ids and not context.lesson_ids
        assert not context.lessons_handled
        assert not provider.queries and not provider.documents
        assert "隐藏手卡哨兵" not in json.dumps(context.audit, ensure_ascii=False)
    finally:
        service.close()


@pytest.mark.asyncio
async def test_embedding_failure_uses_current_question_lexical_fallback():
    provider = RecordingProvider()
    def failing(query):
        raise RuntimeError("private provider failure details must not appear")
    provider.embed_query = failing
    service = DecisionKnowledge(HybridRetriever(provider), [rule()])
    try:
        context = await service.context(question())
        assert context.rule_ids == ("ocg-eligible",)
        assert "送去墓地" in context.text
        assert "private provider" not in json.dumps(context.audit)
    finally:
        service.close()


@pytest.mark.asyncio
async def test_embedding_unavailable_does_not_suppress_legacy_scene_lesson(tmp_path):
    store = LessonStore(tmp_path / "lessons.sqlite")
    store.add_many([Lesson(lesson="Preserve lethal damage resources before fusion.", deck="龙女仆",
                          confidence=.9, validated=True, kind="select_card", source_card=102,
                          hint="504", phase="4", required_codes=(102,))])
    provider = RecordingProvider()
    def failing(query):
        raise RuntimeError("embedding offline")
    provider.embed_query = failing
    service = DecisionKnowledge(HybridRetriever(provider), [], lesson_store=store)
    try:
        context = await service.context(question(), deck="龙女仆")
        assert not context.text and not context.lessons_handled
        assert store.context_for_question("龙女仆", question())[1] == (1,)
    finally:
        service.close()


@pytest.mark.asyncio
async def test_timeout_busy_and_late_result_are_not_reused_for_next_question():
    started = threading.Event()
    release = threading.Event()
    finished = threading.Event()
    provider = RecordingProvider()
    def blocking_query(query):
        provider.queries.append(query)
        if len(provider.queries) == 1:
            started.set()
            release.wait(timeout=3)
            finished.set()
        return (1, 0)
    provider.embed_query = blocking_query
    first_rule = rule("ocg-first", "首题送墓提醒。")
    next_rule = rule("ocg-next", "后题丢弃手牌提醒。", hints=[501])
    service = DecisionKnowledge(HybridRetriever(provider), [first_rule, next_rule], timeout_ms=20)
    try:
        first = await service.context(question())
        assert started.is_set()
        assert not first.text and not first.rule_ids and not first.lessons_handled
        busy = await service.context(question(hint="501"))
        assert not busy.text and not busy.lessons_handled
        assert len(provider.queries) == 1  # No unbounded queue behind slow inference.
        release.set()
        for _ in range(100):
            await asyncio.sleep(.01)
            if finished.is_set():
                break
        assert finished.is_set()
        # The completed task may still be flushing its tiny document cache.
        for _ in range(100):
            next_context = await service.context(question(hint="501"))
            if next_context.text:
                break
            await asyncio.sleep(.01)
        assert next_context.rule_ids == ("ocg-next",)
        assert "首题送墓提醒" not in next_context.text
        assert "后题丢弃手牌提醒" in next_context.text
        assert len(provider.queries) == 2
    finally:
        release.set()
        service.close()


@pytest.mark.asyncio
async def test_prepare_warms_rules_and_close_stops_new_queries():
    provider = RecordingProvider()
    service = DecisionKnowledge(HybridRetriever(provider), [rule()])
    await service.prepare()
    assert provider.documents and not provider.queries
    service.close()
    result = await service.context(question())
    assert not result.text and not result.lessons_handled
    assert not provider.queries


@pytest.mark.asyncio
async def test_rendered_context_obeys_character_budget_and_ids_match_contents():
    provider = RecordingProvider()
    docs = [rule(f"ocg-long-{number}", (f"规则正文{number}。" * 80)) for number in range(4)]
    service = DecisionKnowledge(HybridRetriever(provider), docs, max_chars=350, top_k=3)
    try:
        result = await service.context(question())
        assert len(result.text) <= 350
        assert len(result.rule_ids) <= 3
        assert all(identifier in result.text for identifier in result.rule_ids)
    finally:
        service.close()


@pytest.mark.asyncio
async def test_context_character_budget_includes_joining_newlines():
    provider = RecordingProvider()
    docs = [rule(f"ocg-budget-{letter}", "仅用于长度核验的完整规则说明。" * 6) for letter in ("a", "b")]
    exact_line_sum = sum(len(f"- 规则参考 [{doc.id}]：{doc.text}") for doc in docs)
    assert exact_line_sum >= 200
    service = DecisionKnowledge(HybridRetriever(provider), docs, max_chars=exact_line_sum, top_k=2)
    try:
        result = await service.context(question())
        assert result.text
        assert len(result.text) <= exact_line_sum
    finally:
        service.close()
