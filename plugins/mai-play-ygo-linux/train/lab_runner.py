"""Cancellable, bounded model comparisons on saved questions, never live duels.

All mutations run on the plugin's asyncio loop. A supplied generate callable must
perform at most one provider request and must propagate cancellation; this class
does not retry or switch providers. HTTP handlers should marshal start/stop onto
that loop. Read methods return detached snapshots suitable for the panel thread.
"""

from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import math
import os
from pathlib import Path
import re
import time
import uuid

from ..duel.board_state import parse_board_state
from ..duel.brain_bridge import BrainBridge, SUPPORTED_KINDS, normalize_decision_style
from ..duel.deck_preview import load_deck_preview
from .experimental_brain_bridge import BrainBridge as ExperimentalBrainBridge
from .experimental_decision_memory import parse_decision_envelope


MAX_CALLS = 32
ARMS = ("baseline", "candidate")
ACTIVE_STATUSES = {"running", "cancelling"}
LIMITATION = ("这是保存题目的模型对照，不是真实内核对战，也不是胜率。单题模式不验证跨步记忆；"
              "连续模式只在实际答复匹配录制答复时继续，其他正确策略的后继未验证。没有客户端回执，不能声称动作已执行或效果结算。"
              "两臂使用相同的决策风格、路线与资源保护配置，仅包含当前可见局面、可选构筑和Combo；不读取历史教训、口述教学或录像检索。")


