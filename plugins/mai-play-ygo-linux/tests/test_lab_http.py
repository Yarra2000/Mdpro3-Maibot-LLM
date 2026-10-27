"""Authenticated loopback HTTP -> real lab store/runner; provider is always fake."""
from __future__ import annotations

import asyncio
import http.client
import importlib
import json
from pathlib import Path
import sys
import threading
import time
import types

import pytest

from test_lab_store import sample


ROOT = Path(__file__).resolve().parents[1]
PACKAGE = "mai_play_lab_http_tests"
package = types.ModuleType(PACKAGE)
package.__path__ = [str(ROOT)]
sys.modules.setdefault(PACKAGE, package)
webui = importlib.import_module(PACKAGE + ".webui")
service = importlib.import_module(PACKAGE + ".train.lab")
SECRET = "loopback-only-test-panel-key"
HEADERS = {"X-API-Key": SECRET, "X-YGO-Lab": "1", "Content-Type": "application/json"}


class Harness:
    def __init__(self, path, monkeypatch, *, port=0):
        self.calls = []
        self.closed = 0
        self.block = False
        self.started = threading.Event()
        self.loop = asyncio.new_event_loop()
        ready = threading.Event()

        def run_loop():
            asyncio.set_event_loop(self.loop)
            self.loop.call_soon(ready.set)
            self.loop.run_forever()
            self.loop.close()

        self.thread = threading.Thread(target=run_loop, daemon=True)
        self.thread.start()
        assert ready.wait(5)
        self.plugin = types.SimpleNamespace(
            ctx=types.SimpleNamespace(paths=types.SimpleNamespace(data_dir=str(path))),
            config=types.SimpleNamespace(
                llm=types.SimpleNamespace(decision_api_enabled=True,
                    decision_api_base_url="https://provider.invalid/v1", decision_api_key="DUMMY_PROVIDER_SECRET",
                    decision_api_model="fake-lab-model", decision_api_extra_body="{}", decision_timeout_ms=10000),
                duel=types.SimpleNamespace(brain_max_tokens=100),
                combo_knowledge=types.SimpleNamespace(enabled=False)),
            _card_db=None, _rooms={}, _duel_slot=None, _unloading=False,
            _run_on_plugin_loop=lambda coro: asyncio.run_coroutine_threadsafe(coro, self.loop).result(timeout=10),
        )
        harness = self

        class FakeClient:
            def __init__(self, settings):
                self.settings = settings

            async def generate(self, prompt, **kwargs):
                harness.calls.append({"prompt": prompt, "kwargs": kwargs})
                harness.started.set()
                if harness.block:
                    await asyncio.Event().wait()
                return {"success": True, "response": "1"}

            async def close(self):
                harness.closed += 1

        monkeypatch.setattr(service, "DirectModelClient", FakeClient)
        self.lab = service.DecisionLab(self.plugin)
        self.plugin._decision_lab = self.lab
        self.server = webui.WebUIServer(self.plugin, host="127.0.0.1", port=port,
                                        api_key=SECRET, key_source="test", logger=None)
        assert self.server.start()
        self.port = self.server.bound_port

    def close(self):
        self.server.stop_now()
        asyncio.run_coroutine_threadsafe(self.lab.shutdown(), self.loop).result(timeout=10)
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(timeout=5)
        assert not self.thread.is_alive()

    def request(self, method, path, payload=None, *, headers=None, raw=None):
        headers = dict(HEADERS if headers is None else headers)
        body = raw if raw is not None else (json.dumps(payload, ensure_ascii=False).encode() if payload is not None else None)
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        try:
            connection.request(method, path, body=body, headers=headers)
            response = connection.getresponse()
            result = response.read().decode("utf-8")
            data = json.loads(result) if "application/json" in response.getheader("Content-Type", "") else result
            return response.status, data, dict(response.getheaders())
        finally:
            connection.close()

    def import_sample(self, row=None):
        status, data, _ = self.request("POST", "/api/lab/import", {
            "filename": "sample.json", "content": json.dumps([row or sample()], ensure_ascii=False)})
        assert status == 200 and data["inserted"] == 1, data
        return data["ids"][0]

    def label(self, sid, answer="1", split="test"):
        status, data, _ = self.request("POST", f"/api/lab/sample/{sid}/label", {
            "accepted_answers": [answer], "note": "NOTE_MUST_NOT_ENTER_MODEL_CONTEXT", "split": split})
        assert status == 200 and data["sample"]["labeled"], data
        return data

    def estimate(self, ids):
        status, data, _ = self.request("POST", "/api/lab/run/estimate", {"sample_ids": ids, "rounds": 1, "mode": "single"})
        assert status == 200, data
        return {"sample_ids": ids, "rounds": 1, "mode": "single", "confirm_calls": data["estimate"]["call_limit"],
                "snapshot_hash": data["estimate"]["snapshot_hash"]}

    def finished(self, run_id):
        for _ in range(100):
            status, data, _ = self.request("GET", "/api/lab/run/" + run_id)
            assert status == 200, data
            if data["run"]["status"] not in {"running", "cancelling"}:
                return data["run"]
            time.sleep(.01)
        raise AssertionError("fake run did not finish")


