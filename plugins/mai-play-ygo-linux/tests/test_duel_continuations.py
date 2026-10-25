"""Continuation intent comes from fresh human messages and actual tool outcomes."""
import asyncio
import time
from unittest.mock import AsyncMock

import pytest

from test_duel_request import host, incoming, START_TOOL
from test_single_duel import harness


def mention(text):
    return [{'type':'at','data':{'target_user_id':'999'}},{'type':'text','data':text}]


async def fail_room(plugin):
    async def failed(**kwargs):
        result={'success':False,'room_created':False,'content':'真实开房失败测试回执'}
        plugin._record_duel_outcome(kwargs['stream_id'],result)
        return result
    plugin._start_requested_duel=AsyncMock(side_effect=failed)
    await plugin.on_duel_request_guard(incoming('小蓝帮我开房',mid='first'))
    assert not (await plugin.tool_start_duel(stream_id='s1',group_id='222'))['success']
    assert plugin._room_retry_requests


@pytest.mark.parametrize('text',['那来一局','那就来一局','好，那来一局吧','那来打一把'])
async def test_addressed_confirmation_is_one_real_model_choice(host,text):
    plugin,ctx,module=host
    assert module.is_explicit_room_request(text,mentioned_bot=True)
    assert not module.is_explicit_room_request(text)
    await plugin.on_duel_request_guard(incoming(segments=mention(text)))
    assert plugin._peek_duel_request('s1') is not None
    plugin._start_requested_duel.assert_not_called()  # Granting does not auto-open.
    note=await plugin.on_duel_planner_context(messages=[],tool_definitions=[START_TOOL],session_id='s1')
    assert set(note['modified_kwargs'])=={'messages'}
    assert (await plugin.tool_start_duel(stream_id='s1',group_id='222'))['success']
    assert (await plugin.tool_start_duel(stream_id='s1',group_id='222'))['request_required']
    assert not ctx.send.messages


@pytest.mark.parametrize('text',['小蓝，那来一局','洗衣龙女，那就来一局吧'])
async def test_named_confirmation_needs_no_extra_full_room_request(host,text):
    plugin,_,_=host
    await plugin.on_duel_request_guard(incoming(text))
    assert (await plugin.tool_start_duel(stream_id='s1',group_id='222'))['success']


@pytest.mark.parametrize('text',['那来一局','再试试','再试一次','小蓝，再试试','再开一次吧'])
async def test_same_person_can_continue_pending_request_without_auto_open(host,text):
    plugin,_,_=host
    await plugin.on_duel_request_guard(incoming('小蓝帮我开房',mid='first'))
    await plugin.on_duel_request_guard(incoming(text,mid='followup'))
    plugin._start_requested_duel.assert_not_called()
    assert (await plugin.tool_start_duel(stream_id='s1',group_id='222'))['success']
    plugin._start_requested_duel.assert_awaited_once()


@pytest.mark.parametrize('text',['再试试','那来一局','那就来一局','小蓝，再试一次','重新开房'])
async def test_real_failure_then_fresh_retry_grants_only_one_attempt(host,text):
    plugin,ctx,_=host
    await fail_room(plugin)
    await plugin.on_duel_request_guard(incoming(text,mid='retry'))
    assert plugin._start_requested_duel.await_count==1
    assert (await plugin.tool_start_duel(stream_id='s1',group_id='222'))['room_created'] is False
    assert (await plugin.tool_start_duel(stream_id='s1',group_id='222'))['request_required']
    assert plugin._start_requested_duel.await_count==2
    await plugin.on_duel_request_guard(incoming(text,mid='retry'))
    assert (await plugin.tool_start_duel(stream_id='s1',group_id='222'))['request_required']
    assert not ctx.send.messages


@pytest.mark.parametrize('state',['none','different_person','different_group','different_stream','expired','cancelled',
    'changed_topic','reloaded','successful','fabricated_failure','other_mention','attachment','stale','no_id','self','quoted','negated','future'])
async def test_retry_never_crosses_actor_context_or_revives_invalid_requests(host,monkeypatch,state):
    plugin,ctx,module=host
    if state not in {'none','fabricated_failure'}:await fail_room(plugin)
    if state=='fabricated_failure':
        # A model calling without any observed human intent does not seed a retry.
        assert (await plugin.tool_start_duel(stream_id='s1',group_id='222',confirmed=True))['request_required']
    elif state=='expired':
        mono=module.time.monotonic();monkeypatch.setattr(module.time,'monotonic',lambda:mono+module.REQUEST_TTL+1)
    elif state in {'cancelled','changed_topic'}:
        await plugin.on_duel_request_guard(incoming('算了别开房' if state=='cancelled' else '聊聊画画吧',mid='stop'))
    elif state=='reloaded':plugin._reset_duel_requests()
    elif state=='successful':
        await plugin.on_duel_request_guard(incoming('小蓝帮我开房',mid='success-request'))
        assert plugin._take_duel_request('s1','222')
        plugin._record_duel_outcome('s1',{'success':True,'room_created':True})
        plugin._finish_duel_request('s1',plugin._room_attempts['s1'],{'success':True,'room_created':True})
    message=incoming('再试试',mid='retry',user='333' if state=='different_person' else '111',
        group='444' if state=='different_group' else '222',stream='other' if state=='different_stream' else 's1')
    if state=='other_mention':message['raw_message']=[{'type':'at','data':{'qq':'555'}},{'type':'text','data':'再试试'}]
    elif state=='attachment':message['raw_message']=[{'type':'image','data':{}}];message['processed_plain_text']='再试试'
    elif state=='stale':message['timestamp']=str(time.time()-module.REQUEST_TTL-1)
    elif state=='no_id':message.pop('message_id')
    elif state=='self':message['message_info']['user_info']['user_id']='999'
    elif state=='quoted':message['raw_message']=[{'type':'text','data':'“再试试”'}]
    elif state=='negated':message['raw_message']=[{'type':'text','data':'不要再试试'}]
    elif state=='future':message['raw_message']=[{'type':'text','data':'明天再试试'}]
    await plugin.on_duel_request_guard(message)
    before=plugin._start_requested_duel.await_count
    assert (await plugin.tool_start_duel(stream_id=message['session_id'],group_id=message['message_info']['group_info']['group_id']))['request_required']
    assert plugin._start_requested_duel.await_count==before
    assert not ctx.send.messages


