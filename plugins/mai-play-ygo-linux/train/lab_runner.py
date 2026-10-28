"""Cancellable, bounded model comparisons on saved questions, never live duels.

All mutations run on the plugin's asyncio loop. A supplied generate callable must
perform at most one provider request and must propagate cancellation; this class
does not retry or switch providers. HTTP handlers should marshal start/stop onto
that loop. Read methods return detached snapshots suitable for the panel thread.
"""

from __future__ import annotations

import asyncio
import copy
from dataclasses import asdict
import hashlib
import json
import math
import os
from pathlib import Path
import re
import time
import tempfile
import uuid

from ..duel.board_state import parse_board_state
from ..duel.brain_bridge import BrainBridge, SUPPORTED_KINDS, normalize_decision_style
from ..duel.deck_preview import DeckPreview, load_deck_preview
from .experimental_brain_bridge import BrainBridge as ExperimentalBrainBridge
from .experimental_decision_memory import parse_decision_envelope


MAX_CALLS = 32
ARMS = ("baseline", "candidate")
ACTIVE_STATUSES = {"running", "cancelling"}
LIMITATION = ("这是保存题目的模型对照，不是真实内核对战，也不是胜率。单题模式不验证跨步记忆；"
              "连续模式只在实际答复匹配录制答复时继续，其他正确策略的后继未验证。没有客户端回执，不能声称动作已执行或效果结算。"
              "两臂使用相同的决策风格、路线与资源保护配置，仅包含当前可见局面、可选构筑和Combo；不读取历史教训、口述教学或录像检索。"
              "旧反馈对照使用历史实验桥，可能包含反馈和短计划以外的实现差异，不能把全部结果差异归因于这两项功能。")
