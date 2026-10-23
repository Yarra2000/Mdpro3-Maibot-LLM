"""独立接口的请求格式、超时取消、错误脱敏与插件路由回归，不调用真实模型。"""
import asyncio
from dataclasses import replace
import json
from pathlib import Path
import sys

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from duel.direct_model import DirectModelClient, DirectModelError, DirectModelSettings
from test_plugin_lifecycle import make_plugin as _make_plugin


SETTINGS = DirectModelSettings('https://example.invalid/v1/', 'synthetic-private-key', 'duel-model',
                               '{"thinking":{"type":"disabled"}}')


def make_plugin(path, config):
    return _make_plugin(path, {'plugin': {'config_version': '1.9.0'}, **config})


def settings_for(plugin):
    # 宿主按包名动态加载插件；使用该包自己的配置类型。
    cls = plugin._decision_generate.__globals__['DirectModelSettings']
    return cls(SETTINGS.base_url, SETTINGS.api_key, SETTINGS.model, '{}')


async def client_with(handler, settings=SETTINGS):
    client = DirectModelClient(settings)
    await client._client.aclose()
    client._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return client


@pytest.mark.asyncio
async def test_request_contract_and_actual_response():
    seen = []
    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={'choices': [{'message': {'content': ' 2 '}}]})
    client = await client_with(handler)
    try:
        assert await client.generate('完整局面', max_tokens=128, timeout=2) == {'success': True, 'response': '2'}
        request = seen[0]
        assert str(request.url) == 'https://example.invalid/v1/chat/completions'
        assert request.headers['Authorization'] == 'Bearer synthetic-private-key'
        assert json.loads(request.content) == {
            'model': 'duel-model', 'messages': [{'role': 'user', 'content': '完整局面'}],
            'max_tokens': 128, 'temperature': 0.0, 'stream': False, 'thinking': {'type': 'disabled'},
        }
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_full_endpoint_and_local_no_auth():
    def handler(request):
        assert str(request.url) == 'http://localhost:9999/v1/chat/completions'
        assert 'Authorization' not in request.headers
        return httpx.Response(200, json={'choices': [{'message': {'content': '1'}}]})
    client = await client_with(handler, replace(SETTINGS, base_url='http://localhost:9999/v1/chat/completions', api_key=''))
    try:
        assert (await client.generate('test', max_tokens=8, timeout=1))['response'] == '1'
    finally:
        await client.close()


@pytest.mark.parametrize('changes', [
    {'base_url': ''}, {'base_url': 'file:///tmp/key'}, {'base_url': 'https://user:secret@example.invalid/v1'},
    {'base_url': 'https://example.invalid/v1?api_key=secret'}, {'base_url': 'https://example.invalid/#secret'},
    {'base_url': 'http://localhost:bad/v1'}, {'model': ' '}, {'api_key': 'key\ninjection'},
    {'extra_body': 'invalid'}, {'extra_body': '[]'}, {'extra_body': '{"stream":true}'},
    {'extra_body': '{"messages":[]}'},
])
def test_invalid_configuration_is_rejected_without_echoing_values(changes):
    with pytest.raises(DirectModelError) as error:
        DirectModelClient(replace(SETTINGS, **changes))
    assert 'synthetic-private-key' not in str(error.value)
    assert 'secret' not in str(error.value)


@pytest.mark.asyncio
@pytest.mark.parametrize('status', [301, 401, 402, 403, 404, 429, 500])
async def test_http_errors_do_not_retry_redirect_or_expose_response(status):
    calls = []
    def handler(request):
        calls.append(request)
        return httpx.Response(status, text='synthetic-private-key private-provider-body',
                              headers={'Location': 'https://other.invalid/'})
    client = await client_with(handler)
    try:
        with pytest.raises(DirectModelError, match=f'HTTP {status}') as error:
            await client.generate('局面', max_tokens=8, timeout=1)
        assert 'synthetic-private-key' not in str(error.value)
        assert 'private-provider-body' not in str(error.value)
        if status == 402:
            assert '余额或额度不可用' in str(error.value)
        assert len(calls) == 1
    finally:
        await client.close()


