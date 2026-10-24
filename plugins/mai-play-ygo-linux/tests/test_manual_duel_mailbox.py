"""Manual mailboxes preserve context and report only evidenced lifecycle states."""
from pathlib import Path
import json
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.manual_duel_mailbox import MailboxError, ManualDuelMailbox, main, request_fingerprint


def write(directory, name, value):
    (directory / name).write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def question(directory, *, qid="42", session_id=None, created=100.0):
    request = {"id": qid, "kind": "select_position", "created": created,
               "question": {"id": qid, "kind": "select_position",
                            "option": "1;表侧攻击表示\n2;表侧守备表示"},
               "state": {"turn_player": 1},
               "prompt": "【Combo路线引擎：当前步骤】\n保留路线\n【本局整体卡组预览】\n卡表\n"
                         "你是游戏王对局决策者。\n【可见区域】\n原持有者/素材/指示物\n"}
    if session_id is not None:
        request["session_id"] = session_id
    write(directory, "request.json", request)
    return request


def journal(directory, suffix, events):
    (directory / ("brain" + suffix)).write_text("".join(json.dumps({"schema": 1, **row}) + "\n"
        for row in events), encoding="utf-8")


def mailbox(directory, **kwargs):
    return ManualDuelMailbox(directory, now=lambda: 101.0, **kwargs)


def test_read_preserves_full_prompt_and_repeats_unanswered_question(tmp_path):
    request = question(tmp_path)
    (tmp_path / "last-request-id.txt").write_text("42")
    first, second = mailbox(tmp_path).inspect(), mailbox(tmp_path).inspect()
    assert first == second
    assert first["state"] == "awaiting_model"
    assert first["request"]["prompt"] == request["prompt"]
    assert first["request"]["state"]["turn_player"] == 1
    assert set(p.name for p in tmp_path.iterdir()) == {"request.json", "last-request-id.txt"}


def test_game_finished_takes_precedence_over_stale_status_and_pending_question(tmp_path):
    question(tmp_path)
    write(tmp_path, "status.json", {"finished": False, "stats": {"asked": 42, "answered": 41}})
    write(tmp_path, "result.json", {"outcome": "finished", "result": {"finished": True, "reason": "投降"}})
    result = mailbox(tmp_path).inspect()
    assert result["state"] == "game_finished" and result["source"] == "result.json"
    with pytest.raises(MailboxError, match="game_finished"):
        mailbox(tmp_path).submit("42", "1")
    assert not (tmp_path / "reply.json").exists()


def test_submit_is_normalized_and_not_a_client_ack(tmp_path):
    request = question(tmp_path, session_id="round4")
    report = mailbox(tmp_path, session_id="round4").submit("42", " 2 ", note="守备")
    reply = json.loads((tmp_path / "reply.json").read_text(encoding="utf-8"))
    assert reply["answer"] == "2" and reply["session_id"] == "round4"
    assert reply["request_fingerprint"] == request_fingerprint(request)
    assert report["state"] == "reply_submitted" and report["client_ack"] is None
    assert not report["server_acceptance_confirmed"]
    # The generator deleting the transport file is not evidence that WindBot read .a.
    (tmp_path / "reply.json").unlink()
    assert mailbox(tmp_path).inspect()["state"] == "reply_submitted"
    with pytest.raises(MailboxError, match="reply_submitted"):
        mailbox(tmp_path).submit("42", "1")


@pytest.mark.parametrize("qid,answer", [("41", "1"), ("42", "9"), ("42", "0"), ("42", "yes")])
def test_stale_or_illegal_reply_is_not_published(tmp_path, qid, answer):
    question(tmp_path)
    with pytest.raises(MailboxError):
        mailbox(tmp_path).submit(qid, answer)
    assert not (tmp_path / "reply.json").exists()
    assert not (tmp_path / ".manual-duel-mailbox.lock").exists()


def test_optional_session_check_is_strict_when_requested(tmp_path):
    question(tmp_path, session_id="new-game")
    assert mailbox(tmp_path, session_id="old-game").inspect()["state"] == "unknown"
    with pytest.raises(MailboxError):
        mailbox(tmp_path, session_id="old-game").submit("42", "1")
    question(tmp_path)
    assert mailbox(tmp_path, session_id="new-game").inspect()["state"] == "unknown"


def test_unbound_terminal_file_cannot_confirm_an_explicit_session(tmp_path):
    question(tmp_path, session_id="new-game")
    write(tmp_path, "result.json", {"outcome": "finished", "result": {"finished": True}})
    assert mailbox(tmp_path, session_id="new-game").inspect()["state"] == "unknown"
    write(tmp_path, "result.json", {"session_id": "new-game", "outcome": "finished",
                                  "result": {"finished": True}})
    assert mailbox(tmp_path, session_id="new-game").inspect()["state"] == "game_finished"


