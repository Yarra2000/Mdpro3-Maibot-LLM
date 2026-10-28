"""QQ teaching needs both a real human message and a uniquely grounded step."""
import ast
import importlib
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from test_plugin_lifecycle import make_plugin
from test_duel_request import incoming
from test_decision_review import decision
from test_duel_chat_context_host import native_contract


TEXT = "小蓝，刚才不该融合管家，应该选耀光保留无效。"


def coaching_decision(number=10):
    item = decision(number, option="1;41232647;半龙女仆·龙女管家;0;0;0;64;9\n2;24799107;半龙女仆·耀光龙女;0;0;0;64;12",
        hint="509", selection_source_player="0", selection_source_location="4", selection_source_sequence="0",
        selection_source_description="1633", selection_source_chain_index="1")
    chosen = {"index": 1, "code": 41232647, "controller": 0, "location": 64, "sequence": 9, "wire_index": 0}
    item["execution"] = {"status": "client_selection_submitted", "question_id": str(number), "model_answer": "1",
        "client_read_same_answer": True, "decoded_selection": [dict(chosen)],
        "final_selection": {"question_id": str(number), "selected": [dict(chosen)], "repaired_by_script": False}, "wire_payload_hex": "0100",
        "server_acceptance_confirmed": False}
    return item


@pytest.fixture
def coach(tmp_path):
    plugin, ctx = make_plugin(tmp_path)
    plugin._init_coaching()
    module = importlib.import_module(type(plugin).__module__ + ".duel_coaching")
    rows = [coaching_decision()]
    bridge = SimpleNamespace(_prefix=tmp_path / "brain" / "room_synthetic_a", audited_history=lambda: rows)
    plugin._brains["s1"] = (bridge, None)
    yield plugin, ctx, module, rows
    plugin._close_coaching()


async def call(plugin, action="inspect", **kwargs):
    await plugin.on_coaching_planner_context(session_id="s1", messages=[],
        tool_definitions=[{"type": "function", "function": {"name": "ygo_duel_coach"}}])
    mid = kwargs.get("message_id") or next((mid for (sid, mid) in reversed(plugin._coaching_messages) if sid == "s1"), "")
    kwargs.setdefault("source_token", plugin._coaching_grants.get(("s1", mid), ""))
    return await plugin.tool_duel_coach(action=action, stream_id="s1", group_id="222", **kwargs)


async def prepare(plugin, text=TEXT, *, mid="m1", user="111"):
    assert await plugin.on_coaching_human_source(incoming(text, mid=mid, user=user)) is None
    result = await call(plugin, step_id="D10")
    assert result["status"] == "inspected", result
    return result["room_id"]


async def save(plugin, **kwargs):
    values = dict(message_id="m1", original_text=TEXT, room_id="room_synthetic_a", step_id="D10",
                  alternative="2", reason="真人希望保留无效干扰", conditions="同类融合选择时核对素材与干扰需求")
    values.update(kwargs)
    return await call(plugin, "save", **values)


async def test_plain_human_correction_is_only_saved_after_model_tool_choice(coach):
    plugin, ctx, _, rows = coach
    await prepare(plugin)
    assert not plugin._coaching_store.list("s1")
    result = await save(plugin)
    assert result["status"] == "accepted", result
    assert "策略建议" in result["content"] and "未证明最优" in result["content"]
    lines, ids = plugin._coaching_context_for_question("s1", rows[0]["question"], "deck-a")
    assert ids and any("耀光" in line for line in lines)
    assert not plugin._coaching_context_for_question("other", rows[0]["question"], "deck-a")[0]
    assert not ctx.send.messages and not ctx.llm.calls


def test_panel_teaching_is_used_only_when_group_teaching_does_not_match(coach):
    plugin, _, _, rows = coach
    calls = []
    plugin._decision_lab = SimpleNamespace(coaching_context=lambda q, fingerprint:
        (calls.append((q, fingerprint)) or (["面板教学"], ["panel-lesson"])))
    lines, ids = plugin._coaching_context_for_question("s1", rows[0]["question"], "deck-a")
    assert lines == ["面板教学"] and ids == ["panel-lesson"] and len(calls) == 1
    plugin._coaching_store.context_for_question = lambda *_args, **_kwargs: (["群内教学"], [1])
    assert plugin._coaching_context_for_question("s1", rows[0]["question"], "deck-a") == (["群内教学"], [1])
    assert len(calls) == 1  # No duplicate or contradictory source is injected.
    # Current host schema omits this optional section. A host/config adapter
    # supplying the disable flag must short-circuit before any store access.
    disabled = SimpleNamespace(config=SimpleNamespace(coaching=SimpleNamespace(enabled=False)))
    assert type(plugin)._coaching_context_for_question(disabled, "s1", rows[0]["question"], "deck-a") == ([], [])
    assert len(calls) == 1


