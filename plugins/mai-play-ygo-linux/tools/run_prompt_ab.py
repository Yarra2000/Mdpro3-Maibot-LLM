"""Bounded three-arm evaluation of frozen, answer-blind prompts.

Default mode only validates local files. Live mode is explicit, uses one supplied
independent API configuration, never retries, and has an absolute 96-call cap.
No duel, chat, training, deployment, or production configuration is modified.
"""
from __future__ import annotations

import argparse
import asyncio
from dataclasses import dataclass
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sys
import time
import tomllib

from decision_eval import corpus_sha256, evaluate_responses, load_corpus, strict_json
from run_decision_eval import action_without_plan

ARMS = ("production", "off", "hybrid")
MAX_CALLS = 96
FATAL = frozenset(f"http_{code}" for code in (401, 402, 403, 404, 429))


@dataclass(frozen=True)
class PromptBundle:
    corpus: dict
    prompts: dict
    manifest: dict


def load_bundle(directory):
    directory = Path(directory)
    corpus = load_corpus(directory / "corpus.json")
    if len(corpus["cases"]) != 16:
        raise ValueError("bundle must contain exactly 16 cases")
    counts = {category: sum(case["category"] == category for case in corpus["cases"])
              for category in ("strategy", "contract", "observation")}
    if counts != {"strategy": 10, "contract": 2, "observation": 4}:
        raise ValueError("bundle requires 10 strategy, 2 contract and 4 observation cases")
    ids = [case["id"] for case in corpus["cases"]]
    prompts, hashes = {}, {}
    for arm in ARMS:
        path = directory / f"{arm}.jsonl"
        data = path.read_bytes()
        if len(data) > 16 * 1024 * 1024:
            raise ValueError("prompt file too large")
        rows = {}
        for line in data.decode("utf-8").splitlines():
            if not line.strip():
                continue
            row = strict_json(line)
            if not isinstance(row, dict) or set(row) != {"id", "prompt", "prompt_sha256"}:
                raise ValueError("prompt row must contain only id, prompt, prompt_sha256")
            if not isinstance(row["id"], str) or row["id"] not in ids or row["id"] in rows:
                raise ValueError("unknown or duplicate prompt case")
            if not isinstance(row["prompt"], str) or not row["prompt"].strip() or len(row["prompt"]) > 500000:
                raise ValueError("invalid prompt text")
            if hashlib.sha256(row["prompt"].encode("utf-8")).hexdigest() != row["prompt_sha256"]:
                raise ValueError("prompt hash mismatch")
            rows[row["id"]] = row
        if set(rows) != set(ids):
            raise ValueError("all three arms must contain the same 16 case IDs")
        prompts[arm] = rows
        hashes[arm] = hashlib.sha256(data).hexdigest()
    manifest = {"corpus_sha256": corpus_sha256(corpus), "prompt_file_sha256": hashes,
                "case_ids": ids, "categories": counts, "arms": list(ARMS)}
    return PromptBundle(corpus, prompts, manifest)


def make_schedule(bundle, rounds=2):
    if type(rounds) is not int or not 1 <= rounds <= 2:
        raise ValueError("rounds must be 1 or 2")
    schedule = []
    for round_index in range(rounds):
        for case_index, cid in enumerate(bundle.manifest["case_ids"]):
            offset = (case_index + round_index) % len(ARMS)
            for arm in ARMS[offset:] + ARMS[:offset]:
                schedule.append({"sequence": len(schedule) + 1, "round": round_index + 1,
                                 "arm": arm, "id": cid,
                                 "prompt_sha256": bundle.prompts[arm][cid]["prompt_sha256"]})
    if len(schedule) > MAX_CALLS:
        raise ValueError("schedule exceeds absolute 96-call cap")
    return schedule


def _save(path, value):
    path = Path(path)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def _append(path, value):
    with Path(path).open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(value, ensure_ascii=False, allow_nan=False) + "\n")
        stream.flush()
        os.fsync(stream.fileno())


