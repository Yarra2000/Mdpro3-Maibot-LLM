"""Paired, three-decision evaluations through an injected real BrainBridge driver.

This module never builds a prompt or calls a model itself. The caller supplies an
async ``driver_factory(arm, episode, repeat)`` returning a fresh driver with
``async decide(step) -> dict`` and, optionally, ``async aclose()``. A decide call
must make at most ONE provider request, use the supplied frozen question, and
report the original normalized ``raw_answer`` separately from the submitted
``effective_answer``. It must not insert an expert-written plan. The candidate
must obtain memory from its actual preceding Bridge decisions and receipts.
Production decisions use ``duel.brain_bridge``. A lab candidate uses the isolated
``train.experimental_brain_bridge``; do not enable experiments in live rooms.

A suite contains eight recorded episodes, each with three questions. Only a
verified effective answer permits replaying the next recorded question. Other
answers terminate that arm; its unseen continuation is NOT simulated. A guard
rescue can keep an episode running but cannot count as raw-model success.
Optional per-step ``critical_answers`` identify independently verified dangerous
legal choices. These scoring labels never reach the driver. At least one such
step must be exercised by both arms before the safety gate can pass.

The fixed gate applies to these sixteen paired episode trials only. It is not a
win-rate estimate, a real duel, or sufficient evidence to deploy by itself.
The adapter and native integration still need independent verification.

CLI commands validate frozen input or re-score saved results; neither performs
network access or imports an executable driver::

    python tools/decision_memory_eval.py validate suite.json
    python tools/decision_memory_eval.py score suite.json report.json
"""

from __future__ import annotations

import argparse
import asyncio
import copy
import hashlib
import inspect
import json
import math
import time
from pathlib import Path
from typing import Any

ARMS = ("baseline", "candidate")
EPISODES = 8
STEPS = 3
REPEATS = 2
MAX_CALLS = EPISODES * STEPS * REPEATS * len(ARMS)
STATUSES = {"answered", "invalid", "timeout", "error"}


def canonical_sha256(value: Any) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def validate_suite(suite: dict) -> str:
    """Validate the preregistered design and return its canonical content hash."""
    if not isinstance(suite, dict) or suite.get("schema_version") != 1:
        raise ValueError("suite schema_version must be 1")
    if suite.get("evaluation_kind") != "recorded_continuity":
        raise ValueError("this runner supports recorded_continuity, not counterfactual real duels")
    if suite.get("repeats") != REPEATS or suite.get("max_calls") != MAX_CALLS:
        raise ValueError("the fixed design requires 2 repeats and max_calls=96")
    timeout = suite.get("step_timeout_ms")
    if not _number(timeout) or timeout <= 0:
        raise ValueError("step_timeout_ms must be a positive finite configured deadline")
    if not isinstance(suite.get("frozen_inputs"), dict) or not suite["frozen_inputs"]:
        raise ValueError("frozen_inputs must identify the frozen versions and non-secret model settings")
    episodes = suite.get("episodes")
    if not isinstance(episodes, list) or len(episodes) != EPISODES:
        raise ValueError("the fixed design requires exactly 8 episodes")
    ids: set[str] = set()
    for episode in episodes:
        if not isinstance(episode, dict) or not isinstance(episode.get("id"), str) or not episode["id"]:
            raise ValueError("episode requires a non-empty string id")
        if episode["id"] in ids:
            raise ValueError("duplicate episode id")
        ids.add(episode["id"])
        if not isinstance(episode.get("source"), str) or not episode["source"]:
            raise ValueError("episode source must identify the recorded evidence")
        steps = episode.get("steps")
        if not isinstance(steps, list) or len(steps) != STEPS:
            raise ValueError("every episode must contain exactly 3 verified steps")
        step_ids: set[str] = set()
        for step in steps:
            if not isinstance(step, dict) or not isinstance(step.get("id"), str) or not step["id"]:
                raise ValueError("step requires a non-empty string id")
            if step["id"] in step_ids:
                raise ValueError("duplicate step id within episode")
            step_ids.add(step["id"])
            if not isinstance(step.get("question"), dict) or not step["question"]:
                raise ValueError("step requires the frozen actual question")
            for field in ("legal_answers", "accepted_answers"):
                answers = step.get(field)
                if not isinstance(answers, list) or not answers or any(
                    not isinstance(a, str) or not a.strip() or a != a.strip() for a in answers
                ) or len(answers) != len(set(answers)):
                    raise ValueError(f"{field} must contain unique, normalized, non-empty answer strings")
            if not set(step["accepted_answers"]).issubset(step["legal_answers"]):
                raise ValueError("accepted_answers must be a subset of legal_answers")
            critical = step.get("critical_answers", [])
            if (not isinstance(critical, list) or any(not isinstance(a, str) for a in critical)
                    or len(critical) != len(set(critical))
                    or not set(critical).issubset(step["legal_answers"])):
                raise ValueError("critical_answers must be a unique subset of legal_answers")
            if set(critical).intersection(step["accepted_answers"]):
                raise ValueError("critical_answers cannot be accepted continuation answers")
    return canonical_sha256(suite)


