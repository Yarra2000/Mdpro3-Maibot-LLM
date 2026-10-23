"""已验证请求后的全局单局名额；公开工具的请求校验见 test_duel_request.py。"""

import asyncio
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from test_plugin_lifecycle import make_plugin


async def reached(event):
    await asyncio.wait_for(event.wait(), timeout=2)


@pytest.fixture
async def harness(tmp_path, monkeypatch):
    plugin, ctx = make_plugin(tmp_path, {"plugin": {"config_version": "1.9.0"}, "duel": {
        "max_concurrent_rooms": 99, "summarize_with_ai": False,
        "review_after_duel": False, "inject_to_planner": False,
    }})
    module = sys.modules[type(plugin).__module__]
    h = SimpleNamespace(plugin=plugin, ctx=ctx, module=module, sessions=[], previews=0,
                        fail_start=False, fail_stop=False, accepted=True)
    h.preview_entered, h.preview_release = asyncio.Event(), asyncio.Event()
    h.start_entered, h.start_release = asyncio.Event(), asyncio.Event()
    h.stop_entered, h.stop_release = asyncio.Event(), asyncio.Event()
    h.preview_release.set(); h.start_release.set(); h.stop_release.set()
    ctx.send.text = AsyncMock(return_value=True)

    class Session:
        started = False
        deck_error = "DECKERROR"
        bot_lost_before_start = False

        def __init__(self, *args, **kwargs):
            self.finish = asyncio.Event()
            self.stops = 0
            self.kills = 0
            h.sessions.append(self)

        async def start(self):
            h.start_entered.set()
            await h.start_release.wait()
            if h.fail_start:
                raise module.ProcessError("synthetic start failure")
            return SimpleNamespace()

        async def wait_finished(self):
            await self.finish.wait()
            return module.OUTCOME_FINISHED

        def summary_lines(self):
            return ["合成对局结束"]

        def result_dict(self):
            return {"winner_is_self": True, "turns": 1, "deck_name": "测试卡组"}

        async def stop(self):
            self.stops += 1
            h.stop_entered.set()
            await h.stop_release.wait()
            if h.fail_stop:
                raise RuntimeError("synthetic cleanup failure")

        def kill_now(self):
            self.kills += 1

    async def preview(*args, **kwargs):
        h.previews += 1
        h.preview_entered.set()
        await h.preview_release.wait()
        return None

    async def accepted(*args, **kwargs):
        return h.accepted

    monkeypatch.setattr(module, "DuelSession", Session)
    monkeypatch.setattr(plugin, "_check_ready", lambda: "")
    monkeypatch.setattr(plugin, "_pick_deck", lambda *a, **k: (None, ""))
    monkeypatch.setattr(plugin, "_build_session_config", lambda *a, **k: SimpleNamespace())
    monkeypatch.setattr(plugin, "_start_room_brain", preview)
    monkeypatch.setattr(plugin, "_wait_deck_accepted", accepted)
    monkeypatch.setattr(plugin, "_compose_open_message", lambda *a: "ROOM READY")
    try:
        yield h
    finally:
        h.preview_release.set(); h.start_release.set(); h.stop_release.set()
        h.fail_stop = False
        slot = plugin._duel_slot
        if slot is not None:
            await plugin.tool_stop_duel(stream_id=slot.stream_id)


@pytest.mark.asyncio
@pytest.mark.parametrize("second_stream", ["s1", "other-group"])
async def test_overlapping_starts_reject_before_preview_or_client(harness, second_stream):
    h = harness
    h.preview_release.clear()
    first = asyncio.create_task(h.plugin._start_requested_duel(stream_id="s1"))
    await reached(h.preview_entered)
    result = await h.plugin._start_requested_duel(stream_id=second_stream)
    assert result["busy"] and result["notice_sent"]
    h.ctx.send.text.assert_awaited_once_with(result["content"], second_stream)
    assert "创建房间" in result["content"]
    assert h.previews == 1 and not h.sessions
    h.preview_release.set()
    assert "已经开好" in (await first)["content"]
    assert len(h.sessions) == len(h.plugin._rooms) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("started", [False, True])
async def test_waiting_and_playing_reject_command_once_in_same_group(harness, started):
    h = harness
    await h.plugin._start_requested_duel(stream_id="s1")
    h.sessions[0].started = started
    h.ctx.send.text.reset_mock()
    await h.plugin.cmd_start(text="/开房", stream_id="s1")
    h.ctx.send.text.assert_awaited_once()
    message, target = h.ctx.send.text.call_args.args
    assert target == "s1" and ("有人在打" if started else "等玩家") in message
    assert len(h.sessions) == h.previews == 1


@pytest.mark.asyncio
async def test_finish_keeps_slot_until_process_cleanup_then_reopens(harness):
    h = harness
    await h.plugin._start_requested_duel(stream_id="s1")
    task = h.plugin._duel_slot.room_task
    h.stop_release.clear()
    h.sessions[0].finish.set()
    await reached(h.stop_entered)
    result = await h.plugin._start_requested_duel(stream_id="s2")
    assert result["busy"] and "收尾" in result["content"]
    assert len(h.sessions) == 1
    h.stop_release.set()
    await task
    assert not h.plugin._rooms and h.plugin._duel_slot is None
    await h.plugin._start_requested_duel(stream_id="s2")
    assert len(h.sessions) == 2


