"""Original OCG text, layouts, message payloads and multi-message interactions."""
import ast
import asyncio
import base64
from datetime import datetime, timezone, timedelta
import hashlib
import io
import json
import os
from pathlib import Path
import random
import sqlite3
import sys
from types import SimpleNamespace

import pytest
from PIL import Image

pytest.importorskip('maibot_sdk')
from test_plugin_lifecycle import make_cards_cdb,make_plugin

ROOT=Path(__file__).resolve().parents[1]
ASSETS=Path(os.environ.get('OCG_ORIGINAL_ASSETS',ROOT.parent.parent.parent/'artifacts/ocgbot-parity-assets'))


@pytest.fixture
def original(tmp_path):
    db=make_cards_cdb(tmp_path/'cards.cdb',list(range(1,13)))
    with sqlite3.connect(db) as c:
        c.execute("UPDATE texts SET name='青眼白龙',desc='以高攻击力著称的传说之龙。' WHERE id=1")
        c.execute("UPDATE datas SET type=17,atk=3000,def=2500,level=8,race=8192,attribute=16 WHERE id=1")
        c.execute("UPDATE texts SET name='青眼白龙乙' WHERE id=2")
    instance,ctx=make_plugin(tmp_path/'data',{'plugin':{'enabled':True,'config_version':'1.9.0'},
        'paths':{'cards_cdb':str(db)},'ocg':{'legacy_qq':True,'random_cd':0,'guess_cd':0,'static_path':str(ASSETS)},
        'webui':{'enabled':False},'card_pool':{'auto_update':False}})
    ctx.send.hybrids=[];ctx.send.forwards=[]
    async def hybrid(segments,stream,**kwargs):
        ctx.send.hybrids.append(segments);return True
    async def forward(messages,stream,**kwargs):
        ctx.send.forwards.append(messages);return True
    async def get(key,default=None):return ['qq:111'] if key=='plugin.permission' else '123456'
    ctx.send.hybrid=hybrid;ctx.send.forward=forward;ctx.config=SimpleNamespace(get=get)
    instance._legacy_init()
    return instance,ctx


@pytest.fixture
def visual(original):
    if not (ASSETS/'fonts/msyh.ttc').is_file():
        pytest.skip('Original assets not cached; set OCG_ORIGINAL_ASSETS for pixel/render verification')
    return original


def child(instance,name):
    return sys.modules[type(instance).__module__+'.ocg_legacy.'+name]


def hook_message(text,user='111',group='222',message_id='m1'):
    return {'processed_plain_text':text,'message_info':{'platform':'qq','message_id':message_id,
        'user_info':{'user_id':user},'group_info':{'group_id':group}}}


def add_pic(instance,card_id=1):
    path=instance._legacy_assets().root/f'pics/{card_id}.jpg'
    path.parent.mkdir(parents=True,exist_ok=True)
    Image.new('RGB',(421,614),'#346699').save(path)
    return path


def test_original_functions_and_static_art_are_byte_preserved():
    root=ROOT/'ocg_legacy';manifest=json.loads((root/'provenance.json').read_text())
    mapping={'libraries/globalMessage.py':'words.py','libraries/image.py':'image.py','libraries/FontUtil.py':'fonts.py',
             'daily.py':'daily.py','libraries/Card.py':'card.py','libraries/sendAction.py':'send.py',
             'libraries/charpic.py':'charpic.py','guess_card.py':'guess.py'}
    for key,digest in manifest['sha256'].items():
        if key.startswith('static/'):
            assert hashlib.sha256((root/key).read_bytes()).hexdigest()==digest
            continue
        source,name=key.split(':')
        text=(root/mapping[source]).read_text(encoding='utf-8')
        nodes=ast.parse(text).body
        node=next(n for n in nodes if getattr(n,'name',None)==name or
                  isinstance(n,ast.Assign) and any(getattr(t,'id',None)==name for t in n.targets))
        assert hashlib.sha256(ast.get_source_segment(text,node).encode()).hexdigest()==digest,key