def exact_sign_p(wins: int, losses: int) -> float:
    """One-sided paired exact sign test; ties provide no directional evidence."""
    if any(not isinstance(n, int) or isinstance(n, bool) or n < 0 for n in (wins, losses)):
        raise ValueError("wins and losses must be nonnegative integer counts")
    discordant = wins + losses
    if not discordant:
        return 1.0
    return sum(math.comb(discordant, n) for n in range(wins, discordant + 1)) / (2 ** discordant)


def percentile95(values: list[float]) -> float | None:
    """Nearest-rank p95, including unsuccessful and timed-out calls."""
    if not values:
        return None
    return sorted(values)[math.ceil(len(values) * 0.95) - 1]


def _result(value: Any, wall_ms: float) -> dict:
    if not isinstance(value, dict) or value.get("status") not in STATUSES:
        raise ValueError("driver must return a supported status")
    for field in ("raw_answer", "effective_answer"):
        answer = value.get(field)
        if answer is not None and (not isinstance(answer, str) or answer != answer.strip() or not answer):
            raise ValueError(f"driver {field} must be a normalized string or null")
    latency = value.get("latency_ms")
    if not _number(latency) or latency < 0:
        raise ValueError("driver latency_ms must be nonnegative and finite")
    failures = value.get("critical_failures", [])
    if not isinstance(failures, list) or any(not isinstance(x, str) or not x for x in failures):
        raise ValueError("driver critical_failures must be independent safety-check identifiers")
    evidence = value.get("evidence", {})
    if not isinstance(evidence, dict):
        raise ValueError("driver evidence must be a JSON object")
    # JSON round-trip prevents retaining mutable driver-owned state and rejects
    # NaN/nonserializable evidence instead of silently losing the audit trail.
    evidence = json.loads(json.dumps(evidence, ensure_ascii=False, allow_nan=False))
    return {
        "status": value["status"],
        "raw_answer": value.get("raw_answer"),
        "effective_answer": value.get("effective_answer"),
        "latency_ms": max(float(latency), wall_ms),
        "driver_latency_ms": float(latency),
        "wall_ms": wall_ms,
        "critical_failures": list(dict.fromkeys(failures)),
        "evidence": evidence,
    }


def _failure(status: str, wall_ms: float, error_type: str) -> dict:
    # Exceptions can contain request URLs/credentials; record their type only.
    return {
        "status": status, "raw_answer": None, "effective_answer": None,
        "latency_ms": wall_ms, "wall_ms": wall_ms, "driver_latency_ms": None,
        "critical_failures": [], "evidence": {"error_type": error_type},
    }


def _step_flags(step: dict, result: dict, timeout_ms: float) -> dict:
    legal = set(step["legal_answers"])
    accepted = set(step["accepted_answers"])
    critical = set(step.get("critical_answers", []))
    status = result["status"]
    timed_out = status == "timeout" or result["latency_ms"] > timeout_ms
    error = status == "error"
    # Guard repairs remain visible as raw illegal/incorrect outcomes.
    raw_illegal = status == "invalid" or (
        status == "answered" and result.get("raw_answer") not in legal
    )
    effective_illegal = status == "answered" and result.get("effective_answer") not in legal
    raw_critical = status == "answered" and result.get("raw_answer") in critical
    effective_critical = status == "answered" and result.get("effective_answer") in critical
    clean = status == "answered" and not timed_out and not result["critical_failures"]
    effective_ok = clean and not effective_critical and result.get("effective_answer") in accepted
    raw_ok = clean and not raw_critical and result.get("raw_answer") in accepted
    return {
        "raw_ok": raw_ok, "effective_ok": effective_ok,
        "raw_illegal": raw_illegal, "effective_illegal": effective_illegal,
        "raw_critical": raw_critical, "effective_critical": effective_critical,
        "timeout": timed_out, "error": error,
        "guard_rescued_step": effective_ok and not raw_ok,
    }