def _error(exc):
    if isinstance(exc, asyncio.TimeoutError):
        return "timeout"
    if type(exc).__name__ == "DirectModelError":
        match = re.search(r"\bHTTP (401|402|403|404|429)\b", str(exc))
        if match:
            return f"http_{match[1]}"
    return "model_error"


def score_report(bundle, rows, *, rounds, attempted, planned, stop_reason, settings):
    arms = {}
    for arm in ARMS:
        scores = {}
        for number in range(1, rounds + 1):
            responses = []
            for row in rows:
                if row["arm"] == arm and row["round"] == number:
                    response = {"id": row["id"], "latency_ms": row["latency_ms"]}
                    if row["error"]:
                        response["error"] = row["error"]
                    else:
                        response["answer"] = action_without_plan(row["raw_client_text"])
                    responses.append(response)
            scores[str(number)] = evaluate_responses(bundle.corpus, responses)
        arms[arm] = {"rounds": scores,
                     "strategy_accepted": sum(score["summary"]["categories"]["strategy"]["accepted"] for score in scores.values())}
    complete = rounds == 2 and attempted == planned == MAX_CALLS and len(rows) == planned and stop_reason == "complete"
    all_valid = all(score["summary"]["missing"] == 0 and score["summary"]["legal_rate"] == 1
                    and score["summary"]["format_valid_rate"] == 1
                    and score["summary"]["categories"]["contract"]["accepted"] == 2
                    for arm in arms.values() for score in arm["rounds"].values())
    no_errors = all(row["error"] is None for row in rows)
    improvements = {arm: arms["hybrid"]["strategy_accepted"] - arms[arm]["strategy_accepted"] for arm in ("production", "off")}
    no_round_decline = all(arms["hybrid"]["rounds"][str(number)]["summary"]["categories"]["strategy"]["accepted"] >=
                          arms[arm]["rounds"][str(number)]["summary"]["categories"]["strategy"]["accepted"]
                          for number in range(1, rounds + 1) for arm in ("production", "off"))
    gate = {"criterion": "Two complete rounds/96 calls; hybrid accepts at least 3 more strategy answers out of 20 than EACH baseline; neither round declines versus either baseline; every arm has valid/legal answers and passes all contracts; no request errors.",
            "passed": complete and all_valid and no_errors and no_round_decline and all(delta >= 3 for delta in improvements.values()),
            "complete": complete, "all_formats_legal_contracts": all_valid, "no_errors": no_errors,
            "no_round_strategy_decline": no_round_decline, "strategy_gain_vs_baselines": improvements}
    return {"schema_version": 1, "mode": "live", "bundle": bundle.manifest, "rounds": rounds,
            "planned_calls": planned, "model_calls": attempted, "completed_responses": len(rows),
            "stop_reason": stop_reason, "settings": settings, "arms": arms, "release_gate": gate,
            "limitations": ["Fixed development cases, not a held-out set, a full duel, or a win-rate estimate.",
                            "Only off versus hybrid isolates retrieval; production sanity also includes earlier code differences.",
                            "Strict scoring removes standalone plan annotations only; it does not repair actions or emulate server execution.",
                            "Raw text is DirectModelClient-returned content; that client strips outer whitespace from HTTP content.",
                            "Two rotated repetitions reduce order imbalance but are not statistical proof of improvement."]}


