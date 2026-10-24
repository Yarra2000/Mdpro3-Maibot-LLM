"""Ordinary lookup stays quiet; explicit requests remain complete and independent."""
import asyncio
import sqlite3
import sys
import threading
from unittest.mock import Mock

import pytest

from test_ocg_card_inspect import inspection
from test_ocg_original import original, hook_message


async def record_request(instance, text='小蓝，查一下青眼白龙', *, stream='a', user='111', identity='m1'):
    await instance.on_card_lookup_request_context(hook_message(text,user=user,message_id=identity),stream_id=stream)


async def test_plain_lookup_does_not_fetch_images_send_or_inject_context(inspection):
    instance,ctx=inspection
    instance._legacy_pic=Mock(side_effect=AssertionError('Quiet lookup fetched art'))
    reply=await instance.search_card('1',stream_id='a',user_id='111')
    assert reply['card']['name']=='青眼白龙' and reply['visual']['status']=='not_requested'
    assert not reply['notice_sent'] and not reply['context_synced']
    instance._legacy_present.assert_not_called();ctx.llm.generate.assert_not_called()
    ctx.maisaka.append_context.assert_not_called()


async def test_same_query_across_tool_aliases_reuses_search_and_stays_quiet(inspection):
    instance,ctx=inspection
    query=instance._legacy_query();query.search=Mock(wraps=query.search)
    instance._legacy_query=lambda:query
    first=await instance.search_card('青眼白龙',stream_id='a',user_id='111')
    second=await instance.tool_ocg('search',' 青眼白龙 ',stream_id='a',user_id='111')
    assert first['card']==second['card'] and not first['lookup_cached'] and second['lookup_cached']
    query.search.assert_called_once();instance._legacy_present.assert_not_called()
    ctx.llm.generate.assert_not_called();ctx.maisaka.append_context.assert_not_called()


async def test_repeated_negative_query_has_short_cache_and_no_retry_chain(inspection):
    instance,ctx=inspection
    query=instance._legacy_query();query.search=Mock(wraps=query.search);instance._legacy_query=lambda:query
    a=await instance.search_card('不存在',stream_id='a')
    b=await instance.tool_ocg('search','不存在',stream_id='a')
    assert not a['success'] and not b['success'] and b['lookup_cached']
    query.search.assert_called_once();assert '不要' in b['message']
    for key,(_expiry,result) in list(instance._lookup_queries.items()):instance._lookup_queries[key]=(0,result)
    await instance.search_card('不存在',stream_id='a')
    assert query.search.call_count==2


async def test_card_database_change_invalidates_cached_facts(inspection):
    instance,ctx=inspection
    first=await instance.search_card('1',stream_id='a')
    query=instance._legacy_query()
    with sqlite3.connect(query.cdb) as db:db.execute("UPDATE texts SET desc='更新后的卡片效果' WHERE id=1")
    second=await instance.search_card('1',stream_id='a')
    assert not second['lookup_cached'] and first['card']['effect']!=second['card']['effect']
    assert '更新后的' in second['content']


async def test_numeric_id_cache_does_not_override_different_name_search(inspection):
    instance,ctx=inspection
    a=await instance.search_card('01',stream_id='a')
    b=await instance.search_card('0 1',stream_id='a')
    assert a['card_id']==1 and not b['success'] and not b['lookup_cached']


async def test_new_request_arriving_during_search_keeps_separate_display_ticket(inspection):
    instance,ctx=inspection
    await record_request(instance,identity='m1')
    query=instance._legacy_query();search=query.search
    entered=asyncio.Event();release=threading.Event();loop=asyncio.get_running_loop()
    def slow_search(*args):
        loop.call_soon_threadsafe(entered.set)
        assert release.wait(3)
        return search(*args)
    query.search=slow_search;instance._legacy_query=lambda:query
    task=asyncio.create_task(instance.search_card('1',show_to_chat=True,stream_id='a',user_id='111'))
    try:
        await asyncio.wait_for(entered.wait(),1)
        await record_request(instance,identity='m2')
    finally:release.set()
    first=await task
    second=await instance.search_card('1',show_to_chat=True,stream_id='a',user_id='111')
    assert first['notice_sent'] and second['notice_sent'] and not second['display_suppressed']
    assert instance._legacy_present.await_count==2


