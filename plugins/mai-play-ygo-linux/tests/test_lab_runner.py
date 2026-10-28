"""Lab jobs use real Bridge prompts, bounded fake model calls and no live room."""

import asyncio
import copy
import importlib
import json
from pathlib import Path
import sys
import types

import pytest

PACKAGE = "mai_play_lab_runner_tests"
package = types.ModuleType(PACKAGE)
package.__path__ = [str(Path(__file__).resolve().parents[1])]
sys.modules.setdefault(PACKAGE, package)
module = importlib.import_module(PACKAGE + ".train.lab_runner")
bridge_module = importlib.import_module(PACKAGE + ".duel.brain_bridge")
experimental_module = importlib.import_module(PACKAGE + ".train.experimental_brain_bridge")
LabRunner = module.LabRunner


def sample(number=1, *, session="duel-a", labels=None, recorded="1"):
    state = {"version": 1, "turn": 1, "turn_player": 0, "first_player": 0, "phase": 4,
             "chain_depth": 0, "solving_chain_index": 0, "chain": [], "event_seq": 0, "events": [],
             "players": [{"side": side, "lp": 8000,
                          "counts": {"hand": 0, "deck": 40, "extra": 15, "monster": 0, "spell": 0, "grave": 0, "banished": 0},
                          "zones": {key: [] for key in ("hand", "monster", "spell", "grave", "banished", "extra_faceup")}}
                         for side in range(2)]}
    question = {"id": str(number), "kind": "select_card", "min": "1", "max": "1", "cancelable": "0",
                "hint": "506", "option": "1;100;Alpha;0;0;0;1;0\n2;101;Beta;0;0;0;1;1", "state": json.dumps(state)}
    return {"id": "s" + str(number), "session_id": session, "group_id": session, "source": "PRIVATE_SOURCE_NOT_PROMPT",
            "kind": "select_card", "question": question, "recorded_answer": recorded,
            "accepted_answers": ["1"] if labels is None else labels, "split": "test", "deck_counts": None,
            "notes": "PRIVATE_LABEL_NOT_PROMPT"}


class Store:
    def __init__(self, *rows):
        self.rows = {r["id"]: r for r in rows}

    def detail(self, key):
        if isinstance(key, str) and key.startswith("lesson-source/") and key not in self.rows:
            _, group, signature = key.split("/", 2)
            row = sample(session=group)
            row["id"] = key
            row["question"]["hint"] = signature.removeprefix("scene-")
            return row
        return copy.deepcopy(self.rows.get(key))


async def constant(prompt):
    return "1"


async def start(runner, ids, **kwargs):
    estimate = runner.estimate(ids, **kwargs)
    return await runner.start(ids, expected_snapshot_hash=estimate["snapshot_hash"],
                              confirm_calls=estimate["call_limit"], **kwargs)


async def complete(runner, ids, **kwargs):
    run_id = await start(runner, ids, **kwargs)
    await runner._task
    return runner.get_run(run_id)


@pytest.mark.asyncio
async def test_single_uses_actual_bridge_but_never_leaks_labels_or_saved_notes(tmp_path):
    prompts = []

    async def generate(prompt):
        prompts.append(prompt)
        return '{"answer":"1","plan":{"goal":"OWN_MODEL_PLAN","next_step":"继续核对","preserve":[],"abandon_if":"资源变化"}}' if "动作＋可选短计划" in prompt else "1"

    runner = LabRunner(workspace=tmp_path, store=Store(sample(1), sample(2)), generate=generate)
    result = await complete(runner, ["s1", "s2"])
    assert result["status"] == "done" and result["calls_started"] == result["completed_calls"] == 4
    assert len(prompts) == 4
    assert all("PRIVATE_" not in p and "accepted_answers" not in p for p in prompts)
    assert all("OWN_MODEL_PLAN" not in p and "上一步反馈" not in p for p in prompts)
    assert sum("动作＋可选短计划" in p for p in prompts) == 2
    assert all(r["raw_label_hit"] and r["effective_label_hit"] and r["raw_legal"] for r in result["rows"])
    assert not result["deployed"] and not runner.status()["active"]
    assert runner.list_runs()[0]["run_id"] == result["run_id"]
    assert "frozen_samples" not in runner.list_runs()[0]


