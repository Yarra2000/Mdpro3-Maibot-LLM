"""Strict offline evaluator: no network, card database or opponent private data."""

from __future__ import annotations

import copy
import json
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from decision_eval import (  # noqa: E402
    candidate_card_ids, card_text_ids, corpus_sha256, evaluate_responses, export_cases, legal_answers, load_corpus,
    main, read_responses, strict_json, validate_corpus,
)


@pytest.fixture
def corpus():
    return load_corpus()


def response(cid, answer, **extra):
    return {"id": cid, "answer": answer, "latency_ms": 125.5, **extra}


def scored(corpus, cid, answer):
    report = evaluate_responses(corpus, [response(cid, answer)])
    return next(case for case in report["cases"] if case["id"] == cid)


def test_corpus_has_real_cases_and_separate_observations(corpus):
    result = validate_corpus(corpus)
    assert result["case_count"] == 16
    assert result["categories"] == {"strategy": 10, "contract": 2, "observation": 4}
    assert sum(case["origin"] == "recorded" for case in corpus["cases"]) == 15
    assert all(case["source_ordinal"] != 28 for case in corpus["cases"])
    assert len(result["corpus_sha256"]) == 64


def test_export_has_no_evaluator_labels_and_is_deep_copy(corpus):
    exported = export_cases(corpus)
    for case in exported:
        assert not {"grading", "rationale", "accepted_answers", "forbidden_answers", "title"} & case.keys()
        assert case["question"]["state"]
        assert case["legal_answers"]
        assert case["card_texts"]
    exported[0]["question"]["option"] = "changed"
    assert corpus["cases"][0]["question"]["option"] != "changed"


def test_every_public_candidate_has_card_text_from_bound_database(corpus):
    binding = strict_json((ROOT / "knowledge/dragonmaid-basic.json").read_text(encoding="utf-8"))
    source = next(source for source in corpus["sources"] if source["id"] == "bound-card-database")
    assert source["sha256"] == binding["card_database_sha256"]
    for case in corpus["cases"]:
        assert candidate_card_ids(case["question"]) <= card_text_ids(case["card_texts"]), case["id"]
    parlor = next(case for case in corpus["cases"] if case["id"] == "parlor-first-send")
    assert {57416183, 78231356, 40110009, 16960120, 32600024, 42055234, 12163590} <= card_text_ids(parlor["card_texts"])
    position = next(case for case in corpus["cases"] if case["id"] == "fusion-position")
    assert 24799107 in card_text_ids(position["card_texts"])
    main = next(case for case in corpus["cases"] if case["id"] == "main-phase-damage")
    assert {24361622, 29301450, 48658295} <= card_text_ids(main["card_texts"])


def test_missing_candidate_card_text_is_rejected(corpus):
    case = next(case for case in corpus["cases"] if case["id"] == "parlor-first-send")
    case["card_texts"] = [text for text in case["card_texts"] if "[40110009]" not in text]
    with pytest.raises(ValueError, match="missing public candidate/source card text.*40110009"):
        validate_corpus(corpus)


def test_semantic_sha_ignores_json_whitespace_but_binds_grading(corpus):
    original = corpus_sha256(corpus)
    assert corpus_sha256(json.loads(json.dumps(corpus, indent=4))) == original
    changed = copy.deepcopy(corpus)
    changed["cases"][0]["grading"]["rationale"] += " amendment"
    assert corpus_sha256(changed) != original


def test_missing_answers_never_pass(corpus):
    report = evaluate_responses(corpus, [])
    summary = report["summary"]
    assert summary["missing"] == 16
    assert summary["format_valid_rate"] == 0
    assert summary["legal_rate"] == 0
    assert summary["categories"]["strategy"]["acceptance_rate"] == 0
    assert summary["categories"]["contract"]["acceptance_rate"] == 0
    assert summary["categories"]["observation"]["acceptance_rate"] is None
    assert summary["latency"]["count"] == 0
    assert all(case["status"] == "missing" for case in report["cases"])