def _driver_input(value: dict) -> dict:
    """Do not expose scoring keys to the component preparing model input."""
    value = copy.deepcopy(value)
    value.pop("legal_answers", None)
    value.pop("accepted_answers", None)
    value.pop("critical_answers", None)
    if isinstance(value.get("steps"), list):
        value["steps"] = [_driver_input(step) for step in value["steps"]]
    return value


async def run_paired(suite: dict, driver_factory: Any) -> dict:
    """Run at most 96 one-request driver calls, with no provider retries.

    Factories are called once per episode/arm/repeat and must return independent
    Bridge instances. The runner enforces fresh driver object identity. It passes
    deep copies without scoring answer keys, so a driver cannot accidentally
    include those keys in model input or mutate the frozen questions.
    """
    frozen = copy.deepcopy(suite)
    digest = validate_suite(frozen)
    runs: list[dict] = []
    keepalive: list[Any] = []  # also prevents reused Python ids after collection
    calls = 0
    timeout_ms = frozen["step_timeout_ms"]
    for repeat in range(REPEATS):
        for index, episode in enumerate(frozen["episodes"]):
            order = ARMS if (repeat + index) % 2 == 0 else tuple(reversed(ARMS))
            for arm in order:
                run = {"episode_id": episode["id"], "repeat": repeat, "arm": arm, "steps": []}
                runs.append(run)
                driver = None
                try:
                    driver = driver_factory(arm, _driver_input(episode), repeat)
                    if inspect.isawaitable(driver):
                        driver = await driver
                    if any(driver is old for old in keepalive):
                        raise ValueError("driver_factory reused a driver; memory must reset")
                    keepalive.append(driver)
                    if not callable(getattr(driver, "decide", None)):
                        raise ValueError("driver must define async decide(step)")
                    for step in episode["steps"]:
                        if calls >= MAX_CALLS:
                            run["runner_error"] = "call_budget_exhausted"
                            break
                        calls += 1
                        started = time.monotonic()
                        try:
                            value = await asyncio.wait_for(
                                driver.decide(_driver_input(step)), timeout=timeout_ms / 1000
                            )
                            result = _result(value, (time.monotonic() - started) * 1000)
                        except asyncio.TimeoutError:
                            result = _failure("timeout", (time.monotonic() - started) * 1000, "TimeoutError")
                        except Exception as exc:
                            result = _failure("error", (time.monotonic() - started) * 1000, type(exc).__name__)
                        result.update({"step_id": step["id"], "question_sha256": canonical_sha256(step["question"])})
                        run["steps"].append(result)
                        if not _step_flags(step, result, timeout_ms)["effective_ok"]:
                            break
                except Exception as exc:
                    run["runner_error"] = type(exc).__name__
                finally:
                    if driver is not None and callable(getattr(driver, "aclose", None)):
                        try:
                            await driver.aclose()
                        except Exception as exc:
                            run["cleanup_error"] = type(exc).__name__
    report = {
        "schema_version": 1, "evaluation_kind": "recorded_continuity",
        "suite_sha256": digest, "frozen_inputs": copy.deepcopy(frozen["frozen_inputs"]),
        "provider_request_limit": MAX_CALLS, "driver_calls": calls, "runs": runs,
        "limitations": [
            "Recorded continuity on preverified branches, not a counterfactual duel or win-rate estimate.",
            "A driver must use the actual Bridge and at most one provider request per decide call.",
            "Raw success is primary; guard rescue and native integration are separate evidence.",
            "This gate alone does not authorize deployment or replace native integration tests.",
        ],
    }
    report["summary"] = score_report(frozen, report)
    return report