@pytest.fixture
def panel(tmp_path, monkeypatch):
    harness = Harness(tmp_path, monkeypatch)
    try:
        yield harness
    finally:
        harness.close()


def test_lab_authentication_precedes_body_read_and_custom_header_is_required(panel):
    status, _, _ = panel.request("GET", "/api/lab", headers={})
    assert status == 401
    status, _, _ = panel.request("POST", "/api/lab/run", raw=b"", headers={"Content-Length": str(99 * 1024 * 1024)})
    assert status == 401
    status, _, _ = panel.request("POST", "/api/lab/import", {}, headers={"X-API-Key": SECRET, "Content-Type": "application/json"})
    assert status == 403
    cookie = {"Cookie": f"{webui.COOKIE_NAME}={SECRET}"}
    status, data, headers = panel.request("GET", "/api/lab", headers=cookie)
    assert status == 200 and data["ok"]
    assert "Access-Control-Allow-Origin" not in headers
    status, _, _ = panel.request("POST", "/api/lab/run", {}, headers={**cookie, "Content-Type": "application/json"})
    assert status == 403
    status, page, _ = panel.request("GET", "/")
    assert status == 200 and 'id="view-lab"' in page and 'data-tab="lab"' in page
    assert panel.calls == []


@pytest.mark.parametrize("raw", [b"{", b"[]", b"null", b'{"x":NaN}', b"\xff"])
def test_lab_rejects_invalid_json_without_side_effects(panel, raw):
    status, data, _ = panel.request("POST", "/api/lab/import", raw=raw)
    assert status == 400 and not data["ok"]
    assert panel.lab.store.list_samples()["total"] == 0 and panel.calls == []


@pytest.mark.parametrize("extra,status_expected", [
    ({"Content-Length": str(12 * 1024 * 1024 + 1)}, 413),
    ({"Content-Length": "-1"}, 400),
    ({"Content-Length": "garbage"}, 400),
    ({"Transfer-Encoding": "chunked"}, 400),
    ({"Content-Type": "text/plain"}, 400),
])
def test_lab_bounds_request_framing_before_reading(panel, extra, status_expected):
    status, data, _ = panel.request("POST", "/api/lab/import", raw=b"{}", headers={**HEADERS, **extra})
    assert status == status_expected and not data["ok"]
    assert panel.calls == []


@pytest.mark.parametrize("payload", [
    {"source_id": "../../config.toml"},
    {"filename": "../secret.json", "content": "{}"},
    {"filename": "C:\\secret.json", "content": "{}"},
    {"filename": "safe.json", "content": "C:/private/keys.json"},
    {"filename": "safe.json", "content": {"path": "/etc/passwd"}},
])
def test_lab_import_accepts_data_not_server_paths(panel, payload):
    status, data, _ = panel.request("POST", "/api/lab/import", payload)
    assert status == 400 and not data["ok"]
    assert panel.lab.store.list_samples()["total"] == 0 and panel.calls == []