@pytest.mark.asyncio
async def test_sequence_retains_only_model_plan_and_does_not_fake_receipts(tmp_path):
    prompts = []

    async def generate(prompt):
        prompts.append(prompt)
        return '{"answer":"1","plan":{"goal":"OWN_MODEL_PLAN","next_step":"核对候选","preserve":[],"abandon_if":"资源变化"}}' if "动作＋可选短计划" in prompt else "1"

    runner = LabRunner(workspace=tmp_path, store=Store(sample(1), sample(2)), generate=generate)
    result = await complete(runner, ["s2", "s1"], mode="sequence")
    candidates = [p for p in prompts if "动作＋可选短计划" in p]
    assert len(candidates) == 2 and "OWN_MODEL_PLAN" not in candidates[0] and "OWN_MODEL_PLAN" in candidates[1]
    assert "上一步反馈" in candidates[1] and "实际写入答复" in candidates[1]
    assert "客户端已按该答复提交" not in candidates[1]
    assert all(s["status"] == "completed" for s in result["series"])
    assert [s["question"]["id"] for s in result["frozen_samples"]] == ["1", "2"]


@pytest.mark.asyncio
async def test_correct_alternative_label_still_stops_unproven_recorded_continuation(tmp_path):
    async def generate(prompt):
        return '{"answer":"2"}' if "动作＋可选短计划" in prompt else "1"
    runner = LabRunner(workspace=tmp_path, store=Store(sample(1, labels=["1", "2"]), sample(2)), generate=generate)
    result = await complete(runner, ["s1", "s2"], mode="sequence")
    candidate = [r for r in result["rows"] if r["arm"] == "candidate"]
    assert len(candidate) == 1 and candidate[0]["raw_label_hit"] is True
    assert candidate[0]["recorded_answer_match"] is False
    assert result["series"][1]["status"] == "branch_diverged"
    assert result["status"] == "done" and result["calls_started"] == 3


@pytest.mark.asyncio
async def test_recorded_answer_is_never_an_implicit_label(tmp_path):
    runner = LabRunner(workspace=tmp_path, store=Store(sample(labels=[])), generate=constant)
    result = await complete(runner, ["s1"])
    assert all(row["raw_label_hit"] is None and row["effective_label_hit"] is None for row in result["rows"])
    assert all(arm["labeled_calls"] == 0 for arm in result["summary"].values())


@pytest.mark.asyncio
async def test_guard_repair_is_separate_from_raw_correctness(tmp_path, monkeypatch):
    def guard(q, board, evidence, answer, **kwargs):
        return {"answer": "1", "original_answer": answer, "changed": answer != "1", "reason": "test_safe_repair"}
    monkeypatch.setattr(bridge_module, "guard_ladys_answer", guard)
    monkeypatch.setattr(experimental_module, "guard_ladys_answer", guard)

    async def wrong(prompt):
        return "2"
    runner = LabRunner(workspace=tmp_path, store=Store(sample()), generate=wrong)
    result = await complete(runner, ["s1"])
    assert all(row["raw_answer"] == "2" and row["effective_answer"] == "1" for row in result["rows"])
    assert all(row["raw_label_hit"] is False and row["effective_label_hit"] is True for row in result["rows"])
    assert all(arm["raw_hits"] == 0 and arm["effective_hits"] == 1 and arm["guard_changes"] == 1 for arm in result["summary"].values())


@pytest.mark.asyncio
async def test_single_choice_multi_answer_is_recorded_without_retry(tmp_path):
    calls = []

    async def generate(prompt):
        calls.append(prompt)
        return '{"answer":"1,2"}' if "动作＋可选短计划" in prompt else "1"
    runner = LabRunner(workspace=tmp_path, store=Store(sample(1), sample(2)), generate=generate)
    result = await complete(runner, ["s1", "s2"], mode="sequence")
    row = [r for r in result["rows"] if r["arm"] == "candidate"][0]
    assert row["raw_answer"] == "1,2" and row["status"] == "invalid" and not row["raw_legal"]
    assert row["effective_answer"] is None and len(calls) == 3


@pytest.mark.asyncio
async def test_baseline_uses_production_class_and_candidate_is_an_isolated_module(tmp_path, monkeypatch):
    import inspect
    assert "decision_plan_enabled" not in inspect.signature(bridge_module.BrainBridge).parameters
    assert "decision_feedback_enabled" not in inspect.signature(bridge_module.BrainBridge).parameters
    seen = []

    class Baseline(bridge_module.BrainBridge):
        def __init__(self, **kwargs):
            assert "decision_plan_enabled" not in kwargs and "decision_feedback_enabled" not in kwargs
            seen.append("production")
            super().__init__(**kwargs)

    class Candidate(experimental_module.BrainBridge):
        def __init__(self, **kwargs):
            assert kwargs["decision_plan_enabled"] and kwargs["decision_feedback_enabled"]
            seen.append("isolated_experiment")
            super().__init__(**kwargs)

    monkeypatch.setattr(module, "BrainBridge", Baseline)
    monkeypatch.setattr(module, "ExperimentalBrainBridge", Candidate)
    runner = LabRunner(workspace=tmp_path, store=Store(sample()), generate=constant)
    result = await complete(runner, ["s1"])
    assert result["status"] == "done" and seen == ["production", "isolated_experiment"]
    assert not hasattr(bridge_module, "DecisionMemory")


