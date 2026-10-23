"""Evidence, migration, legal alternatives, and next-decision learning contracts."""
import json
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from duel.brain_bridge import BrainBridge
from duel.decision_review import build_evidence, parse_review, _model_records, _compact_board
from duel.board_state import parse_board_state
from duel.lessons import LessonStore
from test_board_state import snapshot


def decision(number=10, **changes):
    q = {"id": str(number), "kind": "select_card", "hint": "504", "min": "1", "max": "1",
         "selection_source_status": "resolving", "selection_source_card": "102",
         "option": "1;104;已有墓地资源;0;0;0;1;0\n2;105;当前缺少的墓地启动点;0;0;0;1;1",
         "state": json.dumps(snapshot(), ensure_ascii=False)}
    q.update(changes)
    return {"decision_id": f"D{number}", "decision_ordinal": number, "question": q,
            "kind": q["kind"], "answer": "1", "status": "answered", "deck_preview_fingerprint": "deck-a"}


def response(**changes):
    f = {"step_id": "D10", "verdict": "mistake", "reason": "手牌缺少启动资源，重复堆已有卡没有新增收益。",
         "alternative": "2", "benefit": "获得后续启动资源", "when": "当前缺少启动资源而已有同名墓地资源",
         "recommendation": "优先送墓能启动后续展开的卡，重新检查卡文条件。",
         "required_codes": [102], "evidence_ids": ["state", "option", "hint"], "confidence": .9}
    f.update(changes)
    return json.dumps({"findings": [f]}, ensure_ascii=False)


def test_missing_client_receipt_cannot_become_an_executed_model_mistake():
    item=decision();item['execution']={'status':'unconfirmed','server_acceptance_confirmed':False}
    evidence=build_evidence([item])
    assert evidence['records'][0]['execution']['status']=='unconfirmed'
    report,lessons=parse_review(response(),evidence,deck='龙女仆')
    assert report['findings'][0]['verdict']=='uncertain' and not lessons


def test_matching_selection_receipt_allows_candidate_review_without_claiming_server_resolution():
    item=decision();item['execution']={'status':'client_selection_submitted','server_acceptance_confirmed':False}
    report,lessons=parse_review(response(),build_evidence([item]),deck='龙女仆')
    assert report['findings'][0]['candidate_checked'] and lessons


def test_validated_review_is_retrieved_only_in_matching_scene(tmp_path):
    item = decision()
    evidence = build_evidence([item])
    report, lessons = parse_review(response(), evidence, deck="龙女仆")
    assert report["findings"][0]["candidate_checked"] and len(lessons) == 1
    store = LessonStore(tmp_path / "lessons.db")
    assert store.add_many(lessons) == 1
    assert store.add_many(lessons) == 0
    lines, ids = store.context_for_question("龙女仆", item["question"], "deck-a")
    assert ids and "启动资源" in lines[0]
    for deck, q, fp in [("青眼", item["question"], "deck-a"), ("龙女仆", item["question"], "deck-b"),
                        ("龙女仆", decision(hint="501")["question"], "deck-a"),
                        ("龙女仆", decision(selection_source_card="999")["question"], "deck-a")]:
        assert store.context_for_question(deck, q, fp) == ((), ())
    assert store.context_for_question("龙女仆", decision(state="invalid")["question"], "deck-a") == ((), ())


@pytest.mark.parametrize("change", [{"alternative": "999"}, {"alternative": "1"},
    {"alternative": "0"}, {"confidence": .6}, {"confidence": float("nan")},
    {"evidence_ids": ["invented_field"]}])
def test_unsupported_claims_cannot_become_automatic_lessons(change):
    report, lessons = parse_review(response(**change), build_evidence([decision()]))
    assert not lessons and report["findings"][0]["verdict"] == "uncertain"


def test_unseen_step_and_hidden_cards_never_seed_lessons():
    evidence = build_evidence([decision()])
    report, lessons = parse_review(response(step_id="D999"), evidence)
    assert not report["findings"] and not lessons and report["unmatched_findings"] == 1
    _, lessons = parse_review(response(required_codes=[203]), evidence)
    assert not lessons
    encoded = json.dumps(evidence, ensure_ascii=False)
    assert "隐藏盖卡哨兵" not in encoded and "隐藏除外哨兵" not in encoded


def test_invalid_state_or_transport_failure_is_not_a_strategic_mistake():
    for item in [decision(state="broken"), {**decision(), "answer": None, "status": "timeout"}]:
        report, lessons = parse_review(response(), build_evidence([item]))
        assert not lessons and report["findings"][0]["verdict"] == "uncertain"