def test_lab_server_import_annotation_export_and_two_arm_http_run(panel):
    brain = panel.lab.workspace / "brain"
    brain.mkdir()
    records = [{"event": "model_question", "question_id": "1", "question": sample()["question"]},
               {"event": "model_answer_written", "question_id": "1", "answer": "2", "model_original_answer": "2"}]
    (brain / "room-test.decisions.jsonl").write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in records), encoding="utf-8")
    status, listing, _ = panel.request("GET", "/api/lab")
    assert status == 200 and len(listing["sources"]) == 1
    source = listing["sources"][0]
    assert source["label"] == "room-test.decisions.jsonl" and "path" not in source
    assert "DUMMY_PROVIDER_SECRET" not in json.dumps(listing)
    status, imported, _ = panel.request("POST", "/api/lab/import", {"source_id": source["id"]})
    assert status == 200 and imported["inserted"] == 1
    sid = imported["ids"][0]
    status, detail, _ = panel.request("GET", f"/api/lab/sample/{sid}")
    assert status == 200 and detail["sample"]["recorded_answer"] == "2"
    assert detail["sample"]["accepted_answers"] == []
    assert detail["sample"]["board_text"] and detail["sample"]["choices_text"]
    panel.label(sid, "1")
    status, listing, _ = panel.request("GET", "/api/lab?labeled=yes&offset=0&limit=1")
    assert status == 200 and listing["total"] == 1 and len(listing["samples"]) == 1
    status, unlabeled, _ = panel.request("GET", "/api/lab?labeled=no")
    assert status == 200 and unlabeled["total"] == 0
    status, exported, _ = panel.request("GET", "/api/lab/export?split=test")
    assert status == 200 and exported["count"] == 1, exported
    example = json.loads(exported["content"])
    assert example["messages"][-1] == {"role": "assistant", "content": "1"}
    assert "NOTE_MUST_NOT_ENTER_MODEL_CONTEXT" not in example["messages"][0]["content"]
    assert panel.calls == []
    payload = panel.estimate([sid])
    assert payload["confirm_calls"] == 2 and panel.calls == []
    status, started, _ = panel.request("POST", "/api/lab/run", payload)
    assert status == 200, started
    run = panel.finished(started["run"]["run_id"])
    assert run["status"] == "done" and run["completed_calls"] == 2
    assert {row["arm"] for row in run["rows"]} == {"baseline", "candidate"}
    assert all(row["raw_label_hit"] is True for row in run["rows"])
    assert len(panel.calls) == panel.closed == 2
    assert all("NOTE_MUST_NOT_ENTER_MODEL_CONTEXT" not in call["prompt"] for call in panel.calls)
    assert "DUMMY_PROVIDER_SECRET" not in json.dumps(run)
    assert panel.plugin.config.llm.decision_api_model == "fake-lab-model"


def test_lab_start_requires_fresh_snapshot_exact_budget_and_idle_duel(panel):
    sid = panel.import_sample()
    panel.label(sid)
    payload = panel.estimate([sid])
    for changes in ({"confirm_calls": 3}, {"snapshot_hash": "stale"}):
        status, data, _ = panel.request("POST", "/api/lab/run", {**payload, **changes})
        assert status == 400 and not data["ok"]
    panel.label(sid, "2")
    status, data, _ = panel.request("POST", "/api/lab/run", payload)
    assert status == 400 and not data["ok"]
    payload = panel.estimate([sid])
    panel.plugin._rooms = {"live-room": object()}
    status, data, _ = panel.request("POST", "/api/lab/run", payload)
    assert status == 400 and not data["ok"]
    assert panel.calls == []


def test_lab_cancel_stops_fake_inflight_request_and_blocks_second_start(panel):
    sid = panel.import_sample()
    panel.label(sid)
    payload = panel.estimate([sid])
    panel.block = True
    status, started, _ = panel.request("POST", "/api/lab/run", payload)
    assert status == 200 and panel.started.wait(5)
    status, second, _ = panel.request("POST", "/api/lab/run", payload)
    assert status == 400 and not second["ok"]
    run_id = started["run"]["run_id"]
    status, cancelled, _ = panel.request("POST", f"/api/lab/run/{run_id}/cancel", {})
    assert status == 200 and cancelled["run"]["status"] == "cancelled"
    assert len(panel.calls) == panel.closed == 1
    assert panel.finished(run_id)["status"] == "cancelled"


@pytest.mark.parametrize("path", ["/api/lab?labeled=wrong", "/api/lab?limit=not-int", "/api/lab/export?split=both", "/api/lab/sample/../../secrets", "/api/lab/run/../../secrets"])
def test_lab_query_and_identifier_boundaries_are_handled(panel, path):
    status, data, _ = panel.request("GET", path)
    assert status == 400 and not data["ok"]
    assert panel.calls == []


def test_lab_rejects_nine_samples_before_any_model_request(panel):
    rows = [sample(str(i), turn=i) for i in range(1, 10)]
    status, imported, _ = panel.request("POST", "/api/lab/import", {"filename": "nine.json", "content": json.dumps(rows)})
    assert status == 200 and imported["inserted"] == 9
    for sid in imported["ids"]:
        panel.label(sid)
    status, data, _ = panel.request("POST", "/api/lab/run/estimate", {"sample_ids": imported["ids"], "rounds": 1, "mode": "single"})
    assert status == 400 and not data["ok"]
    assert panel.calls == []


@pytest.mark.parametrize("changes", [{"accepted_answers": ["1,2"]}, {"accepted_answers": ["99"]}, {"accepted_answers": 1}, {"split": "both"}, {"note": ["not text"]}])
def test_lab_bad_labels_are_rejected_without_changing_sample(panel, changes):
    sid = panel.import_sample()
    before = panel.lab.store.detail(sid)
    status, data, _ = panel.request("POST", f"/api/lab/sample/{sid}/label", {
        "accepted_answers": ["1"], "note": "", "split": "test", **changes})
    assert status == 400 and not data["ok"]
    assert panel.lab.store.detail(sid) == before
    assert panel.calls == []