def test_multiple_attack_orders_are_accepted(corpus):
    assert scored(corpus, "battle-order-flexible", "1")["status"] == "accepted"
    assert scored(corpus, "battle-order-flexible", "2")["status"] == "accepted"
    assert scored(corpus, "battle-order-flexible", "3")["status"] == "forbidden"


def test_unresolved_choice_is_not_declared_wrong(corpus):
    result = scored(corpus, "opening-normal-summon", "3")
    assert result["legal"]
    assert result["status"] == "unresolved"


def test_observed_historical_choice_is_not_a_gold_label(corpus):
    assert scored(corpus, "parlor-existing-changeover", "1")["status"] == "observed"
    assert scored(corpus, "parlor-existing-changeover", "2")["status"] == "observed"
    assert scored(corpus, "parlor-existing-changeover", "3")["status"] == "observed"
    assert scored(corpus, "opponent-turn-position", "1")["status"] == "observed"


@pytest.mark.parametrize("answer", [1, None, "", " 1", "1 ", "1\n", "01", "1,2", "答案：1", "```1```", True, [1]])
def test_no_silent_format_repair(corpus, answer):
    result = scored(corpus, "battle-final-attack", answer)
    assert result["answer"] == answer
    assert result["status"] == "invalid_format"
    assert not result["format_valid"]
    assert not result["legal"]


def test_well_formed_illegal_answer_is_distinct(corpus):
    result = scored(corpus, "battle-final-attack", "99")
    assert result["format_valid"]
    assert not result["legal"]
    assert result["status"] == "illegal"


def test_cannot_skip_required_self_chain(corpus):
    case = next(case for case in corpus["cases"] if case["id"] == "forced-self-chain-menu")
    assert case["origin"] == "synthetic"
    assert case["question"]["my_phase"] == "0"
    assert legal_answers(case["question"]) == ["1"]
    assert scored(corpus, case["id"], "0")["status"] == "illegal"
    assert scored(corpus, case["id"], "1")["status"] == "accepted"


def test_legal_menu_respects_cancellation_and_forced_chain_flags():
    assert legal_answers({"kind": "select_card", "min": "1", "max": "1", "cancelable": "1", "option": "1;card"}) == ["0", "1"]
    assert legal_answers({"kind": "chain_action", "cancelable": "0", "option": "1;card;forced=0\n2;card;forced=1"}) == ["2"]
    with pytest.raises(ValueError, match="forced"):
        legal_answers({"kind": "chain_action", "cancelable": "0", "option": "1;card;forced=0"})
    with pytest.raises(ValueError, match="consecutive"):
        legal_answers({"kind": "select_position", "option": "3;attack"})


def test_error_response_even_with_answer_is_not_success(corpus):
    report = evaluate_responses(corpus, [response("battle-final-attack", "1", error="deadline exceeded")])
    result = next(case for case in report["cases"] if case["id"] == "battle-final-attack")
    assert result["status"] == "error"
    assert not result["format_valid"]
    assert not result["legal"]
    assert report["summary"]["latency"]["count"] == 1


@pytest.mark.parametrize("latency", [-1, float("inf"), float("nan"), True, "5", None])
def test_bad_latency_is_rejected(corpus, latency):
    with pytest.raises(ValueError, match="latency"):
        evaluate_responses(corpus, [response("battle-final-attack", "1", latency_ms=latency)])


def test_latency_summary_includes_failed_attempts(corpus):
    rows = [response("battle-final-attack", "1", latency_ms=100), response("battle-order-flexible", "bad", latency_ms=300)]
    report = evaluate_responses(corpus, rows)
    assert report["summary"]["latency"] == {"count": 2, "mean_ms": 200, "p50_ms": 200, "p95_ms": 300, "max_ms": 300}
    assert report["summary"]["format_valid_rate"] == 1 / 16


