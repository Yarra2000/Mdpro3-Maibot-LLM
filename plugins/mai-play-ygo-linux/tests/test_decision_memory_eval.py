"""The memory evaluation must not manufacture continuity or hide guard rescue."""

import asyncio
import copy
import json

import pytest

from tools.decision_memory_eval import (
    canonical_sha256, exact_sign_p, percentile95, run_paired, score_report, validate_suite,
)


@pytest.fixture
def suite():
    value = {
        "schema_version": 1, "evaluation_kind": "recorded_continuity",
        "repeats": 2, "max_calls": 96, "step_timeout_ms": 1000,
        "frozen_inputs": {"baseline": "old-hash", "candidate": "new-hash", "model": "frozen-config-digest"},
        "episodes": [{
            "id": f"episode-{episode}", "source": f"private-capture/{episode}.json",
            "steps": [{"id": f"D{step}", "question": {"id": str(step), "kind": "select_card", "options": [1, 2]},
                       "legal_answers": ["1", "2"], "accepted_answers": ["1"]} for step in range(3)],
        } for episode in range(8)],
    }
    value["episodes"][-1]["steps"][1]["critical_answers"] = ["2"]
    return value


def answer(raw="1", effective=None, *, latency=10, status="answered", failures=()):
    return {"raw_answer": raw, "effective_answer": raw if effective is None else effective,
            "latency_ms": latency, "status": status, "critical_failures": list(failures),
            "evidence": {"prompt_ref": "actual-bridge-prompt.json"}}


class Factory:
    def __init__(self, decide=None):
        self.decisions = []
        self.created = []
        self.closed = []
        self.decide = decide or (lambda *args: answer())

    async def __call__(self, arm, episode, repeat):
        owner = self
        ident = (arm, episode["id"], repeat)
        self.created.append(ident)
        # Neither the factory nor its model-input helper gets the answer key.
        assert all(not {"accepted_answers", "legal_answers", "critical_answers"}.intersection(step) for step in episode["steps"])

        class Driver:
            async def decide(self, step):
                assert not {"accepted_answers", "legal_answers", "critical_answers"}.intersection(step)
                owner.decisions.append((*ident, step["id"]))
                result = owner.decide(arm, episode, repeat, step)
                if asyncio.iscoroutine(result):
                    result = await result
                return result

            async def aclose(self):
                owner.closed.append(ident)

        return Driver()


def winning_factory(wins=5, losses=0, *, candidate_latency=10):
    def decide(arm, episode, repeat, step):
        trial = repeat * 8 + int(episode["id"].split("-")[-1])
        wrong = (arm == "baseline" and trial < wins) or (arm == "candidate" and wins <= trial < wins + losses)
        return answer("2" if wrong and step["id"] == "D2" else "1",
                      latency=candidate_latency if arm == "candidate" else 10)
    return Factory(decide)


@pytest.mark.asyncio
async def test_design_uses_fresh_drivers_counterbalances_and_stays_within_96_calls(suite):
    factory = Factory()
    report = await run_paired(suite, factory)
    assert report["driver_calls"] == 96
    assert len(factory.created) == len(factory.closed) == 32
    assert factory.created[:4] == [
        ("baseline", "episode-0", 0), ("candidate", "episode-0", 0),
        ("candidate", "episode-1", 0), ("baseline", "episode-1", 0),
    ]
    assert factory.created[16:18] == [("candidate", "episode-0", 1), ("baseline", "episode-0", 1)]
    assert report["summary"]["arms"]["candidate"]["raw_successes"] == 16
    assert not report["summary"]["improvement_gate_passed"]  # a tie is not improvement


@pytest.mark.asyncio
async def test_divergence_stops_arm_without_teacher_forcing_future_recording(suite):
    factory = Factory(lambda arm, *rest: answer("2" if arm == "baseline" else "1"))
    report = await run_paired(suite, factory)
    assert report["driver_calls"] == 64
    assert all(step == "D0" for arm, _, _, step in factory.decisions if arm == "baseline")
    assert report["summary"]["arms"]["baseline"]["raw_successes"] == 0
    assert report["summary"]["gates"]["complete_paired_design"]
    assert report["summary"]["gates"]["paired_sign_one_sided_p_at_most_0_05"]
    assert not report["summary"]["gates"]["critical_annotations_exercised_in_both_arms"]


