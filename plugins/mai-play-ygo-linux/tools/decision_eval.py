"""Offline, answer-blind decision cases and strict scoring. Never contacts a model.

The corpus contains evaluator labels; only ``export_cases`` output may be sent to
the model. Strategy labels describe the stated task, not a solved YGO position.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import math
from pathlib import Path
import re
import statistics
from typing import Any

DEFAULT_CORPUS = Path(__file__).resolve().parents[1] / "knowledge/evaluation/dragonmaid-v1.json"
ANSWER = re.compile(r"(?:0|[1-9][0-9]*)\Z")
IDENTIFIER = re.compile(r"[a-z][a-z0-9-]{1,99}\Z")
SHA256 = re.compile(r"[0-9a-f]{64}\Z")
QUESTION_KEYS = frozenset("id kind stage option action_card min max cancelable hint tribute selection_source_status selection_source_card selection_source_player selection_source_location selection_source_description selection_source_chain_index turn phase my_phase chain_depth first_player my_lp grave_mine banish_mine hand mine my_spell opp_lp grave_theirs banish_theirs theirs their_spell chain state card card_name effect_player effect_location effect_sequence effect_description position_card_id timing forced".split())
KINDS = frozenset("idle_action battle_action select_card select_effectyn select_position select_place select_turn_order chain_action".split())


def _object(pairs: list[tuple[str, Any]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _constant(value: str) -> None:
    raise ValueError(f"non-finite JSON value: {value}")


def strict_json(text: str) -> Any:
    return json.loads(text, object_pairs_hook=_object, parse_constant=_constant)


def _keys(value: Any, expected: set[str], path: str) -> None:
    if not isinstance(value, dict) or set(value) != expected:
        raise ValueError(f"{path}: expected keys {sorted(expected)}")


def _text(value: Any, path: str, maximum: int = 10000) -> None:
    if not isinstance(value, str) or not value or len(value) > maximum:
        raise ValueError(f"{path}: expected nonempty text, at most {maximum} chars")


def _strings(values: Any, path: str, *, empty: bool = False) -> None:
    if not isinstance(values, list) or (not empty and not values):
        raise ValueError(f"{path}: expected {'possibly empty ' if empty else ''}list")
    for value in values:
        _text(value, path)
    if len(set(values)) != len(values):
        raise ValueError(f"{path}: duplicate values")


def _check_visible_cards(value: Any, path: str) -> None:
    """Defend against accidentally importing omniscient replay identities."""
    if isinstance(value, list):
        for item in value:
            _check_visible_cards(item, path)
    elif isinstance(value, dict):
        if value.get("known") is False:
            if value.get("code") not in (None, 0) or value.get("name") not in (None, ""):
                raise ValueError(f"{path}: hidden card contains identity")
            for field in ("attack", "defense", "level", "rank", "link", "lscale", "rscale"):
                if value.get(field) is not None:
                    raise ValueError(f"{path}: hidden card contains {field}")
        for item in value.values():
            _check_visible_cards(item, path)


def legal_answers(question: dict[str, str]) -> list[str]:
    """Version 1 deliberately supports only single-index decision questions."""
    if question.get("kind") not in KINDS:
        raise ValueError("unsupported question kind")
    if question.get("kind") == "select_card" and (question.get("min"), question.get("max")) != ("1", "1"):
        raise ValueError("v1 supports select_card min=max=1 only")
    result = []
    forced = []
    for option in question.get("option", "").splitlines():
        index, separator, description = option.partition(";")
        if not separator or not description or not ANSWER.fullmatch(index) or index == "0":
            raise ValueError("invalid option row")
        if index in result:
            raise ValueError("duplicate option index")
        result.append(index)
        if "forced=1" in description.split(";"):
            forced.append(index)
    if not result:
        raise ValueError("empty legal menu")
    if result != [str(index) for index in range(1, len(result) + 1)]:
        raise ValueError("option indices must be consecutive and one-based")
    if question.get("kind") == "chain_action" and question.get("cancelable") == "0":
        if not forced:
            raise ValueError("noncancelable chain menu has no forced option")
        result = forced
    if question.get("kind") in {"chain_action", "select_card"} and question.get("cancelable") == "1":
        result.insert(0, "0")
    return result


def candidate_card_ids(question: dict[str, str]) -> set[int]:
    """Only IDs exposed by the request, never private decks or inferred cards."""
    result = set()
    for field in ("card", "position_card_id", "selection_source_card"):
        code = question.get(field, "")
        if code.isdigit() and int(code) > 0:
            result.add(int(code))
    rows = question.get("action_card", "").splitlines()
    if question.get("kind") in {"select_card", "chain_action"}:
        rows += question.get("option", "").splitlines()
    for row in rows:
        parts = row.split(";")
        if len(parts) >= 2 and parts[1].isdigit() and int(parts[1]) > 0:
            result.add(int(parts[1]))
    if question.get("kind") == "battle_action":
        state = strict_json(question["state"])
        for player in state.get("players", []):
            if player.get("side") == 0:
                for card in player.get("zones", {}).get("monster", []):
                    if card.get("known") and isinstance(card.get("code"), int) and card["code"] > 0:
                        result.add(card["code"])
    return result


def card_text_ids(card_texts: list[str]) -> set[int]:
    result = set()
    for text in card_texts:
        match = re.match(r"^.+ \[([1-9][0-9]*)\]｜", text)
        if match:
            result.add(int(match.group(1)))
    return result


def validate_corpus(corpus: dict) -> dict:
    _keys(corpus, {"schema_version", "id", "description", "sources", "cases"}, "corpus")
    if type(corpus["schema_version"]) is not int or corpus["schema_version"] != 1:
        raise ValueError("unsupported corpus schema")
    if not isinstance(corpus["id"], str) or not IDENTIFIER.fullmatch(corpus["id"]):
        raise ValueError("invalid corpus id")
    _text(corpus["description"], "description")
    sources = corpus["sources"]
    if not isinstance(sources, list) or not sources:
        raise ValueError("sources must be nonempty")
    source_ids = set()
    for source in sources:
        _keys(source, {"id", "artifact", "sha256", "description"}, "source")
        if not isinstance(source["id"], str) or not IDENTIFIER.fullmatch(source["id"]) or source["id"] in source_ids:
            raise ValueError("invalid/duplicate source id")
        source_ids.add(source["id"])
        _text(source["artifact"], "source artifact", 250)
        if "/" in source["artifact"] or "\\" in source["artifact"] or ":" in source["artifact"]:
            raise ValueError("source artifact must be a basename, not a private path")
        if not isinstance(source["sha256"], str) or not SHA256.fullmatch(source["sha256"]):
            raise ValueError("invalid source sha256")
        _text(source["description"], "source description")
    cases = corpus["cases"]
    if not isinstance(cases, list) or not cases:
        raise ValueError("cases must be nonempty")
    seen = set()
    counts = {"contract": 0, "strategy": 0, "observation": 0}
    for case in cases:
        _keys(case, {"id", "title", "category", "origin", "source", "source_ordinal", "question", "context", "card_texts", "legal_answers", "grading"}, "case")
        cid = case["id"]
        if not isinstance(cid, str) or not IDENTIFIER.fullmatch(cid) or cid in seen:
            raise ValueError("invalid/duplicate case id")
        seen.add(cid)
        _text(case["title"], cid + " title", 250)
        if case["category"] not in counts or case["origin"] not in {"recorded", "synthetic"}:
            raise ValueError(f"{cid}: invalid category/origin")
        counts[case["category"]] += 1
        if case["source"] not in source_ids or type(case["source_ordinal"]) is not int or case["source_ordinal"] <= 0:
            raise ValueError(f"{cid}: invalid evidence reference")
        _strings(case["context"], cid + " context", empty=True)
        _strings(case["card_texts"], cid + " card_texts", empty=True)
        question = case["question"]
        if not isinstance(question, dict) or set(question) - QUESTION_KEYS:
            raise ValueError(f"{cid}: unexpected question fields")
        for key, value in question.items():
            if not isinstance(value, str) or len(value) > 100000:
                raise ValueError(f"{cid}: question {key} must be text of at most 100000 chars")
        if "state" not in question:
            raise ValueError(f"{cid}: missing visible state")
        state = strict_json(question["state"])
        if not isinstance(state, dict) or state.get("version") != 1 or not isinstance(state.get("players"), list) or len(state["players"]) != 2:
            raise ValueError(f"{cid}: invalid visible state")
        _check_visible_cards(state, cid)
        if {player.get("side") for player in state["players"] if isinstance(player, dict)} != {0, 1}:
            raise ValueError(f"{cid}: expected exactly both player sides")
        for player in state["players"]:
            if not isinstance(player, dict) or player.get("side") not in {0, 1}:
                raise ValueError(f"{cid}: invalid player")
            zones = player.get("zones")
            if not isinstance(zones, dict) or "deck" in zones or "extra" in zones:
                raise ValueError(f"{cid}: private deck/extra identities must not be included")
            if player["side"] == 1 and zones.get("hand"):
                raise ValueError(f"{cid}: opponent hand must be count-only in this corpus")
        if case["legal_answers"] != legal_answers(question):
            raise ValueError(f"{cid}: legal_answers differs from actual menu")
        missing_text = candidate_card_ids(question) - card_text_ids(case["card_texts"])
        if missing_text:
            raise ValueError(f"{cid}: missing public candidate/source card text: {sorted(missing_text)}")
        grading = case["grading"]
        _keys(grading, {"accepted_answers", "forbidden_answers", "criterion", "rationale"}, cid + " grading")
        for field in ("accepted_answers", "forbidden_answers"):
            _strings(grading[field], cid + " " + field, empty=True)
            if set(grading[field]) - set(case["legal_answers"]):
                raise ValueError(f"{cid}: grading contains illegal answer")
        if set(grading["accepted_answers"]) & set(grading["forbidden_answers"]):
            raise ValueError(f"{cid}: contradictory grading")
        if case["category"] == "observation":
            if grading["accepted_answers"] or grading["forbidden_answers"]:
                raise ValueError(f"{cid}: observations must not label strategy correctness")
        elif not grading["accepted_answers"]:
            raise ValueError(f"{cid}: scored cases need accepted answers")
        if case["category"] == "contract" and set(grading["accepted_answers"]) != set(case["legal_answers"]):
            raise ValueError(f"{cid}: contract cases score legality only")
        for field in ("criterion", "rationale"):
            _text(grading[field], cid + " " + field)
    return {"case_count": len(cases), "categories": counts, "corpus_sha256": corpus_sha256(corpus)}


def corpus_sha256(corpus: dict) -> str:
    """Semantic hash is stable across line endings and JSON whitespace."""
    payload = json.dumps(corpus, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def load_corpus(path: str | Path = DEFAULT_CORPUS) -> dict:
    corpus = strict_json(Path(path).read_text(encoding="utf-8"))
    validate_corpus(corpus)
    return corpus


def export_cases(corpus: dict) -> list[dict]:
    """The allowlist is intentional: title and grading may reveal an answer."""
    validate_corpus(corpus)
    fields = ("id", "category", "origin", "source", "source_ordinal", "question", "context", "card_texts", "legal_answers")
    return [{field: copy.deepcopy(case[field]) for field in fields} for case in corpus["cases"]]


def read_responses(path: str | Path) -> list[dict]:
    result = []
    for number, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        if line.strip():
            try:
                result.append(strict_json(line))
            except (ValueError, TypeError) as error:
                raise ValueError(f"response line {number}: {error}") from error
    return result


def _latencies(values: list[float]) -> dict:
    if not values:
        return {"count": 0, "mean_ms": None, "p50_ms": None, "p95_ms": None, "max_ms": None}
    ordered = sorted(values)
    return {"count": len(values), "mean_ms": statistics.mean(values), "p50_ms": statistics.median(values), "p95_ms": ordered[math.ceil(0.95 * len(values)) - 1], "max_ms": max(values)}


def evaluate_responses(corpus: dict, responses: list[dict]) -> dict:
    validate_corpus(corpus)
    valid_ids = {case["id"] for case in corpus["cases"]}
    by_id = {}
    for row in responses:
        if not isinstance(row, dict) or not {"id", "latency_ms"} <= row.keys() or set(row) - {"id", "answer", "latency_ms", "error"}:
            raise ValueError("response requires id, latency_ms and answer or error only")
        cid = row["id"]
        if not isinstance(cid, str) or cid not in valid_ids or cid in by_id:
            raise ValueError("unknown or duplicate response id")
        latency = row["latency_ms"]
        if type(latency) not in (int, float) or not math.isfinite(latency) or latency < 0:
            raise ValueError(f"{cid}: invalid latency_ms")
        if "error" in row:
            _text(row["error"], cid + " error")
        if "answer" not in row and "error" not in row:
            raise ValueError(f"{cid}: missing answer/error")
        by_id[cid] = row
    results = []
    for case in corpus["cases"]:
        cid = case["id"]
        row = by_id.get(cid)
        answer = row.get("answer") if row else None
        format_ok = isinstance(answer, str) and ANSWER.fullmatch(answer) is not None
        legal = bool(format_ok and answer in case["legal_answers"])
        if row is None:
            status = "missing"
        elif "error" in row:
            status = "error"
            format_ok = legal = False
        elif not format_ok:
            status = "invalid_format"
        elif not legal:
            status = "illegal"
        elif case["category"] == "observation":
            status = "observed"
        elif answer in case["grading"]["accepted_answers"]:
            status = "accepted"
        elif answer in case["grading"]["forbidden_answers"]:
            status = "forbidden"
        else:
            status = "unresolved"
        results.append({"id": cid, "category": case["category"], "status": status, "answer": answer, "format_valid": bool(format_ok), "legal": legal, "latency_ms": row["latency_ms"] if row else None, "criterion": case["grading"]["criterion"], "rationale": case["grading"]["rationale"]})
    total = len(results)
    summary = {"total": total, "answered": len(by_id), "missing": total - len(by_id), "format_valid_rate": sum(r["format_valid"] for r in results) / total, "legal_rate": sum(r["legal"] for r in results) / total, "categories": {}, "latency": _latencies([r["latency_ms"] for r in results if r["latency_ms"] is not None])}
    for category in ("contract", "strategy", "observation"):
        group = [r for r in results if r["category"] == category]
        statuses = {status: sum(r["status"] == status for r in group) for status in ("accepted", "forbidden", "unresolved", "observed", "missing", "error", "invalid_format", "illegal")}
        summary["categories"][category] = {"total": len(group), **statuses, "acceptance_rate": statuses["accepted"] / len(group) if group and category != "observation" else None}
    return {"schema_version": 1, "corpus_id": corpus["id"], "corpus_sha256": corpus_sha256(corpus), "summary": summary, "cases": results, "limitations": ["Independent single-step cases do not establish whole-game win rate or execution success.", "Unresolved legal choices are not declared wrong; accepted choices are task-scoped rather than proven globally optimal.", "Missing/errors/invalid answers never count as accepted; latency includes every submitted response, including errors."]}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("validate")
    export = sub.add_parser("export", help="write answer-blind JSONL; never export evaluator labels")
    export.add_argument("--output", type=Path, required=True)
    evaluate = sub.add_parser("evaluate")
    evaluate.add_argument("--responses", type=Path, required=True)
    evaluate.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        corpus = load_corpus(args.corpus)
        if args.command == "validate":
            print(json.dumps(validate_corpus(corpus), ensure_ascii=False, indent=2))
        elif args.command == "export":
            with args.output.open("w", encoding="utf-8", newline="\n") as output:
                for case in export_cases(corpus):
                    output.write(json.dumps(case, ensure_ascii=False, allow_nan=False) + "\n")
            print(json.dumps({"exported": len(corpus["cases"]), "corpus_sha256": corpus_sha256(corpus)}))
        else:
            report = evaluate_responses(corpus, read_responses(args.responses))
            args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
            print(json.dumps(report["summary"], ensure_ascii=False, indent=2))
    except (ValueError, TypeError, OSError) as error:
        parser.exit(2, f"error: {error}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
