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


@pytest.mark.parametrize('text',[
    '来找小蓝打牌','小蓝来打一局','小蓝，来打牌！','小蓝一起打牌吧',
    '小蓝过来打牌','请小蓝来打牌','麻烦小蓝来打一局','请小蓝过来打牌',
    '小蓝，和我打一局游戏王','小蓝跟我来一局','小蓝，我们来打一把吧',
    '小蓝，来打一局吗？','小蓝来一局','洗衣龙女，陪我打一局',
    '我来找小蓝打牌','我要找小蓝打牌','我想找小蓝打牌','找小蓝打一把',
    '和小蓝打一局','我和小蓝来一局','我想和小蓝打牌','来找洗衣龙女仆打牌',
    '小蓝，来打游戏王吧，我用MDPro3','小蓝，来打一局，用YGOMobile客户端',
])
async def test_bot_targeted_invitation_grants_exactly_one_tool_call(host,text):
    plugin,_,module=host
    assert module.is_explicit_room_request(text)
    await plugin.on_duel_request_guard(incoming(text))
    assert (await plugin.tool_start_duel(stream_id='s1',group_id='222'))['success']
    assert (await plugin.tool_start_duel(stream_id='s1',group_id='222'))['request_required']
    plugin._start_requested_duel.assert_awaited_once()


@pytest.mark.parametrize('text',[
    '来打牌','来打一局','一起打牌吧','我想打牌','小蓝在打牌','小蓝打牌真厉害',
    '小蓝会打牌吗','小蓝能打牌吗','小蓝可以打牌吗','小蓝想打牌',
    '小蓝别来打一局','小蓝不要来打牌','不想找小蓝打牌','不是来找小蓝打牌',
    '小蓝不来打牌','小蓝我们不打牌','别找小蓝打牌','不用找小蓝打牌',
    '明天来找小蓝打牌','下次来找小蓝打牌','以后找小蓝打牌','小蓝明天来打一局',
    '小蓝等会来打牌','如果小蓝来打一局','要是能找小蓝打牌就好了',
    '他来找小蓝打牌','有人来找小蓝打牌','我朋友来找小蓝打牌','让他找小蓝打牌',
    '来找龙皇打牌','小蓝和龙皇打一局','小蓝帮我找龙皇打牌','找小蓝和龙皇打牌',
    '他说小蓝来打一局','小蓝说来打一局','“来找小蓝打牌”','「小蓝来打一局」',
    '> 小蓝来打一局','小蓝\n来打一局','小蓝来打一局是什么意思',
    '小蓝：来打一局','小蓝:来打牌','小蓝：帮我开房',
    '为什么来找小蓝打牌','小蓝来打一局了吗','我刚才来找小蓝打牌',
    '小蓝来打一局，算了','小蓝，来打牌但是先别开房',
    '小蓝用龙女仆别开房','小蓝用龙女仆不要开房',
    '小蓝用龙女仆来打一局',  # Deck clauses are only supported by explicit room requests.
])
async def test_ambiguous_negated_quoted_future_and_third_party_invitations_never_grant(host,text):
    plugin,_,module=host
    assert not module.is_explicit_room_request(text)
    await plugin.on_duel_request_guard(incoming(text))
    assert (await plugin.tool_start_duel(stream_id='s1',group_id='222'))['request_required']
    plugin._start_requested_duel.assert_not_called()
    plugin._yield_daily_practice.assert_not_called()


@pytest.mark.parametrize('text',['来打牌','过来打牌','来打一局','一起打游戏王吧'])
async def test_play_invitation_requires_real_bot_mention_and_rejects_other_mentions(host,text):
    plugin,_,module=host
    assert not module.is_explicit_room_request(text)
    assert module.is_explicit_room_request(text,mentioned_bot=True)
    assert not module.is_explicit_room_request(text,mentioned_bot=True,mentioned_other=True)
    parts=[{'type':'at','data':{'target_user_id':'999'}},{'type':'text','data':text}]
    await plugin.on_duel_request_guard(incoming(segments=parts))
    assert (await plugin.tool_start_duel(stream_id='s1',group_id='222'))['success']
    parts.append({'type':'at','data':{'target_user_id':'555'}})
    await plugin.on_duel_request_guard(incoming(mid='m2',segments=parts))
    assert (await plugin.tool_start_duel(stream_id='s1',group_id='222'))['request_required']
    plugin._start_requested_duel.assert_awaited_once()


def test_configured_bot_names_are_literal_opponents(host):
    check=host[2].is_explicit_room_request
    assert check('来找蓝蓝+打牌',names=('蓝蓝+',))
    assert check('蓝蓝+来打一局',names=('蓝蓝+',))
    assert not check('来找蓝蓝打牌',names=('蓝蓝+',))


@pytest.mark.parametrize('text',['来找小蓝打牌','小蓝来打一局'])
async def test_invitation_reaches_existing_single_duel_pipeline(harness,text):
    h=harness;h.plugin._yield_daily_practice=AsyncMock(return_value=False)
    await h.plugin.on_duel_request_guard(incoming(text))
    await h.plugin.tool_start_duel(stream_id='s1',group_id='222')
    assert len(h.sessions)==1 and h.previews==1 and 's1' in h.plugin._rooms
    await h.plugin.on_duel_request_guard(incoming(text,stream='other',group='333',mid='m2'))
    assert (await h.plugin.tool_start_duel(stream_id='other',group_id='333'))['busy']
    assert len(h.sessions)==1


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


START_TOOL = {'type': 'function', 'function': {'name': 'ygo_duel_start', 'parameters': {'type': 'object'}}}


