"""Read and answer an isolated duel's local mailbox without hiding prompt context.

This tool neither opens a room nor contacts SSH/model services. Client consumption
means an actual WindBot ``answer_read`` receipt, not server acceptance.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import json
import math
import os
from pathlib import Path
import sys
import time
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from duel.brain_bridge import BrainBridge
from duel.decision_audit import read_events


MAX_JSON_BYTES = 64 * 1024 * 1024


class MailboxError(ValueError):
    """The request cannot safely be read or answered."""


def request_fingerprint(request: dict) -> str:
    """Bind a reply to the complete published request, including prompt/session."""
    body = json.dumps(request, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def _number(value):
    return float(value) if type(value) in (int, float) and math.isfinite(value) else None


class ManualDuelMailbox:
    def __init__(self, output_dir, *, prefix="brain", session_id=None, now=time.time,
                 status_max_age=60.0):
        self.directory = Path(output_dir)
        if not self.directory.is_dir():
            raise MailboxError("output_dir must be an existing local or mounted directory")
        if not prefix or Path(prefix).name != prefix or any(c in prefix for c in "/\\"):
            raise MailboxError("prefix must be a filename, not a path")
        self.prefix = prefix
        self.session_id = None if session_id is None else str(session_id)
        self.now = now
        self.status_max_age = float(status_max_age)

    def _json(self, name):
        path = self.directory / name
        try:
            if path.stat().st_size > MAX_JSON_BYTES:
                raise MailboxError(f"{name}: file too large")
            value = json.loads(path.read_text(encoding="utf-8-sig"))
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as exc:
            raise MailboxError(f"{name}: unreadable JSON ({type(exc).__name__})") from exc
        if not isinstance(value, dict):
            raise MailboxError(f"{name}: expected a JSON object")
        return value

    def _check_session(self, value, *, required=False, request=None):
        expected = self.session_id
        if expected is None and request is not None and request.get("session_id") is not None:
            expected = str(request["session_id"])
        actual = value.get("session_id")
        if expected is not None and (required or actual is not None):
            if actual is None or str(actual) != expected:
                raise MailboxError("session_id does not match the requested session")

    def _terminal(self, request=None):
        result = self._json("result.json")
        if result is not None:
            self._check_session(result, required=True, request=request)
            if "outcome" not in result and not isinstance(result.get("result"), dict):
                raise MailboxError("result.json has no terminal result")
            # A runner writes this artifact in finally, including failed/aborted games.
            return {"state": "game_finished", "source": "result.json", "result": {
                k: result[k] for k in ("session_id", "outcome", "turns", "stats", "result") if k in result
            }, "server_acceptance_confirmed": False}
        status = self._json("status.json")
        if status and status.get("finished") is True:
            self._check_session(status, required=True, request=request)
            return {"state": "game_finished", "source": "status.json", "result": None,
                    "server_acceptance_confirmed": False}
        return None

    def _events(self, suffix):
        try:
            return read_events(self.directory / (self.prefix + suffix))
        except (OSError, ValueError) as exc:
            raise MailboxError(f"{self.prefix}{suffix}: unreadable audit ({type(exc).__name__})") from exc

    @staticmethod
    def _fresh(row, request, *, engine=False):
        """Question IDs restart each game: receipts must also postdate this request."""
        created = _number(request.get("created"))
        timestamp = _number(row.get("created_at_ms" if engine else "created_at"))
        if engine and timestamp is not None:
            timestamp /= 1000
        # The C# journal stores integer milliseconds; allow only that rounding loss.
        tolerance = 0.001 if engine else 0
        if created is None or timestamp is None or timestamp + tolerance < created:
            return False
        sid = request.get("session_id")
        return row.get("session_id") is None or sid is not None and str(row["session_id"]) == str(sid)

    @staticmethod
    def _normalize(request, answer):
        if not isinstance(answer, str):
            return None
        try:
            return BrainBridge._normalize_answer(request["kind"], answer, request["question"])
        except (KeyError, ValueError, TypeError):
            return None

    def inspect(self):
        """Return the current question again until it is submitted/consumed/finished.

        No read cursor is stored. ``request.prompt`` is returned byte-for-byte as
        a Python string; JSON encoding may escape newlines but removes no content.
        """
        try:
            # A request's session binds terminal artifacts even when the CLI caller
            # omitted --session-id. Legacy per-game directories can remain unbound.
            request = self._json("request.json")
            terminal = self._terminal(request)
            if terminal:
                return terminal
            if not request:
                return {"state": "unknown", "reason": "no_current_request"}
            self._check_session(request, required=True)
            qid = request.get("id")
            question = request.get("question")
            if (not isinstance(qid, str) or not qid or not isinstance(question, dict)
                    or question.get("id") != qid or question.get("kind") != request.get("kind")
                    or not isinstance(request.get("prompt"), str)):
                raise MailboxError("request.json has inconsistent id/kind/question/prompt")
            fingerprint = request_fingerprint(request)
            report = {"state": "awaiting_model", "request": request,
                      "request_fingerprint": fingerprint, "question_id": qid,
                      "session_id": request.get("session_id"), "client_ack": None,
                      "response_observed": False, "server_acceptance_confirmed": False}
            model = [r for r in self._events(".decisions.jsonl")
                     if str(r.get("question_id")) == qid and self._fresh(r, request)]
            engine = [r for r in self._events(".trace.jsonl") if self._fresh(r, request, engine=True)]
            related = [r for r in engine if str(r.get("question_id")) == qid]
            read = [r for r in related if r.get("event") == "answer_read"]
            writes = [r for r in model if r.get("event") == "model_answer_written"]
            failures = [r for r in model if r.get("event") == "model_failed"]
            fallbacks = [r for r in engine if r.get("event") == "fallback"
                         and str(r.get("related_question_id")) == qid]
            report["response_observed"] = any(r.get("event") == "wire_response_queued"
                and qid in [str(x) for x in r.get("question_ids", [])] for r in engine)

            pending = self._json("reply.json")
            submission = self._json("manual-mailbox-submission.json")
            answers = []
            if pending is not None:
                if str(pending.get("id")) != qid:
                    raise MailboxError("reply.json belongs to a different question")
                if request.get("session_id") is not None and pending.get("session_id") != request["session_id"]:
                    raise MailboxError("reply.json belongs to another or unspecified session")
                if "request_fingerprint" not in pending:
                    raise MailboxError("reply.json is unbound to the current request (missing request_fingerprint)")
                if pending["request_fingerprint"] != fingerprint:
                    raise MailboxError("reply.json belongs to a different request revision")
                answers.append(("reply.json", pending.get("answer")))
            if submission and submission.get("request_fingerprint") == fingerprint:
                answers.append(("manual-mailbox-submission.json", submission.get("answer")))
            if writes:
                answers.append((self.prefix + ".decisions.jsonl", writes[-1].get("answer")))
            if read:
                answers.append((self.prefix + ".trace.jsonl", read[-1].get("answer")))
            normalized = [(source, self._normalize(request, answer)) for source, answer in answers]
            if any(answer is None for _, answer in normalized):
                raise MailboxError("an observed answer is not legal for the current request")
            if len({answer for _, answer in normalized}) > 1:
                raise MailboxError("submitted/model/client answers disagree")
            if normalized:
                report.update(state="reply_submitted", answer=normalized[-1][1],
                              submission_sources=[source for source, _ in normalized])
            if read:
                report.update(state="client_consumed", client_ack={k: read[-1].get(k) for k in
                    ("event", "question_id", "answer", "created_at_ms", "sequence")})
            if failures or fallbacks:
                report.update(state="unknown", reason="model_failure_or_client_fallback",
                    model_failure=failures[-1].get("status") if failures else None,
                    fallback_reasons=[r.get("reason") for r in fallbacks])
            deadline = _number(request.get("expires_at"))
            if report["state"] == "awaiting_model" and deadline is not None and self.now() >= deadline:
                report.update(state="unknown", reason="request_expired")
            status = self._json("status.json")
            if status:
                self._check_session(status, request=request)
                updated = _number(status.get("updated"))
                if report["state"] == "awaiting_model" and updated is not None and self.now() - updated > self.status_max_age:
                    report.update(state="unknown", reason="runner_status_stale")
            # Prefer completion published during the reads and detect a concurrent new question.
            current = self._json("request.json")
            terminal = self._terminal(current or request)
            if terminal:
                return terminal
            if current is None or request_fingerprint(current) != fingerprint:
                return {"state": "unknown", "reason": "request_changed_during_read"}
            return report
        except MailboxError as exc:
            return {"state": "unknown", "reason": str(exc)}

    @contextmanager
    def _writer_lock(self):
        path = self.directory / ".manual-duel-mailbox.lock"
        try:
            descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError as exc:
            raise MailboxError("another mailbox writer holds the lock") from exc
        try:
            os.close(descriptor)
            yield
        finally:
            path.unlink(missing_ok=True)

    def _atomic_json(self, name, data):
        path = self.directory / name
        temp = self.directory / ("." + name + "." + uuid.uuid4().hex + ".tmp")
        try:
            with temp.open("x", encoding="utf-8", newline="\n") as handle:
                json.dump(data, handle, ensure_ascii=False, indent=2)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)

    def submit(self, question_id, answer, *, note=""):
        """Normalize and publish once; a second submission never overwrites the first."""
        with self._writer_lock():
            current = self.inspect()
            if current["state"] != "awaiting_model":
                raise MailboxError("cannot reply while state is " + current["state"])
            if str(question_id) != current["question_id"]:
                raise MailboxError("stale question_id")
            request = current["request"]
            normalized = self._normalize(request, answer)
            if normalized is None:
                raise MailboxError("answer is not a legal candidate for this request")
            payload = {"id": request["id"], "answer": normalized, "note": str(note),
                       "submitted_at": self.now(), "submission_id": uuid.uuid4().hex,
                       "request_fingerprint": current["request_fingerprint"]}
            if request.get("session_id") is not None:
                payload["session_id"] = request["session_id"]
            latest = self.inspect()
            if (latest["state"] != "awaiting_model"
                    or latest.get("request_fingerprint") != current["request_fingerprint"]):
                raise MailboxError("request changed or game finished before submission")
            self._atomic_json("reply.json", payload)
            # Persist publication evidence across the runner's deletion of reply.json.
            self._atomic_json("manual-mailbox-submission.json", payload)
            return self.inspect()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--prefix", default="brain")
    parser.add_argument("--session-id")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("read", help="show current state and complete original prompt")
    commands.add_parser("status", help="show state and receipts without the large request body")
    reply = commands.add_parser("reply", help="validate and submit an answer once")
    reply.add_argument("question_id")
    reply.add_argument("answer")
    reply.add_argument("--note", default="")
    args = parser.parse_args(argv)
    try:
        mailbox = ManualDuelMailbox(args.output_dir, prefix=args.prefix, session_id=args.session_id)
        report = mailbox.submit(args.question_id, args.answer, note=args.note) if args.command == "reply" else mailbox.inspect()
        if args.command == "status":
            report.pop("request", None)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    except (MailboxError, OSError) as exc:
        print(json.dumps({"state": "unknown", "error": str(exc)}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