@pytest.mark.asyncio
async def test_common_bridge_options_are_frozen_for_both_real_implementations(tmp_path, monkeypatch):
    seen = []

    def capture(cls):
        class Wrapped(cls):
            def __init__(self, **kwargs):
                seen.append({k: kwargs[k] for k in ("style", "route_engine_enabled", "protect_core_monsters")})
                super().__init__(**kwargs)
        return Wrapped

    monkeypatch.setattr(module, "BrainBridge", capture(bridge_module.BrainBridge))
    monkeypatch.setattr(module, "ExperimentalBrainBridge", capture(experimental_module.BrainBridge))
    options = {"style": "conservative", "route_engine_enabled": False, "protect_core_monsters": False}
    runner = None

    async def generate(prompt):
        runner.bridge_options = {"style": "aggressive", "route_engine_enabled": True, "protect_core_monsters": True}
        return "1"

    runner = LabRunner(workspace=tmp_path, store=Store(sample()), generate=generate, bridge_options=options)
    result = await complete(runner, ["s1"])
    assert seen == [options, options] and result["bridge_options"] == options


@pytest.mark.parametrize("options", [{"decision_plan_enabled": True}, {"generate": "code"}, {"route_engine_enabled": "false"}])
def test_common_options_cannot_enable_experiments_or_inject_arbitrary_bridge_arguments(tmp_path, options):
    runner = LabRunner(workspace=tmp_path, store=Store(sample()), generate=constant, bridge_options=options)
    with pytest.raises(ValueError, match="仅允许"):
        runner.estimate(["s1"])


@pytest.mark.asyncio
async def test_confirmed_snapshot_stays_frozen_if_labels_change_during_job(tmp_path):
    store = Store(sample())

    async def generate(prompt):
        store.rows["s1"]["accepted_answers"] = ["2"]
        return "1"
    runner = LabRunner(workspace=tmp_path, store=store, generate=generate)
    result = await complete(runner, ["s1"])
    assert all(row["raw_label_hit"] for row in result["rows"])
    assert result["frozen_samples"][0]["accepted_answers"] == ["1"]


@pytest.mark.asyncio
async def test_start_requires_matching_estimate_and_exact_call_confirmation(tmp_path):
    store = Store(sample())
    runner = LabRunner(workspace=tmp_path, store=store, generate=constant)
    estimate = runner.estimate(["s1"])
    with pytest.raises(ValueError, match="确认"):
        await runner.start(["s1"], expected_snapshot_hash=estimate["snapshot_hash"], confirm_calls=1)
    store.rows["s1"]["accepted_answers"] = ["2"]
    with pytest.raises(ValueError, match="已变化"):
        await runner.start(["s1"], expected_snapshot_hash=estimate["snapshot_hash"], confirm_calls=2)
    assert not runner.list_runs()


@pytest.mark.asyncio
async def test_budget_has_exactly_one_provider_request_per_question_and_at_most_32(tmp_path):
    calls = []

    async def generate(prompt):
        calls.append(1)
        return "1"
    runner = LabRunner(workspace=tmp_path, store=Store(*(sample(n) for n in range(1, 17))), generate=generate)
    with pytest.raises(ValueError, match="32"):
        runner.estimate(["s" + str(n) for n in range(1, 17)], repeats=2)
    result = await complete(runner, ["s" + str(n) for n in range(1, 9)], repeats=2)
    assert len(calls) == result["calls_started"] == result["planned_calls"] == 32


@pytest.mark.asyncio
async def test_provider_failure_stops_job_without_retry_or_exposing_exception_text(tmp_path):
    calls = []

    async def generate(prompt):
        calls.append(1)
        raise RuntimeError("secret-api-key-or-url")
    runner = LabRunner(workspace=tmp_path, store=Store(sample(1), sample(2)), generate=generate)
    result = await complete(runner, ["s1", "s2"])
    assert result["status"] == "failed" and len(calls) == 1
    assert result["rows"][0]["failure"] == "RuntimeError"
    assert "secret-api-key-or-url" not in json.dumps(result)


@pytest.mark.asyncio
async def test_timeout_cancels_inflight_request_without_retry(tmp_path):
    cancelled = asyncio.Event()

    async def generate(prompt):
        try:
            await asyncio.sleep(10)
        finally:
            cancelled.set()
    runner = LabRunner(workspace=tmp_path, store=Store(sample()), generate=generate, timeout_ms=200)
    result = await complete(runner, ["s1"])
    assert result["status"] == "failed" and result["calls_started"] == 1
    assert result["rows"][0]["status"] == "timeout" and cancelled.is_set()


