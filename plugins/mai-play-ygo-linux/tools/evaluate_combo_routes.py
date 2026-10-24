"""Evaluate Combo guidance and progress against fixed, synthetic visible states.

Uses the real knowledge loader, card-database binding and route engine. No model,
network, game server or live duel is invoked. The result is a regression measure,
not model accuracy, tactical optimality or win rate. Run each source version in a
separate Python process to prevent cross-version import contamination.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib
import json
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CASES = ROOT / "knowledge/evaluation/combo-routes-v1.json"
EXPECTED_FIELDS = {"recommendation_codes", "pending_present", "not_completed", "blocked_route"}


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_cases(path: Path) -> dict:
    document = json.loads(path.read_text(encoding="utf-8"))
    if document.get("schema_version") != 1 or not document.get("cases"):
        raise ValueError("unsupported or empty Combo scenario corpus")
    identifiers = set()
    for case in document["cases"]:
        if not case.get("id") or case["id"] in identifiers or not case.get("steps"):
            raise ValueError("scenario IDs must be unique and each scenario needs steps")
        identifiers.add(case["id"])
        for step in case["steps"]:
            expected = step["expected"]
            if not isinstance(expected, dict) or not expected or set(expected) - EXPECTED_FIELDS:
                raise ValueError(f"{case['id']}: unknown or empty expected fields")
            for key, value in expected.items():
                if key == "recommendation_codes":
                    if (not isinstance(value, list) or any(type(code) is not int or code <= 0 for code in value)
                            or len(set(value)) != len(value)):
                        raise ValueError(f"{case['id']}: recommendation_codes must contain unique positive IDs")
                elif key == "pending_present":
                    if type(value) is not bool:
                        raise ValueError(f"{case['id']}: pending_present must be Boolean")
                elif not isinstance(value, str) or not value:
                    raise ValueError(f"{case['id']}: expected route ID must be nonempty text")
    return document


def _implementation(source: Path):
    # Importing this evaluator is harmless. Import the selected implementation
    # only when evaluation starts, and reject an already-loaded other version.
    for name, module in tuple(sys.modules.items()):
        if name == "duel" or name.startswith("duel."):
            filename = getattr(module, "__file__", None)
            if filename and not Path(filename).resolve().is_relative_to(source):
                raise ValueError("another duel implementation is already imported; use a fresh Python process")
    sys.path.insert(0, str(source))
    return (
        importlib.import_module("duel.board_state").parse_board_state,
        importlib.import_module("duel.cards").CardDatabase,
        importlib.import_module("duel.combo_knowledge").load_knowledge,
        importlib.import_module("duel.combo_routes").ComboRouteEngine,
    )


def evaluate(source: Path, cases_path: Path, database_path: Path) -> dict:
    source = source.resolve()
    document = load_cases(cases_path)
    database_hash = sha256(database_path)
    if database_hash != document["card_database_sha256"]:
        raise ValueError("card database SHA-256 does not match the frozen scenarios")
    parse_board_state, CardDatabase, load_knowledge, ComboRouteEngine = _implementation(source)
    database = CardDatabase(database_path)
    try:
        knowledge = load_knowledge(source / "knowledge", database)
        if knowledge is None:
            raise ValueError("real knowledge loader rejected the profile or card binding")
        rows = []
        for case in document["cases"]:
            engine = ComboRouteEngine(knowledge)
            results = []
            for number, step in enumerate(case["steps"], 1):
                question = step["question"]
                board = parse_board_state(json.dumps(step["state"], ensure_ascii=False))
                hint = engine.render(question, board)
                actual = {
                    "recommendation_codes": sorted({item["code"] for item in engine.recommendations}),
                    "recommendation_indices": sorted({item["index"] for item in engine.recommendations}),
                    "pending_present": engine.pending is not None,
                    "completed": sorted(engine.completed),
                    "blocked_routes": sorted({route for route, node in engine.blocked}),
                    "status": engine.status,
                    "evidence": engine.evidence(),
                    "hint": hint,
                }
                expected = step["expected"]
                checks = {}
                for key, value in expected.items():
                    if key == "recommendation_codes":
                        checks[key] = actual[key] == sorted(value)
                    elif key == "pending_present":
                        checks[key] = actual[key] == value
                    elif key == "not_completed":
                        checks[key] = value not in actual["completed"]
                    elif key == "blocked_route":
                        checks[key] = value in actual["blocked_routes"]
                    else:
                        raise ValueError(f"unknown expected field: {key}")
                results.append({"step": number, "passed": all(checks.values()), "checks": checks,
                                "expected": expected, "actual": actual})
                if step["answer"] is not None:
                    engine.record(question, step["answer"])
            rows.append({"id": case["id"], "category": case["category"], "reason": case["reason"],
                         "passed": all(result["passed"] for result in results), "steps": results})
        summary = {"cases": len(rows), "passed": sum(row["passed"] for row in rows),
                   "failed_ids": [row["id"] for row in rows if not row["passed"]]}
        for category in sorted({row["category"] for row in rows}):
            chosen = [row for row in rows if row["category"] == category]
            summary[category] = {"count": len(chosen), "passed": sum(row["passed"] for row in chosen)}
        # A step with no explicit recommendation expectation cannot establish
        # that an otherwise legal recommendation was unexpected.
        summary["unexpected_recommendation_cases"] = sum(
            any("recommendation_codes" in step["expected"]
                and bool(set(step["actual"]["recommendation_codes"])
                         - set(step["expected"]["recommendation_codes"]))
                for step in row["steps"])
            for row in rows
        )
        source_files = [source / "duel/combo_routes.py", source / "duel/combo_knowledge.py",
                        source / "knowledge/dragonmaid-basic.json"]
        return {
            "schema_version": 1,
            "scope": document["scope"],
            "source": str(source),
            "source_hashes": {str(path.relative_to(source)): sha256(path) for path in source_files},
            "scenario_sha256": sha256(cases_path),
            "card_database_sha256": database_hash,
            "knowledge_revision": knowledge.revision,
            "recipe_count": len(knowledge.recipes),
            "network_calls": 0,
            "model_calls": 0,
            "summary": summary,
            "cases": rows,
        }
    finally:
        database.close()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=ROOT, help="plugin directory containing duel/ and knowledge/")
    parser.add_argument("--cases", type=Path, default=DEFAULT_CASES, help="frozen scenario JSON")
    parser.add_argument("--database", type=Path, required=True, help="explicit path to the matching cards.cdb")
    parser.add_argument("--output", type=Path, required=True, help="write full evidence as JSON")
    args = parser.parse_args(argv)
    try:
        report = evaluate(args.source, args.cases, args.database)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, ImportError) as exc:
        print(f"Combo evaluation failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(report["summary"], ensure_ascii=False))
    return 0 if report["summary"]["passed"] == report["summary"]["cases"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