@pytest.mark.parametrize("filename", ["result.json", "status.json"])
@pytest.mark.parametrize("old_session", [None, "old-game"])
def test_default_session_binding_rejects_old_or_unbound_terminal(tmp_path, filename, old_session):
    question(tmp_path, session_id="new-game")
    terminal = {"outcome": "finished", "finished": True, "result": {"finished": True}}
    if old_session is not None:
        terminal["session_id"] = old_session
    write(tmp_path, filename, terminal)
    report = mailbox(tmp_path).inspect()
    assert report["state"] == "unknown" and "session_id" in report["reason"]
    with pytest.raises(MailboxError, match="unknown"):
        mailbox(tmp_path).submit("42", "1")
    assert not (tmp_path / "reply.json").exists()


@pytest.mark.parametrize("filename", ["result.json", "status.json"])
def test_default_session_binding_accepts_matching_terminal_over_pending_request(tmp_path, filename):
    question(tmp_path, session_id="new-game")
    write(tmp_path, filename, {"session_id": "new-game", "outcome": "finished",
                              "finished": True, "result": {"finished": True}})
    report = mailbox(tmp_path).inspect()
    assert report["state"] == "game_finished" and report["source"] == filename


@pytest.mark.parametrize("pending", [
    {"id": "42", "answer": "2"},
    {"id": "41", "answer": "2"},
    {},
])
def test_unbound_or_stale_pending_reply_is_unknown_and_never_overwritten(tmp_path, pending):
    question(tmp_path, created=200.0)
    write(tmp_path, "reply.json", pending)
    before = (tmp_path / "reply.json").read_bytes()
    report = mailbox(tmp_path).inspect()
    assert report["state"] == "unknown" and "reply.json" in report["reason"]
    with pytest.raises(MailboxError, match="unknown"):
        mailbox(tmp_path).submit("42", "1")
    assert (tmp_path / "reply.json").read_bytes() == before
    assert not (tmp_path / "manual-mailbox-submission.json").exists()


def test_same_question_id_from_older_request_keeps_fingerprint_binding(tmp_path):
    old = question(tmp_path, created=100.0)
    write(tmp_path, "reply.json", {"id": "42", "answer": "2",
                                   "request_fingerprint": request_fingerprint(old)})
    question(tmp_path, created=200.0)
    report = mailbox(tmp_path).inspect()
    assert report["state"] == "unknown" and "different request revision" in report["reason"]


def test_session_change_during_read_does_not_accept_previous_sessions_terminal(tmp_path, monkeypatch):
    question(tmp_path, session_id="old-game")
    box = mailbox(tmp_path)
    original = box._events

    def events(suffix):
        question(tmp_path, session_id="new-game", created=101.0)
        write(tmp_path, "result.json", {"session_id": "old-game", "outcome": "finished",
                                       "result": {"finished": True}})
        return original(suffix)

    monkeypatch.setattr(box, "_events", events)
    report = box.inspect()
    assert report["state"] == "unknown" and "session_id" in report["reason"]


def test_actual_model_and_native_receipts_distinguish_publication_and_consumption(tmp_path):
    question(tmp_path)
    journal(tmp_path, ".decisions.jsonl", [{"event": "model_answer_written", "question_id": "42",
        "kind": "select_position", "answer": "2", "created_at": 100.2}])
    assert mailbox(tmp_path).inspect()["state"] == "reply_submitted"
    journal(tmp_path, ".trace.jsonl", [{"event": "answer_read", "question_id": 42,
        "answer": "2", "created_at_ms": 100400, "sequence": 15},
        {"event": "wire_response_queued", "question_ids": [42], "payload_hex": "04000000",
         "created_at_ms": 100410}])
    report = mailbox(tmp_path).inspect()
    assert report["state"] == "client_consumed" and report["response_observed"]
    assert report["client_ack"]["event"] == "answer_read"
    assert not report["server_acceptance_confirmed"]


def test_wrong_question_old_game_and_untimed_receipts_are_not_acks(tmp_path):
    question(tmp_path)
    journal(tmp_path, ".trace.jsonl", [
        {"event": "answer_read", "question_id": 41, "answer": "1", "created_at_ms": 100500},
        {"event": "answer_read", "question_id": 42, "answer": "1", "created_at_ms": 99000},
        {"event": "answer_read", "question_id": 42, "answer": "1"},
    ])
    write(tmp_path, "brain.history", {"question_id": 42, "answer": "1", "status": "executed"})
    report = mailbox(tmp_path).inspect()
    assert report["state"] == "awaiting_model" and report["client_ack"] is None


