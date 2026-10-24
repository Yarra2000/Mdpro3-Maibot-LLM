"""Synthetic retrieval evaluation contracts; no embeddings, models or network."""
import copy
import json
from pathlib import Path
from types import SimpleNamespace
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from evaluate_retrieval import (DEFAULT_CORPUS, eligible_lessons, evaluate, export_queries,
                               load_corpus, main, prepare_cases, validate_corpus)
from duel.knowledge_retrieval import RetrievalDocument


@pytest.fixture
def corpus():
    return load_corpus()


class RecordingRanker:
    def __init__(self, empty=False):
        self.status = {"mode": "lexical", "model": None}
        self.calls = []
        self.empty = empty

    def prepare(self, documents):
        self.documents = list(documents)

    def rank(self, query, documents, limit=3):
        self.calls.append((query, list(documents)))
        return [] if self.empty else [SimpleNamespace(document=doc) for doc in documents[:limit]]


def test_fixture_is_explicitly_synthetic_and_has_both_categories(corpus):
    assert validate_corpus(corpus)["case_count"] == 27
    assert {case["origin"] for case in corpus["cases"]} == {"synthetic"}
    assert sum(case["category"] == "rule" for case in corpus["cases"]) == 19
    assert sum(case["category"] == "lesson" for case in corpus["cases"]) == 8
    assert all(doc["metadata"]["origin"] == "synthetic" for doc in corpus["lesson_documents"])


def test_export_is_answer_blind_whitelist_and_deep_copy(corpus):
    exported = export_queries(corpus)
    assert all(set(query) == {"text", "question", "lesson_context"} for query in exported)
    assert not any("grading" in query or "rationale" in query for query in exported)
    exported[0]["question"]["kind"] = "changed"
    assert corpus["cases"][0]["query"]["question"]["kind"] != "changed"


@pytest.mark.parametrize("mutate", [
    lambda c: c["cases"][0]["query"].update(grading={"answer": "secret"}),
    lambda c: c["cases"][0]["query"]["question"].update(rationale="secret"),
    lambda c: c["cases"].append(copy.deepcopy(c["cases"][0])),
    lambda c: c["cases"][0]["grading"]["unsafe_ids"].append(c["cases"][0]["grading"]["relevant_ids"][0]),
    lambda c: c["lesson_documents"][0]["metadata"].update(confidence=float("nan")),
    lambda c: c["lesson_documents"][0]["metadata"].update(origin="recorded"),
    lambda c: c.update(rule_document_path="../../private.json"),
])
def test_invalid_corpus_rejected(corpus, mutate):
    mutate(corpus)
    with pytest.raises(ValueError):
        validate_corpus(corpus)


def test_duplicate_json_keys_rejected(tmp_path):
    path = tmp_path / "bad.json"
    path.write_text('{"cases":[],"cases":[]}', encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate JSON key"):
        load_corpus(path)


def test_query_cannot_be_copied_into_lesson_document(corpus):
    corpus["lesson_documents"][0]["text"] += corpus["cases"][0]["query"]["text"]
    with pytest.raises(ValueError, match="query copied"):
        validate_corpus(corpus)


def test_relevant_labels_resolve_to_actual_eligible_documents(corpus):
    prepared, rule_sha = prepare_cases(corpus)
    assert len(prepared) == 27 and len(rule_sha) == 64
    for case, query, docs in prepared:
        assert query == case["query"]["text"]
        assert set(case["grading"]["relevant_ids"]) <= {doc.id for doc in docs}


def test_rule_unknown_phase_does_not_silently_pass_label(corpus):
    case = next(c for c in corpus["cases"] if c["id"] == "r09-defender-attack")
    case["query"]["question"]["phase"] = "unknown"
    with pytest.raises(ValueError, match="ineligible"):
        prepare_cases(corpus)


def test_actual_lesson_filters_exclude_all_labelled_hard_negatives(corpus):
    prepared, _ = prepare_cases(corpus)
    for case, _, docs in prepared:
        if case["category"] == "lesson":
            assert not set(case["grading"]["unsafe_ids"]) & {doc.id for doc in docs}, case["id"]


def test_current_card_text_fingerprint_excludes_old_lessons(corpus):
    case = next(c for c in corpus["cases"] if c["id"] == "l06-revised-text")
    docs = [RetrievalDocument(**doc) for doc in corpus["lesson_documents"]]
    selected = eligible_lessons(docs, case["query"]["lesson_context"])
    assert [doc.id for doc in selected] == ["synthetic-revised-card-text"]


def test_missing_visible_resource_cannot_be_retrieved(corpus):
    case = next(c for c in corpus["cases"] if c["id"] == "l01-reserve-transform")
    context = copy.deepcopy(case["query"]["lesson_context"])
    context["visible_codes"] = []
    assert eligible_lessons([RetrievalDocument(**doc) for doc in corpus["lesson_documents"]], context) == []


def test_empty_retrieval_counts_as_miss_without_shrinking_denominator(corpus):
    ranker = RecordingRanker(empty=True)
    report = evaluate(corpus, ranker)
    assert report["metrics"]["count"] == 27
    assert report["metrics"]["top1_accuracy"] == report["metrics"]["recall_at_3"] == 0
    assert len(ranker.calls) == 27
    assert all(case["eligible_count"] > 0 for case in report["cases"])
    assert report["metrics"]["unsafe_hit_count_at_3"] == 0


def test_ranker_receives_only_query_text_and_eligible_documents(corpus):
    ranker = RecordingRanker()
    evaluate(corpus, ranker)
    for case, (query, docs) in zip(corpus["cases"], ranker.calls):
        assert query == case["query"]["text"]
        assert case["grading"]["rationale"] not in query
        assert all(not {"grading", "relevant_ids", "unsafe_ids", "rationale"} & set(doc.metadata) for doc in docs)


def test_ranker_cannot_smuggle_ineligible_document(corpus):
    ranker = RecordingRanker()
    ranker.rank = lambda query, docs, limit=3: [SimpleNamespace(document=RetrievalDocument("invented", "invalid", {}))]
    with pytest.raises(ValueError, match="ineligible"):
        evaluate(corpus, ranker)


def test_lexical_cli_never_instantiates_embedding_provider(corpus, tmp_path, monkeypatch):
    import duel.knowledge_retrieval as module
    def forbidden(*args, **kwargs):
        raise AssertionError("no model allowed")
    monkeypatch.setattr(module, "FastEmbedProvider", forbidden)
    output = tmp_path / "report.json"
    assert main(["--mode", "lexical", "--output", str(output)]) == 0
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["mode"] == "lexical" and "hybrid" not in report
    assert report["lexical"]["metrics"]["count"] == 27


def test_compare_requires_explicit_local_model_cache(tmp_path):
    with pytest.raises(SystemExit) as failure:
        main(["--mode", "compare", "--output", str(tmp_path / "report.json")])
    assert failure.value.code == 2
