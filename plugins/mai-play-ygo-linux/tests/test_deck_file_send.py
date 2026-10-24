"""File delivery contracts: real pool bytes, correct conversation, truthful result."""
import base64
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from test_plugin_lifecycle import make_plugin


@pytest.fixture
def deck_host(tmp_path):
    plugin, ctx = make_plugin(tmp_path / 'data')
    module = sys.modules[type(plugin).__module__]
    pool = module.DeckPool(tmp_path / 'data')
    plugin._deck_pool = pool
    for name in ['测试龙女仆', '测试龙女仆备选']:
        pool.add(group_id='222', display_name=name, contributor_id='111', contributor_name='test',
                 ydk_text='#created by fixture\n#main\n89631139\n89631139\n#extra\n23995346\n!side\n14558127\n',
                 deck_code='', source_format='ydk', main_count=2, extra_count=1, side_count=1)
    # Listing positions must never be confused with database IDs.
    pool._connection.execute('UPDATE decks SET deck_id = deck_id + 80')
    pool._connection.commit()
    ctx.chat = SimpleNamespace(get_all_streams=AsyncMock(return_value={'success': True, 'streams': [
        {'session_id': 's', 'platform': 'qq', 'is_group_session': True, 'group_id': '222'},
        {'session_id': 'private', 'platform': 'qq', 'is_group_session': False, 'group_id': '', 'user_id': '111'},
    ]}))
    ctx.api = SimpleNamespace(call=AsyncMock(return_value={'success': True, 'result':
        {'status': 'ok', 'retcode': 0, 'data': {'file_id': 'file'}}}))
    yield plugin, ctx
    pool.close()


@pytest.mark.parametrize('selector', ['1', '#1', '测试龙女仆'])
async def test_sends_original_file_without_text_cardlist(deck_host, selector):
    plugin, ctx = deck_host
    selected = plugin._deck_pool.list_decks('s')[0]
    raw = selected.ydk_path.read_bytes()
    result = await plugin.tool_send_deck(selector, stream_id='s')
    assert selected.deck_id == 81
    assert result['file_sent'] and result['success'] and result['notice_sent']
    assert result['counts'] == {'main': 2, 'extra': 1, 'side': 1}
    assert result['filename'] == '测试龙女仆.ydk'
    args, kwargs = ctx.api.call.call_args
    assert args == ('adapter.napcat.file.upload_group_file',)
    assert kwargs['params']['group_id'] == '222'
    assert base64.b64decode(kwargs['params']['file'].removeprefix('base64://')) == raw
    assert selected.ydk_path.read_bytes() == raw
    assert not ctx.send.messages and not ctx.llm.calls


async def test_current_file_counts_and_bytes_win_over_stale_database(deck_host):
    plugin, ctx = deck_host
    path = plugin._deck_pool.list_decks('s')[0].ydk_path
    raw = b'\xef\xbb\xbf#main\r\n89631139\r\n#extra\r\n!side\r\n'
    path.write_bytes(raw)
    result = await plugin.tool_send_deck('1', stream_id='s')
    assert result['file_sent'] and result['counts'] == {'main': 1, 'extra': 0, 'side': 0}
    assert base64.b64decode(ctx.api.call.call_args.kwargs['params']['file'][9:]) == raw


async def test_ambiguous_name_returns_choices_without_sending(deck_host):
    plugin, ctx = deck_host
    result = await plugin.tool_send_deck('龙女仆', stream_id='s')
    assert result['requires_selection'] and not result['file_sent']
    assert [c['number'] for c in result['candidates']] == [1, 2]
    ctx.api.call.assert_not_called()


@pytest.mark.parametrize('query', ['', '81', '../../secret.ydk', '不存在的卡组'])
async def test_unknown_queries_never_send(deck_host, query):
    plugin, ctx = deck_host
    result = await plugin.tool_send_deck(query, stream_id='s')
    assert not result['file_sent']
    ctx.api.call.assert_not_called()