def test_client_millisecond_timestamp_rounding_does_not_lose_a_real_receipt(tmp_path):
    question(tmp_path, created=100.0008)
    journal(tmp_path, ".trace.jsonl", [{"event": "answer_read", "question_id": 42,
        "answer": "1", "created_at_ms": 100000}])
    assert mailbox(tmp_path).inspect()["state"] == "client_consumed"


def test_submit_validates_select_card_quantity_and_candidate_indices(tmp_path):
    request = question(tmp_path)
    request.update(kind="select_card", question={"id": "42", "kind": "select_card",
        "min": "2", "max": "2", "cancelable": "0",
        "option": "1;101;first;0;0;0;4;0\n2;202;second;0;0;0;4;1\n3;303;third;0;0;0;4;2"})
    write(tmp_path, "request.json", request)
    for answer in ("1", "1,1", "1,4"):
        with pytest.raises(MailboxError, match="legal"):
            mailbox(tmp_path).submit("42", answer)
    assert mailbox(tmp_path).submit("42", "1, 3")["answer"] == "1,3"


def test_conflicting_receipt_does_not_claim_our_answer_was_consumed(tmp_path):
    question(tmp_path)
    mailbox(tmp_path).submit("42", "1")
    journal(tmp_path, ".trace.jsonl", [{"event": "answer_read", "question_id": 42,
        "answer": "2", "created_at_ms": 100400}])
    report = mailbox(tmp_path).inspect()
    assert report["state"] == "unknown" and "disagree" in report["reason"]


def test_explicit_failure_or_fallback_is_not_waiting_for_a_human_answer(tmp_path):
    question(tmp_path)
    journal(tmp_path, ".decisions.jsonl", [{"event": "model_failed", "question_id": "42",
        "kind": "select_position", "status": "timeout", "created_at": 100.5}])
    report = mailbox(tmp_path).inspect()
    assert report["state"] == "unknown" and report["model_failure"] == "timeout"
    (tmp_path / "brain.decisions.jsonl").unlink()
    journal(tmp_path, ".trace.jsonl", [{"event": "fallback", "related_question_id": 42,
        "reason": "turn_budget_exhausted", "created_at_ms": 100500}])
    assert mailbox(tmp_path).inspect()["fallback_reasons"] == ["turn_budget_exhausted"]


def test_absent_expired_stale_and_partial_files_report_unknown(tmp_path):
    assert mailbox(tmp_path).inspect() == {"state": "unknown", "reason": "no_current_request"}
    request = question(tmp_path)
    request["expires_at"] = 100.9
    write(tmp_path, "request.json", request)
    assert mailbox(tmp_path).inspect()["reason"] == "request_expired"
    question(tmp_path)
    write(tmp_path, "status.json", {"finished": False, "updated": 1})
    assert mailbox(tmp_path).inspect()["reason"] == "runner_status_stale"
    (tmp_path / "request.json").write_text('{"id":')
    assert mailbox(tmp_path).inspect()["state"] == "unknown"


def test_game_ending_between_inspections_rejects_submission(tmp_path, monkeypatch):
    question(tmp_path)
    box = mailbox(tmp_path)
    original = box.inspect
    count = 0

    def inspect():
        nonlocal count
        count += 1
        if count == 2:
            write(tmp_path, "result.json", {"outcome": "finished", "result": {"reason": "投降"}})
        return original()

    monkeypatch.setattr(box, "inspect", inspect)
    with pytest.raises(MailboxError, match="finished"):
        box.submit("42", "1")
    assert not (tmp_path / "reply.json").exists()


def test_question_changing_between_inspections_rejects_old_answer(tmp_path, monkeypatch):
    question(tmp_path)
    box = mailbox(tmp_path)
    original = box.inspect
    count = 0

    def inspect():
        nonlocal count
        count += 1
        if count == 2:
            question(tmp_path, qid="43", created=101)
        return original()

    monkeypatch.setattr(box, "inspect", inspect)
    with pytest.raises(MailboxError, match="changed"):
        box.submit("42", "1")
    assert not (tmp_path / "reply.json").exists()


def test_writer_lock_prevents_simultaneous_replies(tmp_path):
    question(tmp_path)
    (tmp_path / ".manual-duel-mailbox.lock").write_text("")
    with pytest.raises(MailboxError, match="writer"):
        mailbox(tmp_path).submit("42", "1")
    assert (tmp_path / ".manual-duel-mailbox.lock").exists()


def test_cli_read_keeps_original_prompt_and_status_omits_only_request_body(tmp_path, capsys):
    request = question(tmp_path)
    assert main(["--output-dir", str(tmp_path), "read"]) == 0
    assert json.loads(capsys.readouterr().out)["request"]["prompt"] == request["prompt"]
    assert main(["--output-dir", str(tmp_path), "status"]) == 0
    assert "request" not in json.loads(capsys.readouterr().out)