async def test_planner_sees_capability_but_remains_free_to_reply_without_opening(host):
    plugin,ctx,_=host
    message=incoming('小蓝来打一局')
    assert await plugin.on_duel_request_guard(message) is None
    history=[{'role':'system','content':'原有人设'}, {'role':'user','content':'小蓝来打一局'}]
    tools=[START_TOOL]
    result=await plugin.on_duel_planner_context(messages=history,tool_definitions=tools,session_id='s1')
    changed=result['modified_kwargs']
    assert set(changed)=={'messages'}  # No forced tool list, tool call or command rewrite.
    assert changed['messages'][:-1]==history
    note=changed['messages'][-1]
    assert note['role']=='system' and 'ygo_duel_start' in note['content']
    assert '由你结合当前对话判断' in note['content'] and '不代表你已经接受或已经开房' in note['content']
    assert len(history)==2 and tools==[START_TOOL] and message['raw_message'][0]['data']=='小蓝来打一局'
    # A model choosing to chat does not cause any implicit room operation.
    reply=await plugin.on_duel_reply_context(session_id='s1',extra_prompt='原有回复要求')
    prompt=reply['modified_kwargs']['extra_prompt']
    assert prompt.startswith('原有回复要求\n\n') and '遵循聊天模型根据对话作出的判断' in prompt
    assert '不能据此声称已经开房' in prompt
    plugin._start_requested_duel.assert_not_called()
    plugin._yield_daily_practice.assert_not_called()
    assert not ctx.send.messages and plugin._peek_duel_request('s1') is not None
    # Opening only happens if the model later chooses the real tool.
    assert (await plugin.tool_start_duel(stream_id='s1',group_id='222'))['success']
    plugin._start_requested_duel.assert_awaited_once()
    assert await plugin.on_duel_reply_context(session_id='s1') is None


@pytest.mark.parametrize('tools',[None,[],[{'type':'function','function':{'name':'reply'}}], [{'function':None}]])
async def test_planner_capability_note_respects_actual_tool_availability(host,tools):
    plugin,_,_=host
    await plugin.on_duel_request_guard(incoming())
    assert await plugin.on_duel_planner_context(messages=[],tool_definitions=tools,session_id='s1') is None
    assert plugin._peek_duel_request('s1') is not None
    plugin._start_requested_duel.assert_not_called()


@pytest.mark.parametrize('state',['ordinary','different_session','cancelled','consumed','expired','reloaded'])
async def test_capability_context_requires_current_unconsumed_request(host,state,monkeypatch):
    plugin,_,module=host
    await plugin.on_duel_request_guard(incoming('今天吃什么' if state=='ordinary' else '小蓝来打一局'))
    session='other' if state=='different_session' else 's1'
    if state=='cancelled':await plugin.on_duel_request_guard(incoming('算了别开房',mid='m2'))
    elif state=='consumed':assert plugin._take_duel_request('s1')
    elif state=='reloaded':plugin._reset_duel_requests()
    elif state=='expired':
        now=module.time.monotonic()
        monkeypatch.setattr(module.time,'monotonic',lambda:now+module.REQUEST_TTL+1)
    assert await plugin.on_duel_planner_context(messages=[],tool_definitions=[START_TOOL],session_id=session) is None
    assert await plugin.on_duel_reply_context(session_id=session) is None
    plugin._start_requested_duel.assert_not_called()


@pytest.mark.parametrize('question',['房间号呢','房间密码呢','开好了吗','人呢','小蓝，开好了没？','还在吗'])
async def test_screenshot_slow_planner_and_progress_question_keep_one_grant(host,monkeypatch,question):
    plugin,_,module=host
    now=module.time.time();mono=module.time.monotonic()
    original=incoming(segments=[{'type':'at','data':{'target_user_id':'999'}},{'type':'text','data':'过来打牌'}])
    await plugin.on_duel_request_guard(original)
    first=plugin._peek_duel_request('s1')
    assert first is not None
    # Reproduce the real 21:25:16 -> 21:29:22 planner delay, with a follow-up.
    monkeypatch.setattr(module.time,'time',lambda:now+246)
    monkeypatch.setattr(module.time,'monotonic',lambda:mono+246)
    assert await plugin.on_duel_request_guard(incoming(question,mid='progress')) is None
    assert plugin._peek_duel_request('s1')==first  # No deadline extension.
    plugin._start_requested_duel.assert_not_called()
    assert (await plugin.tool_start_duel(stream_id='s1',group_id='222'))['success']
    plugin._start_requested_duel.assert_awaited_once()


@pytest.mark.parametrize('state',['none','expired','cancelled','consumed','other_user','other_group'])
async def test_progress_questions_never_create_revive_or_extend_permission(host,monkeypatch,state):
    plugin,_,module=host
    if state!='none':await plugin.on_duel_request_guard(incoming('小蓝过来打牌'))
    if state=='expired':
        now=module.time.monotonic()
        monkeypatch.setattr(module.time,'monotonic',lambda:now+module.REQUEST_TTL+1)
    elif state=='cancelled':await plugin.on_duel_request_guard(incoming('算了别开房',mid='cancel'))
    elif state=='consumed':assert plugin._take_duel_request('s1')
    elif state=='other_user':await plugin.on_duel_request_guard(incoming('聊别的',mid='revoke'))
    elif state=='other_group':assert plugin._take_duel_request('s1')
    message=incoming('开好了吗',mid='progress',user='333' if state=='other_user' else '111',
                     stream='other' if state=='other_group' else 's1',group='444' if state=='other_group' else '222')
    await plugin.on_duel_request_guard(message)
    assert (await plugin.tool_start_duel(stream_id=message['session_id'],group_id=message['message_info']['group_info']['group_id']))['request_required']
    plugin._start_requested_duel.assert_not_called()
