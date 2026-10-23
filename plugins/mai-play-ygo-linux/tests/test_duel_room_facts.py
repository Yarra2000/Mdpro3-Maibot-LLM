"""Real room facts must override fabricated success without forcing a duel."""
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from test_duel_request import host,incoming
from test_single_duel import harness


@pytest.mark.parametrize('response',[
    '嗯！房间已经开好啦！房间号是21293，哥哥快点进来吧',
    '房间开好了，快进来吧','开房成功了','已经开好房了','开好了！',
    '房间号：21293','房间密码 abcdef','地址为 mygo.example.org:888',
    '正在开房，哥哥等我','刚刚在开房中啦～',
])
async def test_failure_result_stays_available_and_outbound_claim_is_corrected(host,response):
    plugin,ctx,_=host
    denied=await plugin.tool_start_duel(stream_id='s1',group_id='222')
    assert denied['request_required'] and not denied['success']
    note=await plugin.on_duel_room_reply_facts(session_id='s1',extra_prompt='原有要求')
    assert note['modified_kwargs']['extra_prompt'].startswith('原有要求')
    assert '最近一次开房工具返回' in note['modified_kwargs']['extra_prompt']
    assert '未创建房间' in note['modified_kwargs']['extra_prompt']
    result=await plugin.on_duel_room_reply_guard(session_id='s1',response=response)
    text=result['modified_kwargs']['response']
    assert '没有创建成功' in text and '21293' not in text and 'abcdef' not in text
    assert result['modified_kwargs']['skip_post_process']
    assert not result['modified_kwargs']['enable_chinese_typo']
    assert await plugin.on_duel_room_reply_guard(session_id='other',response=response) is None
    plugin._start_requested_duel.assert_not_called()
    assert not ctx.send.messages


@pytest.mark.parametrize('response',[
    '这局先不打啦','好呀，可以打一局','我今天想继续聊天','你想用什么卡组？',
    '开好了吗？','房间还没开好','开房失败了','房间号是多少？','这张卡攻击力是21293',
    '可以用 /开房 请求联机','房间密码是每局随机生成的',
])
async def test_guard_preserves_model_choice_questions_and_unrelated_chat(host,response):
    plugin,_,_=host
    await plugin.on_duel_request_guard(incoming('小蓝过来打牌'))
    assert await plugin.on_duel_room_reply_guard(session_id='s1',response=response) is None
    assert plugin._peek_duel_request('s1') is not None
    plugin._start_requested_duel.assert_not_called()


async def test_live_room_values_are_authoritative_and_disappear_when_room_closes(host):
    plugin,_,_=host
    hint='服务器 correct.example.org:888\n房间密码 truthful'
    plugin._rooms['s1']=SimpleNamespace(session=SimpleNamespace(info=SimpleNamespace(connection_hint=lambda platform:hint)),task=None)
    assert await plugin.on_duel_room_reply_guard(session_id='s1',response='房间开好了，快来') is None
    result=await plugin.on_duel_room_reply_guard(session_id='s1',response='房间号是21293')
    assert hint in result['modified_kwargs']['response'] and '21293' not in result['modified_kwargs']['response']
    plugin._record_duel_outcome('s1',{'success':True})
    plugin._rooms.clear()
    result=await plugin.on_duel_room_reply_guard(session_id='s1',response='房间已经开好啦')
    assert '没有创建成功' in result['modified_kwargs']['response']
    assert '已结束或关闭' in plugin._duel_fact_prompt('s1')


async def test_preparing_and_busy_states_never_publish_fake_room_ids(host):
    plugin,_,_=host
    plugin._duel_slot=SimpleNamespace(stream_id='s1',phase='opening')
    assert await plugin.on_duel_room_reply_guard(session_id='s1',response='正在开房') is None
    result=await plugin.on_duel_room_reply_guard(session_id='s1',response='房间开好了，房间号21293')
    assert '还没有确认成功' in result['modified_kwargs']['response']
    plugin._duel_slot.phase='closing'
    assert '收尾' in (await plugin.on_duel_room_reply_guard(session_id='s1',response='房间开好了'))['modified_kwargs']['response']
    plugin._touch_duel_topic('other')
    assert '其他群' in plugin._duel_fact_prompt('other')


async def test_late_replies_get_facts_even_after_authorization_expiry(host,monkeypatch):
    plugin,_,module=host
    await plugin.on_duel_request_guard(incoming('小蓝过来打牌'))
    now=module.time.monotonic()
    monkeypatch.setattr(module.time,'monotonic',lambda:now+module.REQUEST_TTL+1)
    assert plugin._peek_duel_request('s1') is None
    assert '没有实际创建' in plugin._duel_fact_prompt('s1')
    assert await plugin.on_duel_room_reply_guard(session_id='s1',response='房间号21293') is not None


@pytest.mark.parametrize('mode',['ok','start_failed','deck_rejected','send_failed','send_exception'])
async def test_real_start_pipeline_returns_structured_truth(harness,mode):
    h=harness
    h.plugin._yield_daily_practice=AsyncMock(return_value=False)
    if mode=='start_failed':h.fail_start=True
    if mode=='deck_rejected':h.accepted=False
    if mode=='send_failed':h.ctx.send.text.return_value=False
    if mode=='send_exception':h.ctx.send.text.side_effect=RuntimeError('send unavailable')
    await h.plugin.on_duel_request_guard(incoming('小蓝过来打牌'))
    result=await h.plugin.tool_start_duel(stream_id='s1',group_id='222')
    created=mode not in ('start_failed','deck_rejected')
    assert result['success']==result['room_created']==created
    if created:
        assert result['notice_sent']==(mode=='ok') and isinstance(result['room'],dict)
    else:
        assert 's1' not in h.plugin._rooms and '没有创建成功' in h.plugin._duel_fact_prompt('s1')