async def test_recipient_always_comes_from_current_host_session(deck_host):
    plugin, ctx = deck_host
    result = await plugin.tool_send_deck('1', stream_id='private', user_id='999', group_id='999')
    assert result['file_sent']
    assert ctx.api.call.call_args.args == ('adapter.napcat.file.upload_private_file',)
    assert ctx.api.call.call_args.kwargs['params']['user_id'] == '111'
    assert 'group_id' not in ctx.api.call.call_args.kwargs['params']


@pytest.mark.parametrize('context', [{}, {'stream_id': 'unknown'}, {'stream_id': 's', 'chat_id': 'private'}])
async def test_missing_or_conflicting_context_never_sends(deck_host, context):
    plugin, ctx = deck_host
    result = await plugin.tool_send_deck('1', **context)
    assert not result['file_sent']
    ctx.api.call.assert_not_called()


@pytest.mark.parametrize('response', [None, {}, {'status': 'failed', 'retcode': 1200}, {'status': 'ok', 'retcode': 1},
    {'success': False, 'error': 'host failed'}, {'success': True, 'result': {'status': 'failed', 'retcode': 1200}},
    {'success': True, 'result': None}, {'success': False, 'status': 'ok', 'retcode': 0}])
async def test_unconfirmed_delivery_is_not_success_and_not_retried(deck_host, response):
    plugin, ctx = deck_host
    ctx.api.call.return_value = response
    result = await plugin.tool_send_deck('1', stream_id='s')
    assert not result['success'] and not result['file_sent'] and not result['notice_sent']
    assert result['delivery_status'] == 'unconfirmed'
    assert ctx.api.call.await_count == 1 and not ctx.send.messages


@pytest.mark.parametrize('error', [TimeoutError('timeout'), OSError('connection lost'), ValueError('invalid receipt')])
async def test_timeout_does_not_promise_delivery(deck_host, error):
    plugin, ctx = deck_host
    ctx.api.call.side_effect = error
    result = await plugin.tool_send_deck('1', stream_id='s')
    assert not result['file_sent'] and result['delivery_status'] == 'unconfirmed'
    assert ctx.api.call.await_count == 1


@pytest.mark.parametrize('content', [b'', b'not a deck', b'#extra\n123\n!side\n', b'x' * (2 * 1024 * 1024 + 1)],
                         ids=['empty', 'text', 'no-main', 'oversized'])
async def test_invalid_files_never_upload(deck_host, content):
    plugin, ctx = deck_host
    plugin._deck_pool.list_decks('s')[0].ydk_path.write_bytes(content)
    result = await plugin.tool_send_deck('1', stream_id='s')
    assert not result['file_sent']
    ctx.api.call.assert_not_called()


async def test_command_sends_file_and_only_explains_errors_as_text(deck_host):
    plugin, ctx = deck_host
    await plugin.cmd_send_deck('/发卡组 1', stream_id='s')
    assert ctx.api.call.await_count == 1 and not ctx.send.messages
    await plugin.cmd_send_deck('/导出卡组 不存在', stream_id='s')
    assert ctx.api.call.await_count == 1 and len(ctx.send.messages) == 1


async def test_planner_guidance_requires_available_tool_and_does_not_send(deck_host):
    plugin, ctx = deck_host
    messages = [{'role': 'user', 'content': '发我测试龙女仆卡组'}]
    assert await plugin.on_deck_file_planner_context(messages=messages, tool_definitions=[]) is None
    result = await plugin.on_deck_file_planner_context(messages=messages,
        tool_definitions=[{'type': 'function', 'function': {'name': 'ygo_deck_send'}}])
    outgoing = result['modified_kwargs']['messages']
    assert outgoing[:-1] == messages and len(messages) == 1
    assert 'ygo_deck_send' in outgoing[-1]['content']
    ctx.api.call.assert_not_called()


async def test_reply_context_reports_only_own_session_result(deck_host):
    plugin, ctx = deck_host
    await plugin.tool_send_deck('1', stream_id='s')
    assert await plugin.on_deck_file_reply_context(session_id='private') is None
    result = await plugin.on_deck_file_reply_context(session_id='s', extra_prompt='原提示')
    assert '原提示' in result['modified_kwargs']['extra_prompt']
    assert '测试龙女仆.ydk' in result['modified_kwargs']['extra_prompt']
