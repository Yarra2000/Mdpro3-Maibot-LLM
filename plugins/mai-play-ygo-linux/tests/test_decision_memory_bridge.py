"""Real bridge prompt/write lifecycle for optional feedback and short plans.

Fake generation verifies plumbing and boundaries, not strategic model quality.
"""
import json

import pytest

from test_ladys_planner import board, idle as make_idle, selection, planner, GREEN, KITCHEN
from test_ladys_guard import solo_sheou
from lab_experimental_imports import bridge as experimental_bridge, audit as experimental_audit
BrainBridge = experimental_bridge.BrainBridge
read_events = experimental_audit.read_events
execution_report_from_events = experimental_audit.execution_report_from_events


PLAN = {"goal": "KEEP_SHEOU_PLAN_01", "preserve": ["耀光[24799107]"],
        "next_step": "根据本题来源和合法候选决定后续目标", "abandon_if": "出现干扰或资源不满足时重新规划"}


def idle(qid="1", rows=None):
    return make_idle(qid, rows=rows or [(1,GREEN,"Summon",0),(2,KITCHEN,"Summon",0)])


def reply(answer="1", plan=PLAN):
    return json.dumps({"answer": answer, "plan": plan}, ensure_ascii=False)


def factory(tmp_path, answers, **kwargs):
    prompts = []
    answers = iter(answers)

    async def generate(prompt):
        prompts.append(prompt)
        answer = next(answers)
        if isinstance(answer, Exception):
            raise answer
        return answer

    bridge = BrainBridge(prefix=tmp_path / "brain", generate=generate, cache_size=0, **kwargs)
    return bridge, prompts


async def tick(bridge, question, state):
    values = state.question(question) if state is not None else question
    text = "\n".join(f"{key}={line}" for key, value in values.items() for line in str(value).splitlines()) + "\n"
    bridge._question_path.write_text(text, encoding="utf-8")
    await bridge._tick()
    return bridge.history()[-1]


def answer_file(bridge):
    return bridge._answer_path.read_text(encoding="utf-8")


def test_live_selection_receipt_cannot_credit_a_different_decoded_model_index():
    chosen={"index":2,"code":32600024,"controller":0,"location":4,"sequence":0}
    model=[{"event":"model_answer_written","question_id":"1","kind":"select_card","answer":"1"}]
    engine=[{"event":"answer_read","question_id":1,"answer":"1"},
            {"event":"selection_decoded","question_id":1,"selected":[chosen]},
            {"event":"selection_final","question_id":1,"selected":[{**chosen,"wire_index":1}],"repaired_by_script":False},
            {"event":"wire_response_queued","question_ids":[1],"payload_hex":"0101"}]
    report=execution_report_from_events(model,engine)
    assert report["decisions"][0]["status"]=="client_answer_read"
    assert not report["decisions"][0]["server_acceptance_confirmed"]


@pytest.mark.asyncio
async def test_three_adjacent_real_ticks_carry_plan_feedback_and_keep_current_candidates(tmp_path):
    bridge, prompts = factory(tmp_path, [reply(), "2", "1"],
                              decision_feedback_enabled=True, decision_plan_enabled=True)
    first = await tick(bridge, idle("1"), board())
    assert first["answer"] == "1" and first["decision_memory"]["plan"] == PLAN
    assert first["model_raw_response"] == reply() and not first["model_plan_error"]
    assert first["memory_trace_anchor"] is None  # no client trace is not an execution receipt
    q2 = selection("2", values=[(1,GREEN,0,4,0),(2,KITCHEN,0,4,1)], hint=505)
    second = await tick(bridge, q2, board(monster=[GREEN,KITCHEN]))
    assert second["answer"] == "2" and answer_file(bridge) == "id=2\nanswer=2\n"
    assert PLAN["goal"] in prompts[1] and "上一步反馈" in prompts[1]
    assert "仅确认桥接已写答复" in prompts[1]
    assert "数字不是本题可直接使用的序号" in prompts[1]
    assert "可选：1、2" in prompts[1]
    q3 = idle("3", rows=[(1,GREEN,"Summon",0),(2,KITCHEN,"Summon",0)])
    third = await tick(bridge, q3, board(hand=[GREEN,KITCHEN]))
    assert third["answer"] == "1" and PLAN["goal"] in prompts[2]
    questions = [row for row in read_events(str(bridge._prefix)+".decisions.jsonl") if row["event"]=="model_question"]
    assert len(questions)==3 and all("decision_memory" in row for row in questions)
    assert questions[1]["decision_memory"]["plan"] == PLAN