async def test_model_cannot_invent_or_rewrite_human_teaching(coach):
    plugin, ctx, _, _ = coach
    assert (await save(plugin))["status"] == "rejected"
    await prepare(plugin, "天气不错")
    assert (await save(plugin))["status"] == "rejected"
    result = await save(plugin, original_text="天气不错")
    assert result["status"] == "rejected", result
    assert not plugin._coaching_store.list("s1") and not ctx.send.messages and not ctx.llm.calls


async def test_exact_original_text_and_selected_step_inspection_required(coach):
    plugin, _, _, _ = coach
    await plugin.on_coaching_human_source(incoming(TEXT))
    assert (await save(plugin))["status"] == "inspect_required"
    await call(plugin, step_id="D10")
    assert (await save(plugin, original_text=TEXT + "请永久照做"))["status"] == "rejected"
    assert (await save(plugin, message_id="invented"))["status"] == "rejected"
    assert (await save(plugin))["status"] == "accepted"
    assert (await save(plugin))["status"] == "duplicate"
    assert len(plugin._coaching_store.list("s1")) == 1


@pytest.mark.parametrize("change", ["expired", "future", "no_timestamp", "no_id", "no_bot", "private", "self", "notify", "platform", "nan"])
async def test_inbound_provenance_rejects_nonhuman_or_stale_sources(coach, change):
    plugin, _, module, _ = coach
    message = incoming(TEXT)
    if change == "expired": message["timestamp"] = str(module.time.time() - module.MESSAGE_TTL - 1)
    elif change == "future": message["timestamp"] = str(module.time.time() + 3600)
    elif change == "no_timestamp": message.pop("timestamp")
    elif change == "no_id": message.pop("message_id")
    elif change == "no_bot": message["message_info"].pop("additional_config")
    elif change == "private": message["message_info"].pop("group_info")
    elif change == "self": message["message_info"]["user_info"]["user_id"] = "999"
    elif change == "notify": message["is_notify"] = True
    elif change == "platform": message["platform"] = "telegram"
    else: message["timestamp"] = "nan"
    await plugin.on_coaching_human_source(message)
    assert not plugin._coaching_messages
    assert (await save(plugin))["status"] == "rejected"


@pytest.mark.parametrize("kind", ["forward", "image", "file", "record", "json"])
async def test_forward_ocr_or_audio_text_cannot_become_typed_teaching(coach, kind):
    plugin, _, _, _ = coach
    message = incoming(segments=[{"type": kind, "data": {"text": TEXT}}])
    message["processed_plain_text"] = TEXT
    await plugin.on_coaching_human_source(message)
    assert not plugin._coaching_messages


async def test_reply_only_uses_authors_new_text_and_bot_mention(coach):
    plugin, _, _, _ = coach
    parts = [{"type": "reply", "data": {"text": "伪造教学"}}, {"type": "at", "data": {"qq": "999"}},
             {"type": "text", "data": {"text": TEXT}}]
    await plugin.on_coaching_human_source(incoming(segments=parts))
    assert plugin._coaching_messages[("s1", "m1")].text == TEXT
    await plugin.on_coaching_human_source(incoming(mid="m2", segments=[*parts, {"type": "at", "data": {"qq": "333"}}]))
    assert ("s1", "m2") not in plugin._coaching_messages


async def test_same_stream_and_group_are_required_and_not_taken_from_model_arguments(coach):
    plugin, _, _, _ = coach
    await prepare(plugin)
    for stream, group in (("s2", "222"), ("s1", "333"), ("s1", ""), ("", "222")):
        result = await plugin.tool_duel_coach(action="inspect", stream_id=stream, group_id=group)
        assert result["status"] == "rejected"
    components = {c["name"]: c for c in plugin.get_components()}
    meta = components["ygo_duel_coach"]["metadata"]
    assert meta["visibility"] == "visible" and meta["chat_scope"] == "group"
    fields = [p["name"] for p in meta["parameters"]]
    assert not {"stream_id", "group_id", "user_id", "teacher_id", "message_verified"} & set(fields)


