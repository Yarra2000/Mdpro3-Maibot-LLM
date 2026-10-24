"""Resolve candidates through actual image input and scoped visual knowledge."""
import asyncio
import base64
import io
import json
import sys
from unittest.mock import AsyncMock

from PIL import Image
import pytest

from test_ocg_original import original,add_pic,hook_message


@pytest.fixture
def inspection(original):
    instance,ctx=original;add_pic(instance)
    instance._legacy_present=AsyncMock(return_value=True)
    ctx.llm.generate=AsyncMock(return_value={'success':True,'response':'蓝色背景中的一只龙。','model':'test-vlm'})
    ctx.maisaka.append_context=AsyncMock(return_value={'success':True})
    return instance,ctx


@pytest.mark.parametrize('entry',['search','inspect','image','ocg-search','ocg-inspect'])
async def test_exact_name_with_fuzzy_alternative_expands_and_reads_real_image(inspection,entry):
    instance,ctx=inspection
    assert instance._legacy_query().search('青眼白龙').amount==2
    args={'stream_id':'a','user_id':'111','group_id':'222','show_to_chat':True}
    if entry=='search':reply=await instance.search_card('青眼白龙',**args)
    elif entry=='inspect':reply=await instance.inspect_card('1',**args)
    elif entry=='image':reply=await instance.get_card_image('1',**args)
    else:reply=await instance.tool_ocg(entry.split('-')[1],'青眼白龙',**args)
    assert reply['success'] and reply['notice_sent'] and reply['card_id']==1
    assert reply['card']['name']=='青眼白龙' and '3000' in reply['content']
    assert reply['visual']['status']=='recognized' and reply['image_sent']
    assert not instance._legacy_searches and not ctx.send.messages
    prompt=ctx.llm.generate.await_args.args[0]
    assert ctx.llm.generate.await_args.kwargs['model']=='vlm'
    assert [p['type'] for p in prompt[0]['content']]==['text','image']
    assert '青眼白龙' not in prompt[0]['content'][0]['text']  # Art is not inferred from the answer.
    raw=base64.b64decode(prompt[0]['content'][1]['image_base64'])
    assert Image.open(io.BytesIO(raw)).size==(421,614)
    context=ctx.maisaka.append_context.await_args
    assert context.args[0]=='a' and '玩家 QQ：111' in context.kwargs['visible_text']
    assert context.args[1][1]['type']=='image' and base64.b64decode(context.args[1][1]['binary_data_base64'])==raw
    assert '蓝色背景中的一只龙' in context.args[1][1]['data']
    assert 'image_base64' not in json.dumps(reply) and 'binary_data_base64' not in json.dumps(reply)


async def test_ambiguous_candidates_have_ids_and_continuation_without_human_wait(inspection):
    instance,ctx=inspection
    reply=await instance.search_card('青眼',stream_id='a',user_id='111')
    assert reply['requires_selection'] and not reply['notice_sent']
    assert {c['id'] for c in reply['results']}=={1,2}
    assert 'ygo_card_inspect' in reply['next_step']
    instance._legacy_present.assert_not_called();ctx.llm.generate.assert_not_called()
    assert not instance._legacy_searches


async def test_no_hit_does_not_render_or_invent_picture(inspection):
    instance,ctx=inspection
    reply=await instance.inspect_card('无此卡片',stream_id='a',user_id='111')
    assert not reply['success'] and reply['results']==[]
    instance._legacy_present.assert_not_called();ctx.llm.generate.assert_not_called()


@pytest.mark.parametrize('failure',[{'success':False,'response':'invented'},
                                  {'success':True,'reasoning':'analysis only, no final visual result'},
                                  RuntimeError('vision failed')])
async def test_failed_vision_keeps_facts_but_never_claims_art_was_seen(inspection,failure):
    instance,ctx=inspection
    if isinstance(failure,Exception):ctx.llm.generate.side_effect=failure
    else:ctx.llm.generate.return_value=failure
    reply=await instance.inspect_card('1',show_to_chat=True,stream_id='a',user_id='111')
    assert reply['card']['name']=='青眼白龙' and reply['visual']['status']=='failed'
    assert not reply['visual']['description']
    assert all(part['type']=='text' for part in ctx.maisaka.append_context.await_args.args[1])
    assert '尚未完成视觉识别' in ctx.maisaka.append_context.await_args.kwargs['visible_text']


async def test_missing_card_art_is_explicit_and_does_not_call_vision(inspection):
    instance,ctx=inspection
    reply=await instance.inspect_card('2',stream_id='a',user_id='111')
    assert reply['card_id']==2 and not reply['image_available'] and not reply['image_sent']
    assert reply['visual']['status']=='unavailable';ctx.llm.generate.assert_not_called()


async def test_same_art_parallel_requests_share_vision_but_keep_contexts_separate(inspection):
    instance,ctx=inspection
    a,b=await asyncio.gather(instance.search_card('1',read_image=True,stream_id='a',user_id='111'),
                             instance.search_card('1',read_image=True,stream_id='b',user_id='222'))
    assert a['visual']['status']==b['visual']['status']=='recognized'
    assert not a['notice_sent'] and not b['notice_sent']
    instance._legacy_present.assert_not_called()
    ctx.llm.generate.assert_awaited_once()
    ctx.maisaka.append_context.assert_not_called()


