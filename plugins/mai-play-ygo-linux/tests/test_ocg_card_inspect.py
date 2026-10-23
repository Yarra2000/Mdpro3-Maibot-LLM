"""Resolve candidates through actual image input and scoped visual knowledge."""
import asyncio
import base64
import io
import json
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
    args={'stream_id':'a','user_id':'111','group_id':'222'}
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
    reply=await instance.inspect_card('1',stream_id='a',user_id='111')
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
    a,b=await asyncio.gather(instance.inspect_card('1',stream_id='a',user_id='111'),
                             instance.inspect_card('1',stream_id='b',user_id='222'))
    assert a['visual']['status']==b['visual']['status']=='recognized'
    ctx.llm.generate.assert_awaited_once()
    assert {c.args[0] for c in ctx.maisaka.append_context.await_args_list}=={'a','b'}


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
