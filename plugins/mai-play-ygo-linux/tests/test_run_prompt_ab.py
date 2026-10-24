"""Frozen-prompt AB orchestration tests with in-memory fake backends only."""
import asyncio
import builtins
import copy
import hashlib
import json
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from decision_eval import load_corpus
from run_prompt_ab import ARMS, load_bundle, main, make_schedule, run_ab, score_report


@pytest.fixture
def bundle_dir(tmp_path):
    folder = tmp_path / "bundle"
    folder.mkdir()
    corpus = load_corpus()
    for case in corpus["cases"]:
        case["grading"]["rationale"] += " LABEL_SENTINEL_NEVER_SEND"
    (folder / "corpus.json").write_text(json.dumps(corpus, ensure_ascii=False), encoding="utf-8")
    for arm in ARMS:
        rows = []
        for case in corpus["cases"]:
            prompt = f"VISIBLE FIXTURE PROMPT {arm} {case['id']}"
            rows.append({"id": case["id"], "prompt": prompt, "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest()})
        (folder / f"{arm}.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    return folder


@pytest.fixture
def bundle(bundle_dir):
    return load_bundle(bundle_dir)


def rewrite_rows(folder, arm, mutate):
    path = folder / f"{arm}.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    mutate(rows)
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


@pytest.mark.parametrize("mutate", [
    lambda rows: rows.pop(),
    lambda rows: rows.append(copy.deepcopy(rows[0])),
    lambda rows: rows[0].update(id="unknown-case"),
    lambda rows: rows[0].update(prompt="tampered"),
    lambda rows: rows[0].update(grading={"answer": "1"}),
])
def test_incomplete_duplicate_tampered_or_extra_prompt_fields_rejected(bundle_dir, mutate):
    rewrite_rows(bundle_dir, "hybrid", mutate)
    with pytest.raises(ValueError):
        load_bundle(bundle_dir)


def test_schedule_uses_each_pair_once_per_round_and_rotates_order(bundle):
    schedule = make_schedule(bundle)
    assert len(schedule) == 96
    assert [row["arm"] for row in schedule[:6]] == ["production", "off", "hybrid", "off", "hybrid", "production"]
    assert [row["arm"] for row in schedule[48:51]] == ["off", "hybrid", "production"]
    for number in (1, 2):
        rows = [row for row in schedule if row["round"] == number]
        assert len({(row["id"], row["arm"]) for row in rows}) == 48
    for invalid in (0, 3, True):
        with pytest.raises(ValueError):
            make_schedule(bundle, invalid)


@pytest.mark.asyncio
async def test_validate_default_never_imports_model_client_or_creates_output(bundle_dir, tmp_path, monkeypatch, capsys):
    original = builtins.__import__
    def guarded(name, *args, **kwargs):
        if name == "duel.direct_model":
            raise AssertionError("no model import in validate mode")
        return original(name, *args, **kwargs)
    monkeypatch.setattr(builtins, "__import__", guarded)
    output = tmp_path / "unused"
    assert await main(["--bundle", str(bundle_dir), "--output", str(output)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["model_calls"] == 0 and report["planned_calls"] == 96
    assert not output.exists()


@pytest.mark.asyncio
async def test_call_cap_answer_blindness_and_write_ahead_checkpoint(bundle, tmp_path):
    output = tmp_path / "limited"
    seen = []
    allowed = {row["prompt"] for arm in bundle.prompts.values() for row in arm.values()}
    async def backend(prompt, **kwargs):
        assert prompt in allowed and "LABEL_SENTINEL" not in prompt
        assert kwargs == {"max_tokens": 256, "timeout": 15.6}
        events = [json.loads(line) for line in (output / "checkpoint.jsonl").read_text().splitlines()]
        assert events[-1]["event"] == "request_started"
        seen.append(prompt)
        return "1"
    report = await run_ab(bundle, output, backend, call_limit=5)
    assert len(seen) == report["model_calls"] == 5
    assert report["stop_reason"] == "call_limit" and not report["release_gate"]["passed"]
    assert len((output / "responses.jsonl").read_text().splitlines()) == 5
    assert len((output / "checkpoint.jsonl").read_text().splitlines()) == 10


@pytest.mark.asyncio
async def test_output_reuse_never_calls_backend(bundle, tmp_path):
    async def forbidden(*args, **kwargs):
        raise AssertionError("must not call")
    existing = tmp_path / "existing"
    existing.mkdir()
    with pytest.raises(FileExistsError):
        await run_ab(bundle, existing, forbidden)
    with pytest.raises(ValueError, match="1..96"):
        await run_ab(bundle, tmp_path / "too-many", forbidden, call_limit=97)
    assert not (tmp_path / "too-many").exists()


class DirectModelError(RuntimeError):
    pass


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [401, 402, 403, 404, 429])
async def test_fatal_http_stops_globally_without_exposing_exception(bundle, tmp_path, status):
    count = 0
    async def backend(*args, **kwargs):
        nonlocal count
        count += 1
        raise DirectModelError(f"HTTP {status} https://private.example SECRET_TOKEN vendor response")
    output = tmp_path / str(status)
    report = await run_ab(bundle, output, backend)
    assert count == 1 and report["stop_reason"] == f"http_{status}"
    assert not report["release_gate"]["passed"]
    for path in output.iterdir():
        assert "SECRET_TOKEN" not in path.read_text(encoding="utf-8")
        assert "private.example" not in path.read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_two_consecutive_errors_reset_after_success(bundle, tmp_path):
    answers = iter([RuntimeError("first"), "1", RuntimeError("second"), RuntimeError("third")])
    async def backend(*args, **kwargs):
        value = next(answers)
        if isinstance(value, Exception):
            raise value
        return value
    report = await run_ab(bundle, tmp_path / "errors", backend)
    assert report["model_calls"] == 4 and report["stop_reason"] == "two_consecutive_errors"


@pytest.mark.asyncio
async def test_timeout_counts_calls_and_stops_without_retry(bundle, tmp_path):
    calls = 0
    async def backend(*args, **kwargs):
        nonlocal calls
        calls += 1
        await asyncio.sleep(10)
    report = await run_ab(bundle, tmp_path / "timeouts", backend, timeout=.005)
    assert calls == report["model_calls"] == 2
    assert report["stop_reason"] == "two_consecutive_errors"
    rows = [json.loads(line) for line in (tmp_path / "timeouts/responses.jsonl").read_text().splitlines()]
    assert all(row["error"] == "timeout" for row in rows)


@pytest.mark.asyncio
async def test_interruption_keeps_reserved_call_and_forbids_resume(bundle, tmp_path):
    async def backend(*args, **kwargs):
        raise asyncio.CancelledError
    output = tmp_path / "interrupted"
    with pytest.raises(asyncio.CancelledError):
        await run_ab(bundle, output, backend)
    report = json.loads((output / "report.json").read_text(encoding="utf-8"))
    assert report["model_calls"] == 1 and report["completed_responses"] == 0
    assert report["stop_reason"] == "interrupted" and not report["release_gate"]["passed"]
    with pytest.raises(FileExistsError):
        await run_ab(bundle, output, backend)


@pytest.mark.asyncio
async def test_plan_removal_does_not_repair_whitespace_or_explanation(bundle, tmp_path):
    answers = iter(["1\nplan=dragonmaid-basic/parlor-sheou", " 1", "1 because it is best"])
    async def backend(*args, **kwargs):
        return next(answers)
    report = await run_ab(bundle, tmp_path / "formats", backend, call_limit=3)
    summaries = {arm: report["arms"][arm]["rounds"]["1"]["summary"] for arm in ARMS}
    assert summaries["production"]["format_valid_rate"] == 1 / 16
    assert summaries["off"]["format_valid_rate"] == summaries["hybrid"]["format_valid_rate"] == 0
    saved = [json.loads(line) for line in (tmp_path / "formats/responses.jsonl").read_text().splitlines()]
    assert saved[1]["raw_client_text"] == " 1"


@pytest.mark.asyncio
async def test_complete_run_is_exactly_96_calls_and_equal_perfect_arms_fail_improvement_gate(bundle, tmp_path):
    answers = {case["id"]: (case["grading"]["accepted_answers"] or case["legal_answers"])[0] for case in bundle.corpus["cases"]}
    prompts = {row["prompt"]: answers[row["id"]] for arm in bundle.prompts.values() for row in arm.values()}
    count = 0
    async def backend(prompt, **kwargs):
        nonlocal count
        count += 1
        return prompts[prompt]
    report = await run_ab(bundle, tmp_path / "complete", backend)
    assert count == report["model_calls"] == 96
    assert report["release_gate"]["complete"] and report["release_gate"]["all_formats_legal_contracts"]
    assert not report["release_gate"]["passed"]
    assert all(value["strategy_accepted"] == 20 for value in report["arms"].values())


def scored_rows(bundle, strategy_counts):
    counters = {(arm, number): 0 for arm in ARMS for number in (1, 2)}
    cases = {case["id"]: case for case in bundle.corpus["cases"]}
    rows = []
    for request in make_schedule(bundle):
        case = cases[request["id"]]
        accepted = case["grading"]["accepted_answers"] or case["legal_answers"]
        answer = accepted[0]
        if case["category"] == "strategy":
            key = (request["arm"], request["round"])
            counters[key] += 1
            if counters[key] > strategy_counts[request["arm"]][request["round"] - 1]:
                answer = next(value for value in case["legal_answers"] if value not in accepted)
        rows.append({**request, "raw_client_text": answer, "latency_ms": 1., "error": None})
    return rows


@pytest.mark.parametrize("counts,passed", [
    ({"production": [7, 7], "off": [8, 8], "hybrid": [10, 10]}, True),
    ({"production": [7, 7], "off": [9, 9], "hybrid": [10, 10]}, False),
    ({"production": [8, 5], "off": [7, 6], "hybrid": [7, 10]}, False),
])
def test_gate_checks_both_baselines_three_answer_margin_and_each_round(bundle, counts, passed):
    rows = scored_rows(bundle, counts)
    report = score_report(bundle, rows, rounds=2, attempted=96, planned=96, stop_reason="complete", settings={})
    assert report["release_gate"]["passed"] is passed
