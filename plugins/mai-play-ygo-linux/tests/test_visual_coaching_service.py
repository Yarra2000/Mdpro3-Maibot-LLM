"""Panel teaching through the real HTTP/service/bridge, with fake providers only."""
import copy
import importlib
import json
from pathlib import Path

import pytest

from test_lab_service import lab, uploaded
from test_lab_http import Harness


def fusion_record(*, session="teaching-game", qid="28", lp=8000):
    fixture = json.loads((Path(__file__).parent / "fixtures/dark_fusion_choice_20261028.json").read_text(encoding="utf8"))
    state = copy.deepcopy(fixture["state"])
    state["players"][0]["lp"] = lp
    question = dict(fixture["question"], id=qid, state=json.dumps(state, ensure_ascii=False))
    # Synthetic counts for service testing, not a claim about the recorded deck.
    deck = {"main": {str(100000 + i): 1 for i in range(40)},
            "extra": {"24799107": 2, "41232647": 2, "41232648": 1}, "side": {}}
    return {"question": question, "session_id": session, "deck_counts": deck,
            "answer": "5", "model_original_answer": "5"}


def create(lab, *, scope="exact_scene"):
    sid = uploaded(lab, fusion_record())["ids"][0]
    lab.store.label(sid, "1", notes="SCORE_ONLY_NOT_TEACHING", split="train")
    result = lab.post("/api/lab/teaching", {"sample_id": sid, "answer": "1", "title": "融合目标比较",
        "reason": "TEACHING_REASON: 优先考虑耀光的无效与3500打点", "conditions": "对方有3000攻，且缺少其他管家联动",
        "exceptions": "已有耀光或需要管家即时解场时重新判断", "scope_mode": scope})
    return sid, result["lesson"]


def test_draft_validate_activate_and_revoke_affect_live_context_without_an_api(lab):
    sid, lesson = create(lab)
    sample = lab.store.detail(sid)
    db = lab._db()
    try:
        fingerprint = lab._teaching_fingerprint(sample, db)
    finally:
        db.close()
    assert lesson["status"] == "draft" and lesson["validation"]["passed"]
    assert not lab.coaching_context(sample["question"], fingerprint)[0]
    checked = lab.post(f"/api/lab/teaching/{lesson['id']}/validate", {"expected_revision": lesson["revision"]})
    assert checked["validation"]["passed"]
    active = lab.post(f"/api/lab/teaching/{lesson['id']}/status",
                     {"status": "active", "expected_revision": lesson["revision"]})["lesson"]
    lines, ids = lab.coaching_context(sample["question"], fingerprint)
    assert ids and any("TEACHING_REASON" in line for line in lines)
    assert "SCORE_ONLY_NOT_TEACHING" not in str(lines)
    listing = lab.get("/api/lab/teaching", {})
    assert listing["lessons"][0]["hit_count"] == 1
    assert "question" not in listing["lessons"][0] and "guard" not in listing["lessons"][0]
    with pytest.raises(ValueError):
        lab.post(f"/api/lab/teaching/{lesson['id']}/status", {"status": "revoked", "expected_revision": lesson["revision"]})
    lab.post(f"/api/lab/teaching/{lesson['id']}/status", {"status": "revoked", "expected_revision": active["revision"]})
    assert not lab.coaching_context(sample["question"], fingerprint)[0]


def test_missing_deck_is_visible_and_cannot_activate_a_teaching(lab):
    record = fusion_record()
    del record["deck_counts"]
    sid = uploaded(lab, record)["ids"][0]
    detail = lab.get("/api/lab/sample/" + sid, {})["sample"]
    assert detail["board_view"]["available"] and not detail["teaching"]["eligible"]
    assert "完整构筑" in detail["teaching"]["reason"]
    with pytest.raises(ValueError, match="完整构筑"):
        lab.post("/api/lab/teaching", {"sample_id": sid, "answer": "1", "reason": "请选择耀光"})


def test_source_deleted_stale_revision_and_changed_deck_block_activation(lab, monkeypatch):
    sid, lesson = create(lab)
    path = f"/api/lab/teaching/{lesson['id']}/status"
    with pytest.raises(ValueError, match="版本"):
        lab.post(path, {"status": "active", "expected_revision": 0})
    original = lab._teaching_fingerprint
    monkeypatch.setattr(lab, "_teaching_fingerprint", lambda *_: "a" * 64)
    with pytest.raises(ValueError):
        lab.post(path, {"status": "active", "expected_revision": lesson["revision"]})
    monkeypatch.setattr(lab, "_teaching_fingerprint", original)
    lab.store.delete(sid)
    with pytest.raises(ValueError, match="删除"):
        lab.post(path, {"status": "active", "expected_revision": lesson["revision"]})
    assert lab.teaching.get(lesson["id"])["status"] == "draft"