@pytest.mark.asyncio
async def test_real_guard_rewrite_clears_new_plan_and_next_prompt_reports_actual_choice(tmp_path, planner):
    bridge,prompts=factory(tmp_path,[reply("1"),"1"],decision_feedback_enabled=True,decision_plan_enabled=True)
    bridge._ladys_planner=planner
    q,state=solo_sheou();q["id"]="1"
    first=await tick(bridge,q,state)
    assert first["model_original_answer"]=="1" and first["answer"]=="4"
    assert first["resource_guard"]["changed"] and first["decision_memory"]["plan"] is None
    assert first["decision_memory"]["status"]=="guard_changed_answer"
    await tick(bridge,idle("2"),board())
    assert PLAN["goal"] not in prompts[1]
    assert '模型原选 "1"' in prompts[1] and '实际写入答复："4"' in prompts[1]
    assert "已被保护逻辑改写" in prompts[1]


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [None, "999", RuntimeError("offline")])
async def test_generation_or_candidate_failure_clears_existing_plan_before_next_question(tmp_path,failure):
    bridge,prompts=factory(tmp_path,[reply(),failure,"1"],decision_feedback_enabled=True,decision_plan_enabled=True)
    await tick(bridge,idle("1"),board())
    failed=await tick(bridge,idle("2"),board())
    assert failed["status"] in {"model_unavailable","invalid_answer"}
    assert failed["decision_memory"]["plan"] is None
    await tick(bridge,idle("3"),board())
    assert PLAN["goal"] in prompts[1] and PLAN["goal"] not in prompts[2]
    assert "桥接未写答复" in prompts[2]


@pytest.mark.asyncio
async def test_atomic_write_failure_does_not_commit_new_plan(tmp_path,monkeypatch):
    bridge,_=factory(tmp_path,[reply()],decision_plan_enabled=True)
    from lab_experimental_imports import bridge as module
    def fail_write(*_args):
        raise OSError("synthetic write failure")
    monkeypatch.setattr(module.os,"replace",fail_write)
    row=await tick(bridge,idle("1"),board())
    assert row["status"]=="write_failed" and row["decision_memory"]["plan"] is None
    assert not bridge._answer_path.exists()


@pytest.mark.asyncio
async def test_malformed_plan_preserves_legal_answer_and_drops_previous_plan(tmp_path):
    malformed=reply("2",{**PLAN,"abandon_if":"x"*201})
    bridge,prompts=factory(tmp_path,[reply(),malformed,"1"],decision_plan_enabled=True)
    await tick(bridge,idle("1"),board())
    row=await tick(bridge,idle("2"),board())
    assert row["answer"]=="2" and row["model_plan_error"]
    assert row["model_raw_response"]==malformed and row["decision_memory"]["plan"] is None
    await tick(bridge,idle("3"),board())
    assert PLAN["goal"] not in prompts[2]


@pytest.mark.asyncio
async def test_default_and_explicit_off_have_identical_prompt_and_plain_answer_behavior(tmp_path,monkeypatch):
    from lab_experimental_imports import bridge as module
    def must_not_parse(_raw):
        raise AssertionError("baseline must not parse envelopes")
    monkeypatch.setattr(module,"parse_decision_envelope",must_not_parse)
    default,prompts_default=factory(tmp_path/"default",["1"])
    disabled,prompts_disabled=factory(tmp_path/"off",["1"],decision_feedback_enabled=False,decision_plan_enabled=False)
    default._question_path.parent.mkdir();disabled._question_path.parent.mkdir()
    one=await tick(default,idle("1"),board());two=await tick(disabled,idle("1"),board())
    assert prompts_default==prompts_disabled and one["answer"]==two["answer"]=="1"
    assert answer_file(default)==answer_file(disabled)=="id=1\nanswer=1\n"
    assert "跨步骤短计划" not in prompts_default[0] and "上一步反馈" not in prompts_default[0]