async def test_retry_progress_does_not_extend_original_deadline_or_create_grant(host,monkeypatch):
    plugin,_,module=host
    await fail_room(plugin)
    retry=plugin._room_retry_requests['s1']
    mono=module.time.monotonic();monkeypatch.setattr(module.time,'monotonic',lambda:mono+30)
    await plugin.on_duel_request_guard(incoming('开好了吗',mid='progress'))
    assert plugin._room_retry_requests['s1']==retry and plugin._peek_duel_request('s1') is None
    await plugin.on_duel_request_guard(incoming('再试试',mid='retry'))
    assert plugin._peek_duel_request('s1') is not None


async def test_parallel_denial_does_not_consume_the_actual_opening_context(host):
    plugin,_,_=host
    await plugin.on_duel_request_guard(incoming('小蓝帮我开房',mid='first'))
    assert plugin._take_duel_request('s1','222')
    assert (await plugin.tool_start_duel(stream_id='s1',group_id='222'))['request_required']
    assert plugin._room_attempts
    plugin._record_duel_outcome('s1',{'success':False,'room_created':False,'content':'启动失败'})
    plugin._finish_duel_request('s1',plugin._room_attempts['s1'],{'success':False,'room_created':False})
    await plugin.on_duel_request_guard(incoming('再试试',mid='retry'))
    assert plugin._peek_duel_request('s1') is not None


async def test_pipeline_exception_can_be_retried_only_by_new_human_message(host):
    plugin,_,_=host
    plugin._start_requested_duel=AsyncMock(side_effect=RuntimeError('mock start failure'))
    await plugin.on_duel_request_guard(incoming('小蓝帮我开房',mid='first'))
    with pytest.raises(RuntimeError):await plugin.tool_start_duel(stream_id='s1',group_id='222')
    assert plugin._room_retry_requests and plugin._peek_duel_request('s1') is None
    await plugin.on_duel_request_guard(incoming('再试试',mid='retry'))
    assert plugin._peek_duel_request('s1') is not None


@pytest.mark.parametrize('text',['算了别开房','聊聊别的吧'])
async def test_cancellation_during_opening_cannot_be_revived_by_late_failure(host,text):
    plugin,_,_=host
    started=asyncio.Event();finish=asyncio.Event()
    async def slow(**kwargs):
        started.set();await finish.wait()
        return {'success':False,'room_created':False}
    plugin._start_requested_duel=AsyncMock(side_effect=slow)
    await plugin.on_duel_request_guard(incoming('小蓝帮我开房',mid='first'))
    task=asyncio.create_task(plugin.tool_start_duel(stream_id='s1',group_id='222'))
    await started.wait()
    await plugin.on_duel_request_guard(incoming(text,mid='cancel'))
    finish.set();await task
    assert not plugin._room_retry_requests
    await plugin.on_duel_request_guard(incoming('再试试',mid='retry'))
    assert plugin._peek_duel_request('s1') is None


async def test_result_is_bound_to_the_request_that_started_that_invocation(host):
    plugin,_,module=host
    await plugin.on_duel_request_guard(incoming('小蓝帮我开房',mid='first'))
    assert plugin._take_duel_request('s1','222')
    first=plugin._room_attempts['s1']
    await plugin.on_duel_request_guard(incoming('小蓝帮我开房',user='333',mid='new-person'))
    assert plugin._take_duel_request('s1','222')
    second=plugin._room_attempts['s1']
    plugin._finish_duel_request('s1',first,{'success':False,'room_created':False})
    assert not plugin._room_retry_requests and plugin._room_attempts['s1']==second
    plugin._finish_duel_request('s1',second,{'success':False,'room_created':False})
    assert plugin._room_retry_requests['s1'].user_id=='333'


async def test_failed_real_pipeline_then_retry_uses_same_single_duel_slot(harness):
    h=harness;h.fail_start=True
    await h.plugin.on_duel_request_guard(incoming(segments=mention('那来一局'),mid='first'))
    first=await h.plugin.tool_start_duel(stream_id='s1',group_id='222')
    assert not first['success'] and not first['room_created'] and h.plugin._duel_slot is None
    await h.plugin.on_duel_request_guard(incoming('再试试',mid='retry'))
    h.fail_start=False
    second=await h.plugin.tool_start_duel(stream_id='s1',group_id='222')
    assert second['success'] and second['room_created'] and len(h.sessions)==2
    assert 's1' in h.plugin._rooms
    assert (await h.plugin.tool_start_duel(stream_id='s1',group_id='222'))['request_required']
    # Repeating an old utterance cannot grant another open after success.
    await h.plugin.on_duel_request_guard(incoming('再试试',mid='after-success'))
    assert (await h.plugin.tool_start_duel(stream_id='s1',group_id='222'))['request_required']
