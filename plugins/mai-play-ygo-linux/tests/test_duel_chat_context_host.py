"""Check real Host message serialization and model prompt payloads in its image."""
import ast
import base64
import hashlib
import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional

import pytest

from test_duel_request import host, incoming


@pytest.fixture
def native_contract():
    root=Path(os.environ.get('MAIBOT_HOST_ROOT','/MaiMBot'))
    path=root/'src/plugin_runtime/host/message_utils.py'
    if not path.is_file():
        pytest.skip('Native Host prompt contract is checked in the production image')
    from src.common.data_models import message_component_data_model as models
    ns=dict(vars(models),base64=base64,hashlib=hashlib,Any=Any,Dict=Dict,List=List,Optional=Optional,
            MessageDict=dict,MessageInfoDict=dict,UserInfoDict=dict,GroupInfoDict=dict,
            logger=logging.getLogger('native-duel-chat-test'))
    tree=ast.parse(path.read_text(encoding='utf-8-sig'))
    node=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='PluginMessageUtils')
    module=ast.Module(body=[ast.ImportFrom(module='__future__',names=[ast.alias(name='annotations')],level=0),node],type_ignores=[])
    exec(compile(ast.fix_missing_locations(module),str(path),'exec'),ns)
    # Importing the chat package starts Host database/emoji services. Extract
    # only its pure conversion functions so the sandbox needs no live state.
    def load(relative,name):
        source=root/relative
        node=next(n for n in ast.walk(ast.parse(source.read_text(encoding='utf-8-sig')))
                  if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef)) and n.name==name)
        node.decorator_list=[]
        module=ast.Module(body=[ast.ImportFrom(module='__future__',names=[ast.alias(name='annotations')],level=0),node],type_ignores=[])
        exec(compile(ast.fix_missing_locations(module),str(source),'exec'),ns)
        return ns[name]
    from src.llm_models.payload_content.message import MessageBuilder,RoleType
    from src.llm_models.payload_content.tool_option import normalize_tool_option,normalize_tool_options
    from src.core.tooling import ToolSpec
    ns.update(MessageBuilder=MessageBuilder,RoleType=RoleType,normalize_tool_option=normalize_tool_option,
              normalize_tool_options=normalize_tool_options,ToolSpec=ToolSpec)
    for name in ('_normalize_role','_append_content_parts','_build_tool_calls','_build_message_from_dict'):
        load('src/services/llm_service.py',name)
    serialize=load('src/plugin_runtime/hook_payloads.py','serialize_prompt_messages')
    serialize_tools=load('src/plugin_runtime/hook_payloads.py','serialize_tool_definitions')
    parameters=load('src/plugin_runtime/host/component_registry.py','_get_parameters_schema')
    methods={name:staticmethod(load('src/plugin_runtime/component_query.py',name)) for name in (
        '_build_tool_definition','_build_tool_parameters_schema','_get_tool_visibility','_build_tool_spec')}
    query=type('ComponentQueryService',(),methods);ns['ComponentQueryService']=query
    def tool_spec(metadata):
        entry=SimpleNamespace(name='ygo_duel_start',plugin_id='mai-play-ygo-linux',metadata=metadata,
            description=metadata.get('description') or metadata.get('brief_description'),parameters=metadata.get('parameters',[]),
            parameters_raw=metadata.get('parameters_raw',{}),invoke_method='plugin.invoke_tool',legacy_component_type='')
        entry._get_parameters_schema=lambda:parameters(entry)
        return query._build_tool_spec(entry)
    return ns['PluginMessageUtils'],lambda values:[ns['_build_message_from_dict'](v) for v in values],serialize,tool_spec,serialize_tools