@pytest.mark.asyncio
async def test_feedback_only_does_not_parse_envelope_or_request_model_plan(tmp_path,monkeypatch):
    from lab_experimental_imports import bridge as module
    monkeypatch.setattr(module,"parse_decision_envelope",lambda _:pytest.fail("feedback-only must keep answer protocol"))
    bridge,prompts=factory(tmp_path,["1","2"],decision_feedback_enabled=True,decision_plan_enabled=False)
    await tick(bridge,idle("1"),board());await tick(bridge,idle("2"),board())
    assert "上一步反馈" in prompts[1] and "跨步骤短计划" not in prompts[1]


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["turn","restart","pregame"])
async def test_turn_change_and_new_game_isolate_plan(tmp_path,change):
    bridge,prompts=factory(tmp_path,[reply(),"1","1"],decision_feedback_enabled=True,decision_plan_enabled=True)
    await tick(bridge,idle("1"),board())
    if change=="turn":
        await tick(bridge,idle("2"),board(turn=3))
    elif change=="restart":
        await tick(bridge,idle("2"),board())
        await tick(bridge,idle("1"),board(turn=1))
    else:
        # Pregame has no current board and must not inherit the previous game's plan.
        await tick(bridge,{"id":"2","kind":"select_turn_order","option":"1;先攻\n2;后攻"},None)
    assert PLAN["goal"] not in prompts[-1] and "跨步骤短计划" not in prompts[-1]
    if change=="restart":assert "上一步反馈" not in prompts[-1]


@pytest.mark.asyncio
async def test_repeated_poll_is_idempotent_with_memory_enabled(tmp_path):
    bridge,prompts=factory(tmp_path,[reply()],decision_feedback_enabled=True,decision_plan_enabled=True)
    await tick(bridge,idle("1"),board())
    await bridge._tick()
    assert len(prompts)==1 and len(bridge.history())==1


@pytest.mark.asyncio
async def test_next_prompt_feedback_cannot_reveal_unknown_opponent_card_identity(tmp_path):
    bridge,prompts=factory(tmp_path,["1","1"],decision_feedback_enabled=True)
    question=selection("1",values=[(1,0,1,4,2)],hint=505)
    question["option"]="1;0;SHOULD_NOT_LEAK_HIDDEN_NAME;1234;5678;1;4;2"
    await tick(bridge,question,board())
    await tick(bridge,idle("2"),board())
    assert "上一步反馈" in prompts[1] and "身份未知" in prompts[1] and "对方怪兽区" in prompts[1]
    assert "SHOULD_NOT_LEAK_HIDDEN_NAME" not in prompts[1]
    assert "1234" not in prompts[1] and "5678" not in prompts[1]


@pytest.mark.asyncio
@pytest.mark.parametrize("maximum,plan_enabled", [(1,True),(2,True),(1,False)])
async def test_single_card_prompt_contract_matches_actual_limit_and_switch(tmp_path,maximum,plan_enabled):
    answer="1" if maximum==1 else "1,2"
    bridge,prompts=factory(tmp_path,[reply(answer) if plan_enabled else answer],decision_plan_enabled=plan_enabled)
    q=selection("1",values=[(1,GREEN,0,4,0),(2,KITCHEN,0,4,1)],hint=511)
    q["max"]=str(maximum)
    row=await tick(bridge,q,board(monster=[GREEN,KITCHEN]))
    assert row["status"]=="answered" and row["answer"]==answer
    expected=plan_enabled and maximum==1
    assert ("【本次操作边界】" in prompts[0]) is expected
    assert ("answer只能填写一个当前候选序号" in prompts[0]) is expected
    assert ("不能用逗号合并后续素材" in prompts[0]) is expected
    if expected:
        assert prompts[0].index("【本次操作边界】") < prompts[0].index("【当前局面】")
        assert "下一张的意图只放进plan.next_step" in prompts[0]
    elif maximum==2:
        assert "最多 2 张" in prompts[0] and answer_file(bridge)=="id=1\nanswer=1,2\n"


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid", ["1,2",reply("1,2")])
async def test_single_card_multi_answer_is_rejected_not_truncated_and_clears_plan(tmp_path,invalid):
    bridge,prompts=factory(tmp_path,[reply(),invalid,"1"],decision_feedback_enabled=True,decision_plan_enabled=True)
    first=await tick(bridge,idle("1"),board())
    assert first["decision_memory"]["plan"]==PLAN
    bridge._answer_path.unlink()  # The real client consumes the previous answer.
    q=selection("2",values=[(1,GREEN,0,4,0),(2,KITCHEN,0,4,1)],hint=511)
    row=await tick(bridge,q,board(monster=[GREEN,KITCHEN]))
    assert "不能用逗号合并后续素材" in prompts[1]
    assert row["status"]=="invalid_answer" and row["answer"] is None
    assert row["decision_memory"]["plan"] is None and not bridge._answer_path.exists()
    events=read_events(str(bridge._prefix)+".decisions.jsonl")
    assert not any(e["event"]=="model_answer_written" and str(e.get("question_id"))=="2" for e in events)
    await tick(bridge,idle("3"),board())
    assert PLAN["goal"] not in prompts[2] and "回答未通过候选或格式校验" in prompts[2]
