"""Answer-blind, synthetic retrieval evaluation; never calls a chat model.

The optional comparison arm uses a previously downloaded local FastEmbed model.
Rule and lesson eligibility use production code. Lesson fixtures live only in a
temporary SQLite database; they are not real reviewed games or runtime evidence.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import math
from pathlib import Path
import statistics
import sys
import time
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from duel.knowledge_retrieval import RetrievalDocument, HybridRetriever
from duel.rule_knowledge import load_rule_documents, eligible_rules
from duel.lessons import Lesson, LessonStore

DEFAULT_CORPUS = ROOT / "knowledge/evaluation/retrieval-v1.json"


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _constant(value):
    raise ValueError(f"nonfinite JSON constant: {value}")


def load_corpus(path=DEFAULT_CORPUS):
    value = json.loads(Path(path).read_text(encoding="utf-8"), object_pairs_hook=_object, parse_constant=_constant)
    validate_corpus(value)
    return value


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _keys(value, expected, where):
    if not isinstance(value, dict) or set(value) != set(expected.split()):
        raise ValueError(f"{where}: invalid keys")


def _strings(values, where, allow_empty=False):
    if not isinstance(values, list) or (not values and not allow_empty) or any(not isinstance(v, str) or not v for v in values) or len(set(values)) != len(values):
        raise ValueError(f"{where}: expected unique strings")


def validate_corpus(corpus):
    _keys(corpus, "schema_version description limitations rule_document_path lesson_documents cases", "corpus")
    if corpus["schema_version"] != 1 or not isinstance(corpus["description"], str):
        raise ValueError("unsupported corpus")
    _strings(corpus["limitations"], "limitations")
    # Source files are repository-controlled; no arbitrary fixture-directed reads.
    if corpus["rule_document_path"] != "knowledge/rules/core-v1.json":
        raise ValueError("unsupported rule_document_path")
    if not isinstance(corpus["lesson_documents"], list) or not isinstance(corpus["cases"], list) or not corpus["cases"]:
        raise ValueError("missing documents or cases")
    identifiers = set()
    for doc in corpus["lesson_documents"]:
        _keys(doc, "id text metadata", "lesson document")
        if not isinstance(doc["id"], str) or doc["id"] in identifiers or not doc["id"].startswith("synthetic-") or not isinstance(doc["text"], str) or not doc["text"]:
            raise ValueError("invalid lesson document")
        identifiers.add(doc["id"])
        meta = doc["metadata"]
        _keys(meta, "source_type origin validated confidence deck deck_fingerprint kind source_card hint phase required_codes", "lesson metadata")
        if meta["source_type"] != "lesson" or meta["origin"] != "synthetic" or type(meta["validated"]) is not bool:
            raise ValueError("lessons must be explicitly synthetic")
        if type(meta["confidence"]) not in (int, float) or not math.isfinite(meta["confidence"]) or not 0 <= meta["confidence"] <= 1:
            raise ValueError("invalid lesson confidence")
        if any(not isinstance(meta[k], str) for k in ("deck", "deck_fingerprint", "kind", "hint", "phase")):
            raise ValueError("invalid lesson strings")
        if type(meta["source_card"]) is not int or not isinstance(meta["required_codes"], list) or any(type(c) is not int or c <= 0 for c in meta["required_codes"]):
            raise ValueError("invalid lesson card identities")
    cases = set()
    for case in corpus["cases"]:
        _keys(case, "id origin category query grading", "case")
        if not isinstance(case["id"], str) or case["id"] in cases or case["origin"] != "synthetic" or case["category"] not in {"rule", "lesson"}:
            raise ValueError("invalid or duplicate case")
        cases.add(case["id"])
        _keys(case["query"], "text question lesson_context", "query")
        query = case["query"]
        if not isinstance(query["text"], str) or not query["text"].strip() or not isinstance(query["question"], dict):
            raise ValueError("invalid query")
        if set(query["question"]) - {"kind", "phase", "state", "hint", "selection_source_card"}:
            raise ValueError("unrecognized question field")
        if any(not isinstance(value, str) for value in query["question"].values()):
            raise ValueError("question fields must be strings")
        if case["category"] == "rule":
            if query["lesson_context"] is not None:
                raise ValueError("rule has lesson context")
        else:
            context = query["lesson_context"]
            _keys(context, "deck deck_fingerprint kind source_card hint phase visible_codes", "lesson context")
            if type(context["source_card"]) is not int or any(not isinstance(context[k], str) for k in ("deck", "deck_fingerprint", "kind", "hint", "phase")):
                raise ValueError("invalid lesson context")
            if not isinstance(context["visible_codes"], list) or any(type(code) is not int or code <= 0 for code in context["visible_codes"]):
                raise ValueError("invalid visible codes")
        _keys(case["grading"], "relevant_ids unsafe_ids rationale", "grading")
        _strings(case["grading"]["relevant_ids"], "relevant_ids")
        _strings(case["grading"]["unsafe_ids"], "unsafe_ids", allow_empty=True)
        if set(case["grading"]["relevant_ids"]) & set(case["grading"]["unsafe_ids"]):
            raise ValueError("relevant and unsafe labels overlap")
        if not isinstance(case["grading"]["rationale"], str) or not case["grading"]["rationale"]:
            raise ValueError("missing grading rationale")
        if any(query["text"] == d["text"] or query["text"] in d["text"] for d in corpus["lesson_documents"]):
            raise ValueError("query copied into document")
    return {"case_count": len(cases), "corpus_sha256": digest(corpus)}


def export_queries(corpus):
    """Labels, rationale, case ID and category never reach the ranker."""
    validate_corpus(corpus)
    return [copy.deepcopy(case["query"]) for case in corpus["cases"]]


def eligible_lessons(documents, context):
    """Exercise the real LessonStore eligibility on an isolated synthetic DB."""
    players = []
    for side in (0, 1):
        zones = {name: [] for name in ("hand", "monster", "spell", "grave", "banished", "extra_faceup")}
        if side == 0:
            zones["hand"] = [{"zone": "hand", "controller": 0, "sequence": index, "position": 8,
                              "known": True, "code": code, "name": f"合成夹具卡{code}"}
                             for index, code in enumerate(context["visible_codes"])]
        counts = {name: len(zones[name]) for name in ("hand", "monster", "spell", "grave", "banished")}
        counts.update(deck=35, extra=15)
        players.append({"side": side, "lp": 8000, "counts": counts, "zones": zones})
    state = {"version": 1, "turn": 3, "turn_player": 0, "phase": int(context["phase"]), "chain_depth": 0,
             "solving_chain_index": 0, "chain": [], "players": players, "event_seq": 0, "events": []}
    question = {"kind": context["kind"], "hint": context["hint"], "selection_source_status": "resolving",
                "selection_source_card": str(context["source_card"]), "state": json.dumps(state)}
    with tempfile.TemporaryDirectory(prefix="retrieval-lessons-") as folder:
        store = LessonStore(Path(folder) / "lessons.db")
        for index, doc in enumerate(documents, 1):
            metadata = {k: v for k, v in doc.metadata.items() if k not in {"source_type", "origin"}}
            metadata["required_codes"] = tuple(metadata["required_codes"])
            store.add_many([Lesson(lesson=doc.text, evidence=doc.id, created_at=float(index), **metadata)])
        selected = store.eligible_for_question(context["deck"], question, context["deck_fingerprint"])
        by_id = {doc.id: doc for doc in documents}
        return [by_id[lesson.evidence] for lesson in selected]


def prepare_cases(corpus):
    """Join labels only for evaluation after producing query/candidate inputs."""
    validate_corpus(corpus)
    rule_path = ROOT / corpus["rule_document_path"]
    rules = load_rule_documents(rule_path, ruleset="ocg")
    lessons = tuple(RetrievalDocument(**doc) for doc in corpus["lesson_documents"])
    known = {doc.id for doc in (*rules, *lessons)}
    if any(query["text"] in doc.text for query in export_queries(corpus) for doc in rules):
        raise ValueError("query copied into rule document")
    prepared = []
    for case, query in zip(corpus["cases"], export_queries(corpus)):
        labels = case["grading"]
        if not set(labels["relevant_ids"] + labels["unsafe_ids"]) <= known:
            raise ValueError(f"{case['id']}: unknown labelled document")
        docs = eligible_rules(rules, query["question"], ruleset="ocg") if case["category"] == "rule" else eligible_lessons(lessons, query["lesson_context"])
        if not set(labels["relevant_ids"]) <= {doc.id for doc in docs}:
            raise ValueError(f"{case['id']}: labelled relevant document is ineligible")
        prepared.append((case, query["text"], list(docs)))
    return prepared, hashlib.sha256(rule_path.read_bytes()).hexdigest()


def evaluate(corpus, retriever):
    prepared, rule_sha = prepare_cases(corpus)
    documents = {doc.id: doc for _, _, docs in prepared for doc in docs}
    start = time.perf_counter()
    retriever.prepare(list(documents.values()))
    prepare_ms = (time.perf_counter() - start) * 1000
    cases = []
    for case, text, docs in prepared:
        start = time.perf_counter()
        hits = retriever.rank(text, docs, limit=3)
        latency_ms = (time.perf_counter() - start) * 1000
        retrieved = [hit.document.id for hit in hits]
        if len(retrieved) != len(set(retrieved)) or not set(retrieved) <= {doc.id for doc in docs}:
            raise ValueError("ranker returned duplicate or ineligible documents")
        relevant, unsafe = map(set, (case["grading"]["relevant_ids"], case["grading"]["unsafe_ids"]))
        cases.append({"id": case["id"], "category": case["category"], "retrieved_ids": retrieved,
                      "eligible_count": len(docs), "top1_correct": bool(retrieved) and retrieved[0] in relevant,
                      "recall_at_3": len(relevant & set(retrieved)) / len(relevant),
                      "unsafe_ids_at_3": sorted(unsafe & set(retrieved)), "latency_ms": latency_ms,
                      "retriever_status": copy.deepcopy(retriever.status)})
    def metrics(items):
        latencies = sorted(c["latency_ms"] for c in items)
        return {"count": len(items), "top1_accuracy": sum(c["top1_correct"] for c in items) / len(items),
                "recall_at_3": statistics.mean(c["recall_at_3"] for c in items),
                "unsafe_case_rate_at_3": sum(bool(c["unsafe_ids_at_3"]) for c in items) / len(items),
                "unsafe_hit_count_at_3": sum(len(c["unsafe_ids_at_3"]) for c in items),
                "latency_ms": {"mean": statistics.mean(latencies), "median": statistics.median(latencies),
                               "p95": latencies[math.ceil(len(latencies) * .95) - 1], "max": max(latencies)}}
    return {"corpus_sha256": digest(corpus), "rule_document_sha256": rule_sha, "prepare_ms": prepare_ms,
            "latency_scope": "One rank call per query after document preparation; eligibility/SQLite setup excluded. Model loading and document embedding are in prepare_ms.",
            "document_count": len(documents), "metrics": metrics(cases),
            "by_category": {category: metrics([c for c in cases if c["category"] == category]) for category in sorted({c["category"] for c in cases})},
            "cases": cases, "retriever_status": copy.deepcopy(retriever.status)}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS)
    parser.add_argument("--mode", choices=("lexical", "compare", "validate"), default="lexical")
    parser.add_argument("--model", default="BAAI/bge-small-zh-v1.5")
    parser.add_argument("--model-cache", type=Path)
    parser.add_argument("--embedding-cache", type=Path)
    parser.add_argument("--threads", type=int, default=2)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    if args.mode == "compare" and args.model_cache is None:
        parser.error("compare requires --model-cache containing a previously downloaded model; this tool never downloads")
    corpus = load_corpus(args.corpus)
    if args.mode == "validate":
        prepared, rule_sha = prepare_cases(corpus)
        report = {**validate_corpus(corpus), "rule_document_sha256": rule_sha, "ready_cases": len(prepared)}
    else:
        report = {"schema_version": 1, "mode": args.mode, "origin": "synthetic", "limitations": corpus["limitations"],
                  "lexical": evaluate(corpus, HybridRetriever())}
        if args.mode == "compare":
            from duel.knowledge_retrieval import FastEmbedProvider
            provider = FastEmbedProvider(model_name=args.model, cache_dir=str(args.model_cache), threads=args.threads, local_files_only=True)
            hybrid = HybridRetriever(provider=provider, cache_path=args.embedding_cache)
            report["hybrid"] = evaluate(corpus, hybrid)
            report["actual_hybrid_case_count"] = sum(c["retriever_status"].get("mode") == "hybrid" for c in report["hybrid"]["cases"])
            report["comparison_complete"] = report["actual_hybrid_case_count"] == len(corpus["cases"])
            report["difference_hybrid_minus_lexical"] = {key: report["hybrid"]["metrics"][key] - report["lexical"]["metrics"][key]
                                                       for key in ("top1_accuracy", "recall_at_3", "unsafe_case_rate_at_3")}
            old, new = report["lexical"]["metrics"], report["hybrid"]["metrics"]
            report["retrieval_gate"] = {"criterion": "All cases use actual hybrid; top1 and recall@3 do not decline; at least one strictly improves; zero unsafe top3 hits.",
                                        "passed": report["comparison_complete"] and new["top1_accuracy"] >= old["top1_accuracy"]
                                        and new["recall_at_3"] >= old["recall_at_3"]
                                        and (new["top1_accuracy"] > old["top1_accuracy"] or new["recall_at_3"] > old["recall_at_3"])
                                        and new["unsafe_hit_count_at_3"] == 0}
    output = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(output, encoding="utf-8")
    else:
        print(output)
    return 0 if args.mode != "compare" or report["comparison_complete"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