@pytest.mark.parametrize('entry',['search','ocg-search'])
async def test_fact_lookup_defaults_to_silent_without_visual_work(inspection,entry):
    instance,ctx=inspection
    if entry=='search':reply=await instance.search_card('青眼白龙',stream_id='a',user_id='111')
    else:reply=await instance.tool_ocg('search','青眼白龙',stream_id='a',user_id='111')
    assert reply['success'] and reply['card_id']==1 and not reply['notice_sent']
    assert reply['visual']['status']=='not_requested' and not reply['image_sent']
    instance._legacy_present.assert_not_called();ctx.llm.generate.assert_not_called()
    assert not ctx.send.messages


@pytest.mark.parametrize('entry',['inspect','image','ocg-inspect'])
@pytest.mark.parametrize('legacy_qq',[True,False])
async def test_visual_entries_stay_silent_until_explicit_display_request(inspection,entry,legacy_qq):
    instance,ctx=inspection;instance.config.ocg.legacy_qq=legacy_qq
    args={'stream_id':'a','user_id':'111'}
    if entry=='inspect':reply=await instance.inspect_card('1',**args)
    elif entry=='image':reply=await instance.get_card_image('1',**args)
    else:reply=await instance.tool_ocg('inspect','1',**args)
    assert reply['success'] and reply['visual']['status']=='recognized'
    assert not reply['notice_sent'] and not reply['image_sent']
    instance._legacy_present.assert_not_called()
    assert not ctx.send.messages


async def test_wiki_fallback_never_sends_implicitly_or_claims_visual_recognition(inspection,monkeypatch):
    instance,ctx=inspection
    wiki=sys.modules[type(instance).__module__+'.wiki']
    monkeypatch.setattr(instance,'_search_cards',AsyncMock(return_value=[{'id':1,'cn_name':'青眼白龙'}]))
    monkeypatch.setattr(instance,'_local_card_image',lambda card_id:'image-bytes')
    ctx.send.image=AsyncMock(return_value=True)
    reply=await wiki.YugiohWikiTools.get_card_image(instance,'1',stream_id='a')
    assert reply['image_available'] and not reply['notice_sent']
    assert reply['visual']['status']=='not_requested'
    ctx.send.image.assert_not_called()
    shown=await wiki.YugiohWikiTools.get_card_image(instance,'1',show_to_chat=True,stream_id='a')
    assert shown['notice_sent'] and shown['image_sent']
    assert shown['visual']['status']=='not_requested'
    ctx.send.image.assert_awaited_once_with('image-bytes','a')


async def test_nonlegacy_image_command_still_sends_on_explicit_user_request(inspection,monkeypatch):
    instance,ctx=inspection;instance.config.ocg.legacy_qq=False
    monkeypatch.setattr(instance,'_search_cards',AsyncMock(return_value=[{'id':1,'cn_name':'青眼白龙'}]))
    monkeypatch.setattr(instance,'_local_card_image',lambda card_id:'image-bytes')
    ctx.send.image=AsyncMock(return_value=True)
    reply=await instance.cmd_ocg('/卡图 1',stream_id='a',user_id='111')
    assert reply[0] and '已发送' in reply[1]
    ctx.send.image.assert_awaited_once_with('image-bytes','a')
    ctx.llm.generate.assert_not_called()


def test_lookup_sdk_schemas_expose_explicit_display_and_optional_vision(inspection):
    instance,_=inspection
    for name in ('search_card','inspect_card','get_card_image','tool_ocg'):
        schema=getattr(instance,name).__maibot_component_info__.get_parameters_schema()
        assert schema['properties']['show_to_chat']['type']=='boolean'
        assert 'show_to_chat' not in schema.get('required',[])
        if name in ('search_card','tool_ocg'):
            assert schema['properties']['read_image']['type']=='boolean'
            assert 'read_image' not in schema.get('required',[])


async def test_command_single_result_records_facts_then_visual_in_background(inspection):
    instance,ctx=inspection;started=asyncio.Event();finish=asyncio.Event()
    async def vision(*a,**kw):
        started.set();await finish.wait();return {'success':True,'response':'蓝色画面'}
    ctx.llm.generate.side_effect=vision
    try:
        reply=await instance.on_ocg_original_hook(hook_message('/查卡 1'),stream_id='a')
        assert reply['action']=='abort'
        assert ctx.maisaka.append_context.await_count==1
        await asyncio.wait_for(started.wait(),1)
        tasks=list(instance._legacy_visual_tasks);finish.set();await asyncio.gather(*tasks)
        assert ctx.maisaka.append_context.await_count==2
        assert '蓝色画面' in ctx.maisaka.append_context.await_args.kwargs['visible_text']
    finally:await instance._legacy_shutdown()


async def test_unload_cancels_pending_command_vision(inspection):
    instance,ctx=inspection;started=asyncio.Event()
    async def vision(*a,**kw):started.set();await asyncio.Event().wait()
    ctx.llm.generate.side_effect=vision
    await instance.on_ocg_original_hook(hook_message('/查卡 1'),stream_id='a')
    await asyncio.wait_for(started.wait(),1)
    tasks=list(instance._legacy_visual_tasks)
    await instance._legacy_shutdown()
    assert not instance._legacy_visual_tasks and all(t.done() for t in tasks)
    assert ctx.maisaka.append_context.await_count==1
