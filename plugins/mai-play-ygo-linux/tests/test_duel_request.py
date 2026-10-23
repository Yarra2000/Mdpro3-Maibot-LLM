"""Human intent is observed from inbound messages, never asserted by the model."""
import asyncio
import sys
import time
from unittest.mock import AsyncMock

import pytest

from test_plugin_lifecycle import make_plugin
from test_single_duel import harness


@pytest.fixture
def host(tmp_path):
    plugin,ctx=make_plugin(tmp_path,{'plugin':{'config_version':'1.9.0'},'card_pool':{'auto_update':False}})
    plugin._start_requested_duel=AsyncMock(return_value={'success':True,'content':'ROOM'})
    plugin._yield_daily_practice=AsyncMock()
    return plugin,ctx,sys.modules[type(plugin).__module__+'.duel_request']


def incoming(text='小蓝，帮我开个房',*,stream='s1',user='111',group='222',mid='m1',timestamp=None,segments=None):
    return {'platform':'qq','session_id':stream,'message_id':mid,'timestamp':str(time.time() if timestamp is None else timestamp),
            'message_info':{'user_info':{'user_id':user},'group_info':{'group_id':group},'additional_config':{'self_id':'999'}},
            'raw_message':segments if segments is not None else [{'type':'text','data':text}]}


@pytest.mark.parametrize('text',[
    '小蓝，帮我开个房','小蓝开房','小蓝，请开一个游戏王房间吧！',
    '洗衣龙女，麻烦你给我建一间房','小蓝，能不能帮我开房？',
    '小蓝用龙女仆卡组帮我开个房','小蓝，用龙女仆开个房吧','开个房','请帮我开房',
    '/开房','/开局','/开房 MDPro3','小蓝给我开一局游戏王',
    '小蓝，帮我开房，我用MDPro3','小蓝帮我开个房，用YGOMobile客户端',
])
def test_clear_requests(host,text):
    assert host[2].is_explicit_room_request(text)


@pytest.mark.parametrize('text',[
    '来对哈 小蓝','来对一把','想打牌','有人玩游戏王吗','今天打不打牌',
    '小蓝想开房','小蓝别开房','小蓝不要帮我开房','小蓝暂时不用开房',
    '小蓝，明天帮我开房','如果有人来小蓝帮我开房','小蓝开房了吗','小蓝你会开房吗',
    '小蓝可以开房吗','能不能开房','开房吗','谁来开房','让龙皇开房','小蓝让龙皇开房',
    '他刚才说小蓝帮我开房','有人说“小蓝开房”','小蓝：我已经开房了',
    '> 小蓝帮我开房','`/开房`','/开房是什么意思','/开房了吗','/开房 foo',
    '开局这手牌不错','开房和建房有什么区别','小蓝\n帮我开房',
    '小蓝先别开房我还没准备好','小蓝帮我开房这句话是什么意思',
])
def test_chat_quotes_questions_and_negations_are_not_requests(host,text):
    assert not host[2].is_explicit_room_request(text)


async def test_model_cannot_fabricate_authorization_or_interrupt_practice(host):
    plugin,ctx,_=host
    result=await plugin.tool_start_duel(stream_id='s1',group_id='222',user_id='111',
        confirmed=True,request_text='小蓝帮我开房',explicit_request=True)
    assert result['request_required'] and not result['success'] and not result['notice_sent']
    plugin._start_requested_duel.assert_not_called();plugin._yield_daily_practice.assert_not_called()
    assert not ctx.send.messages and not plugin._rooms and plugin._duel_slot is None


async def test_actual_misfire_does_not_authorize_even_with_bot_name_and_mention(host):
    plugin,_,_=host
    await plugin.on_duel_request_guard(incoming(segments=[{'type':'text','data':'来对哈'},
        {'type':'at','data':{'target_user_id':'555'}},{'type':'text','data':' 小蓝'}]))
    assert (await plugin.tool_start_duel(stream_id='s1',group_id='222'))['request_required']
    plugin._start_requested_duel.assert_not_called()


async def test_real_request_is_stream_bound_and_single_use_under_parallel_calls(host):
    plugin,ctx,_=host
    assert await plugin.on_duel_request_guard(incoming()) is None
    assert (await plugin.tool_start_duel(stream_id='other',group_id='222'))['request_required']
    assert (await plugin.tool_start_duel(stream_id='s1',group_id='other'))['request_required']
    results=await asyncio.gather(*(plugin.tool_start_duel(stream_id='s1',group_id='222') for _ in range(2)))
    assert sum(bool(r.get('request_required')) for r in results)==1
    plugin._start_requested_duel.assert_awaited_once()
    assert not ctx.send.messages
    await plugin.on_duel_request_guard(incoming())
    assert (await plugin.tool_start_duel(stream_id='s1',group_id='222'))['request_required']