@pytest.mark.asyncio
async def test_new_estimate_timeout_cannot_change_running_comparison(tmp_path):
    calls = []
    runner = None

    async def generate(prompt):
        calls.append(1)
        if len(calls) == 1:
            runner.timeout_ms = 200  # another panel estimate/config changed
        await asyncio.sleep(.25)
        return "1"

    runner = LabRunner(workspace=tmp_path, store=Store(sample()), generate=generate, timeout_ms=1000)
    result = await complete(runner, ["s1"])
    assert result["status"] == "done" and len(calls) == 2
    assert all(row["status"] == "answered" for row in result["rows"])


@pytest.mark.asyncio
async def test_stop_cancels_inflight_generation_and_blocks_concurrent_start(tmp_path):
    started, cancelled = asyncio.Event(), asyncio.Event()

    async def generate(prompt):
        started.set()
        try:
            await asyncio.sleep(10)
        finally:
            cancelled.set()
    runner = LabRunner(workspace=tmp_path, store=Store(sample()), generate=generate)
    rid = await start(runner, ["s1"])
    await started.wait()
    with pytest.raises(ValueError, match="已有"):
        await start(runner, ["s1"])
    assert await runner.stop(rid)
    result = runner.get_run(rid)
    assert cancelled.is_set() and result["status"] == "cancelled"
    assert result["calls_started"] == 1 and result["rows"][0]["status"] == "cancelled"
    assert not runner.status()["active"]


@pytest.mark.asyncio
async def test_immediate_stop_before_coroutine_starts_is_persisted(tmp_path):
    runner = LabRunner(workspace=tmp_path, store=Store(sample()), generate=constant)
    rid = await start(runner, ["s1"])
    assert await runner.stop(rid)
    assert runner.get_run(rid)["status"] == "cancelled"
    assert runner.get_run(rid)["calls_started"] == 0


@pytest.mark.asyncio
async def test_old_stop_cannot_mark_new_run_cancelled_after_slot_reuse(tmp_path):
    entered = asyncio.Event()

    async def generate(prompt):
        entered.set()
        await asyncio.sleep(10)
    runner = LabRunner(workspace=tmp_path, store=Store(sample()), generate=generate)
    old_id = await start(runner, ["s1"])
    await entered.wait()
    old_task = runner._task

    async def start_when_finished():
        try:
            await old_task
        except asyncio.CancelledError:
            pass
        return await start(runner, ["s1"])

    replacement = asyncio.create_task(start_when_finished())
    await asyncio.sleep(0)  # register before stop's waiter on the same old task
    await runner.stop(old_id)
    new_id = await replacement
    assert new_id != old_id and runner.get_run(new_id)["status"] == "running"
    assert runner.get_run(old_id)["status"] == "cancelled"
    await runner.shutdown()


@pytest.mark.parametrize("mutate,mode", [
    (lambda rows: rows[0].update(split="train"), "single"),
    (lambda rows: rows[1].update(session_id="other-duel"), "sequence"),
    (lambda rows: rows[1]["question"].update(id="3"), "sequence"),
    (lambda rows: rows[1]["question"].update(id="1"), "sequence"),
    (lambda rows: rows[1].update(recorded_answer=None), "sequence"),
    (lambda rows: rows[1].update(recorded_answer="999"), "sequence"),
    (lambda rows: rows[0].update(accepted_answers=["999"]), "single"),
    (lambda rows: rows[0]["question"].update(state="{}"), "sequence"),
])
def test_invalid_splits_sequences_and_labels_are_rejected_before_any_call(tmp_path, mutate, mode):
    rows = [sample(1), sample(2)]
    mutate(rows)
    runner = LabRunner(workspace=tmp_path, store=Store(*rows), generate=constant)
    with pytest.raises(ValueError):
        runner.estimate(["s1", "s2"], mode=mode)
    assert not runner.list_runs()


def test_unknown_counts_are_not_a_complete_sequence(tmp_path):
    row = sample(1)
    state = json.loads(row["question"]["state"])
    state["players"][1]["counts"]["deck"] = None
    row["question"]["state"] = json.dumps(state)
    runner = LabRunner(workspace=tmp_path, store=Store(row, sample(2)), generate=constant)
    with pytest.raises(ValueError, match="完整局面"):
        runner.estimate(["s1", "s2"], mode="sequence")