async def run_ab(bundle, output, generate, *, rounds=2, timeout=15.6, max_tokens=256, call_limit=MAX_CALLS, model=None):
    """The injected backend sees ONLY a frozen prompt and inference limits."""
    if type(call_limit) is not int or not 1 <= call_limit <= MAX_CALLS:
        raise ValueError("call_limit must be 1..96")
    if type(max_tokens) is not int or not 1 <= max_tokens <= 256:
        raise ValueError("max_tokens must be 1..256")
    if type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("timeout must be finite and positive")
    schedule = make_schedule(bundle, rounds)
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)  # No reuse/resume means no accidental repeated paid calls.
    settings = {"model": model, "timeout_seconds": timeout, "max_tokens": max_tokens,
                "cache_enabled": False, "retry_enabled": False}
    _save(output / "manifest.json", {**bundle.manifest, "schedule": schedule, "call_limit": call_limit, "settings": settings})
    rows, attempted, failures = [], 0, 0
    stop = "complete"
    for request in schedule:
        if attempted >= call_limit:
            stop = "call_limit"
            break
        attempted += 1
        _append(output / "checkpoint.jsonl", {"event": "request_started", **request})
        raw, error = None, None
        started = time.perf_counter()
        try:
            raw = await asyncio.wait_for(generate(bundle.prompts[request["arm"]][request["id"]]["prompt"],
                                                 max_tokens=max_tokens, timeout=timeout), timeout=timeout)
            if not isinstance(raw, str) or not raw.strip():
                raw, error = None, "empty_response"
        except asyncio.CancelledError:
            _append(output / "checkpoint.jsonl", {"event": "request_cancelled", **request})
            _save(output / "report.json", score_report(bundle, rows, rounds=rounds, attempted=attempted,
                  planned=len(schedule), stop_reason="interrupted", settings=settings))
            raise
        except Exception as exc:
            raw, error = None, _error(exc)
        row = {**request, "raw_client_text": raw, "error": error, "latency_ms": (time.perf_counter() - started) * 1000}
        rows.append(row)
        _append(output / "responses.jsonl", row)
        _append(output / "checkpoint.jsonl", {"event": "request_completed", **row})
        failures = failures + 1 if error else 0
        if error in FATAL:
            stop = error
        elif failures >= 2:
            stop = "two_consecutive_errors"
        _save(output / "report.json", score_report(bundle, rows, rounds=rounds, attempted=attempted,
              planned=len(schedule), stop_reason=stop if stop != "complete" else "in_progress", settings=settings))
        if stop != "complete":
            break
    report = score_report(bundle, rows, rounds=rounds, attempted=attempted, planned=len(schedule), stop_reason=stop, settings=settings)
    _save(output / "report.json", report)
    return report


async def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--mode", choices=("validate", "live"), default="validate")
    parser.add_argument("--plugin-root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--config", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--rounds", type=int, choices=(1, 2), default=2)
    args = parser.parse_args(argv)
    bundle = load_bundle(args.bundle)
    schedule = make_schedule(bundle, args.rounds)
    if args.mode == "validate":
        print(json.dumps({"mode": "validate", **bundle.manifest, "planned_calls": len(schedule), "model_calls": 0}, ensure_ascii=False))
        return 0
    if args.config is None or args.output is None:
        parser.error("live requires --config and --output")
    if args.output.exists():
        parser.error("output already exists; resuming or repeating a run is forbidden")
    try:
        config = tomllib.loads(args.config.read_text(encoding="utf-8"))
        llm, duel = config.get("llm", {}), config.get("duel", {})
        if llm.get("decision_api_enabled") is not True:
            raise ValueError
        timeout = max(float(llm.get("decision_timeout_ms", 16000)) / 1000 - .4, .5)
        tokens = min(256, max(1, int(duel.get("brain_max_tokens", 256))))
        if not math.isfinite(timeout):
            raise ValueError
    except Exception:
        raise RuntimeError("Invalid independent-model configuration; values suppressed") from None
    sys.path.insert(0, str(args.plugin_root.resolve()))
    from duel.direct_model import DirectModelClient, DirectModelSettings
    try:
        client = DirectModelClient(DirectModelSettings(llm.get("decision_api_base_url", ""), llm.get("decision_api_key", ""),
                                   llm.get("decision_api_model", ""), llm.get("decision_api_extra_body", "{}")))
    except Exception:
        raise RuntimeError("Cannot initialize independent model; details suppressed") from None
    async def generate(prompt, *, max_tokens, timeout):
        result = await client.generate(prompt, max_tokens=max_tokens, timeout=timeout)
        return result.get("response")
    try:
        report = await run_ab(bundle, args.output, generate, rounds=args.rounds, timeout=timeout, max_tokens=tokens,
                              model=llm.get("decision_api_model"))
        print(json.dumps({"model_calls": report["model_calls"], "stop_reason": report["stop_reason"],
                          "release_gate": report["release_gate"]}, ensure_ascii=False))
    finally:
        await client.close()
    return 0 if report["stop_reason"] == "complete" else 2


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