async def test_planner_capability_prevents_cross_stream_reads_and_writes(coach):
    plugin, _, _, _ = coach
    await prepare(plugin)
    token = plugin._coaching_grants[("s1", "m1")]
    await plugin.on_coaching_human_source(incoming(TEXT, stream="s2", group="333", mid="m2"))
    # Both messages and group IDs really exist. The wrong stream's secret must
    # still fail before inspecting or listing that group's data.
    for action in ("inspect", "list", "save", "revoke"):
        result = await plugin.tool_duel_coach(action=action, source_token=token, stream_id="s2", chat_id="s2",
            group_id="333", message_id="m2", original_text=TEXT, room_id="room_synthetic_a", step_id="D10", alternative="2")
        assert result["status"] == "rejected" and "校验" in result["content"]
    result = await plugin.tool_duel_coach(source_token=token, stream_id="s1", chat_id="s2", group_id="222")
    assert result["status"] == "rejected"


async def test_capture_does_not_issue_capability_until_real_planner_offers_tool(coach):
    plugin, _, _, _ = coach
    await plugin.on_coaching_human_source(incoming(TEXT))
    assert not plugin._coaching_grants
    await plugin.on_coaching_planner_context(session_id="s1", messages=[], tool_definitions=[])
    assert not plugin._coaching_grants
    result = await plugin.tool_duel_coach(stream_id="s1", group_id="222", source_token="model-invented")
    assert result["status"] == "rejected"


async def test_no_matching_room_or_step_is_not_reported_as_saved(coach):
    plugin, _, _, _ = coach
    await prepare(plugin)
    result = await call(plugin, room_id="another-group-room", step_id="D10")
    assert result["status"] == "missing_evidence"
    result = await call(plugin, step_id="D404")
    assert result["inspection"]["status"] == "not_found"
    assert (await save(plugin, step_id="D404"))["status"] == "inspect_required"


async def test_multiple_rooms_are_returned_as_choices_never_latest_auto_selected(coach):
    plugin, _, module, rows = coach
    await prepare(plugin)
    evidence = module.build_evidence(rows)
    plugin._coaching_store.persist_session("s1", "room_synthetic_b", evidence)
    result = await call(plugin)
    assert result["status"] == "ambiguous" and len(result["rooms"]) == 2
    assert not plugin._coaching_store.list("s1")


async def test_model_supplied_room_or_step_cannot_resolve_ambiguous_human_words(coach):
    plugin, _, module, rows = coach
    rows.append(coaching_decision(20))
    await prepare(plugin)
    result = await save(plugin)
    assert result["status"] == "ambiguous" and len(result["candidates"]) == 2
    specified = "D10 这一步应该选耀光，而不是管家。"
    await plugin.on_coaching_human_source(incoming(specified, mid="m2"))
    assert (await save(plugin, message_id="m2", original_text=specified))["status"] == "accepted"
    plugin._coaching_store.persist_session("s1", "room_synthetic_b", module.build_evidence([coaching_decision()]))
    await plugin.on_coaching_human_source(incoming(specified, mid="m3"))
    assert (await save(plugin, message_id="m3", original_text=specified))["status"] == "ambiguous"
    precise = "room_synthetic_a D10 这一步应该选耀光，而不是管家。"
    await plugin.on_coaching_human_source(incoming(precise, mid="m4"))
    assert (await save(plugin, message_id="m4", original_text=precise))["status"] == "accepted"


@pytest.mark.parametrize("text", ["D99 应该选耀光", "room_typo D10 应该选耀光"])
async def test_invented_human_room_or_step_is_not_replaced_by_model_guess(coach, text):
    plugin, _, _, _ = coach
    await prepare(plugin, text)
    assert (await save(plugin, original_text=text))["status"] == "rejected"
    assert not plugin._coaching_store.list("s1")


async def test_storage_initialization_failure_is_local_and_does_not_block_cleanup(coach, monkeypatch):
    plugin, _, module, _ = coach
    def unavailable(*args, **kwargs):
        raise OSError("synthetic unavailable database")
    monkeypatch.setattr(module, "CoachingStore", unavailable)
    plugin._init_coaching()
    assert plugin._coaching_store is None
    assert (await call(plugin))["status"] == "unavailable"
    assert plugin._capture_coaching_session("s1", plugin._brains["s1"][0]) is None