def test_default_settings_and_original_fuzzy_sort_alias_and_custom_cards(original):
    instance,_=original
    defaults=type(instance.config.ocg)()
    assert defaults.legacy_qq and defaults.guess_cd==20 and defaults.guess_timeout==30 and not defaults.use_web_pic
    query=instance._legacy_query()
    js=query.search('青白')
    assert js.cards[0].name=='青眼白龙'
    assert js.cards[0].type=='怪兽 通常' and js.cards[0].zz=='龙族'
    assert js.cards[0].level=='8 星'
    assert query.search('114514').cards[0].name=='摸鱼的G'


async def test_mode_three_is_original_header_then_full_picture(visual):
    instance,ctx=visual;add_pic(instance)
    js=instance._legacy_query().search('1')
    await instance._legacy_present(js,3,'s')
    parts=ctx.send.hybrids[-1]
    assert [p['type'] for p in parts]==['text','image']
    assert parts[0]['data']==f'卡片id:1  {js.cards[0].forbidden}\n 青眼白龙\n'
    assert Image.open(io.BytesIO(base64.b64decode(parts[1]['content']))).size==(421,614)


async def test_mode_one_is_full_picture_then_verbatim_card_text(visual):
    instance,ctx=visual;add_pic(instance)
    js=instance._legacy_query().search('1')
    await instance._legacy_present(js,1,'s')
    parts=ctx.send.hybrids[-1]
    assert [p['type'] for p in parts]==['image','text']
    assert parts[1]['data']==f'青眼白龙\n怪兽 通常\nid-1 {js.cards[0].forbidden}\n\n8 星 / 龙族 / 光\nATK:3000 / DEF:2500\n\n以高攻击力著称的传说之龙。'


async def test_mode_two_preserves_forward_nodes_nickname_and_footer(original):
    instance,ctx=original
    js=instance._legacy_query().search('测试卡')
    await instance._legacy_present(js,2,'s')
    nodes=ctx.send.forwards[-1]
    assert len(nodes)==7
    assert len({node['nickname'] for node in nodes})==1
    assert nodes[0]['nickname'] in child(instance,'words').lanName
    assert all(node['user_id']=='123456' for node in nodes)
    assert nodes[-2]['segments'][0]['data']==f'欧尼酱！找到了{js.amount}张卡哟~,当前1/{js.pageNum}页'
    assert nodes[-1]['segments'][1]['data']=='输入数字可以选择搜索结果捏！'


async def test_missing_picture_uses_original_background_image(visual):
    instance,ctx=visual
    js=instance._legacy_query().search('测试卡')
    await instance._legacy_present(js,1,'s')
    assert len(ctx.send.images)==1 and not ctx.send.messages
    png=Image.open(io.BytesIO(base64.b64decode(ctx.send.images[0])))
    assert png.mode=='RGB' and png.height>500


async def test_plain_numeric_selection_and_pagination_are_user_scoped(original,monkeypatch):
    instance,ctx=original
    presented=[]
    async def present(js,mode,stream,**kwargs):
        presented.append((js.nowNum,kwargs.get('selected',0)));return True
    monkeypatch.setattr(instance,'_legacy_present',present)
    assert (await instance.on_ocg_original_hook(hook_message('/查卡测试卡'),stream_id='s'))['action']=='abort'
    assert ctx.send.messages[-1]=='欧尼酱~输入任意语句或选择任意卡牌结束本次查卡~'
    assert await instance.on_ocg_original_hook(hook_message('2',user='other'),stream_id='s') is None
    await instance.on_ocg_original_hook(hook_message('下一页'),stream_id='s')
    assert presented[-1]==(2,0)
    await instance.on_ocg_original_hook(hook_message('2'),stream_id='s')
    assert presented[-1]==(2,2) and not instance._legacy_searches


async def test_unrelated_message_ends_search_without_stealing_other_chat(original,monkeypatch):
    instance,_=original
    async def present(*args,**kwargs):return True
    monkeypatch.setattr(instance,'_legacy_present',present)
    await instance.on_ocg_original_hook(hook_message('查卡 测试卡'),stream_id='s')
    assert await instance.on_ocg_original_hook(hook_message('今天吃什么'),stream_id='s') is None
    assert not instance._legacy_searches


async def start_guess(instance,monkeypatch):
    add_pic(instance)
    query=instance._legacy_query();js=query.search('1')
    monkeypatch.setattr(instance,'_legacy_query',lambda:SimpleNamespace(random=lambda:js,search=query.search))
    return await instance.on_ocg_original_hook(hook_message('/猜一张卡',message_id='start-msg'),stream_id='s')