def test_preserves_early_step_and_all_candidates_and_explicit_budget():
    item = decision(61, option="\n".join(f"{i};{100+i};候选{i}" for i in range(1, 30)))
    evidence = build_evidence([decision(), item])
    assert [r["step_id"] for r in evidence["included"]] == ["D10", "D61"]
    assert "29;129;候选29" in evidence["included"][1]["question"]["option"]
    report, lessons = parse_review(response(step_id="D61", alternative="29"), evidence)
    assert "候选29" in report["findings"][0]["alternative"] and lessons
    small = build_evidence([decision(), item], max_chars=1)
    assert not small["included"] and small["omitted"] == ["D10", "D61"]
    assert len(small["records"]) == 2  # Still retained for the saved report.


def test_old_database_migrates_without_auto_injecting_unverified_rows(tmp_path):
    path = tmp_path / "old.db"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE lessons (id INTEGER PRIMARY KEY,created_at REAL,deck TEXT,opponent TEXT,tags TEXT,lesson TEXT,evidence TEXT,confidence REAL)")
        conn.execute("INSERT INTO lessons VALUES(1,1,'龙女仆','','','旧的无证据复盘建议','',0.99)")
    store = LessonStore(path)
    assert len(store.search("", deck="龙女仆")) == 1
    assert store.context_for_question("龙女仆", decision()["question"]) == ((), ())
    assert not store.search("", deck="青眼")
    store.save_review("group-A", {"status": "completed", "findings": []})
    assert store.latest_review("group-A")["status"] == "completed"
    assert store.latest_review("group-B") is None
    LessonStore(path)  # Repeated migrations are safe.


def test_empty_success_distinct_from_broken_model_response():
    evidence = build_evidence([decision()])
    for raw, expected in [('{"findings":[]}', "completed"), ('bad-json', "invalid_response"),
                          ('{"lessons":[{"fix":"泛泛而谈"}]}', "invalid_response")]:
        report, lessons = parse_review(raw, evidence)
        assert report["status"] == expected and not lessons


def test_chain_alternative_must_respect_forcing_and_sort_permutation():
    sort = decision(kind="sort_chain", option="1;102;合成卡A\n2;104;合成卡B")
    sort["answer"] = "1,2"
    for alternative, verdict in [("2,1", "mistake"), ("2,2", "uncertain")]:
        report, _ = parse_review(response(alternative=alternative), build_evidence([sort]))
        assert report["findings"][0]["verdict"] == verdict
    chain = decision(kind="chain_action", cancelable="0", option="1;102;A;0;0;forced=1\n2;104;B;0;0;forced=0")
    for alternative in ("0", "2"):
        report, lessons = parse_review(response(alternative=alternative), build_evidence([chain]))
        assert not lessons and report["findings"][0]["verdict"] == "uncertain"


def test_snapshot_changes_round_trip_preserves_every_visible_zone_and_counts():
    first = decision()
    state = snapshot()
    state["players"][0]["zones"]["hand"] = []
    state["players"][0]["counts"]["hand"] = 0
    state["players"][1]["lp"] = 500
    state["players"][0]["zones"]["monster"][0]["attacked"] = True
    second = decision(11, state=json.dumps(state))
    pack = build_evidence([first, second])
    records = _model_records(pack["included"])
    current = records[0]["board"]["full"]
    def apply(target, patch):
        for key, value in patch.items():
            if isinstance(value, dict) and isinstance(target.get(key), dict):
                apply(target[key], value)
            else:
                target[key] = value
    apply(current, records[1]["board"]["changes"])
    assert current == _compact_board(parse_board_state(second["question"]["state"]))


def test_unknown_effect_source_cannot_become_a_confirmed_mistake():
    report, lessons = parse_review(response(), build_evidence([decision(selection_source_status="unknown")]))
    assert not lessons and report["findings"][0]["verdict"] == "uncertain"


@pytest.mark.asyncio
async def test_bridge_uses_matching_lesson_and_keeps_failed_decision_id(tmp_path):
    captured = []
    async def generate(prompt):
        captured.append(prompt)
        return "2"
    prefix = tmp_path / "bridge"
    bridge = BrainBridge(prefix=prefix, generate=generate,
                         lesson_provider=lambda q: (("条件：合成场景；建议：比较启动资源",), (7,)))
    q = decision()["question"]
    from duel.brain_bridge import parse_question
    # Real mailbox encoding uses repeated option= rows.
    text = "\n".join(f"{k}={line}" for k, v in q.items() for line in str(v).splitlines())
    assert parse_question(text) is not None
    prefix.with_suffix(".q").write_text(text, encoding="utf-8")
    await bridge._tick()
    assert "比较启动资源" in captured[0]
    assert bridge.history()[0]["lesson_ids"] == [7]
    bridge._generate = lambda prompt: (_ for _ in ()).throw(RuntimeError("offline"))
    q["id"] = "11"
    prefix.with_suffix(".q").write_text("\n".join(f"{k}={line}" for k,v in q.items() for line in str(v).splitlines()), encoding="utf-8")
    bridge._cache.clear()
    await bridge._tick()
    history = bridge.history()
    assert [h["decision_id"] for h in history] == ["D1", "D2"]
    assert history[1]["status"] == "model_unavailable" and history[1]["answer"] is None
