"""Rules are source-bound reminders; semantic similarity cannot waive context."""
from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from duel.knowledge_retrieval import RetrievalDocument
from duel.rule_knowledge import eligible_rules, load_rule_documents

PACK = ROOT / "knowledge/rules/core-v1.json"


@pytest.fixture
def docs():
    return load_rule_documents(PACK)


def _ids(documents):
    return {doc.id for doc in documents}


def test_pack_is_finite_source_bound_ocg_reminders(docs):
    assert len(docs) == 22
    assert len(_ids(docs)) == len(docs)
    assert all(doc.metadata["source_type"] == "rule" for doc in docs)
    assert all(doc.metadata["ruleset"] == "ocg" and doc.metadata["revision"]
               and doc.metadata["source_section"] for doc in docs)
    assert all("grading" not in doc.metadata and "accepted_answers" not in doc.metadata for doc in docs)


def test_declared_rulesets_do_not_cross(docs):
    assert load_rule_documents(PACK, ruleset="tcg") == []
    assert eligible_rules(docs, {"kind": "idle_action", "phase": "4"}, ruleset="tcg") == []
    assert eligible_rules(docs, {"kind": "idle_action", "phase": "4", "ruleset": "rush"}) == []


@pytest.mark.parametrize("question", [{}, {"kind": "other"}, {"kind": ["idle_action"]}, None])
def test_missing_or_malformed_decision_does_not_become_wildcard(docs, question):
    assert eligible_rules(docs, question) == []


def test_phase_limits_normal_summon_and_position_reminders(docs):
    main = _ids(eligible_rules(docs, {"kind": "idle_action", "phase": "4"}))
    main2 = _ids(eligible_rules(docs, {"kind": "idle_action", "phase": "256"}))
    battle = _ids(eligible_rules(docs, {"kind": "battle_action", "phase": "16"}))
    assert {"ocg-position-change", "ocg-normal-summon-limit"} <= main & main2
    assert "ocg-position-change" not in battle
    assert "ocg-normal-summon-limit" not in battle
    assert "ocg-direct-attack" in battle


@pytest.mark.parametrize("phase", [None, "", "4.0", 4.0, True, 0, 3, "main1"])
def test_unknown_phase_never_satisfies_restricted_rule(docs, phase):
    actual = _ids(eligible_rules(docs, {"kind": "idle_action", "phase": phase, "my_phase": "4"}))
    assert "ocg-position-change" not in actual
    # General conditional rules do not assert that a board condition holds.
    assert "ocg-normal-summon-limit" not in actual
    assert "ocg-hidden-information" in actual


def test_known_snapshot_phase_supported_but_conflict_not_ignored(docs):
    assert "ocg-position-change" in _ids(eligible_rules(docs, {
        "kind": "idle_action", "state": json.dumps({"phase": 4}),
    }))
    for state in ('{"phase":16}', '{', '{}', 'null', '{"phase":true}'):
        assert "ocg-position-change" not in _ids(eligible_rules(docs, {
            "kind": "idle_action", "phase": "4", "state": state,
        }))


def test_damage_step_document_only_when_exact_damage_phase(docs):
    for phase in (32, 64):
        assert "ocg-damage-step-limit" in _ids(eligible_rules(docs, {
            "kind": "chain_action", "phase": str(phase),
        }))
    for phase in (4, 8, 16, 128, 256, None):
        assert "ocg-damage-step-limit" not in _ids(eligible_rules(docs, {
            "kind": "chain_action", "phase": phase,
        }))


def test_fusion_requires_exact_selection_purpose(docs):
    assert "ocg-fusion-materials" in _ids(eligible_rules(docs, {
        "kind": "select_card", "hint": "511",
    }))
    for hint in (None, "504", "501", 511.0, True):
        assert "ocg-fusion-materials" not in _ids(eligible_rules(docs, {
            "kind": "select_card", "hint": hint, "option": "1;123;融合素材",
        }))


def test_source_restrictions_use_effect_provenance_not_visible_card(docs):
    original = next(doc for doc in docs if doc.id == "ocg-activation-target")
    metadata = deepcopy(original.metadata)
    metadata["source_card_ids"] = [123]
    document = RetrievalDocument(id=original.id, text=original.text, metadata=metadata)
    for extra in ({"card": "123"}, {"source_card": "123"}, {"option": "1;123;卡名"},
                  {"selection_source_card": "123", "selection_source_status": "unknown"},
                  {"selection_source_card": 123.0, "selection_source_status": "resolving"},
                  {"selection_source_card": "456", "selection_source_status": "resolving"}):
        assert eligible_rules([document], {"kind": "select_card", **extra}) == []
    assert eligible_rules([document], {"kind": "select_card", "selection_source_card": "123",
                                      "selection_source_status": "resolving"}) == [document]


def test_activating_source_needs_complete_provenance(docs):
    original = next(doc for doc in docs if doc.id == "ocg-activation-target")
    document = RetrievalDocument(id=original.id, text=original.text,
                                 metadata={**original.metadata, "source_card_ids": [123]})
    question = {"kind": "select_card", "selection_source_status": "activating",
                "selection_source_card": "123", "selection_source_chain_index": "1",
                "selection_source_player": "0", "selection_source_location": "8"}
    assert eligible_rules([document], question) == [document]
    for key in ("selection_source_chain_index", "selection_source_player", "selection_source_location"):
        incomplete = dict(question)
        del incomplete[key]
        assert eligible_rules([document], incomplete) == []


@pytest.mark.parametrize("mutation", [
    lambda item: item.update(source_url="https://www.yugioh-card.com.example.org/japan/rule"),
    lambda item: item.update(source_url="https://user:secret@www.yugioh-card.com/japan/rule"),
    lambda item: item.update(source_url="file:///C:/rules.txt"),
    lambda item: item.update(source_url="https://www.db.yugioh-card.com/rushdb/faq_search.action"),
    lambda item: item.update(ruleset="tcg"),
    lambda item: item.update(phases=[True]),
    lambda item: item.update(kinds=[]),
    lambda item: item.update(kinds=["any"]),
    lambda item: item.update(hints=[]),
    lambda item: item.update(source_card_ids=[123.0]),
    lambda item: item.update(accepted_answers=["1"]),
])
def test_rejects_unbound_or_malformed_pack(tmp_path, mutation):
    pack = json.loads(PACK.read_text(encoding="utf-8"))
    mutation(pack["documents"][0])
    path = tmp_path / "rules.json"
    path.write_text(json.dumps(pack, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(ValueError):
        load_rule_documents(path)


def test_rejects_duplicate_rule_ids_and_json_keys(tmp_path):
    pack = json.loads(PACK.read_text(encoding="utf-8"))
    pack["documents"].append(pack["documents"][0])
    path = tmp_path / "rules.json"
    path.write_text(json.dumps(pack), encoding="utf-8")
    with pytest.raises(ValueError):
        load_rule_documents(path)
    path.write_text('{"schema_version":1,"schema_version":1}', encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate"):
        load_rule_documents(path)


def test_rule_text_and_question_are_not_mutated(docs):
    before = deepcopy(docs)
    question = {"kind": "sort_chain", "phase": "4"}
    saved = dict(question)
    eligible_rules(docs, question)
    assert docs == before
    assert question == saved