async def test_guess_uses_original_start_timeout_and_direct_answers(visual,monkeypatch):
    instance,ctx=visual
    try:
        await start_guess(instance,monkeypatch)
        parts=ctx.send.hybrids[-1]
        assert parts[0]=={'type':'at','data':{'target_user_id':'111'}}
        assert '你有三次机会哟~30秒后公布答案！(输入跳过结束游戏)' in parts[1]['data']
        assert parts[2]['type']=='image'
        assert not ctx.maisaka.appended  # Starting a puzzle must not disclose its answer.
        await instance.on_ocg_original_hook(hook_message('错的答案'),stream_id='s')
        assert ctx.send.hybrids[-1][-1]['data'].endswith('\r\n还有2次机会！')
        assert await instance.on_ocg_original_hook(hook_message('青眼',user='other'),stream_id='s') is None
        await instance.on_ocg_original_hook(hook_message('青眼'),stream_id='s')
        assert not instance._legacy_rounds
        assert ctx.send.hybrids[-1][-1]['type']=='image'
        assert '青眼白龙' in ctx.send.hybrids[-1][-2]['data']
    finally:await instance._legacy_shutdown()


async def test_guess_plain_skip_reset_and_shutdown_release_timers(visual,monkeypatch):
    instance,ctx=visual
    try:
        await start_guess(instance,monkeypatch)
        await instance.on_ocg_original_hook(hook_message('跳过'),stream_id='s')
        assert not instance._legacy_rounds and not instance._legacy_timers
        await start_guess(instance,monkeypatch)
        await instance.on_ocg_original_hook(hook_message('/猜卡重置',message_id='reset'),stream_id='s')
        assert ctx.send.hybrids[-1][-1]['data']=='猜卡状态已重置'
        await start_guess(instance,monkeypatch)
        timer=next(iter(instance._legacy_timers.values()))
        await instance._ocg_shutdown()
        assert timer.done() and not instance._legacy_rounds
    finally:await instance._legacy_shutdown()


async def test_guess_timeout_replies_to_start_and_shows_original_full_card(visual,monkeypatch):
    instance,ctx=visual
    try:
        await start_guess(instance,monkeypatch)
        key,round_=next(iter(instance._legacy_rounds.items()))
        timer=instance._legacy_timers[key];timer.cancel();await asyncio.gather(timer,return_exceptions=True)
        round_.deadline=0
        await instance._legacy_guess_expire(key,round_)
        parts=ctx.send.hybrids[-1]
        assert parts[0]=={'type':'reply','data':{'target_message_id':'start-msg'}}
        assert parts[1]['data']=='时间到啦！答案是青眼白龙哦~'
        assert parts[2]['type']=='image'
    finally:await instance._legacy_shutdown()


async def test_daily_uses_original_series_art_and_single_image_with_at(visual):
    instance,ctx=visual
    result=await instance._legacy_tool('daily',stream_id='s',user_id='123456')
    assert result['success'] and result['notice_sent']
    parts=ctx.send.hybrids[-1]
    assert [p['type'] for p in parts]==['at','image']
    rendered=Image.open(io.BytesIO(base64.b64decode(parts[1]['content'])))
    assert rendered.size==Image.open(instance._legacy_assets().path('images/daily_xilie.png')).size
    assert not ctx.send.messages


async def test_original_help_aliases_send_images(visual):
    instance,ctx=visual
    for command in ('/help','/ygo help','/菜单','/#帮助','/.help','/ocg帮助'):
        assert (await instance.on_ocg_original_hook(hook_message(command),stream_id='s'))['action']=='abort'
    assert len(ctx.send.images)==6 and not ctx.send.messages


async def test_admin_reply_strings_and_global_player_cooldown(original,monkeypatch):
    instance,ctx=original
    await instance.cmd_ocg_admin(text='/抽卡功能 off',stream_id='s',user_id='111')
    assert ctx.send.messages[-1]=='功能已经关闭'
    await instance.cmd_ocg_admin(text='/抽卡功能 on',stream_id='s',user_id='111')
    assert ctx.send.messages[-1]=='功能已经开启'
    await instance.cmd_ocg_admin(text='/猜卡cd 10',stream_id='s',user_id='111')
    assert ctx.send.messages[-1]=='成功更新冷却时间 未设定 -> 10'
    await instance._legacy_command('/查卡方式 2','s','111')
    assert ctx.send.messages[-1]=='查卡方式已更新为方法2'
    instance.config.ocg.random_cd=10
    instance._legacy_mark_cd('random','111')
    with pytest.raises(ValueError,match='你的CD还有'):
        instance._legacy_cd('random','other-stream','111')