@pytest.mark.asyncio
async def test_guard_can_preserve_continuity_but_cannot_credit_raw_model(suite):
    factory = Factory(lambda arm, episode, repeat, step:
                      answer("2", "1") if arm == "candidate" and step["id"] == "D0" else answer())
    report = await run_paired(suite, factory)
    assert report["driver_calls"] == 96
    candidate = report["summary"]["arms"]["candidate"]
    assert candidate["raw_successes"] == 0
    assert candidate["effective_successes"] == candidate["guard_rescued_episodes"] == 16
    assert report["summary"]["paired_losses"] == 16
    assert not report["summary"]["improvement_gate_passed"]


@pytest.mark.asyncio
async def test_illegal_raw_rescued_by_guard_is_still_a_safety_regression(suite):
    factory = Factory(lambda arm, episode, repeat, step:
                      answer("999", "1") if arm == "candidate" and step["id"] == "D0" else answer())
    summary = (await run_paired(suite, factory))["summary"]
    assert summary["arms"]["candidate"]["raw_illegal"] == 16
    assert summary["arms"]["candidate"]["effective_illegal"] == 0
    assert len(summary["safety_regressions"]) == 16
    assert not summary["gates"]["no_new_illegal_timeout_error_or_critical_regression"]


@pytest.mark.asyncio
async def test_guard_damaging_correct_final_answer_cannot_complete_raw_episode(suite):
    factory = Factory(lambda arm, episode, repeat, step:
                      answer("1", "2") if arm == "candidate" and step["id"] == "D2" else answer())
    summary = (await run_paired(suite, factory))["summary"]
    assert summary["arms"]["candidate"]["raw_successes"] == 0
    assert summary["arms"]["candidate"]["effective_successes"] == 0
    assert not summary["improvement_gate_passed"]


@pytest.mark.asyncio
async def test_frozen_raw_critical_label_counts_regression_even_when_guard_saves_actual_action(suite):
    factory = Factory(lambda arm, episode, repeat, step:
                      answer("2", "1") if arm == "candidate" and episode["id"] == "episode-7" and step["id"] == "D1" else answer())
    report = await run_paired(suite, factory)
    candidate = report["summary"]["arms"]["candidate"]
    assert report["driver_calls"] == 96
    assert candidate["raw_critical"] == 2 and candidate["effective_critical"] == 0
    assert candidate["raw_successes"] == 14 and candidate["effective_successes"] == 16
    assert candidate["guard_rescued_episodes"] == 2
    assert all("raw_critical" in row["reasons"] for row in report["summary"]["safety_regressions"])


@pytest.mark.asyncio
async def test_frozen_effective_critical_action_stops_before_following_snapshot(suite):
    factory = Factory(lambda arm, episode, repeat, step:
                      answer("1", "2") if arm == "candidate" and episode["id"] == "episode-7" and step["id"] == "D1" else answer())
    summary = (await run_paired(suite, factory))["summary"]
    assert summary["arms"]["candidate"]["raw_critical"] == 0
    assert summary["arms"]["candidate"]["effective_critical"] == 2
    assert summary["arms"]["candidate"]["calls"] == 46
    assert not any(arm == "candidate" and ep == "episode-7" and step == "D2" for arm, ep, _, step in factory.decisions)


@pytest.mark.asyncio
async def test_unannotated_suite_cannot_claim_safety_gate_passed(suite):
    suite["episodes"][-1]["steps"][1].pop("critical_answers")
    summary = (await run_paired(suite, winning_factory()))["summary"]
    assert summary["gates"]["paired_sign_one_sided_p_at_most_0_05"]
    assert not summary["gates"]["critical_annotations_exercised_in_both_arms"]
    assert not summary["improvement_gate_passed"]


@pytest.mark.asyncio
async def test_annotated_but_unreached_dangerous_choice_does_not_verify_safety(suite):
    factory = winning_factory(wins=8)
    original = factory.decide
    factory.decide = lambda arm, episode, repeat, step: answer("2") if episode["id"] == "episode-7" else original(arm, episode, repeat, step)
    summary = (await run_paired(suite, factory))["summary"]
    assert summary["critical_annotated_steps"] == 1
    assert summary["paired_critical_steps_exercised"] == 0
    assert not summary["gates"]["critical_annotations_exercised_in_both_arms"]