@pytest.mark.asyncio
async def test_restart_marks_abandoned_run_interrupted_and_never_resumes_calls(tmp_path):
    runner = LabRunner(workspace=tmp_path, store=Store(sample()), generate=constant)
    result = await complete(runner, ["s1"])
    result["status"] = "running"
    runner._save(result)
    fresh = LabRunner(workspace=tmp_path, store=Store(sample()), generate=constant)
    assert fresh.get_run(result["run_id"])["status"] == "interrupted"
    assert fresh.get_run(result["run_id"])["calls_started"] == 2
    assert not fresh.status()["active"]
    with pytest.raises(ValueError):
        fresh.get_run("../../config.toml")


@pytest.mark.asyncio
async def test_real_sample_store_contract_and_deck_counts_work_without_paid_preview(tmp_path):
    store_module = importlib.import_module(PACKAGE + ".train.lab_store")
    store = store_module.LabStore(tmp_path)
    row = sample()
    result = store.import_data([{"question": row["question"], "answer": "1", "session_id": "duel-a",
                                 "deck_counts": {"main": {"100": 40}, "extra": {}, "side": {}}}])
    sid = result["ids"][0]
    store.label(sid, accepted_answers=["1"], split="test")
    calls = []

    async def generate(prompt):
        calls.append(prompt)
        return "1"
    runner = LabRunner(workspace=tmp_path, store=store, generate=generate)
    outcome = await complete(runner, [sid])
    assert outcome["status"] == "done" and len(calls) == 2
    assert all("主卡组：40 张" in prompt for prompt in calls)
    assert all("本局整体卡组预览" in prompt for prompt in calls)


def lesson(identifier="lesson-a", *, group="teaching-group", signature="scene-other", revision=1):
    return {"id": identifier, "revision": revision, "version": 1, "status": "draft", "eligible": True,
            "source_group_id": group, "source_question_signature": signature,
            "sample_id": "lesson-source/" + str(group) + "/" + signature,
            "reason": "HUMAN_SAVED_ADVICE choose the first legal candidate", "snapshot_hash": "core-content-hash"}


class TeachingStore:
    """A pure frozen-rendering provider; deliberately contains no test labels."""

    def __init__(self, *lessons):
        self.lessons = list(lessons)
        self.seen = []

    def snapshot(self, *, include_drafts=False):
        assert include_drafts
        return copy.deepcopy(self.lessons)

    def eligibility(self, row):
        return {"source_question_signature": "scene-" + row["question"]["hint"]}

    def match_evidence(self, question, fingerprint, *, lessons):
        assert "accepted_answers" not in question and "recorded_answer" not in question
        self.seen.append(copy.deepcopy(lessons))
        return {"status": "matched" if lessons else "missed", "reason": "pure frozen test provider",
                "ids": [row["id"] for row in lessons], "lines": [row["reason"] for row in lessons]}


TEACHING = {"comparison": "teaching", "teaching_ids": ["lesson-a"]}


@pytest.mark.asyncio
async def test_teaching_uses_production_for_both_arms_and_only_human_saved_advice(tmp_path, monkeypatch):
    prompts, bridges = [], []

    class Production(bridge_module.BrainBridge):
        def __init__(self, **kwargs):
            bridges.append(kwargs)
            assert "decision_plan_enabled" not in kwargs and "decision_feedback_enabled" not in kwargs
            super().__init__(**kwargs)

    class ForbiddenExperiment:
        def __init__(self, **kwargs):
            raise AssertionError("teaching comparisons must not enable feedback or plans")

    monkeypatch.setattr(module, "BrainBridge", Production)
    monkeypatch.setattr(module, "ExperimentalBrainBridge", ForbiddenExperiment)

    async def generate(prompt):
        prompts.append(prompt)
        return "1" if "HUMAN_SAVED_ADVICE" in prompt else "2"

    teaching = TeachingStore(lesson())
    runner = LabRunner(workspace=tmp_path, store=Store(sample()), generate=generate, teaching_store=teaching)
    result = await complete(runner, ["s1"], **TEACHING)
    assert result["status"] == "done" and result["comparison"] == "teaching"
    assert len(bridges) == 2 and "coaching_provider" not in bridges[0] and callable(bridges[1]["coaching_provider"])
    assert all("PRIVATE_" not in p and "accepted_answers" not in p and "动作＋可选短计划" not in p for p in prompts)
    assert "HUMAN_SAVED_ADVICE" not in prompts[0] and "HUMAN_SAVED_ADVICE" in prompts[1]
    baseline, candidate = result["rows"]
    assert baseline["raw_answer"] == "2" and not baseline["raw_label_hit"]
    assert candidate["raw_answer"] == "1" and candidate["raw_label_hit"]
    assert baseline["teaching_match_status"] == "disabled"
    assert candidate["teaching_match_status"] == "matched" and candidate["matched_count"] == 1
    assert candidate["teaching_ids"] == ["lesson-a"]
    assert candidate["teaching"]["matches"] == [{"id": "lesson-a", "revision": 1}]
    assert all(row["execution_evidence"] == "bridge_write_only_no_client_receipt" for row in result["rows"])
    assert "frozen_teaching" not in runner.list_runs()[0]
    assert result["summary"]["candidate"]["teaching_matched_calls"] == 1