@pytest.mark.asyncio
async def test_cancel_during_preview_releases_without_starting_client(harness):
    h = harness
    h.preview_release.clear()
    opening = asyncio.create_task(h.plugin._start_requested_duel(stream_id="s1"))
    await reached(h.preview_entered)
    result = await h.plugin.tool_stop_duel(stream_id="s1")
    assert "关掉" in result["content"] and opening.cancelled()
    assert not h.sessions and h.plugin._duel_slot is None
    h.preview_release.set()
    await h.plugin._start_requested_duel(stream_id="s2")
    assert len(h.sessions) == 1


@pytest.mark.asyncio
async def test_cancel_during_client_start_blocks_until_cleanup(harness):
    h = harness
    h.start_release.clear(); h.stop_release.clear()
    opening = asyncio.create_task(h.plugin._start_requested_duel(stream_id="s1"))
    await reached(h.start_entered)
    stop = asyncio.create_task(h.plugin.tool_stop_duel(stream_id="s1"))
    await reached(h.stop_entered)
    result = await h.plugin._start_requested_duel(stream_id="s2")
    assert result["busy"] and "收尾" in result["content"]
    assert not stop.done()
    h.stop_release.set()
    await stop
    assert opening.cancelled() and h.sessions[0].stops == 1
    assert h.plugin._duel_slot is None


@pytest.mark.asyncio
async def test_repeated_cancellation_cannot_release_running_cleanup(harness):
    h = harness
    h.start_release.clear(); h.stop_release.clear()
    opening = asyncio.create_task(h.plugin._start_requested_duel(stream_id="s1"))
    await reached(h.start_entered)
    slot = h.plugin._duel_slot
    opening.cancel()
    await reached(h.stop_entered)
    opening.cancel()
    with pytest.raises(asyncio.CancelledError):
        await opening
    assert (await h.plugin._start_requested_duel(stream_id="s2"))["busy"]
    h.stop_release.set()
    await slot.cleanup_task
    assert h.plugin._duel_slot is None and h.sessions[0].stops == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["start", "deck_rejected"])
async def test_open_failure_cleans_candidate_and_releases(harness, failure):
    h = harness
    h.fail_start = failure == "start"
    h.accepted = failure != "deck_rejected"
    result = await h.plugin._start_requested_duel(stream_id="s1")
    assert "已经开好" not in result["content"]
    assert h.sessions[0].stops == 1
    assert h.plugin._duel_slot is None and not h.plugin._rooms
    h.fail_start = False; h.accepted = True
    await h.plugin._start_requested_duel(stream_id="s2")
    assert len(h.sessions) == 2


@pytest.mark.asyncio
async def test_cleanup_failure_keeps_slot_and_cancel_can_retry(harness):
    h = harness
    await h.plugin._start_requested_duel(stream_id="s1")
    task = h.plugin._duel_slot.room_task
    h.fail_stop = True
    h.sessions[0].finish.set()
    with pytest.raises(RuntimeError, match="cleanup failure"):
        await task
    assert h.plugin._duel_slot.phase == "closing"
    assert (await h.plugin._start_requested_duel(stream_id="s2"))["busy"]
    h.fail_stop = False
    await h.plugin.tool_stop_duel(stream_id="s1")
    assert h.plugin._duel_slot is None


@pytest.mark.asyncio
async def test_old_cleanup_cannot_release_new_room(harness):
    h = harness
    await h.plugin._start_requested_duel(stream_id="s1")
    old = h.plugin._duel_slot
    h.sessions[0].finish.set()
    await old.room_task
    await h.plugin._start_requested_duel(stream_id="s1")
    current = h.plugin._duel_slot
    await h.plugin._close_duel_slot(old)
    assert h.plugin._duel_slot is current
    assert h.plugin._rooms["s1"].session is h.sessions[1]
    assert h.sessions[1].stops == 0


@pytest.mark.asyncio
async def test_unload_also_kills_candidate_before_room_registration(harness):
    h = harness
    h.start_release.clear()
    opening = asyncio.create_task(h.plugin._start_requested_duel(stream_id="s1"))
    await reached(h.start_entered)
    await h.plugin.on_unload()
    with pytest.raises(asyncio.CancelledError):
        await opening
    assert h.sessions[0].kills == 1 and h.plugin._duel_slot is None
    assert (await h.plugin._start_requested_duel(stream_id="s2"))["busy"]


@pytest.mark.asyncio
async def test_busy_send_failure_still_blocks_client_and_command_retries(harness):
    h = harness
    await h.plugin._start_requested_duel(stream_id="s1")
    h.ctx.send.text.reset_mock()
    h.ctx.send.text.side_effect = [False, True]
    await h.plugin.cmd_start(text="/开房", stream_id="s1")
    assert h.ctx.send.text.await_count == 2
    assert len(h.sessions) == h.previews == 1
    h.ctx.send.text.side_effect = None