def test_table_timeline_actual_groups_and_manifest_version_are_reported(lab):
    record = fusion_record(qid="28")
    first = uploaded(lab, record)["ids"][0]
    second = uploaded(lab, fusion_record(qid="30", lp=7000))["ids"][0]
    other = uploaded(lab, fusion_record(session="another-game", qid="1", lp=5000))["ids"][0]
    sample = lab.get("/api/lab/sample/" + first, {})["sample"]
    assert [row["id"] for row in sample["timeline"]] == [first, second]
    assert other not in str(sample["timeline"])
    assert sample["group_id"] == lab.store.detail(second)["group_id"]
    assert lab.get("/api/lab", {})["plugin_version"] == lab._version()
    assert sample["teaching"]["eligible"]
    assert any(c["card"]["code"] == 24799107 for c in sample["board_view"]["candidates"])


async def test_real_bridge_receives_enabled_teaching_without_scoring_notes(lab, tmp_path):
    sid, lesson = create(lab, scope="same_effect")
    lab.post(f"/api/lab/teaching/{lesson['id']}/status", {"status": "active", "expected_revision": lesson["revision"]})
    sample = lab.store.detail(sid)
    db = lab._db()
    try:
        fingerprint = lab._teaching_fingerprint(sample, db)
    finally:
        db.close()
    from test_lab_service import module
    captured = []
    async def generate(prompt):
        captured.append(prompt)
        return "5"  # Human advice does not forcibly replace the model answer.
    prefix = tmp_path / "integration-brain"
    bridge = module.BrainBridge(prefix=prefix, generate=generate, card_db=None,
        coaching_provider=lambda q: lab.coaching_context(q, fingerprint), protect_core_monsters=False)
    q = sample["question"]
    Path(str(prefix) + ".q").write_text("".join(k + "=" + line + "\n" for k, value in q.items() for line in value.split("\n")), encoding="utf8")
    await bridge._tick()
    assert len(captured) == 1 and "TEACHING_REASON" in captured[0]
    assert "SCORE_ONLY_NOT_TEACHING" not in captured[0]
    assert bridge.history()[-1]["answer"] == "5"
    assert lesson["id"] in bridge.history()[-1]["coaching_ids"]


def test_http_teaching_rehearsal_and_held_out_keep_versions_and_no_live_hits(tmp_path, monkeypatch):
    panel = Harness(tmp_path, monkeypatch)
    try:
        import sqlite3
        from types import SimpleNamespace
        from test_lab_http import service
        path = tmp_path / "synthetic-cards.cdb"
        with sqlite3.connect(path) as db:
            db.executescript("CREATE TABLE texts(id INTEGER PRIMARY KEY,name TEXT,desc TEXT);"
                             "CREATE TABLE datas(id INTEGER PRIMARY KEY,type INTEGER,atk INTEGER,def INTEGER,level INTEGER);")
            codes = list(range(100000, 100040)) + [24799107, 41232647, 41232648]
            db.executemany("INSERT INTO texts VALUES(?,?,?)", [(code, "测试卡" + str(code), "已知测试卡文") for code in codes])
            db.executemany("INSERT INTO datas VALUES(?,33,1000,1000,4)", [(code,) for code in codes])
        panel.plugin._card_db = SimpleNamespace(path=path)
        previous = service.CardDatabase(path)
        previous.close()
        panel.lab.runner.card_db = previous
        sid, lesson = create(panel.lab, scope="same_effect")
        held = uploaded(panel.lab, fusion_record(session="independent-game", qid="31", lp=6500))["ids"][0]
        panel.lab.store.label(held, "1", split="test")
        for mode, sample_id in (("rehearsal", sid), ("held_out", held)):
            body = {"sample_ids": [sample_id], "rounds": 1, "mode": "single", "comparison": "teaching",
                    "teaching_mode": mode, "teaching_ids": [lesson["id"]]}
            status, quote, _ = panel.request("POST", "/api/lab/run/estimate", body)
            assert status == 200, quote
            estimate = quote["estimate"]
            assert estimate["call_limit"] == 2 and not panel.lab.teaching.get(lesson["id"])["hit_count"]
            status, response, _ = panel.request("POST", "/api/lab/run", {**body,
                "snapshot_hash": estimate["snapshot_hash"], "confirm_calls": estimate["call_limit"]})
            assert status == 200, response
            import time
            deadline = time.monotonic() + 8
            while panel.lab.runner.status()["active"] and time.monotonic() < deadline:
                time.sleep(.02)
            run = panel.lab.runner.get_run(response["run"]["run_id"])
            assert run["status"] == "done", run
            assert run["comparison"] == "teaching" and run["teaching_mode"] == mode
            assert run["plugin_version"] == panel.lab._version()
            rows = {row["arm"]: row for row in run["rows"]}
            assert not rows["baseline"]["teaching_ids"] and rows["candidate"]["teaching_ids"] == [lesson["id"]]
            assert rows["candidate"]["execution_evidence"] == "bridge_write_only_no_client_receipt"
        assert len(panel.calls) == 4
        assert sum("TEACHING_REASON" in call["prompt"] for call in panel.calls) == 2
        assert not panel.lab.teaching.get(lesson["id"])["hit_count"]
    finally:
        panel.close()