@pytest.mark.parametrize('accept',[False,True])
async def test_native_at_request_stays_chat_and_only_model_tool_choice_opens(host,native_contract,accept):
    plugin,ctx,_=host
    utils,deserialize,serialize,build_tool,serialize_tools=native_contract
    parts=[{'type':'at','data':{'target_user_id':'999','target_user_nickname':'崭新的未来龙皇 小蓝'}},
           {'type':'text','data':' 过来打牌'}]
    raw=incoming(segments=parts)
    message=SimpleNamespace(message_id=raw['message_id'],timestamp=datetime.fromtimestamp(float(raw['timestamp']),timezone.utc),
        platform='qq',session_id='s1',raw_message=utils._message_sequence_from_dict(parts),
        message_info=SimpleNamespace(user_info=SimpleNamespace(user_id='111',user_nickname='隔离玩家',user_cardname=''),
            group_info=SimpleNamespace(group_id='222',group_name='隔离测试'),additional_config={'self_id':'999'}),
        is_mentioned=True,is_at=True,is_emoji=False,is_picture=False,is_command=False,is_notify=False,
        reply_to=None,processed_plain_text=None)
    wire=utils._session_message_to_dict(message)
    original=json.dumps(wire,ensure_ascii=False)
    components={c['name']:c for c in plugin.get_components()}
    async def invoke(name,**args):
        return await getattr(plugin,components[name]['metadata']['handler_name'])(**args)
    assert await invoke('ygo_duel_request_guard',message=wire) is None
    assert plugin._peek_duel_request('s1') is not None
    assert json.dumps(wire,ensure_ascii=False)==original and not message.is_command
    assert components['ygo_duel_start']['metadata']['visibility']=='visible'
    assert components['ygo_duel_planner_context']['metadata']['hook']=='maisaka.planner.before_request'
    assert components['ygo_duel_reply_context']['metadata']['hook']=='maisaka.replyer.before_request'
    # Use the Host's tool conversion as well as its final prompt round trip.
    spec=build_tool(components['ygo_duel_start']['metadata'])
    assert spec.metadata['visibility']=='visible'
    tools=serialize_tools([spec.to_llm_definition()])
    history=[{'role':'system','content':'原有人设'}, {'role':'user','content':'@小蓝 过来打牌'}]
    result=await invoke('ygo_duel_planner_context',messages=history,tool_definitions=tools,session_id='s1')
    changed=json.loads(json.dumps(result))['modified_kwargs']
    assert set(changed)=={'messages'}
    restored=serialize(deserialize(changed['messages']))
    assert restored[:-1]==history and 'ygo_duel_start' in restored[-1]['content']
    plugin._start_requested_duel.assert_not_called()
    # Simulate either legal model output. No paid model request or live room.
    if accept:
        assert (await invoke('ygo_duel_start',stream_id='s1',group_id='222'))['success']
        plugin._start_requested_duel.assert_awaited_once()
    else:
        result=await invoke('ygo_duel_reply_context',session_id='s1',extra_prompt='本轮模型选择继续聊天')
        assert '本轮模型选择继续聊天' in result['modified_kwargs']['extra_prompt']
        plugin._start_requested_duel.assert_not_called()
    assert not ctx.send.messages and not ctx.llm.calls


async def test_native_final_reply_consumer_receives_corrected_text_and_postprocess_flags(host,native_contract):
    plugin,ctx,_=host
    await plugin.tool_start_duel(stream_id='s1',group_id='222')  # Actual failed guard result.
    path=Path(os.environ.get('MAIBOT_HOST_ROOT','/MaiMBot'))/'src/maisaka/builtin_tool/reply.py'
    tree=ast.parse(path.read_text(encoding='utf-8-sig'))
    ns={}
    for name in ('_require_hook_bool','_invoke_before_post_process_hook'):
        node=next(n for n in tree.body if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef)) and n.name==name)
        module=ast.Module(body=[ast.ImportFrom(module='__future__',names=[ast.alias(name='annotations')],level=0),node],type_ignores=[])
        exec(compile(ast.fix_missing_locations(module),str(path),'exec'),ns)
    components={c['name']:c for c in plugin.get_components()}
    assert components['ygo_room_reply_guard']['metadata']['hook']=='maisaka.reply.before_post_process'
    class Manager:
        async def invoke_hook(self,name,**kwargs):
            assert name=='maisaka.reply.before_post_process'
            result=await getattr(plugin,components['ygo_room_reply_guard']['metadata']['handler_name'])(**kwargs)
            result=json.loads(json.dumps(result)) if result else {}
            return SimpleNamespace(kwargs={**kwargs,**result.get('modified_kwargs',{})})
    context=SimpleNamespace(runtime=SimpleNamespace(session_id='s1'),get_runtime_manager=lambda:Manager())
    text,options=await ns['_invoke_before_post_process_hook'](context,'房间已经开好啦！房间号是21293','test-message',{})
    assert '21293' not in text and '没有创建成功' in text
    assert options=={'skip_post_process':True,'enable_splitter':False,'enable_chinese_typo':False}
    plugin._start_requested_duel.assert_not_called()
    assert not ctx.send.messages and not ctx.llm.calls