@pytest.mark.asyncio
async def test_held_out_excludes_same_group_and_same_question_even_when_ids_differ(tmp_path):
    teaching = TeachingStore(lesson("same-group", group="duel-a"),
                             lesson("same-question", group="a-different-import", signature="scene-506"),
                             lesson("no-provenance", group=None), lesson())
    ids = [row["id"] for row in teaching.lessons]
    runner = LabRunner(workspace=tmp_path, store=Store(sample()), generate=constant, teaching_store=teaching)
    estimate = runner.estimate(["s1"], comparison="teaching", teaching_ids=ids)
    excluded = {row["id"]: row["reason"] for row in estimate["teaching"]["excluded"]}
    assert excluded == {"same-group": "same_source_group", "same-question": "same_question", "no-provenance": "unknown_provenance"}
    assert estimate["teaching"]["eligible_lessons"] == [{"id": "lesson-a", "revision": 1}]
    result = await complete(runner, ["s1"], comparison="teaching", teaching_ids=ids)
    assert result["rows"][1]["teaching_ids"] == ["lesson-a"]
    assert len(result["frozen_teaching"]["lessons"]) == 4
    assert all([row["id"] for row in frozen] == ["lesson-a"] for frozen in teaching.seen)


@pytest.mark.asyncio
async def test_rehearsal_allows_training_same_question_and_is_marked_not_generalization(tmp_path):
    row = sample(); row["split"] = "train"
    teaching = TeachingStore(lesson(group="duel-a", signature="scene-506"))
    runner = LabRunner(workspace=tmp_path, store=Store(row), generate=constant, teaching_store=teaching)
    result = await complete(runner, ["s1"], teaching_mode="rehearsal", **TEACHING)
    assert result["status"] == "done" and result["rows"][1]["matched_count"] == 1
    assert result["teaching"]["evaluation_scope"] == "rehearsal_not_generalization"
    assert result["teaching"]["generalization_claimed"] is False
    assert "不代表泛化" in result["limitations"]
    assert not result["teaching"]["excluded"]


@pytest.mark.asyncio
async def test_teaching_snapshot_ignores_later_edit_revoke_and_provider_swap(tmp_path):
    teaching = TeachingStore(lesson())
    prompts = []
    runner = None

    async def generate(prompt):
        prompts.append(prompt)
        teaching.lessons.clear()
        runner.teaching_store = TeachingStore()
        return "1"

    runner = LabRunner(workspace=tmp_path, store=Store(sample()), generate=generate, teaching_store=teaching)
    result = await complete(runner, ["s1"], **TEACHING)
    assert result["status"] == "done" and "HUMAN_SAVED_ADVICE" in prompts[1]
    assert result["frozen_teaching"]["lessons"][0]["revision"] == 1
    assert result["rows"][1]["teaching"]["matches"] == [{"id": "lesson-a", "revision": 1}]


@pytest.mark.asyncio
async def test_teaching_estimate_rechecks_selected_content_revisions_and_not_unselected_edits(tmp_path):
    teaching = TeachingStore(lesson(), lesson("unselected"))
    runner = LabRunner(workspace=tmp_path, store=Store(sample()), generate=constant, teaching_store=teaching)
    estimate = runner.estimate(["s1"], **TEACHING)
    teaching.lessons[1]["reason"] = "UNSELECTED_EDIT"
    assert runner.estimate(["s1"], **TEACHING)["snapshot_hash"] == estimate["snapshot_hash"]
    teaching.lessons[0]["revision"] = 2
    with pytest.raises(ValueError, match="教学资料已变化"):
        await runner.start(["s1"], expected_snapshot_hash=estimate["snapshot_hash"], confirm_calls=2, **TEACHING)
    assert not runner.list_runs()


@pytest.mark.asyncio
async def test_all_excluded_teaching_reports_zero_coverage_and_never_starts_paid_work(tmp_path):
    teaching = TeachingStore(lesson(group="duel-a"))
    runner = LabRunner(workspace=tmp_path, store=Store(sample()), generate=constant, teaching_store=teaching)
    estimate = runner.estimate(["s1"], **TEACHING)
    assert estimate["teaching"]["matched_samples"] == 0 and estimate["teaching"]["coverage_rate"] == 0
    assert estimate["teaching"]["coverage"][0]["status"] == "missed"
    with pytest.raises(ValueError, match="没有覆盖"):
        await runner.start(["s1"], expected_snapshot_hash=estimate["snapshot_hash"], confirm_calls=2, **TEACHING)
    assert not runner.list_runs()