def test_duplicate_unknown_extra_or_incomplete_response_is_rejected(corpus):
    with pytest.raises(ValueError, match="duplicate"):
        evaluate_responses(corpus, [response("battle-final-attack", "1")] * 2)
    with pytest.raises(ValueError, match="unknown"):
        evaluate_responses(corpus, [response("not-a-real-case", "1")])
    with pytest.raises(ValueError, match="requires"):
        evaluate_responses(corpus, [response("battle-final-attack", "1", raw_answer="1")])
    with pytest.raises(ValueError, match="missing answer"):
        evaluate_responses(corpus, [{"id": "battle-final-attack", "latency_ms": 1}])


@pytest.mark.parametrize("text", ['{"x":1,"x":2}', '{"x":NaN}', '{"x":Infinity}'])
def test_noncanonical_json_is_rejected(text):
    with pytest.raises(ValueError):
        strict_json(text)


def test_jsonl_rejects_duplicate_keys_and_reports_line(tmp_path):
    path = tmp_path / "responses.jsonl"
    path.write_text('\n{"id":"a","id":"b"}\n', encoding="utf-8")
    with pytest.raises(ValueError, match="line 2"):
        read_responses(path)


def test_hidden_card_identity_is_rejected(corpus):
    case = next(case for case in corpus["cases"] if case["id"] == "battle-final-attack")
    state = strict_json(case["question"]["state"])
    hidden = next(card for card in state["players"][1]["zones"]["banished"] if not card["known"])
    hidden["code"] = 1234
    case["question"]["state"] = json.dumps(state)
    with pytest.raises(ValueError, match="hidden card"):
        validate_corpus(corpus)


def test_opponent_hand_and_private_deck_are_rejected(corpus):
    for zone, side in (("hand", 1), ("deck", 0), ("extra", 1)):
        candidate = copy.deepcopy(corpus)
        case = candidate["cases"][0]
        state = strict_json(case["question"]["state"])
        state["players"][side]["zones"][zone] = [{"code": 1234}]
        case["question"]["state"] = json.dumps(state)
        with pytest.raises(ValueError):
            validate_corpus(candidate)


def test_disagreement_with_menu_and_strategy_labels_is_rejected(corpus):
    candidate = copy.deepcopy(corpus)
    candidate["cases"][0]["legal_answers"].append("99")
    with pytest.raises(ValueError, match="actual menu"):
        validate_corpus(candidate)
    candidate = copy.deepcopy(corpus)
    candidate["cases"][0]["grading"]["forbidden_answers"].append("1")
    with pytest.raises(ValueError, match="contradictory"):
        validate_corpus(candidate)
    candidate = copy.deepcopy(corpus)
    observed = next(case for case in candidate["cases"] if case["category"] == "observation")
    observed["grading"]["accepted_answers"] = ["1"]
    with pytest.raises(ValueError, match="observations"):
        validate_corpus(candidate)


def test_metadata_cannot_smuggle_private_paths_or_unreviewed_fields(corpus):
    candidate = copy.deepcopy(corpus)
    candidate["sources"][0]["artifact"] = "C:/private/history.json"
    with pytest.raises(ValueError, match="basename"):
        validate_corpus(candidate)
    candidate = copy.deepcopy(corpus)
    candidate["cases"][0]["question"]["group_id"] = "123456"
    with pytest.raises(ValueError, match="unexpected question"):
        validate_corpus(candidate)


def test_cli_export_and_evaluation_do_not_need_model(tmp_path, corpus, capsys):
    exported = tmp_path / "questions.jsonl"
    assert main(["export", "--output", str(exported)]) == 0
    rows = [strict_json(line) for line in exported.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 16
    assert all("grading" not in row and "title" not in row for row in rows)
    responses = tmp_path / "responses.jsonl"
    responses.write_text(json.dumps(response("battle-final-attack", "1")), encoding="utf-8")
    output = tmp_path / "report.json"
    assert main(["evaluate", "--responses", str(responses), "--output", str(output)]) == 0
    report = strict_json(output.read_text(encoding="utf-8"))
    assert report["corpus_sha256"] == corpus_sha256(corpus)
    assert report["summary"]["missing"] == 15
    assert report["summary"]["categories"]["strategy"]["accepted"] == 1
    capsys.readouterr()