async def test_real_bot_mention_and_split_text_are_accepted_but_other_mentions_are_not(host):
    plugin,_,_=host
    parts=[{'type':'at','data':{'target_user_id':'999'}},{'type':'text','data':'请帮我'},
           {'type':'text','data':{'text':'开房'}}]
    await plugin.on_duel_request_guard(incoming(segments=parts))
    assert (await plugin.tool_start_duel(stream_id='s1',group_id='222'))['success']
    parts.append({'type':'at','data':{'target_user_id':'555'}})
    await plugin.on_duel_request_guard(incoming(mid='m2',segments=parts))
    assert (await plugin.tool_start_duel(stream_id='s1',group_id='222'))['request_required']


@pytest.mark.parametrize('kind',['forward','image','file','dict'])
async def test_attachments_and_processed_quoted_text_never_grant_permission(host,kind):
    plugin,_,_=host
    message=incoming(segments=[{'type':kind,'data':{} }])
    message['processed_plain_text']='小蓝帮我开房'
    await plugin.on_duel_request_guard(message)
    assert (await plugin.tool_start_duel(stream_id='s1',group_id='222'))['request_required']


@pytest.mark.parametrize('change',['stale','future','no_timestamp','no_id','private','self','non_qq','notify'])
async def test_only_fresh_human_group_messages_can_authorize(host,change):
    plugin,_,module=host;message=incoming()
    if change=='stale':message['timestamp']=str(time.time()-module.REQUEST_TTL-1)
    elif change=='future':message['timestamp']=str(time.time()+3600)
    elif change=='no_timestamp':message.pop('timestamp')
    elif change=='no_id':message.pop('message_id')
    elif change=='private':message['message_info'].pop('group_info')
    elif change=='self':message['message_info']['user_info']['user_id']='999'
    elif change=='non_qq':message['platform']='telegram'
    else:message['is_notify']=True
    await plugin.on_duel_request_guard(message)
    assert (await plugin.tool_start_duel(stream_id='s1',group_id='222'))['request_required']


@pytest.mark.parametrize('followup',['算了','小蓝，别开房','聊点别的'])
async def test_requester_can_revoke_and_other_group_chat_does_not_count_as_a_request(host,followup):
    plugin,_,_=host
    await plugin.on_duel_request_guard(incoming())
    await plugin.on_duel_request_guard(incoming('普通群聊',user='333',mid='other'))
    assert plugin._room_requests
    await plugin.on_duel_request_guard(incoming(followup,mid='m2'))
    assert (await plugin.tool_start_duel(stream_id='s1',group_id='222'))['request_required']


async def test_expiry_and_reload_drop_unused_requests(host,monkeypatch):
    plugin,_,module=host
    await plugin.on_duel_request_guard(incoming())
    now=module.time.monotonic()
    monkeypatch.setattr(module.time,'monotonic',lambda:now+module.REQUEST_TTL+1)
    assert (await plugin.tool_start_duel(stream_id='s1',group_id='222'))['request_required']
    monkeypatch.undo()
    await plugin.on_duel_request_guard(incoming(mid='m2'))
    plugin._reset_duel_requests()
    assert (await plugin.tool_start_duel(stream_id='s1',group_id='222'))['request_required']


async def test_command_is_explicit_without_model_and_does_not_leave_a_grant(host):
    plugin,_,_=host
    await plugin.on_duel_request_guard(incoming('/开房'))
    await plugin.cmd_start(text='/开房',stream_id='s1',group_id='222')
    plugin._start_requested_duel.assert_awaited_once()
    assert (await plugin.tool_start_duel(stream_id='s1',group_id='222'))['request_required']
    for text in ('/开房是什么意思','/开房 随便写的','小蓝开房',''):
        assert not (await plugin.cmd_start(text=text,stream_id='s1',group_id='222'))[0]
    plugin._start_requested_duel.assert_awaited_once()


async def test_guard_protects_the_real_client_start_pipeline(harness):
    h=harness
    h.plugin._yield_daily_practice=AsyncMock(return_value=False)
    assert (await h.plugin.tool_start_duel(stream_id='s1',group_id='222'))['request_required']
    assert not h.sessions and h.previews==0
    h.plugin._yield_daily_practice.assert_not_called()
    await h.plugin.on_duel_request_guard(incoming())
    await h.plugin.tool_start_duel(stream_id='s1',group_id='222')
    assert len(h.sessions)==1 and h.previews==1 and 's1' in h.plugin._rooms
    h.plugin._yield_daily_practice.assert_awaited_once()
    assert (await h.plugin.tool_start_duel(stream_id='s1',group_id='222'))['request_required']
    assert len(h.sessions)==1


async def test_unload_clears_real_hook_observation(host):
    plugin,_,_=host
    await plugin.on_duel_request_guard(incoming())
    assert plugin._room_requests
    await plugin.on_unload()
    assert not plugin._take_duel_request('s1','222')