@pytest.mark.asyncio
async def test_teaching_renderer_failure_stops_before_candidate_provider_request(tmp_path):
    class Broken(TeachingStore):
        def match_evidence(self, *args, **kwargs):
            if len(self.seen) >= 2:
                raise RuntimeError("secret-do-not-log")
            return super().match_evidence(*args, **kwargs)

    calls = []

    async def generate(prompt):
        calls.append(prompt)
        return "1"

    runner = LabRunner(workspace=tmp_path, store=Store(sample()), generate=generate, teaching_store=Broken(lesson()))
    result = await complete(runner, ["s1"], **TEACHING)
    assert result["status"] == "failed" and len(calls) == result["calls_started"] == 1
    assert result["rows"][1]["failure"] == "teaching_context_failed"
    assert result["rows"][1]["teaching_match_status"] == "error"
    assert "secret-do-not-log" not in json.dumps(result)


@pytest.mark.parametrize("changes", [
    {"teaching_ids": None}, {"teaching_ids": []}, {"teaching_ids": ["lesson-a", "lesson-a"]},
    {"teaching_ids": ["absent"]}, {"teaching_mode": "independent"}, {"mode": "sequence"},
])
def test_teaching_invalid_requests_are_rejected_before_calls(tmp_path, changes):
    runner = LabRunner(workspace=tmp_path, store=Store(sample()), generate=constant, teaching_store=TeachingStore(lesson()))
    with pytest.raises(ValueError):
        runner.estimate(["s1"], **{**TEACHING, **changes})
    assert not runner.list_runs()


def test_held_out_requires_real_group_id_and_supported_scene_signature(tmp_path):
    row = sample(); row.pop("group_id")
    store = Store(row)
    teaching = TeachingStore(lesson())
    runner = LabRunner(workspace=tmp_path, store=store, generate=constant, teaching_store=teaching)
    with pytest.raises(ValueError, match="group_id"):
        runner.estimate(["s1"], **TEACHING)
    store.rows["s1"]["group_id"] = "duel-a"
    teaching.eligibility = lambda row: {"source_question_signature": ""}
    with pytest.raises(ValueError, match="场景指纹"):
        runner.estimate(["s1"], **TEACHING)


def test_feedback_does_not_read_teaching_and_rejects_selected_teaching(tmp_path):
    class Forbidden:
        def snapshot(self, **kwargs):
            raise AssertionError("feedback must not consult teaching")

    runner = LabRunner(workspace=tmp_path, store=Store(sample()), generate=constant, teaching_store=Forbidden())
    assert runner.estimate(["s1"])["comparison"] == "feedback"
    with pytest.raises(ValueError, match="反馈对照"):
        runner.estimate(["s1"], teaching_ids=["lesson-a"])


def real_teaching_sample():
    fixture = json.loads((Path(__file__).parent / "fixtures/dark_fusion_choice_20261028.json").read_text(encoding="utf-8"))
    return {"id": "fusion-sample", "session_id": "fusion-session", "group_id": "fusion-group", "split": "test",
            "source": "PRIVATE_SOURCE_NOT_PROMPT", "kind": "select_card", "accepted_answers": ["1"],
            "recorded_answer": "5", "deck_counts": {"main": {"100": 40}, "extra": {}, "side": {}},
            "question": {**fixture["question"], "state": json.dumps(fixture["state"], ensure_ascii=False)}}


@pytest.mark.asyncio
async def test_real_visual_store_rehearsal_roundtrip_uses_frozen_deck_and_no_hit_writes(tmp_path):
    visual = importlib.import_module(PACKAGE + ".duel.visual_coaching")
    teaching = visual.VisualCoachingStore(tmp_path)
    item = real_teaching_sample()
    prompts = []

    async def generate(prompt):
        prompts.append(prompt)
        return "1"

    runner = LabRunner(workspace=tmp_path, store=Store(item), generate=generate, teaching_store=teaching)
    preview = runner._preview(item, tmp_path, None)
    draft = teaching.save_draft(item, deck_fingerprint=preview.fingerprint, answer="1", reason="先比较耀光与管家",
                               conditions="当前素材与对面攻击力相同", exceptions="有明确其他收益时重新比较")
    kwargs = {"comparison": "teaching", "teaching_mode": "rehearsal", "teaching_ids": [draft["id"]]}
    result = await complete(runner, [item["id"]], **kwargs)
    assert result["status"] == "done"
    assert result["teaching"]["matched_samples"] == 1 and result["teaching"]["coverage_rate"] == 1
    assert result["rows"][1]["teaching_ids"] == [draft["id"]]
    assert "先比较耀光与管家" not in prompts[0] and "先比较耀光与管家" in prompts[1]
    assert teaching.get(draft["id"])["status"] == "draft" and teaching.get(draft["id"])["hit_count"] == 0
    assert result["frozen_samples"][0]["frozen_preview"]["fingerprint"] == preview.fingerprint