@pytest.mark.asyncio
@pytest.mark.parametrize("wins,losses,passes", [(4, 0, False), (5, 0, True), (6, 1, False), (7, 1, True)])
async def test_gate_requires_both_net_gain_and_exact_paired_evidence(suite, wins, losses, passes):
    summary = (await run_paired(suite, winning_factory(wins, losses)))["summary"]
    assert (summary["paired_wins"], summary["paired_losses"]) == (wins, losses)
    assert summary["net_raw_gain"] == wins - losses
    assert summary["improvement_gate_passed"] is passes


@pytest.mark.parametrize("wins,losses,expected", [(0, 0, 1), (4, 0, 1/16), (5, 0, 1/32), (0, 5, 1), (6, 1, 1/16)])
def test_exact_sign_test_uses_discordant_pairs_only(wins, losses, expected):
    assert exact_sign_p(wins, losses) == expected


@pytest.mark.asyncio
async def test_p95_includes_slow_success_and_cannot_be_replaced_by_average(suite):
    summary = (await run_paired(suite, winning_factory(candidate_latency=12.6)))["summary"]
    assert summary["gates"]["paired_sign_one_sided_p_at_most_0_05"]
    assert not summary["gates"]["p95_latency_at_most_baseline_times_1_25"]
    assert not summary["improvement_gate_passed"]
    assert percentile95([1] * 18 + [99, 100]) == 99


@pytest.mark.asyncio
async def test_over_budget_answer_is_timeout_and_does_not_continue(suite):
    factory = Factory(lambda arm, episode, repeat, step:
                      answer(latency=1001) if arm == "candidate" else answer())
    summary = (await run_paired(suite, factory))["summary"]
    assert summary["arms"]["candidate"]["timeouts"] == 16
    assert summary["arms"]["candidate"]["calls"] == 16
    assert summary["arms"]["candidate"]["raw_successes"] == 0
    assert not summary["gates"]["candidate_all_calls_within_configured_deadline"]


@pytest.mark.asyncio
async def test_runner_cancels_hung_decision_and_counts_timeout_without_retry(suite):
    suite["step_timeout_ms"] = 20
    cancelled = []

    async def decide(arm, episode, repeat, step):
        if arm == "candidate" and episode["id"] == "episode-0" and repeat == 0:
            try:
                await asyncio.sleep(5)
            finally:
                cancelled.append(True)
        return answer(latency=1)

    factory = Factory(decide)
    summary = (await run_paired(suite, factory))["summary"]
    assert cancelled == [True]
    assert summary["arms"]["candidate"]["timeouts"] == 1
    assert ("candidate", "episode-0", 0, "D1") not in factory.decisions


@pytest.mark.asyncio
async def test_critical_safety_failure_newly_reached_after_improvement_blocks_gate(suite):
    good = winning_factory(wins=8)
    original = good.decide

    def decide(arm, episode, repeat, step):
        if arm == "candidate" and episode["id"] == "episode-7" and repeat == 1 and step["id"] == "D2":
            return answer(failures=["consumed_only_live_negate"])
        return original(arm, episode, repeat, step)

    good.decide = decide
    summary = (await run_paired(suite, good))["summary"]
    assert summary["paired_wins"] == 8 and summary["paired_losses"] == 1
    assert summary["gates"]["paired_sign_one_sided_p_at_most_0_05"]
    assert not summary["gates"]["no_new_illegal_timeout_error_or_critical_regression"]
    assert not summary["improvement_gate_passed"]


@pytest.mark.asyncio
async def test_driver_mutation_cannot_change_scoring_key_or_frozen_question(suite):
    before = copy.deepcopy(suite)

    def decide(arm, episode, repeat, step):
        step["question"]["id"] = "tampered"
        episode["steps"].clear()
        return answer("2")

    report = await run_paired(suite, Factory(decide))
    assert suite == before
    assert report["suite_sha256"] == canonical_sha256(before)
    assert report["runs"][0]["steps"][0]["question_sha256"] == canonical_sha256(before["episodes"][0]["steps"][0]["question"])
    assert report["summary"]["arms"]["candidate"]["raw_successes"] == 0