async def test_price_and_pie_use_original_image_renderers(visual,monkeypatch):
    instance,ctx=visual
    async def query(url,params):
        if 'jihuanshe' in url:
            return {'total':1,'current_page':1,'last_page':1,'data':[{'number':'X-1','rarity':'SR','min_price':'1.5','name_cn':'青眼白龙','name_origin':'Blue-Eyes'}]}
        return [{'name':'龙女仆','count':'30','recent_time':'2026-10-23T00:00:00Z'},
                {'name':'青眼','count':'20','recent_time':'2026-10-23T00:00:00Z'}]
    monkeypatch.setattr(instance,'_ocg_json',query)
    assert (await instance._legacy_price('青眼',1,'s'))['success']
    assert (await instance._legacy_meta('s'))['success']
    assert len(ctx.send.images)==2 and not ctx.send.messages


async def test_banlist_refresh_keeps_original_success_text_and_updates_display(original,monkeypatch):
    instance,ctx=original
    module=child(instance,'banlist')  # 1.2.39 shares downloads with the background coordinator.
    def request(url,**kwargs):
        if url.endswith('limits.json'):
            return json.dumps({'ja':{'forbidden':{'4007':'青眼の白龍'},'limited':{},'semi_limited':{}}}).encode()
        return json.dumps({'4007':{'id':1,'text':{'name':'青眼白龙'}}}).encode()
    monkeypatch.setattr(module,'guarded_request',request)
    await instance.cmd_ocg_admin(text='/更新禁卡表',stream_id='s',user_id='111')
    assert ctx.send.messages[-2:]==['欧尼酱，正在从官网下载禁卡表','禁卡表更新成功~']
    assert instance._legacy_query().search('1').cards[0].forbidden=='禁'


async def test_non_qq_and_disabled_mode_do_not_intercept_chat(original):
    instance,_=original
    message=hook_message('2');message['message_info']['platform']='telegram'
    assert await instance.on_ocg_original_hook(message,stream_id='s') is None
    instance.config.ocg.legacy_qq=False
    assert await instance.on_ocg_original_hook(hook_message('/查卡 1'),stream_id='s') is None


async def test_host_before_process_raw_segments_and_root_fields(visual):
    instance,ctx=visual
    message=hook_message('',message_id='unused');message['message_info'].pop('platform')
    message.update(platform='qq',message_id='host-message',session_id='s',raw_message=[{'type':'text','data':'/help'}])
    assert (await instance.on_ocg_original_hook(message))['action']=='abort'
    assert len(ctx.send.images)==1
    message['platform']='telegram'
    assert await instance.on_ocg_original_hook(message) is None
    message['platform']='qq';message['raw_message'].append({'type':'file','data':{}})
    assert await instance.on_ocg_original_hook(message) is None


async def test_group_admin_uses_adapter_identity_and_denies_chat_role_claims(original):
    instance,ctx=original;calls=[]
    async def call(api_name,**kwargs):
        calls.append((api_name,kwargs));return {'user_id':'333','role':'admin'}
    ctx.api=SimpleNamespace(call=call)
    message=hook_message('/猜卡cd 15',user='333')
    assert (await instance.on_ocg_original_hook(message,stream_id='s'))['action']=='abort'
    assert ctx.send.messages[-1]=='成功更新冷却时间 未设定 -> 15'
    assert calls[-1][1]=={'group_id':'222','user_id':'333','no_cache':True}
    count=len(ctx.send.messages)
    message=hook_message('/猜卡cd 99',user='444');message['message_info']['user_info']['role']='owner'
    assert (await instance.on_ocg_original_hook(message,stream_id='s'))['action']=='abort'
    assert len(ctx.send.messages)==count
    assert instance._ocg_catalog().load('settings:s')['guess_cd']==15
    assert not (await instance.cmd_ocg_admin(text='/抽卡功能 off',stream_id='s'))[0]
