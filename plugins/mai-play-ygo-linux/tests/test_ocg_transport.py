"""Verify media through the installed Host serializers and final NapCat encoder."""
import ast
import base64
import importlib.util
import os
from pathlib import Path
import sys
from typing import Any, Dict, List, Optional

import pytest

from test_ocg_original import child, original


def test_image_uses_sdk_binary_content(original):
    instance, _ = original
    messages = child(instance, 'message')
    segments = messages.sdk_segments([messages.MessageSegment.image('base64://YWJj')])
    assert segments == [{'type': 'image', 'content': 'YWJj'}]
    with pytest.raises(ValueError):
        messages.sdk_segments([messages.MessageSegment.image('https://example.invalid/image.png')])


@pytest.fixture
def native_transport():
    root = Path(os.environ.get('MAIBOT_HOST_ROOT', '/MaiMBot'))
    if not (root/'src/plugin_runtime/host/message_utils.py').is_file():
        pytest.skip('Run inside the production image for native Host/NapCat verification')
    # Load the installed pure conversion methods without starting the Host, database,
    # plugins, network connections, or real message delivery.
    from src.common.data_models import message_component_data_model as models
    import hashlib
    namespace = dict(vars(models), base64=base64, hashlib=hashlib,
                     Any=Any, Dict=Dict, List=List, Optional=Optional)

    def load_class(relative, name, methods=None):
        source = root/relative
        node = next(n for n in ast.parse(source.read_text(encoding='utf-8-sig')).body
                    if isinstance(n, ast.ClassDef) and n.name == name)
        if methods is not None:
            node.body = [n for n in node.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                         and n.name in methods]
        tree = ast.Module(body=[ast.ImportFrom(module='__future__',
                          names=[ast.alias(name='annotations')], level=0), node], type_ignores=[])
        exec(compile(ast.fix_missing_locations(tree), str(source), 'exec'), namespace)
        return namespace[name]

    core = load_class('src/plugin_runtime/capabilities/core.py', 'RuntimeCoreCapabilityMixin',
                      {'_normalize_plugin_segment', '_normalize_plugin_segments'})
    utils = load_class('src/plugin_runtime/host/message_utils.py', 'PluginMessageUtils')
    path = root/'plugins/MaiBot-Napcat-Adapter/codecs/outbound'
    spec = importlib.util.spec_from_file_location('ocg_native_outbound', path/'__init__.py',
                                                submodule_search_locations=[str(path)])
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    codec = __import__(spec.name+'.message_codec', fromlist=['NapCatOutboundCodec']).NapCatOutboundCodec()

    def encode(segments, forward=False):
        normalized = core._normalize_plugin_segments(segments)
        if forward:
            # send.forward normalizes each node before wrapping the Host forward component.
            normalized = [{'type': 'forward', 'data': [{'user_id': '999', 'user_nickname': '小蓝',
                          'message_id': 'isolated', 'content': normalized}]}]
        sequence = utils._message_sequence_from_dict(normalized)
        raw = utils._message_sequence_to_dict(sequence)
        return codec.build_outbound_action({'message_info': {'group_info': {'group_id': '222'}},
                                             'raw_message': raw}, {})
    return encode


@pytest.mark.parametrize('layout', ['random', 'card_text', 'reply_at', 'forward'])
async def test_original_media_reaches_final_qq_image_segment(original, native_transport, layout):
    instance, ctx = original
    m = child(instance, 'message')
    # Valid 1x1 PNG, unchanged bytes must arrive at the final OneBot file field.
    png = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aP1sAAAAASUVORK5CYII='
    image = m.MessageSegment.image('base64://'+png)
    header = m.MessageSegment.text('卡片id:67468948  -\n 救济之莱亚德\n')
    message = m.Message([image, header] if layout == 'card_text' else [header, image])
    await instance._legacy_send(message, 'isolated',
                                reply='123' if layout == 'reply_at' else '',
                                user='111' if layout == 'reply_at' else '')
    segments = ctx.send.hybrids[-1]
    action, payload = native_transport(segments, forward=layout == 'forward')
    assert action == ('send_group_forward_msg' if layout == 'forward' else 'send_group_msg')
    parts = payload['message'][0]['data']['content'] if layout == 'forward' else payload['message']
    expected = ['image', 'text'] if layout == 'card_text' else ['text', 'image']
    if layout == 'reply_at':
        expected = ['reply', 'at']+expected
        assert parts[0]['data']['id'] == '123' and parts[1]['data']['qq'] == '111'
    assert [p['type'] for p in parts] == expected
    assert next(p for p in parts if p['type'] == 'text')['data']['text'] == header.data['text']
    assert next(p for p in parts if p['type'] == 'image')['data']['file'] == 'base64://'+png