@pytest.mark.asyncio
async def test_real_same_effect_teaching_has_held_out_coverage_only_on_distinct_scene(tmp_path):
    visual = importlib.import_module(PACKAGE + ".duel.visual_coaching")
    teaching = visual.VisualCoachingStore(tmp_path)
    source = real_teaching_sample(); source["split"] = "train"
    other = copy.deepcopy(source)
    other.update(id="unseen-sample", session_id="unseen-session", group_id="unseen-group", split="test")
    state = json.loads(other["question"]["state"])
    state["players"][0]["lp"] -= 100
    other["question"]["state"] = json.dumps(state)
    runner = LabRunner(workspace=tmp_path, store=Store(source, other), generate=constant, teaching_store=teaching)
    preview = runner._preview(source, tmp_path, None)
    row = teaching.save_draft(source, deck_fingerprint=preview.fingerprint, answer="1", reason="比较融合目标的即时收益",
                              scope_mode="same_effect", conditions="能留住本家阻抗与高打点时", exceptions="目标有额外收益时重判")
    result = await complete(runner, [other["id"]], comparison="teaching", teaching_ids=[row["id"]])
    assert result["status"] == "done" and result["teaching"]["coverage_rate"] == 1
    assert result["teaching"]["evaluation_scope"] == "held_out_saved_questions"
    assert result["rows"][1]["teaching_ids"] == [row["id"]]
    matched = result["rows"][1]["teaching"]["matches"][0]
    assert matched["scope_mode"] == "same_effect" and matched["candidate_answers"] == ["1", "2"]
    assert matched["target_kind"] == "card_type_set" and matched["target"]["code"] == 24799107

    # A renamed copy with reordered menu is still the taught question, even
    # under an independently named session and a broader effect-scope lesson.
    duplicate = copy.deepcopy(source)
    duplicate.update(id="renamed-copy", session_id="copy-session", group_id="copy-group", split="test")
    duplicate["question"]["id"] = "999"
    options = duplicate["question"]["option"].splitlines()
    duplicate["question"]["option"] = "\n".join(str(i) + ";" + line.split(";", 1)[1]
                                                  for i, line in enumerate(options[2:] + options[:2], 1))
    runner.store = Store(source, duplicate)
    estimate = runner.estimate([duplicate["id"]], comparison="teaching", teaching_ids=[row["id"]])
    assert estimate["teaching"]["coverage_rate"] == 0
    assert estimate["teaching"]["excluded"][0]["reason"] == "same_question"
    with pytest.raises(ValueError, match="没有覆盖"):
        await runner.start([duplicate["id"]], comparison="teaching", teaching_ids=[row["id"]],
                           expected_snapshot_hash=estimate["snapshot_hash"], confirm_calls=2)


@pytest.mark.asyncio
@pytest.mark.parametrize("change,reason", [("merge", "same_source_group"), ("question", "stale_provenance"),
                                         ("delete", "unknown_provenance"), ("regroup", None)])
async def test_current_teaching_source_group_and_question_are_rechecked_and_frozen(tmp_path, change, reason):
    saved = lesson()
    teaching = TeachingStore(saved)
    store = Store(sample())
    runner = LabRunner(workspace=tmp_path, store=store, generate=constant, teaching_store=teaching)
    first = runner.estimate(["s1"], **TEACHING)
    source = store.detail(saved["sample_id"])
    if change == "merge":
        source["group_id"] = "duel-a"
    elif change == "question":
        source["question"]["hint"] = "changed"
    elif change == "regroup":
        source["group_id"] = "new-canonical-group"
    else:
        source = None
    store.rows[saved["sample_id"]] = source
    after = runner.estimate(["s1"], **TEACHING)
    assert after["snapshot_hash"] != first["snapshot_hash"]
    if reason:
        assert after["teaching"]["excluded"][0]["reason"] == reason
        assert after["teaching"]["coverage_rate"] == 0
    else:
        assert after["teaching"]["coverage_rate"] == 1
    with pytest.raises(ValueError, match="已变化"):
        await runner.start(["s1"], expected_snapshot_hash=first["snapshot_hash"], confirm_calls=2, **TEACHING)
    assert not runner.list_runs()