def _hash(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _copy(value):
    return copy.deepcopy(value)


def _resolve(value):
    return value() if callable(value) else value


def _complete_state(question):
    state = parse_board_state(question.get("state", ""))
    if (any(player["lp"] is None or any(v is None for v in player["counts"].values())
            for player in state.data["players"])
            or len(state.data["chain"]) != state.data["chain_depth"]):
        raise ValueError("测试样本缺少完整局面、双方数量或连锁信息")
    return state


class LabRunner:
    """One task per runner; persisted runs cannot resume paid work after restart."""

    def __init__(self, *, workspace, store, generate, card_db=None, combo_knowledge=None,
                 preview_provider=None, timeout_ms=16000, bridge_options=None):
        self.workspace = Path(workspace)
        self.runs_dir = self.workspace / "lab" / "runs"
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        self.store = store
        self.generate = generate
        self.card_db = card_db
        self.combo_knowledge = combo_knowledge
        self.preview_provider = preview_provider
        self.bridge_options = {} if bridge_options is None else _copy(bridge_options)
        if type(timeout_ms) not in (int, float) or not math.isfinite(timeout_ms) or not 200 <= timeout_ms <= 300000:
            raise ValueError("测试超时必须在200至300000毫秒内")
        self.timeout_ms = float(timeout_ms)
        self._task = None
        self._run = None
        self._loop = None
        # A crashed/previous runner is not resumed. Do not imply a provider
        # request was cancelled remotely; its outcome may be unknown.
        for path in self.runs_dir.glob("*.json"):
            if not re.fullmatch(r"[0-9a-f]{32}\.json", path.name):
                continue
            try:
                row = json.loads(path.read_text(encoding="utf-8"))
                if row.get("status") in ACTIVE_STATUSES:
                    row.update(status="interrupted", finished_at=time.time(),
                               error="服务重新启动，先前请求结果未知；不会自动恢复或重试")
                    self._save(row)
            except (OSError, ValueError, TypeError):
                continue

    def _save(self, run):
        path = self.runs_dir / (run["run_id"] + ".json")
        tmp = path.with_suffix(".tmp")
        with tmp.open("w", encoding="utf-8", newline="\n") as handle:
            json.dump(run, handle, ensure_ascii=False, allow_nan=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)

    def get_run(self, run_id):
        if not isinstance(run_id, str) or not re.fullmatch(r"[0-9a-f]{32}", run_id):
            raise ValueError("测试任务编号无效")
        path = self.runs_dir / (run_id + ".json")
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None

    def list_runs(self, limit=30):
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("任务列表数量须在1至100之间")
        rows = []
        for path in sorted(self.runs_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
            if not re.fullmatch(r"[0-9a-f]{32}\.json", path.name):
                continue
            try:
                row = self.get_run(path.stem)
                if row:
                    rows.append({key: value for key, value in row.items() if key not in {"rows", "frozen_samples"}})
            except (OSError, ValueError):
                continue
            if len(rows) >= limit:
                break
        return rows

    def status(self):
        active = self._task is not None and not self._task.done()
        return {"active": active, "run_id": self._run["run_id"] if active and self._run else None,
                "status": self._run["status"] if active and self._run else "idle", "maximum_calls": MAX_CALLS}

    def _snapshot(self, sample_ids, repeats, mode):
        if type(self.timeout_ms) not in (int, float) or not math.isfinite(self.timeout_ms) or not 200 <= self.timeout_ms <= 300000:
            raise ValueError("测试超时必须在200至300000毫秒内")
        if mode not in {"single", "sequence"} or type(repeats) is not int or repeats not in (1, 2):
            raise ValueError("模式只能是single/sequence，重复次数只能是1或2")
        options = self.bridge_options
        if (not isinstance(options, dict) or set(options) - {"style", "route_engine_enabled", "protect_core_monsters"}
                or not isinstance(options.get("style", "normal"), str)
                or any(type(options.get(key, True)) is not bool for key in ("route_engine_enabled", "protect_core_monsters"))):
            raise ValueError("共享桥接参数仅允许决策风格、路线开关与资源保护开关")
        options = {"style": normalize_decision_style(options.get("style", "normal")),
                   "route_engine_enabled": options.get("route_engine_enabled", True),
                   "protect_core_monsters": options.get("protect_core_monsters", True)}
        if (not isinstance(sample_ids, (list, tuple)) or not sample_ids or len(sample_ids) > 16
                or any(not isinstance(x, str) or not x for x in sample_ids)
                or len(set(sample_ids)) != len(sample_ids)):
            raise ValueError("请选择1至16个不同的样本")
        planned = len(sample_ids) * 2 * repeats
        if planned > MAX_CALLS:
            raise ValueError("单次测试最多32次模型请求，请减少样本或重复次数")
        samples = []
        for sid in sample_ids:
            source = self.store.detail(sid)
            if not isinstance(source, dict):
                raise ValueError("测试样本不存在或已被删除")
            if source.get("split") != "test":
                raise ValueError("只能使用测试集样本；请先按整场将样本划入测试集")
            sample = {key: _copy(source.get(key)) for key in ("id", "session_id", "source", "kind", "question",
                       "recorded_answer", "accepted_answers", "deck_counts")}
            q = sample["question"]
            if (not isinstance(q, dict) or q.get("kind") not in SUPPORTED_KINDS
                    or any(not isinstance(k, str) or not re.fullmatch(r"[a-z_]+", k)
                           or not isinstance(v, str) for k, v in q.items())):
                raise ValueError("样本不是可支持的完整决策题")
            qid = q.get("id", "")
            if not re.fullmatch(r"0|[1-9][0-9]*", qid):
                raise ValueError("样本问题编号必须是规范的非负整数")
            if q["kind"] == "select_turn_order":
                if not sample["deck_counts"] or mode == "sequence":
                    raise ValueError("先后手题须提供完整构筑，且只能独立测试")
            else:
                q = _complete_state(q).question(q)
                sample["question"] = q
            labels = sample["accepted_answers"]
            if not isinstance(labels, list) or len(labels) > 32 or any(not isinstance(x, str) for x in labels):
                raise ValueError("样本标签格式无效")
            normalized = [BrainBridge._normalize_answer(q["kind"], label, q) for label in labels]
            if any(x is None for x in normalized):
                raise ValueError("样本标签不属于当前题合法答案")
            sample["accepted_answers"] = list(dict.fromkeys(normalized))
            recorded = sample["recorded_answer"]
            if recorded is not None:
                if not isinstance(recorded, str):
                    raise ValueError("录制答复格式无效")
                sample["recorded_answer"] = BrainBridge._normalize_answer(q["kind"], recorded, q)
            samples.append(sample)
        if mode == "sequence":
            if not 2 <= len(samples) <= 8:
                raise ValueError("连续测试须选择同一场的2至8题")
            sessions = {s["session_id"] for s in samples}
            if len(sessions) != 1 or not next(iter(sessions)):
                raise ValueError("连续测试的样本必须来自同一场对局")
            samples.sort(key=lambda s: int(s["question"]["id"]))
            ids = [int(s["question"]["id"]) for s in samples]
            if ids != list(range(ids[0], ids[0] + len(ids))):
                raise ValueError("连续测试的问题编号必须连续且不能重复")
            if any(s["recorded_answer"] is None for s in samples):
                raise ValueError("连续测试必须有每一步的合法录制答复，不能猜测后继")
            decks = {_hash(s["deck_counts"]) for s in samples}
            if len(decks) != 1:
                raise ValueError("连续测试的构筑资料必须一致")
        snapshot = {"mode": mode, "repeats": repeats, "samples": samples,
                    "timeout_ms": self.timeout_ms, "maximum_calls": MAX_CALLS, "bridge_options": options}
        return snapshot, _hash(snapshot), planned

    def estimate(self, sample_ids, repeats=1, mode="single"):
        snapshot, digest, planned = self._snapshot(sample_ids, repeats, mode)
        return {"mode": mode, "repeats": repeats, "sample_ids": [s["id"] for s in snapshot["samples"]],
                "samples": len(snapshot["samples"]), "labeled_samples": sum(bool(s["accepted_answers"]) for s in snapshot["samples"]),
                "arms": list(ARMS), "call_limit": planned, "maximum_calls": MAX_CALLS,
                "snapshot_hash": digest, "timeout_ms": self.timeout_ms, "limitations": LIMITATION,
                "bridge_options": _copy(snapshot["bridge_options"]),
                "requires_cost_confirmation": True}

    async def start(self, sample_ids, *, repeats=1, mode="single", expected_snapshot_hash, confirm_calls):
        loop = asyncio.get_running_loop()
        if self._loop is not None and self._loop is not loop:
            raise RuntimeError("测试任务必须在插件主事件循环中运行")
        if self._task is not None and not self._task.done():
            raise ValueError("已有测试任务在运行或取消中")
        snapshot, digest, planned = self._snapshot(sample_ids, repeats, mode)
        if expected_snapshot_hash != digest:
            raise ValueError("样本或标签已变化，请重新预估后确认")
        if type(confirm_calls) is not int or confirm_calls != planned:
            raise ValueError("请先确认本次预估的模型调用上限")
        if not callable(self.generate):
            raise ValueError("没有可用的测试模型接口")
        context = (self.generate, _resolve(self.card_db), _resolve(self.combo_knowledge))
        # No await occurs between checking the slot and reserving it.
        self._loop = loop
        run_id = uuid.uuid4().hex
        self._run = {"run_id": run_id, "status": "running", "mode": mode, "repeats": repeats,
                     "created_at": time.time(), "finished_at": None, "snapshot_hash": digest,
                     "bridge_options": _copy(snapshot["bridge_options"]),
                     "planned_calls": planned, "calls_started": 0, "completed_calls": 0,
                     "rows": [], "series": [], "summary": {}, "frozen_samples": snapshot["samples"],
                     "limitations": LIMITATION, "error": "", "deployed": False}
        self._save(self._run)
        # Capture providers for the whole task. The integration should inject a
        # generate closure bound to one model/configuration, not a fallback chain.
        self._task = loop.create_task(self._execute(snapshot, context), name="ygo-lab-" + run_id)
        return run_id

    async def stop(self, run_id=None):
        if self._loop is not None and asyncio.get_running_loop() is not self._loop:
            raise RuntimeError("停止测试必须在插件主事件循环中运行")
        task = self._task
        run = self._run
        if task is None or task.done():
            return False
        if run_id is not None and run_id != run["run_id"]:
            raise ValueError("指定的测试任务不是正在运行的任务")
        run["status"] = "cancelling"
        self._save(run)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        # Cancellation can happen before the coroutine enters its try/finally.
        if run["status"] in ACTIVE_STATUSES:
            run.update(status="cancelled", finished_at=time.time())
            self._update_summary(run)
            self._save(run)
        return True

    async def shutdown(self):
        await self.stop()

    def _preview(self, sample, directory, card_db):
        if self.preview_provider is not None:
            # Only the sanitized deck counts go to a preview helper; scoring
            # labels and human notes are never model context.
            return self.preview_provider(_copy(sample["deck_counts"]), card_db)
        counts = sample["deck_counts"]
        if counts is None:
            return None
        if not isinstance(counts, dict) or set(counts) != {"main", "extra", "side"}:
            raise ValueError("构筑计数格式无效")
        parts = []
        for zone, marker in (("main", "#main"), ("extra", "#extra"), ("side", "!side")):
            items = counts[zone]
            if not isinstance(items, dict) or len(items) > 60:
                raise ValueError("构筑计数无效")
            cards = []
            for code, amount in sorted(items.items()):
                if (not isinstance(code, str) or not code.isascii() or not code.isdecimal()
                        or not 0 < int(code) <= 0x7fffffff or type(amount) is not int or not 1 <= amount <= 60):
                    raise ValueError("构筑卡号或数量无效")
                cards.extend([code] * amount)
            if zone == "main" and not 40 <= len(cards) <= 60 or zone != "main" and len(cards) > 15:
                raise ValueError("构筑数量不是完整的40至60主卡组及最多15额外/副卡")
            parts.append(marker + "\n" + "\n".join(cards))
        path = directory / "deck.ydk"
        path.write_text("\n".join(parts) + "\n", encoding="utf-8")
        return load_deck_preview(path, card_db)

    def _update_summary(self, run=None):
        run = self._run if run is None else run
        summary = {}
        for arm in ARMS:
            rows = [row for row in run["rows"] if row["arm"] == arm]
            values = sorted(row["latency_ms"] for row in rows)
            summary[arm] = {"calls": len(rows), "labeled_calls": sum(row["raw_label_hit"] is not None for row in rows),
                            "raw_hits": sum(row["raw_label_hit"] is True for row in rows),
                            "effective_hits": sum(row["effective_label_hit"] is True for row in rows),
                            "invalid": sum(row["status"] == "invalid" for row in rows),
                            "timeouts": sum(row["status"] == "timeout" for row in rows),
                            "errors": sum(row["status"] == "error" for row in rows),
                            "cancelled": sum(row["status"] == "cancelled" for row in rows),
                            "guard_changes": sum(bool(row.get("guard", {}).get("changed")) for row in rows),
                            "p95_latency_ms": values[math.ceil(.95 * len(values)) - 1] if values else None}
        run["summary"] = summary
        run["completed_calls"] = len(run["rows"])

    async def _execute(self, snapshot, context):
        generate, card_db, knowledge = context
        timeout_ms = snapshot["timeout_ms"]
        run = self._run
        base = self.runs_dir / run["run_id"]
        try:
            base.mkdir()
            groups = [snapshot["samples"]] if snapshot["mode"] == "sequence" else [[s] for s in snapshot["samples"]]
            for repeat in range(snapshot["repeats"]):
                for group_index, samples in enumerate(groups):
                    order = ARMS if (repeat + group_index) % 2 == 0 else tuple(reversed(ARMS))
                    for arm in order:
                        directory = base / f"r{repeat}-g{group_index}-{arm}"
                        directory.mkdir()
                        prefix = directory / "brain"
                        preview = self._preview(samples[0], directory, card_db)
                        calls_this_question = 0
                        captured = {}

                        async def one_request(prompt):
                            nonlocal calls_this_question
                            if run["status"] == "cancelling":
                                raise asyncio.CancelledError
                            if calls_this_question or run["calls_started"] >= run["planned_calls"] or run["calls_started"] >= MAX_CALLS:
                                raise RuntimeError("测试请求上限已达到，禁止重试")
                            calls_this_question += 1
                            run["calls_started"] += 1
                            captured["prompt_sha256"] = hashlib.sha256(prompt.encode()).hexdigest()
                            self._save(run)
                            try:
                                value = await generate(prompt)
                                if not isinstance(value, str):
                                    raise ValueError("模型答复必须是文本")
                                captured["raw"] = value
                                return value
                            except asyncio.CancelledError:
                                raise
                            except Exception as exc:
                                captured["failure"] = type(exc).__name__
                                raise

                        # The baseline is the actual production implementation.
                        # Experimental constructor arguments never reach it.
                        cls = ExperimentalBrainBridge if arm == "candidate" else BrainBridge
                        options = {**snapshot["bridge_options"], **({"decision_feedback_enabled": True, "decision_plan_enabled": True} if arm == "candidate" else {})}
                        bridge = cls(prefix=prefix, generate=one_request, card_db=card_db,
                                     combo_knowledge=knowledge, deck_preview=preview, cache_size=0,
                                     timeout=timeout_ms / 1000, **options)
                        series = {"arm": arm, "repeat": repeat, "sample_ids": [s["id"] for s in samples],
                                  "status": "running", "visited": 0}
                        run["series"].append(series)
                        for sample in samples:
                            calls_this_question = 0
                            captured.clear()
                            row = await self._decide(bridge, prefix, sample, arm, repeat, captured, timeout_ms)
                            run["rows"].append(row)
                            series["visited"] += 1
                            self._update_summary()
                            self._save(run)
                            if row["status"] == "cancelled" or run["status"] == "cancelling":
                                raise asyncio.CancelledError
                            if row["status"] in {"error", "timeout"}:
                                # Stop this paid task on provider failures; a new
                                # user-confirmed task is required to try again.
                                series["status"] = row["status"]
                                run["status"] = "failed"
                                run["error"] = row["failure"] or row["status"]
                                return
                            if snapshot["mode"] == "sequence" and row["effective_answer"] != sample["recorded_answer"]:
                                series["status"] = "branch_diverged"
                                series["stopped_at_sample"] = sample["id"]
                                break
                        if series["status"] == "running":
                            series["status"] = "completed"
            run["status"] = "done"
        except asyncio.CancelledError:
            run["status"] = "cancelled"
            for series in run["series"]:
                if series["status"] == "running":
                    series["status"] = "cancelled"
            raise
        except Exception as exc:
            run["status"] = "failed"
            run["error"] = type(exc).__name__  # Never store exception text/URLs/credentials.
        finally:
            run["finished_at"] = time.time()
            self._update_summary()
            self._save(run)

    async def _decide(self, bridge, prefix, sample, arm, repeat, captured, timeout_ms):
        question = sample["question"]
        body = "".join(key + "=" + line + "\n" for key, value in question.items() for line in value.split("\n"))
        Path(str(prefix) + ".q").write_text(body, encoding="utf-8")
        before = len(bridge.history())
        started = time.monotonic()
        cancelled = False
        timed_out = False
        try:
            await asyncio.wait_for(bridge._tick(), timeout=timeout_ms / 1000)
        except asyncio.TimeoutError:
            timed_out = True
        except asyncio.CancelledError:
            cancelled = True
        elapsed = (time.monotonic() - started) * 1000
        history = bridge.history()
        entry = history[-1] if len(history) > before else {}
        raw = captured.get("raw")
        action = parse_decision_envelope(raw)["answer"] if arm == "candidate" and raw is not None else raw
        normalized = BrainBridge._normalize_answer(question["kind"], action, question) if isinstance(action, str) else None
        effective = entry.get("answer") if entry.get("status") == "answered" else None
        actual_normalized = BrainBridge._normalize_answer(question["kind"], effective, question) if isinstance(effective, str) else None
        status = {"answered": "answered", "invalid_answer": "invalid", "timeout": "timeout"}.get(entry.get("status"), "error")
        if cancelled:
            status = "cancelled"
        elif timed_out:
            status = "timeout"
        failure = captured.get("failure", "")
        if status != "answered" and not failure:
            failure = {"invalid": "invalid_answer", "timeout": "timeout", "cancelled": "cancelled"}.get(status, "bridge_failed")
        labels = sample["accepted_answers"]
        return {"sample_id": sample["id"], "repeat": repeat, "arm": arm,
                "question_id": question["id"], "kind": question["kind"],
                "raw_response": raw[:8192] if isinstance(raw, str) else None,
                "raw_response_truncated": isinstance(raw, str) and len(raw) > 8192,
                "raw_answer": action[:2048] if isinstance(action, str) else None,
                "normalized_raw_answer": normalized, "effective_answer": effective,
                "raw_legal": normalized is not None, "effective_legal": actual_normalized is not None,
                "raw_label_hit": status == "answered" and normalized in labels if labels else None,
                "effective_label_hit": status == "answered" and actual_normalized in labels if labels else None,
                "latency_ms": elapsed, "status": status, "failure": failure,
                "guard": entry.get("resource_guard") or {}, "decision_memory": entry.get("decision_memory"),
                "prompt_sha256": captured.get("prompt_sha256"), "recorded_answer_match": effective == sample["recorded_answer"],
                "execution_evidence": "bridge_write_only_no_client_receipt",
                "recorded_continuation_not_live": True}