@pytest.mark.asyncio
@pytest.mark.parametrize('payload', [{}, {'choices': []}, {'choices': [{'message': {'content': None}}]},
                                    {'choices': [{'message': {'content': ''}}]}])
async def test_bad_or_reasoning_only_response_is_not_a_decision(payload):
    client = await client_with(lambda request: httpx.Response(200, json=payload))
    try:
        with pytest.raises(DirectModelError, match='有效文本'):
            await client.generate('test', max_tokens=8, timeout=1)
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_deadline_cancels_inflight_request():
    cancelled = asyncio.Event()
    async def handler(request):
        try:
            await asyncio.sleep(10)
        finally:
            cancelled.set()
    client = await client_with(handler)
    try:
        with pytest.raises(asyncio.TimeoutError):
            await client.generate('test', max_tokens=8, timeout=0.02)
        assert cancelled.is_set()
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_external_cancellation_propagates():
    started, cancelled = asyncio.Event(), asyncio.Event()
    async def handler(request):
        started.set()
        try:
            await asyncio.sleep(10)
        finally:
            cancelled.set()
    client = await client_with(handler)
    task = asyncio.create_task(client.generate('test', max_tokens=8, timeout=10))
    try:
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert cancelled.is_set()
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_network_exception_is_sanitized():
    def handler(request):
        raise httpx.ConnectError('synthetic-private-key', request=request)
    client = await client_with(handler)
    try:
        with pytest.raises(DirectModelError, match='网络请求失败') as error:
            await client.generate('test', max_tokens=8, timeout=1)
        assert 'synthetic-private-key' not in str(error.value)
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_plugin_routes_preview_warmup_and_decisions_and_cleans_up(tmp_path):
    plugin, context = make_plugin(tmp_path, {'llm': {
        'decision_api_enabled': True, 'decision_api_base_url': SETTINGS.base_url,
        'decision_api_key': SETTINGS.api_key, 'decision_api_model': SETTINGS.model,
    }})
    seen = []
    def handler(request):
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={'choices': [{'message': {'content': '1'}}]})
    client = await client_with(handler, settings_for(plugin))
    plugin._direct_decision_client = client
    try:
        assert await plugin._brain_generate('完整局面') == '1'
        await plugin._warmup_brain('test')
        deck = tmp_path / 'deck.ydk'
        deck.write_text('#main\n101\n#extra\n!side\n')
        preview = await plugin._preview_room_deck(deck)
        assert preview.status == 'completed'
        assert len(seen) == 3 and not context.llm.calls
        assert all(call['model'] == SETTINGS.model for call in seen)
        plugin.config.llm.decision_api_enabled = False
        await plugin._brain_generate('走宿主')
        assert client._client.is_closed
        assert context.llm.calls[-1]['model'] == 'utils'
        assert plugin._direct_decision_client is None
    finally:
        await plugin.on_unload()


@pytest.mark.asyncio
async def test_bad_direct_config_never_falls_back_to_shared_model(tmp_path):
    plugin, context = make_plugin(tmp_path, {'llm': {'decision_api_enabled': True}})
    assert await plugin._brain_generate('test') is None
    assert not context.llm.calls


@pytest.mark.asyncio
async def test_timeout_reaches_bridge_and_unload_closes_client(tmp_path):
    plugin, context = make_plugin(tmp_path, {'llm': {'decision_api_enabled': True,
        'decision_api_base_url': SETTINGS.base_url, 'decision_api_key': SETTINGS.api_key,
        'decision_api_model': SETTINGS.model, 'decision_timeout_ms': 1}})
    async def handler(request):
        raise httpx.ReadTimeout('synthetic-private-key', request=request)
    client = await client_with(handler, settings_for(plugin))
    plugin._direct_decision_client = client
    try:
        with pytest.raises(asyncio.TimeoutError):
            await plugin._brain_generate('test')
    finally:
        await plugin.on_unload()
    assert client._client.is_closed
    assert plugin._direct_decision_client is None
