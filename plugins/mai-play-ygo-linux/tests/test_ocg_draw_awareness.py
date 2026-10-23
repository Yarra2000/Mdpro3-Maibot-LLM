"""Successful command and tool draws become facts available to the same session."""
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from test_ocg_original import original, hook_message


@pytest.fixture
def drawn(original,monkeypatch):
    instance,ctx=original
    js=instance._legacy_query().search('1')
    monkeypatch.setattr(instance,'_legacy_query',lambda:SimpleNamespace(random=lambda:js))
    instance._legacy_present=AsyncMock(return_value=True)
    ctx.maisaka.append_context=AsyncMock(return_value={'success':True})
    return instance,ctx,js.cards[0]


async def test_random_tool_returns_card_facts_and_records_delivered_draw(drawn):
    instance,ctx,card=drawn
    result=await instance.tool_ocg('random',stream_id='s',user_id='111')
    assert result['success'] and result['notice_sent'] and result['context_synced']
    assert result['card']=={'id':1,'name':'青眼白龙','type':card.type,'effect':card.effect}
    assert all(text in result['content'] for text in ('青眼白龙','3000','2500',card.effect))
    instance._legacy_present.assert_awaited_once()
    args,kwargs=ctx.maisaka.append_context.await_args
    assert args[0]=='s' and args[1][0]['type']=='text'
    assert kwargs['visible_text']==args[1][0]['data']
    assert all(text in kwargs['visible_text'] for text in ('111','青眼白龙',card.effect))
    assert kwargs['source_kind']=='plugin:mai-play-ygo-linux:random-card'
    assert not ctx.send.messages and not ctx.maisaka.triggered


@pytest.mark.parametrize('command',['/抽一张卡','/随机一卡','抽一张卡','随机一卡'])
async def test_command_draw_records_card_without_requiring_model_call(drawn,command):
    instance,ctx,_=drawn
    result=await instance.on_ocg_original_hook(hook_message(command),stream_id='group-a')
    assert result['action']=='abort'
    instance._legacy_present.assert_awaited_once()
    assert ctx.maisaka.append_context.await_args.args[0]=='group-a'
    assert '青眼白龙' in ctx.maisaka.append_context.await_args.kwargs['visible_text']
    assert not ctx.send.messages and not ctx.maisaka.triggered


async def test_draw_context_stays_in_callers_session_and_identifies_player(drawn):
    instance,ctx,_=drawn
    await instance._legacy_tool('random',stream_id='group-a',user_id='111')
    await instance._legacy_tool('random',stream_id='group-b',user_id='222')
    a,b=ctx.maisaka.append_context.await_args_list
    assert a.args[0]=='group-a' and '玩家 QQ：111' in a.kwargs['visible_text']
    assert b.args[0]=='group-b' and '玩家 QQ：222' in b.kwargs['visible_text']


async def test_failed_card_delivery_does_not_create_draw_context(drawn):
    instance,ctx,_=drawn
    instance._legacy_present.return_value=False
    result=await instance._legacy_tool('random',stream_id='s',user_id='111')
    assert not result['success'] and 'card' not in result
    ctx.maisaka.append_context.assert_not_called()


@pytest.mark.parametrize('failure',[{'success':False},RuntimeError('context unavailable')])
async def test_context_failure_preserves_successful_draw_and_tool_facts(drawn,failure):
    instance,ctx,_=drawn
    if isinstance(failure,Exception):ctx.maisaka.append_context.side_effect=failure
    else:ctx.maisaka.append_context.return_value=failure
    result=await instance._legacy_tool('random',stream_id='s',user_id='111')
    assert result['success'] and result['notice_sent'] and not result['context_synced']
    assert result['card']['name']=='青眼白龙'
    assert not ctx.send.messages