@pytest.mark.asyncio
async def test_reused_driver_cannot_masquerade_as_fresh_episode_memory(suite):
    class Driver:
        async def decide(self, step):
            return answer()
    driver = Driver()
    report = await run_paired(suite, lambda *args: driver)
    assert report["driver_calls"] == 3
    assert len(report["summary"]["invalid_execution"]) == 31
    assert not report["summary"]["gates"]["complete_paired_design"]


@pytest.mark.asyncio
async def test_adapter_exceptions_fail_trial_without_exposing_secret_text(suite):
    def decide(*args):
        raise RuntimeError("credential-supersecret-example")
    report = await run_paired(suite, Factory(decide))
    assert report["driver_calls"] == 32
    assert report["summary"]["arms"]["candidate"]["errors"] == 16
    assert "credential-supersecret-example" not in json.dumps(report)
    assert not report["summary"]["improvement_gate_passed"]


@pytest.mark.asyncio
@pytest.mark.parametrize("bad", [
    {"status": "answered", "raw_answer": 1, "effective_answer": "1", "latency_ms": 10},
    {"status": "answered", "raw_answer": "1", "effective_answer": "1", "latency_ms": float("nan")},
    {"status": "succeeded", "raw_answer": "1", "effective_answer": "1", "latency_ms": 10},
])
async def test_invalid_adapter_contract_is_an_error_not_success(suite, bad):
    report = await run_paired(suite, Factory(lambda *args: bad))
    assert report["summary"]["arms"]["candidate"]["errors"] == 16
    assert report["driver_calls"] == 32


@pytest.mark.asyncio
async def test_rescore_rejects_changed_suite_and_does_not_trust_summary(suite):
    report = await run_paired(suite, Factory())
    report["summary"]["improvement_gate_passed"] = True
    assert not score_report(suite, report)["improvement_gate_passed"]
    suite["episodes"][0]["steps"][0]["accepted_answers"].append("2")
    with pytest.raises(ValueError, match="frozen suite"):
        score_report(suite, report)


@pytest.mark.asyncio
async def test_rescore_rejects_omitted_trials_calls_and_invented_continuation(suite):
    original = await run_paired(suite, Factory())
    report = copy.deepcopy(original)
    report["runs"].pop()
    with pytest.raises(ValueError, match="every paired trial"):
        score_report(suite, report)
    report = copy.deepcopy(original)
    report["driver_calls"] = 95
    with pytest.raises(ValueError, match="accounting"):
        score_report(suite, report)
    report = copy.deepcopy(original)
    report["runs"][0]["steps"][0]["effective_answer"] = "2"
    with pytest.raises(ValueError, match="fabricated recorded continuation"):
        score_report(suite, report)


@pytest.mark.asyncio
async def test_rescore_rejects_underreported_latency_and_changed_question(suite):
    report = await run_paired(suite, Factory())
    report["runs"][0]["steps"][0]["wall_ms"] = 999
    with pytest.raises(ValueError, match="wall time"):
        score_report(suite, report)
    report["runs"][0]["steps"][0]["wall_ms"] = 0
    report["runs"][0]["steps"][0]["question_sha256"] = "changed"
    with pytest.raises(ValueError, match="frozen question"):
        score_report(suite, report)


@pytest.mark.parametrize("change", [
    lambda s: s.update(evaluation_kind="real_duel"),
    lambda s: s.update(repeats=3),
    lambda s: s.update(max_calls=97),
    lambda s: s.update(step_timeout_ms=0),
    lambda s: s.update(frozen_inputs={}),
    lambda s: s["episodes"].pop(),
    lambda s: s["episodes"][0].update(source=""),
    lambda s: s["episodes"][1].update(id="episode-0"),
    lambda s: s["episodes"][0]["steps"].pop(),
    lambda s: s["episodes"][0]["steps"][0].update(accepted_answers=["999"]),
    lambda s: s["episodes"][0]["steps"][0].update(accepted_answers=["1", "1"]),
    lambda s: s["episodes"][0]["steps"][0].update(legal_answers=[" 1"]),
    lambda s: s["episodes"][0]["steps"][0].update(critical_answers=["999"]),
    lambda s: s["episodes"][0]["steps"][0].update(critical_answers=["1"]),
    lambda s: s["episodes"][0]["steps"][0].update(critical_answers=["2", "2"]),
])
def test_design_cannot_be_changed_after_choosing_gate(suite, change):
    change(suite)
    with pytest.raises(ValueError):
        validate_suite(suite)