TEACHING_LIMITATION = ("这是保存题目的教学关闭/开启对照，不是真实内核对战或胜率。两臂均使用同一生产决策桥、"
                      "风格、路线与资源保护；仅开启臂读取本次确认时冻结的人工教学。没有客户端回执，"
                      "不能声称动作已执行或效果结算；不自动把测试标签、录制答复或样本备注作为教学。")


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
                 preview_provider=None, timeout_ms=16000, bridge_options=None, teaching_store=None):
        self.workspace = Path(workspace)
        self.runs_dir = self.workspace / "lab" / "runs"
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        self.store = store
        self.generate = generate
        self.card_db = card_db
        self.combo_knowledge = combo_knowledge
        self.preview_provider = preview_provider
        self.teaching_store = teaching_store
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
                    rows.append({key: value for key, value in row.items()
                                 if key not in {"rows", "frozen_samples", "frozen_teaching"}})
            except (OSError, ValueError):
                continue
            if len(rows) >= limit:
                break
        return rows

    def status(self):
        active = self._task is not None and not self._task.done()
        return {"active": active, "run_id": self._run["run_id"] if active and self._run else None,
                "status": self._run["status"] if active and self._run else "idle", "maximum_calls": MAX_CALLS}

    def _teaching_snapshot(self, samples, teaching_mode, teaching_ids):
        store = self.teaching_store
        if store is None or not all(callable(getattr(store, key, None))
                                    for key in ("snapshot", "eligibility", "match_evidence")):
            raise ValueError("尚未配置可冻结的人工教学资料库")
        all_lessons = _copy(store.snapshot(include_drafts=True))
        if not isinstance(all_lessons, list) or len(all_lessons) > 1000:
            raise ValueError("教学快照格式无效或超过1000条")
        lessons = [row for row in all_lessons if isinstance(row, dict) and row.get("id") in teaching_ids]
        if {row["id"] for row in lessons} != set(teaching_ids):
            raise ValueError("选中的教学不存在或已被撤销，请重新选择")
        lessons.sort(key=lambda row: row["id"])
        # Freeze all selected lessons, including exclusions and revisions. An
        # unrelated unselected teaching edit does not invalidate this estimate.
        _hash(lessons)
        groups = sorted({sample.get("group_id") for sample in samples if sample.get("group_id")})
        signatures = []
        for sample in samples:
            eligibility = store.eligibility(_copy(sample))
            signature = eligibility.get("source_question_signature") if isinstance(eligibility, dict) else None
            if teaching_mode == "held_out" and not signature:
                raise ValueError("无法核实测试题的独立来源或场景指纹，请使用复习模式")
            if signature:
                signatures.append(signature)
        available, excluded, seen, provenance = [], [], set(), []
        for lesson in lessons:
            if (not isinstance(lesson, dict) or not isinstance(lesson.get("id"), str) or not lesson["id"]
                    or type(lesson.get("revision")) is not int or lesson["revision"] < 1
                    or lesson["id"] in seen):
                raise ValueError("教学快照缺少唯一编号或版本")
            seen.add(lesson["id"])
            ref = {"id": lesson["id"], "revision": lesson["revision"]}
            group = lesson.get("source_group_id")
            signature = lesson.get("source_question_signature")
            reason = None
            if lesson.get("status") not in {"draft", "active"} or lesson.get("eligible") is not True:
                reason = "not_eligible"
            elif teaching_mode == "held_out":
                if not isinstance(group, str) or not group or not isinstance(signature, str) or not signature:
                    reason = "unknown_provenance"
                else:
                    # Import deduplication may merge session groups after a
                    # teaching was saved. Resolve its current canonical group,
                    # while retaining the original signed teaching unchanged.
                    source_id = lesson.get("sample_id")
                    current = self.store.detail(source_id) if isinstance(source_id, str) and source_id else None
                    current_group = current.get("group_id") if isinstance(current, dict) else None
                    current_evidence = store.eligibility(_copy(current)) if isinstance(current, dict) else {}
                    current_signature = current_evidence.get("source_question_signature") if isinstance(current_evidence, dict) else None
                    provenance.append({**ref, "sample_id": source_id, "current_group_id": current_group,
                                       "current_question_signature": current_signature})
                    if not isinstance(current_group, str) or not current_group or not current_signature:
                        reason = "unknown_provenance"
                    elif current_signature != signature:
                        reason = "stale_provenance"
                    elif current_group in groups:
                        reason = "same_source_group"
                    elif signature in signatures:
                        reason = "same_question"
            if reason:
                excluded.append({**ref, "reason": reason})
            else:
                available.append(lesson)
        coverage = []
        card_db = _resolve(self.card_db)
        with tempfile.TemporaryDirectory(prefix="teaching-preview-", dir=self.workspace / "lab") as temporary:
            directory = Path(temporary)
            assert directory.resolve().is_relative_to((self.workspace / "lab").resolve())
            for sample in samples:
                preview = self._preview(sample, directory, card_db)
                if preview is not None and not isinstance(preview, DeckPreview):
                    raise ValueError("教学测试须使用可冻结的完整卡组预览")
                sample["frozen_preview"] = asdict(preview) if preview is not None else None
                evidence = self._match_teaching(store, sample["question"],
                                                preview.fingerprint if preview is not None else "", available)
                coverage.append({"sample_id": sample["id"], **{key: value for key, value in evidence.items() if key != "lines"}})
        return {"mode": teaching_mode, "snapshot_hash": _hash(lessons), "lessons": lessons,
                "eligible_lessons": available, "excluded": excluded,
                "current_source_provenance": provenance,
                "coverage": coverage, "matched_samples": sum(bool(row["ids"]) for row in coverage),
                "coverage_rate": sum(bool(row["ids"]) for row in coverage) / len(samples),
                "source_groups": groups, "source_question_signatures": sorted(set(signatures)),
                "generalization_claimed": False,
                "evaluation_scope": "held_out_saved_questions" if teaching_mode == "held_out" else "rehearsal_not_generalization"}

    @staticmethod
    def _teaching_metadata(teaching):
        if teaching is None:
            return None
        return {key: _copy(teaching[key]) for key in ("mode", "snapshot_hash", "excluded", "source_groups",
                "source_question_signatures", "generalization_claimed", "evaluation_scope", "coverage",
                "matched_samples", "coverage_rate", "current_source_provenance")} | {
                    "total_lessons": len(teaching["lessons"]),
                    "eligible_lessons": [{"id": row["id"], "revision": row["revision"]}
                                         for row in teaching["eligible_lessons"]]}

    @staticmethod
    def _match_teaching(store, question, fingerprint, lessons):
        evidence = store.match_evidence(_copy(question), fingerprint, lessons=_copy(lessons))
        if not isinstance(evidence, dict):
            raise ValueError("教学匹配记录无效")
        lines, ids = evidence.get("lines", ()), evidence.get("ids", ())
        if (not isinstance(lines, (list, tuple)) or not all(isinstance(line, str) for line in lines)
                or not isinstance(ids, (list, tuple)) or any(not isinstance(key, str) for key in ids)
                or len(set(ids)) != len(ids) or not set(ids) <= {row["id"] for row in lessons}
                or bool(lines) != bool(ids)):
            raise ValueError("教学匹配内容与冻结资料不一致")
        details = evidence.get("matches", ())
        if (not isinstance(details, (list, tuple)) or any(not isinstance(item, dict) for item in details)
                or any(item.get("id") not in ids for item in details)
                or len({item.get("id") for item in details}) != len(details)):
            raise ValueError("教学匹配身份记录无效")
        by_id = {item["id"]: item for item in details}
        matches = []
        for lesson in lessons:
            if lesson["id"] not in ids:
                continue
            detail = by_id.get(lesson["id"], {})
            matches.append({"id": lesson["id"], "revision": lesson["revision"],
                            **{key: _copy(detail[key]) for key in ("scope_mode", "candidate_answers", "target_kind", "target")
                               if key in detail}})
        return {"status": "matched" if ids else "missed", "reason": str(evidence.get("reason", ""))[:1024],
                "provider_status": str(evidence.get("status", ""))[:100], "ids": list(ids), "lines": list(lines),
                "matches": matches}

    def _snapshot(self, sample_ids, repeats, mode, comparison="feedback", teaching_mode="held_out", teaching_ids=None):
        if type(self.timeout_ms) not in (int, float) or not math.isfinite(self.timeout_ms) or not 200 <= self.timeout_ms <= 300000:
            raise ValueError("测试超时必须在200至300000毫秒内")
        if mode not in {"single", "sequence"} or type(repeats) is not int or repeats not in (1, 2):
            raise ValueError("模式只能是single/sequence，重复次数只能是1或2")
        if comparison not in {"feedback", "teaching"} or teaching_mode not in {"held_out", "rehearsal"}:
            raise ValueError("对照仅支持feedback/teaching，教学模式仅支持held_out/rehearsal")
        if comparison == "teaching" and mode != "single":
            raise ValueError("教学对照首版仅支持单题；连续测试仍可选择反馈与短计划对照")
        if comparison == "teaching":
            if (not isinstance(teaching_ids, (list, tuple)) or not 1 <= len(teaching_ids) <= 32
                    or any(not isinstance(key, str) or not key for key in teaching_ids)
                    or len(set(teaching_ids)) != len(teaching_ids)):
                raise ValueError("教学对照须选择1至32条不同的教学")
        elif teaching_ids:
            raise ValueError("反馈对照不能同时选择教学资料")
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
            if source.get("split") != "test" and not (comparison == "teaching" and teaching_mode == "rehearsal"
                                                      and source.get("split") == "train"):
                raise ValueError("只能使用测试集样本；请先按整场将样本划入测试集")
            if comparison == "teaching" and teaching_mode == "held_out" and (
                    not isinstance(source.get("group_id"), str) or not source["group_id"]):
                raise ValueError("独立测试必须有可核实的来源group_id，不能只按场次猜测")
            sample = {key: _copy(source.get(key)) for key in ("id", "session_id", "group_id", "split", "source", "kind", "question",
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
        teaching = self._teaching_snapshot(samples, teaching_mode, teaching_ids) if comparison == "teaching" else None
        snapshot = {"mode": mode, "repeats": repeats, "samples": samples, "comparison": comparison,
                    "teaching_mode": teaching_mode, "teaching": teaching, "teaching_ids": sorted(teaching_ids or []),
                    "timeout_ms": self.timeout_ms, "maximum_calls": MAX_CALLS, "bridge_options": options}
        return snapshot, _hash(snapshot), planned

    def estimate(self, sample_ids, repeats=1, mode="single", comparison="feedback", teaching_mode="held_out", teaching_ids=None):
        snapshot, digest, planned = self._snapshot(sample_ids, repeats, mode, comparison, teaching_mode, teaching_ids)
        return {"mode": mode, "repeats": repeats, "sample_ids": [s["id"] for s in snapshot["samples"]],
                "comparison": comparison, "teaching_mode": teaching_mode,
                "teaching_ids": snapshot["teaching_ids"],
                "teaching": self._teaching_metadata(snapshot["teaching"]),
                "samples": len(snapshot["samples"]), "labeled_samples": sum(bool(s["accepted_answers"]) for s in snapshot["samples"]),
                "arms": list(ARMS), "call_limit": planned, "maximum_calls": MAX_CALLS,
                "snapshot_hash": digest, "timeout_ms": self.timeout_ms,
                "limitations": TEACHING_LIMITATION + ("复习已教题，结果不代表泛化提升。" if teaching_mode == "rehearsal" else
                               "独立测试排除同来源分组及直接相同题的教学。") if comparison == "teaching" else LIMITATION,
                "bridge_options": _copy(snapshot["bridge_options"]),
                "requires_cost_confirmation": True}

    async def start(self, sample_ids, *, repeats=1, mode="single", comparison="feedback", teaching_mode="held_out",
                    teaching_ids=None, expected_snapshot_hash, confirm_calls):
        loop = asyncio.get_running_loop()
        if self._loop is not None and self._loop is not loop:
            raise RuntimeError("测试任务必须在插件主事件循环中运行")
        if self._task is not None and not self._task.done():
            raise ValueError("已有测试任务在运行或取消中")
        snapshot, digest, planned = self._snapshot(sample_ids, repeats, mode, comparison, teaching_mode, teaching_ids)
        if expected_snapshot_hash != digest:
            raise ValueError("样本、标签或教学资料已变化，请重新预估后确认")
        if comparison == "teaching" and not snapshot["teaching"]["matched_samples"]:
            raise ValueError("所选教学对测试题没有覆盖，不启动模型计费；请选可适用的教学或使用复习模式")
        if type(confirm_calls) is not int or confirm_calls != planned:
            raise ValueError("请先确认本次预估的模型调用上限")
        if not callable(self.generate):
            raise ValueError("没有可用的测试模型接口")
        context = (self.generate, _resolve(self.card_db), _resolve(self.combo_knowledge), self.teaching_store)
        # No await occurs between checking the slot and reserving it.
        self._loop = loop
        run_id = uuid.uuid4().hex
        self._run = {"run_id": run_id, "status": "running", "mode": mode, "repeats": repeats,
                     "comparison": comparison, "teaching_mode": teaching_mode,
                     "teaching_ids": snapshot["teaching_ids"],
                     "teaching": self._teaching_metadata(snapshot["teaching"]),
                     "frozen_teaching": _copy(snapshot["teaching"]),
                     "created_at": time.time(), "finished_at": None, "snapshot_hash": digest,
                     "bridge_options": _copy(snapshot["bridge_options"]),
                     "planned_calls": planned, "calls_started": 0, "completed_calls": 0,
                     "rows": [], "series": [], "summary": {}, "frozen_samples": snapshot["samples"],
                     "limitations": TEACHING_LIMITATION + ("复习已教题，结果不代表泛化提升。" if teaching_mode == "rehearsal" else
                                    "独立测试排除同来源分组及直接相同题的教学。") if comparison == "teaching" else LIMITATION,
                     "error": "", "deployed": False}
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
                            "teaching_matched_calls": sum(row.get("teaching_match_status") == "matched" for row in rows),
                            "teaching_missed_calls": sum(row.get("teaching_match_status") == "missed" for row in rows),
                            "p95_latency_ms": values[math.ceil(.95 * len(values)) - 1] if values else None}
        run["summary"] = summary
        run["completed_calls"] = len(run["rows"])

    async def _execute(self, snapshot, context):
        generate, card_db, knowledge, teaching_store = context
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
                        if snapshot["comparison"] == "teaching":
                            frozen_preview = samples[0]["frozen_preview"]
                            preview = DeckPreview(**frozen_preview) if frozen_preview is not None else None
                        else:
                            preview = self._preview(samples[0], directory, card_db)
                        calls_this_question = 0
                        captured = {}

                        async def one_request(prompt):
                            nonlocal calls_this_question
                            if run["status"] == "cancelling":
                                raise asyncio.CancelledError
                            if captured.get("teaching_error"):
                                captured["failure"] = "teaching_context_failed"
                                raise ValueError("冻结教学读取失败，不能继续无教学的开启臂")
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

                        # Teaching isolates only the frozen advice: both arms use
                        # production. The older feedback experiment stays separate.
                        experimental = snapshot["comparison"] == "feedback" and arm == "candidate"
                        cls = ExperimentalBrainBridge if experimental else BrainBridge
                        options = {**snapshot["bridge_options"], **({"decision_feedback_enabled": True, "decision_plan_enabled": True} if experimental else {})}
                        if snapshot["comparison"] == "teaching" and arm == "candidate":
                            frozen_lessons = snapshot["teaching"]["eligible_lessons"]

                            def coaching_provider(question):
                                try:
                                    evidence = self._match_teaching(teaching_store, question,
                                                                   preview.fingerprint if preview is not None else "", frozen_lessons)
                                    captured["teaching_evidence"] = {key: value for key, value in evidence.items() if key != "lines"}
                                    return tuple(evidence["lines"]), tuple(evidence["ids"])
                                except Exception:
                                    captured["teaching_error"] = True
                                    raise

                            options["coaching_provider"] = coaching_provider
                        bridge = cls(prefix=prefix, generate=one_request, card_db=card_db,
                                     combo_knowledge=knowledge, deck_preview=preview, cache_size=0,
                                     timeout=timeout_ms / 1000, **options)
                        series = {"arm": arm, "repeat": repeat, "sample_ids": [s["id"] for s in samples],
                                  "status": "running", "visited": 0}
                        run["series"].append(series)
                        for sample in samples:
                            calls_this_question = 0
                            captured.clear()
                            row = await self._decide(bridge, prefix, sample, arm, repeat, captured, timeout_ms,
                                                     comparison=snapshot["comparison"])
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

    async def _decide(self, bridge, prefix, sample, arm, repeat, captured, timeout_ms, *, comparison="feedback"):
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
        action = parse_decision_envelope(raw)["answer"] if comparison == "feedback" and arm == "candidate" and raw is not None else raw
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
        teaching = captured.get("teaching_evidence", {"status": "disabled" if arm == "baseline" or comparison != "teaching"
                                                      else "not_applicable", "ids": [], "matches": []})
        if captured.get("teaching_error"):
            teaching = {"status": "error", "ids": [], "matches": [], "reason": "teaching_context_failed"}
        if comparison == "teaching" and arm == "candidate" and status == "answered" and (
                list(entry.get("coaching_ids", [])) != teaching["ids"]):
            status, failure = "error", "teaching_bridge_evidence_mismatch"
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
                "comparison": comparison, "teaching": _copy(teaching),
                "teaching_ids": list(teaching["ids"]), "teaching_match_status": teaching["status"],
                "matched_count": len(teaching["ids"]),
                "prompt_sha256": captured.get("prompt_sha256"), "recorded_answer_match": effective == sample["recorded_answer"],
                "execution_evidence": "bridge_write_only_no_client_receipt",
                "recorded_continuation_not_live": True}