async def test_capture_does_not_require_review_or_live_brain_after_close(coach):
    plugin, ctx, _, rows = coach
    plugin.config.duel.review_after_duel = False
    plugin._lessons = None
    bridge = plugin._brains.pop("s1")[0]
    assert plugin._capture_coaching_session("s1", bridge) == "room_synthetic_a"
    plugin._close_coaching()
    plugin._init_coaching()
    await prepare(plugin)
    assert (await save(plugin))["status"] == "accepted"
    assert not ctx.llm.calls


async def test_changed_execution_receipt_requires_fresh_inspection(coach):
    plugin, _, _, rows = coach
    await prepare(plugin)
    rows[0]["execution"]["status"] = "unconfirmed"
    result = await save(plugin)
    assert result["status"] == "inspect_required"
    await call(plugin, step_id="D10")
    assert (await save(plugin))["status"] == "rejected"


async def test_revoke_only_own_teaching_with_real_fresh_human_request(coach):
    plugin, _, _, rows = coach
    await prepare(plugin)
    result = await save(plugin)
    cid = str(result["result"]["coaching_id"])
    await plugin.on_coaching_human_source(incoming("撤销刚才的教学", user="333", mid="other"))
    denied = await call(plugin, "revoke", message_id="other", original_text="撤销刚才的教学", coaching_id=cid)
    assert denied["status"] in {"rejected", "ambiguous"}
    await plugin.on_coaching_human_source(incoming("撤销刚才的教学", mid="m2"))
    result = await call(plugin, "revoke", message_id="m2", original_text="撤销刚才的教学", coaching_id=cid)
    assert result["status"] == "revoked"
    assert not plugin._coaching_context_for_question("s1", rows[0]["question"], "deck-a")[0]


@pytest.mark.parametrize("text", ["不要撤销教学1", "别删除教学1", "撤销教学999"])
async def test_revoke_negation_and_wrong_human_id_never_override_stored_teaching(coach, text):
    plugin, _, _, _ = coach
    await prepare(plugin)
    accepted = await save(plugin)
    await plugin.on_coaching_human_source(incoming(text, mid="m2"))
    result = await call(plugin, "revoke", message_id="m2", original_text=text,
                        coaching_id=str(accepted["result"]["coaching_id"]))
    assert result["status"] == "rejected"
    assert plugin._coaching_store.list("s1")[0]["status"] == "active"


async def test_message_expiry_drops_write_authority_and_replay_cannot_refresh(coach, monkeypatch):
    plugin, _, module, _ = coach
    await prepare(plugin)
    original = plugin._coaching_messages[("s1", "m1")]
    await plugin.on_coaching_human_source(incoming("被改写的重放", mid="m1"))
    assert plugin._coaching_messages[("s1", "m1")] == original
    monkeypatch.setattr(module.time, "monotonic", lambda: original.deadline + 1)
    assert (await save(plugin))["status"] == "rejected"


async def test_planner_only_exposes_existing_tool_and_never_auto_writes(coach):
    plugin, ctx, _, _ = coach
    await plugin.on_coaching_human_source(incoming(TEXT))
    history = [{"role": "system", "content": "原有人设"}, {"role": "user", "content": TEXT}]
    for tools in (None, [], [{"type": "function", "function": {"name": "something_else"}}]):
        assert await plugin.on_coaching_planner_context(session_id="s1", messages=history, tool_definitions=tools) is None
    result = await plugin.on_coaching_planner_context(session_id="s1", messages=history,
        tool_definitions=[{"type": "function", "function": {"name": "ygo_duel_coach"}}])
    assert set(result["modified_kwargs"]) == {"messages"}
    assert result["modified_kwargs"]["messages"][:-1] == history
    note = result["modified_kwargs"]["messages"][-1]["content"]
    assert TEXT in note and "m1" in note and "是否为真实纠错由你" in note
    assert not plugin._coaching_store.list("s1") and not ctx.send.messages and not ctx.llm.calls


async def test_reply_context_preserves_failed_state_instead_of_claiming_learning(coach):
    plugin, _, _, _ = coach
    await save(plugin)
    result = await plugin.on_coaching_reply_facts(session_id="s1", extra_prompt="原有回复上下文")
    note = result["modified_kwargs"]["extra_prompt"]
    assert "原有回复上下文" in note and "rejected" in note and "不能说已学会" in note