async def test_one_human_request_does_not_repeat_card_for_tool_aliases(inspection):
    instance,ctx=inspection
    await record_request(instance)
    a=await instance.search_card('青眼白龙',show_to_chat=True,stream_id='a',user_id='111')
    b=await instance.inspect_card('1',show_to_chat=True,stream_id='a',user_id='111')
    c=await instance.get_card_image('青眼白龙',show_to_chat=True,stream_id='a',user_id='111')
    assert a['notice_sent'] and a['visual']['status']=='recognized'
    assert all(x['display_suppressed'] and x['previously_sent'] and not x['notice_sent'] for x in (b,c))
    instance._legacy_present.assert_awaited_once();ctx.maisaka.append_context.assert_awaited_once()
    ctx.llm.generate.assert_awaited_once()


@pytest.mark.parametrize('stream,user,identity',[('a','111','m2'),('a','222','m1'),('b','111','m1')])
async def test_new_message_other_player_and_other_chat_can_request_same_card(inspection,stream,user,identity):
    instance,ctx=inspection
    await record_request(instance)
    await instance.inspect_card('1',show_to_chat=True,stream_id='a',user_id='111')
    await record_request(instance,stream=stream,user=user,identity=identity)
    reply=await instance.inspect_card('1',show_to_chat=True,stream_id=stream,user_id=user)
    assert reply['notice_sent'] and not reply['display_suppressed']
    assert instance._legacy_present.await_count==2


async def test_failed_display_can_retry_without_false_deduplication(inspection):
    instance,ctx=inspection
    await record_request(instance)
    instance._legacy_present.side_effect=[False,True]
    first=await instance.inspect_card('1',show_to_chat=True,stream_id='a',user_id='111')
    second=await instance.inspect_card('1',show_to_chat=True,stream_id='a',user_id='111')
    assert not first['notice_sent'] and second['notice_sent'] and not second['display_suppressed']


async def test_concurrent_explicit_calls_display_only_once(inspection):
    instance,ctx=inspection
    await record_request(instance)
    replies=await asyncio.gather(*(instance.inspect_card('1',show_to_chat=True,stream_id='a',user_id='111') for _ in range(3)))
    assert sum(reply['notice_sent'] for reply in replies)==1
    instance._legacy_present.assert_awaited_once();ctx.maisaka.append_context.assert_awaited_once()


async def test_internal_visual_request_does_not_display_or_append_context(inspection):
    instance,ctx=inspection
    reply=await instance.inspect_card('1',stream_id='a',user_id='111')
    assert reply['visual']['status']=='recognized' and not reply['notice_sent']
    instance._legacy_present.assert_not_called();ctx.maisaka.append_context.assert_not_called()


async def test_followup_facts_reuses_known_visual_without_loading_image_again(inspection):
    instance,ctx=inspection
    visual=await instance.inspect_card('1',stream_id='a',user_id='111')
    instance._legacy_pic=Mock(side_effect=AssertionError('Facts followup refetched art'))
    reply=await instance.search_card('1',stream_id='a',user_id='111')
    assert reply['visual']['status']=='recognized' and reply['visual']['description']==visual['visual']['description']
    assert reply['visual']['cached'] and not reply['notice_sent']
    ctx.llm.generate.assert_awaited_once();ctx.maisaka.append_context.assert_not_called()


async def test_policy_uses_current_tools_and_recent_results_without_changing_history(inspection):
    instance,ctx=inspection
    messages=[{'role':'user','content':'小蓝查卡有点勤快了'}]
    assert await instance.on_card_lookup_planner_context(messages=messages,tool_definitions=[]) is None
    await instance.search_card('1',stream_id='a')
    reply=await instance.on_card_lookup_planner_context(messages=messages,session_id='a',
        tool_definitions=[{'function':{'name':'ygo_card_search'}}])
    note=reply['modified_kwargs']['messages'][-1]['content']
    assert 'show_to_chat=false' in note and '普通聊天' in note and '青眼白龙' in note
    assert reply['modified_kwargs']['messages'][:-1]==messages and len(messages)==1
    other=await instance.on_card_lookup_planner_context(messages=messages,session_id='b',
        tool_definitions=[{'function':{'name':'ygo_card_search'}}])
    assert '青眼白龙' not in other['modified_kwargs']['messages'][-1]['content']


async def test_query_cache_is_bounded_and_request_hook_accepts_missing_metadata(inspection):
    instance,ctx=inspection
    for i in range(135):await instance.search_card(f'无结果{i}',stream_id='a')
    assert len(instance._lookup_queries)<=128
    await instance.on_card_lookup_request_context(message={})
    await instance.on_card_lookup_request_context(message={'message_info':{'user_info':'malformed'}})