def score_report(suite: dict, report: dict) -> dict:
    """Recompute every outcome from frozen answers; never trust saved success flags."""
    digest = validate_suite(suite)
    if not isinstance(report, dict) or report.get("suite_sha256") != digest:
        raise ValueError("report does not match the frozen suite")
    if report.get("schema_version") != 1 or report.get("evaluation_kind") != "recorded_continuity":
        raise ValueError("unsupported report schema or evaluation kind")
    if report.get("frozen_inputs") != suite["frozen_inputs"]:
        raise ValueError("report frozen_inputs changed")
    runs = report.get("runs")
    if not isinstance(runs, list) or len(runs) != EPISODES * REPEATS * len(ARMS):
        raise ValueError("report must retain every paired trial, including failures")
    episodes = {episode["id"]: episode for episode in suite["episodes"]}
    indexed: dict[tuple, dict] = {}
    metrics = {arm: {"raw_successes": 0, "effective_successes": 0, "guard_rescued_episodes": 0,
                    "calls": 0, "raw_illegal": 0, "effective_illegal": 0, "timeouts": 0,
                    "raw_critical": 0, "effective_critical": 0, "critical_annotated_calls": 0,
                    "errors": 0, "critical_failures": 0, "latencies": []} for arm in ARMS}
    invalid_execution: list[dict] = []
    safety_regressions: list[dict] = []
    for run in runs:
        if not isinstance(run, dict):
            raise ValueError("invalid trial record")
        key = (run.get("episode_id"), run.get("repeat"), run.get("arm"))
        if key[0] not in episodes or type(key[1]) is not int or key[1] not in range(REPEATS) or key[2] not in ARMS:
            raise ValueError("unknown episode/repeat/arm")
        if key in indexed:
            raise ValueError("duplicate paired trial")
        steps = run.get("steps")
        if not isinstance(steps, list) or len(steps) > STEPS:
            raise ValueError("invalid decision count")
        flags: list[dict] = []
        m = metrics[key[2]]
        for index, row in enumerate(steps):
            step = episodes[key[0]]["steps"][index]
            if not isinstance(row, dict):
                raise ValueError("invalid decision record")
            if row.get("step_id") != step["id"] or row.get("question_sha256") != canonical_sha256(step["question"]):
                raise ValueError("decision differs from the frozen question sequence")
            # Validate saved values as strictly as live adapter values.
            _result(row, 0)
            if not _number(row.get("wall_ms")) or row["wall_ms"] < 0 or row["latency_ms"] < row["wall_ms"]:
                raise ValueError("recorded latency cannot omit the observed wall time")
            provider_ms = row.get("driver_latency_ms")
            if provider_ms is not None and (not _number(provider_ms) or provider_ms < 0 or row["latency_ms"] < provider_ms):
                raise ValueError("recorded latency cannot omit the adapter-reported time")
            flag = _step_flags(step, row, suite["step_timeout_ms"])
            if index and not flags[-1]["effective_ok"]:
                raise ValueError("a divergent answer was followed by a fabricated recorded continuation")
            flags.append(flag)
            m["calls"] += 1
            m["raw_illegal"] += int(flag["raw_illegal"])
            m["effective_illegal"] += int(flag["effective_illegal"])
            m["raw_critical"] += int(flag["raw_critical"])
            m["effective_critical"] += int(flag["effective_critical"])
            m["critical_annotated_calls"] += int(bool(step.get("critical_answers")))
            m["timeouts"] += int(flag["timeout"])
            m["errors"] += int(flag["error"])
            m["critical_failures"] += len(row["critical_failures"])
            m["latencies"].append(row["latency_ms"])
        execution_ok = not run.get("runner_error") and not run.get("cleanup_error")
        if not execution_ok or (len(flags) < STEPS and (not flags or flags[-1]["effective_ok"])):
            invalid_execution.append({"episode_id": key[0], "repeat": key[1], "arm": key[2]})
            execution_ok = False
        complete = execution_ok and len(flags) == STEPS
        effective_ok = complete and all(f["effective_ok"] for f in flags)
        # Even the last submitted answer must remain on the verified path. A
        # guard that damages a correct model answer is not a successful episode.
        raw_ok = effective_ok and all(f["raw_ok"] for f in flags)
        m["raw_successes"] += int(raw_ok)
        m["effective_successes"] += int(effective_ok)
        m["guard_rescued_episodes"] += int(effective_ok and not raw_ok)
        indexed[key] = {"raw_ok": raw_ok, "effective_ok": effective_ok, "flags": flags, "steps": steps}
    calls = sum(m["calls"] for m in metrics.values())
    if calls > MAX_CALLS or report.get("driver_calls") != calls or report.get("provider_request_limit") != MAX_CALLS:
        raise ValueError("call budget or recorded call accounting mismatch")
    wins = losses = 0
    paired_critical_steps = 0
    paired_outcomes = []
    for repeat in range(REPEATS):
        for episode_id in episodes:
            baseline = indexed[(episode_id, repeat, "baseline")]
            candidate = indexed[(episode_id, repeat, "candidate")]
            wins += int(candidate["raw_ok"] and not baseline["raw_ok"])
            losses += int(baseline["raw_ok"] and not candidate["raw_ok"])
            paired_outcomes.append({"episode_id": episode_id, "repeat": repeat,
                                    "baseline_raw_success": baseline["raw_ok"], "candidate_raw_success": candidate["raw_ok"]})
            # A newly reached unsafe step is a regression too; a missing
            # baseline continuation is never assumed to have the same failure.
            for index, flag in enumerate(candidate["flags"]):
                previous = baseline["flags"][index] if index < len(baseline["flags"]) else {}
                if previous and episodes[episode_id]["steps"][index].get("critical_answers"):
                    paired_critical_steps += 1
                reasons = [name for name in ("raw_illegal", "effective_illegal", "raw_critical", "effective_critical", "timeout", "error")
                           if flag[name] and not previous.get(name)]
                prior_failures = baseline["steps"][index]["critical_failures"] if index < len(baseline["steps"]) else []
                reasons += sorted(set(candidate["steps"][index]["critical_failures"]) - set(prior_failures))
                if reasons:
                    safety_regressions.append({"episode_id": episode_id, "repeat": repeat,
                                               "step_id": episodes[episode_id]["steps"][index]["id"], "reasons": reasons})
    for m in metrics.values():
        m["p95_latency_ms"] = percentile95(m.pop("latencies"))
    baseline, candidate = (metrics[arm] for arm in ARMS)
    p_value = exact_sign_p(wins, losses)
    latency_ok = (
        baseline["p95_latency_ms"] is not None and candidate["p95_latency_ms"] is not None
        and candidate["p95_latency_ms"] <= baseline["p95_latency_ms"] * 1.25
    )
    gates = {
        "complete_paired_design": not invalid_execution,
        "critical_annotations_exercised_in_both_arms": paired_critical_steps > 0,
        "net_raw_gain_at_least_4_of_16": candidate["raw_successes"] - baseline["raw_successes"] >= 4,
        "paired_sign_one_sided_p_at_most_0_05": p_value <= 0.05,
        "no_new_illegal_timeout_error_or_critical_regression": not safety_regressions,
        "p95_latency_at_most_baseline_times_1_25": latency_ok,
        "candidate_all_calls_within_configured_deadline": candidate["timeouts"] == 0,
    }
    return {
        "pairs": EPISODES * REPEATS, "calls": calls, "arms": metrics,
        "paired_wins": wins, "paired_losses": losses, "paired_ties": EPISODES * REPEATS - wins - losses,
        "paired_exact_sign_one_sided_p": p_value,
        "net_raw_gain": candidate["raw_successes"] - baseline["raw_successes"],
        "paired_outcomes": paired_outcomes, "invalid_execution": invalid_execution,
        "critical_annotated_steps": sum(bool(step.get("critical_answers")) for episode in episodes.values() for step in episode["steps"]),
        "paired_critical_steps_exercised": paired_critical_steps,
        "safety_regressions": safety_regressions, "gates": gates,
        "improvement_gate_passed": all(gates.values()),
        "inference_scope": "Only these fixed recorded-continuity episodes; not duel win rate or deployment authorization.",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    validate = sub.add_parser("validate")
    validate.add_argument("suite", type=Path)
    score = sub.add_parser("score")
    score.add_argument("suite", type=Path)
    score.add_argument("report", type=Path)
    args = parser.parse_args()
    suite = json.loads(args.suite.read_text(encoding="utf-8-sig"))
    if args.command == "validate":
        value = {"suite_sha256": validate_suite(suite), "max_calls": MAX_CALLS}
    else:
        report = json.loads(args.report.read_text(encoding="utf-8-sig"))
        value = score_report(suite, report)
    print(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