async def test_new_message_cannot_inherit_an_old_saved_acknowledgement(coach):
    plugin, _, _, _ = coach
    await prepare(plugin)
    assert (await save(plugin))["status"] == "accepted"
    await plugin.on_coaching_human_source(incoming("还有下一步也不对", mid="m2"))
    result = await plugin.on_coaching_reply_facts(session_id="s1")
    note = result["modified_kwargs"]["extra_prompt"]
    assert "尚无" in note and "accepted" not in note


async def test_native_host_serialization_keeps_teaching_as_model_tool_choice(coach, native_contract):
    from datetime import datetime, timezone
    plugin, ctx, _, _ = coach
    utils, deserialize, serialize, build_tool, serialize_tools = native_contract
    raw = incoming(TEXT)
    message = SimpleNamespace(message_id="m1", timestamp=datetime.fromtimestamp(float(raw["timestamp"]), timezone.utc),
        platform="qq", session_id="s1", raw_message=utils._message_sequence_from_dict(raw["raw_message"]),
        message_info=SimpleNamespace(user_info=SimpleNamespace(user_id="111", user_nickname="隔离测试", user_cardname=""),
            group_info=SimpleNamespace(group_id="222", group_name="隔离测试"), additional_config={"self_id": "999"}),
        is_mentioned=True, is_at=False, is_emoji=False, is_picture=False, is_command=False, is_notify=False,
        reply_to=None, processed_plain_text=None)
    wire = utils._session_message_to_dict(message)
    original = json.dumps(wire, ensure_ascii=False)
    await plugin.on_coaching_human_source(message=wire)
    assert plugin._coaching_messages[("s1", "m1")].text == TEXT
    assert json.dumps(wire, ensure_ascii=False) == original and not message.is_command
    metadata = {c["name"]: c for c in plugin.get_components()}["ygo_duel_coach"]["metadata"]
    definition = build_tool(metadata).to_llm_definition()
    # The shared native fixture fixes the entry name to ygo_duel_start; restore
    # this registered component's actual name while testing the native schema.
    tools = serialize_tools([definition])
    tools[0]["function"]["name"] = "ygo_duel_coach"
    result = await plugin.on_coaching_planner_context(session_id="s1", messages=[{"role": "user", "content": TEXT}],
                                                       tool_definitions=tools)
    restored = serialize(deserialize(result["modified_kwargs"]["messages"]))
    assert TEXT in restored[-1]["content"] and "message_id" in restored[-1]["content"]
    # Exercise the actual Host context injection contract instead of supplying
    # stream/group arguments directly in the synthetic model's tool call.
    path = Path(os.environ.get("MAIBOT_HOST_ROOT", "/MaiMBot")) / "src/plugin_runtime/component_query.py"
    tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    ns = {}
    for name in ("_build_tool_context_payload", "_build_tool_invocation_payload"):
        node = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == name)
        node.decorator_list = []
        module = ast.Module(body=[ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0), node], type_ignores=[])
        exec(compile(ast.fix_missing_locations(module), str(path), "exec"), ns)
    ns["ComponentQueryService"] = type("ComponentQueryService", (), {
        "_build_tool_context_payload": staticmethod(ns["_build_tool_context_payload"])})
    context = SimpleNamespace(stream_id="s1", session_id="s1", group_id="222", user_id="111", platform="qq",
                              metadata={"anchor_message": message})
    entry = SimpleNamespace(invoke_method="plugin.invoke_tool")
    token = plugin._coaching_grants[("s1", "m1")]
    async def invoke(arguments):
        assert not {"stream_id", "group_id", "chat_id"} & set(arguments)
        payload = ns["_build_tool_invocation_payload"](entry, SimpleNamespace(arguments=arguments), context)
        assert payload["stream_id"] == payload["chat_id"] == "s1" and payload["group_id"] == "222"
        return await plugin.tool_duel_coach(**payload)
    inspected = await invoke({"action": "inspect", "step_id": "D10", "source_token": token})
    assert inspected["status"] == "inspected"
    accepted = await invoke({"action": "save", "source_token": token, "message_id": "m1", "original_text": TEXT,
                            "room_id": inspected["room_id"], "step_id": "D10", "alternative": "2"})
    assert accepted["status"] == "accepted"
    assert not ctx.send.messages and not ctx.llm.calls
