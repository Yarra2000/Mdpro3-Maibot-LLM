"""QQ behavior adapter around the original ocgbot-v2 renderers and vocabulary."""
from __future__ import annotations

import asyncio
import base64
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
import io
import json
import logging
from pathlib import Path
import random
import re
import site
import time
from types import SimpleNamespace

from PIL import Image
from maibot_sdk import Command, HookHandler
from maibot_sdk.types import HookMode, HookOrder

from ..duel import card_images
from ..duel.netguard import guarded_request
from ..ocg_catalog import SHANGHAI
from .assets import LegacyAssets, RENDER_LOCK
from . import image, send, daily, guess, words
from .help_text import HELP_TEXT
from .message import Message, MessageSegment, sdk_segments
from .query import LegacyQuery, result
from .knowledge import CardKnowledgeTools


logger=logging.getLogger("mai-play-ygo.ocg-original")
_PICTURE_UNSET=object()
HELP_ALIASES={"ygo help","ygohelp","ygo帮助","#帮助","y帮助",".help","yhelp","#菜单","菜单","help","ocg帮助","卡查帮助"}
ADMIN_COMMANDS=("抽卡功能","猜卡功能","抽卡cd","猜卡cd","更新禁卡表")
COMMANDS={"查卡","ck","CK","随机一卡","抽一张卡","今日游戏王","今日卡运","今日牌运",
          "游戏王猜卡","猜一张卡","猜卡重置","查询饼图","查饼图","饼图查询",
          "集换社查询","价格查询","查价格","查询价格","查卡价","查卡方式"}


def sent_ok(value):
    return bool(value.get("success")) if isinstance(value,dict) else bool(value)


@dataclass
class SearchSession:
    keyword: str
    js: object
    mode: int
    deadline: float


@dataclass
class OriginalGuess:
    card: object
    full_image: str
    remaining: int
    deadline: float
    user_id: str
    message_id: str
    generation: int


class LegacyQQTools(CardKnowledgeTools):
    async def _legacy_admin_allowed(self,user,group_id="",platform="qq"):
        """Use host operators or query the adapter; chat text never supplies a role."""
        if not user or platform.lower()!='qq':return False
        try:
            operators=await self.ctx.config.get('plugin.permission',[])
            if f'qq:{user}' in {str(item).strip().lower() for item in operators}:return True
        except Exception:pass
        if not group_id:return False
        try:
            member=await self.ctx.api.call('adapter.napcat.group.get_group_member_info',
                group_id=str(group_id),user_id=str(user),no_cache=True)
            return isinstance(member,dict) and str(member.get('user_id'))==str(user) and member.get('role') in ('admin','owner')
        except Exception:
            logger.warning('Unable to verify original OCG administrator')
            return False

    def _legacy_init(self):
        if not hasattr(self,"_legacy_searches"):
            self._legacy_searches={}
            self._legacy_rounds={}
            self._legacy_timers={}
            self._legacy_locks={}
            self._legacy_generation=0
            self._legacy_visual_tasks=set()
            self._legacy_visual_locks={}
            self._legacy_visual_gate=asyncio.Semaphore(2)

    def _legacy_assets(self):
        key=(Path(self.ctx.paths.data_dir),self.config.ocg.static_path)
        if getattr(self,"_legacy_asset_key",None)!=key:
            self._legacy_asset_instance=LegacyAssets(*key)
            self._legacy_asset_key=key
        return self._legacy_asset_instance

    def _legacy_query(self):
        catalog=self._ocg_catalog()
        return LegacyQuery(catalog.cdb,catalog.aliases,self._legacy_assets(),catalog.load("legacy:forbidden"))

    async def _legacy_shutdown(self):
        self._legacy_init()
        self._legacy_generation+=1
        tasks=list(self._legacy_timers.values())+list(self._legacy_visual_tasks)
        for task in tasks:task.cancel()
        if tasks:await asyncio.gather(*tasks,return_exceptions=True)
        self._legacy_timers.clear();self._legacy_rounds.clear();self._legacy_searches.clear()
        self._legacy_visual_tasks.clear()

    async def _legacy_send(self,message,stream,*,user="",reply=""):
        parts=Message(message)
        if user:parts.insert(0,MessageSegment.at(user))
        if reply:parts.insert(0,MessageSegment("reply",{"id":reply}))
        segments=sdk_segments(parts)
        if len(segments)==1 and segments[0]["type"]=="text":
            return sent_ok(await self.ctx.send.text(segments[0]["data"],stream))
        if len(segments)==1 and segments[0]["type"]=="image":
            return sent_ok(await self.ctx.send.image(segments[0]["content"],stream))
        return sent_ok(await self.ctx.send.hybrid(segments,stream))

    async def _legacy_pic(self,card_id):
        assets=self._legacy_assets()
        path=assets.path(f"pics/{int(card_id)}.jpg")
        if path.is_file():return path
        cache=Path(self.ctx.paths.data_dir)/"card_pics"
        found=card_images.cached_pic(int(card_id),cache)
        if found:return found
        if not self.config.ocg.use_web_pic:return None
        def download():
            raw=guarded_request(card_images.picture_url(card_id),timeout=self.config.wiki.timeout,max_bytes=4*1024*1024)
            with Image.open(io.BytesIO(raw)) as pic:pic.verify()
            destination=card_images.picture_cache_dir(card_id,cache)
            destination.mkdir(parents=True,exist_ok=True)
            target=destination/f"{int(card_id)}.jpg"
            temporary=target.with_suffix(".part");temporary.write_bytes(raw);temporary.replace(target)
            return target
        try:return await asyncio.to_thread(download)
        except Exception:
            logger.warning("Original card picture unavailable for %s",card_id)
            return None

    async def _legacy_render(self,function,*args):
        return await asyncio.to_thread(self._legacy_assets().render,function,*args)

    async def _legacy_present(self,js,mode,stream,*,selected=0,group=True,bot_id="",picture_path=_PICTURE_UNSET):
        if not js.amount:
            return await self._legacy_send(random.choice(words.noSearchText),stream)
        if js.cards is None:
            return await self._legacy_send("页码超出最大值`"+str(js.pageNum)+"`",stream)
        number=selected-1 if selected else 0
        card=js.cards[number]
        picture=picture_path
        if picture is _PICTURE_UNSET:
            picture=await self._legacy_pic(card.cardId) if selected or js.amount==1 else None
        if mode==2 and group:
            nodes=[]
            if picture:
                await self._legacy_render(send.messageListAppend,js,picture,number,nodes)
            elif selected:
                one=SimpleNamespace(amount=js.amount,pageNum=js.pageNum,nowNum=js.nowNum,cards=[card])
                send.messageListCreate(one,nodes)
            else:send.messageListCreate(js,nodes)
            nickname=random.choice(words.lanName)
            if not bot_id and hasattr(self.ctx,"config"):
                try:bot_id=str(await self.ctx.config.get("bot.qq_account", ""))
                except Exception:pass
            return sent_ok(await self.ctx.send.forward([
                {"user_id":bot_id,"nickname":nickname,"segments":sdk_segments(node)} for node in nodes],stream))
        if picture:
            function=send.getPicOnlyMessage if mode==3 else send.getAllMessage
            args=(js,number,picture) if mode==3 else (js,picture,number)
            message=await self._legacy_render(function,*args)
            return await self._legacy_send(message,stream)
        one=SimpleNamespace(amount=js.amount,pageNum=js.pageNum,nowNum=js.nowNum,cards=[card]) if selected else js
        messages=[]
        class Collector:
            async def send(self,message):messages.append(message)
            async def finish(self,message):messages.append(message)
        def render():
            # The upstream async helper has no I/O: collect its exact image message.
            asyncio.run(send.send_cards_byCard(one,Collector()))
            return messages
        collected=await self._legacy_render(render)
        ok=True
        for message in collected:ok=await self._legacy_send(message,stream) and ok
        return ok

    def _legacy_cd(self,kind,stream,user):
        catalog=self._ocg_catalog()
        settings=catalog.load("settings:"+stream,{})
        if not settings.get(kind+"_enabled",True):
            raise ValueError("抽卡功能已关闭！" if kind=="random" else "猜卡功能已关闭！")
        cd=settings.get(kind+"_cd",getattr(self.config.ocg,kind+"_cd"))
        last=catalog.load(f"legacy:{kind}:last:{user}",0)
        left=last+cd-time.time()
        if left>0:
            hours=minutes=0
            if left>=60:
                minutes,seconds=divmod(left,60);hours,minutes=divmod(minutes,60)
            else:seconds=left
            duration=f"{str(round(hours))+'小时' if hours else ''}{str(round(minutes))+'分钟' if minutes else ''}{str(round(seconds,3))+'秒' if seconds else ''}"
            saying=words.random_sendwitchoutcd() if kind=="random" else words.guess_sendwitchoutcd()
            raise ValueError(f"{saying} 你的CD还有{duration}！")

    def _legacy_mark_cd(self,kind,user):
        self._ocg_catalog().save(f"legacy:{kind}:last:{user}",time.time())

    async def _legacy_remember_draw(self,stream,user,card,details):
        """Record a delivered draw in this session without sending another QQ message."""
        context=("【游戏王 OCG 抽卡记录：你已获知本次结果】\n"
                 "你已收到以下卡名、卡号、类型、攻守和效果，可以据此回答抽到了什么及卡片用途。\n"
                 "用户问能否看到或知道抽到什么时，按这条记录回答；更新前无法读取抽卡结果的旧答复已不适用于本次。\n"
                 "卡图的画面细节以实际识图结果为准。无需主动重复播报；用户后续追问时正常回答。\n"
                 f"玩家 QQ：{user}\n时间：{datetime.now(SHANGHAI).isoformat(timespec='seconds')}\n"
                 +details)
        try:
            result=await self.ctx.maisaka.append_context(
                stream,[{"type":"text","data":context}],visible_text=context,
                source_kind="plugin:mai-play-ygo-linux:random-card")
            ok=sent_ok(result)
        except Exception:
            logger.exception("Unable to remember delivered OCG draw %s",card.cardId)
            return False
        if not ok:logger.warning("Host rejected context for delivered OCG draw %s",card.cardId)
        return ok

    async def _legacy_random(self,stream,user):
        self._legacy_cd("random",stream,user)
        try:js=await asyncio.to_thread(self._legacy_query().random)
        except Exception:
            await self._legacy_send("咿呀？卡组被送进异次元了呢~",stream)
            return {"success":False,"notice_sent":True}
        self._legacy_mark_cd("random",user)
        ok=await self._legacy_present(js,3,stream)
        if not ok:return {"success":False,"notice_sent":True}
        card=js.cards[0]
        details=send.getResult(card)
        remembered=await self._legacy_remember_draw(stream,user,card,details)
        return {"success":True,"notice_sent":True,"game":"游戏王 OCG","card_id":card.cardId,
                "card":{"id":card.cardId,"name":card.name,"type":card.type,"effect":card.effect},
                "content":details,"context_synced":remembered}

    async def _legacy_daily(self,stream,user):
        qq=int(user)
        now=datetime.now(SHANGHAI)
        day,month,year=now.day+4,now.month,now.year%100
        days=((day+11)*year//month+month*31)*(year-day+23)
        point=(days*qq)>>8
        values=[]
        for _ in range(len(daily.wm_list)):
            values.append(point&3);point>>=2
        assets=self._legacy_assets()
        cards=json.loads(assets.path("json/daily_card.json").read_text(encoding="utf-8"))
        card=cards[point%len(cards)];number=point%int(card['nums'])
        await asyncio.to_thread(assets.ensure,f"decks/{card['id']}/{card['id']}-{number}.jpg")
        # Freeze the same local date for both hashing and the original weekday label.
        def render():
            saved=daily.datetime
            daily.datetime=SimpleNamespace(datetime=SimpleNamespace(now=lambda:now))
            try:return daily.getDailyPic(point,values)
            finally:daily.datetime=saved
        message=await self._legacy_render(render)
        return {"success":await self._legacy_send(message,stream,user=user),"notice_sent":True}

    async def _legacy_search_start(self,keyword,page,stream,user,*,group=True,bot_id=""):
        if not keyword:
            await self._legacy_send("请输入需要查询的卡名",stream)
            return {"success":False,"notice_sent":True}
        js=await asyncio.to_thread(self._legacy_query().search,keyword,page)
        mode=self._ocg_catalog().load("mode:"+stream,1) if group else 1
        ok=await self._legacy_present(js,mode,stream,group=group,bot_id=bot_id)
        if ok and js.cards:
            await self._legacy_publish_card_context(js.cards,stream,user,keyword=keyword)
            if js.amount==1:self._legacy_queue_card_visual(js.cards[0],stream,user,keyword)
        if js.cards and js.amount>1:
            self._legacy_searches[(stream,user)]=SearchSession(keyword,js,mode,time.monotonic()+120)
            await self._legacy_send("欧尼酱~输入任意语句或选择任意卡牌结束本次查卡~",stream)
        else:self._legacy_searches.pop((stream,user),None)
        return {"success":ok,"notice_sent":True,"count":js.amount,"content":"已按原版样式发送查卡结果。"}

    async def _legacy_search_reply(self,text,stream,user,group=True):
        key=(stream,user);session=self._legacy_searches.get(key)
        if not session:return False
        if time.monotonic()>session.deadline:
            self._legacy_searches.pop(key,None);return False
        if text.isdigit():
            self._legacy_searches.pop(key,None)
            if session.js.cards and 1<=int(text)<=len(session.js.cards):
                card=session.js.cards[int(text)-1]
                if await self._legacy_present(session.js,session.mode,stream,selected=int(text),group=group):
                    await self._legacy_publish_card_context([card],stream,user,keyword=session.keyword)
                    self._legacy_queue_card_visual(card,stream,user,session.keyword)
            return True
        if text in ("上一页","下一页"):
            page=session.js.nowNum
            if text=="下一页" and page==session.js.pageNum:
                await self._legacy_send("欧尼酱~已经到最后一页了~",stream);return True
            if text=="上一页" and page==1:
                await self._legacy_send("欧尼酱~已经是第一页了~",stream);return True
            page+=1 if text=="下一页" else -1
            session.js=result(session.js.all_cards,page)
            if await self._legacy_present(session.js,session.mode,stream,group=group):
                await self._legacy_publish_card_context(session.js.cards,stream,user,keyword=session.keyword)
            return True
        self._legacy_searches.pop(key,None)
        return False

    def _legacy_end_guess(self,key):
        self._legacy_rounds.pop(key,None)
        task=self._legacy_timers.pop(key,None)
        if task and task is not asyncio.current_task():task.cancel()

    async def _legacy_guess_start(self,stream,user,message_id="",group=True):
        key=(stream,user)
        if key in self._legacy_rounds:return {"success":True,"notice_sent":True}
        if not group:return {"success":False,"notice_sent":True}
        self._legacy_cd("guess",stream,user)
        generation=self._legacy_generation
        js=await asyncio.to_thread(self._legacy_query().random);card=js.cards[0]
        path=await self._legacy_pic(card.cardId)
        if path is None:
            await self._legacy_send("对应图片不存在，无法进行猜卡~",stream)
            return {"success":False,"notice_sent":True}
        def render():
            with Image.open(path) as full:
                full=full.copy();w,h=full.size
                cropped=full.crop((w*.08,h*.2,w*.9,h*.6)) if "灵摆" in card.type else full.crop((w*.13,h*.19,w*.87,h*.7))
                puzzle=guess.getGuessImg(cropped)
                return image.image_to_base64(full).decode(),image.image_to_base64(puzzle).decode()
        full,puzzle=await self._legacy_render(render)
        if generation!=self._legacy_generation:return {"success":False,"notice_sent":False}
        timeout=self.config.ocg.guess_timeout
        message=Message([MessageSegment.at(user),MessageSegment.text(words.get_named()+"，你有三次机会哟~"+str(timeout)+"秒后公布答案！(输入跳过结束游戏)"),MessageSegment.image("base64://"+puzzle)])
        ok=await self._legacy_send(message,stream)
        if not ok or generation!=self._legacy_generation:return {"success":False,"notice_sent":True}
        self._legacy_mark_cd("guess",user)
        round_=OriginalGuess(card,full,3,time.monotonic()+timeout,user,message_id,generation)
        self._legacy_rounds[key]=round_
        self._legacy_timers[key]=asyncio.create_task(self._legacy_guess_expire(key,round_))
        return {"success":True,"notice_sent":True,"remaining":3,"content":"猜卡图片已发送，不要泄露答案或再作解释。"}

    async def _legacy_guess_finish(self,key,round_,kind,*,reply=False):
        self._legacy_end_guess(key)
        phrase=getattr(words,"guess_"+kind)().format(round_.card.name)
        message=Message([MessageSegment.text(phrase),MessageSegment.image("base64://"+round_.full_image)])
        return await self._legacy_send(message,key[0],user="" if kind=="timeout" else round_.user_id,
                                       reply=round_.message_id if reply else "")

    async def _legacy_guess_answer(self,text,stream,user):
        key=(stream,user);round_=self._legacy_rounds.get(key)
        if not round_:return {"success":False,"notice_sent":False}
        if time.monotonic()>=round_.deadline:
            await self._legacy_guess_finish(key,round_,"timeout",reply=True)
            return {"success":True,"notice_sent":True,"finished":True}
        if text in ("跳过","跳过猜卡"):
            await self._legacy_guess_finish(key,round_,"skip")
            return {"success":True,"notice_sent":True,"finished":True}
        js=await asyncio.to_thread(self._legacy_query().search,text)
        if js.cards is not None and not guess.isGuessWin(js,round_.card.name,text):
            await self._legacy_guess_finish(key,round_,"win")
            return {"success":True,"notice_sent":True,"finished":True,"correct":True}
        if round_.remaining==1:
            await self._legacy_guess_finish(key,round_,"lose")
            return {"success":True,"notice_sent":True,"finished":True,"correct":False}
        card=round_.card
        if round_.remaining==3:hint="是"+card.mainType+"卡"
        elif card.mainType=="怪兽":hint=random.choice(["种族是"+card.zz,"属性是"+card.attribute,"完整类型是"+card.type])
        else:hint="完整类型是"+card.type
        round_.remaining-=1
        await self._legacy_send(words.guess_tips().format(hint)+f"\r\n还有{round_.remaining}次机会！",stream,user=user)
        return {"success":True,"notice_sent":True,"remaining":round_.remaining,"correct":False}

    async def _legacy_guess_expire(self,key,round_):
        try:
            await asyncio.sleep(max(0,round_.deadline-time.monotonic()))
            if self._legacy_rounds.get(key) is round_:
                # Remain tracked while sending so unload can cancel the send as well.
                self._legacy_rounds.pop(key,None)
                message=Message([MessageSegment.text(words.guess_timeout().format(round_.card.name)),MessageSegment.image("base64://"+round_.full_image)])
                await self._legacy_send(message,key[0],reply=round_.message_id)
        except asyncio.CancelledError:raise
        except Exception:logger.exception("Original guess timeout send failed")
        finally:
            if self._legacy_timers.get(key) is asyncio.current_task():self._legacy_timers.pop(key,None)

    async def _legacy_price(self,keyword,page,stream):
        try:
            data=await self._ocg_json(self.config.ocg.price_endpoint,{"game_key":"ygo","game_sub_key":"ocg","type":"card_version","keyword":keyword,"page":page})
            content=""
            for item in data['data']:
                content+=f"{item['number']} {item['rarity']}   {item['min_price']}￥起 \n名称：{item['name_cn']} {item['name_origin']} \n\n"
            label=f"找到了{data['total']}条数据哟~,当前{data['current_page']}/{data['last_page']}页 数据来源：集换社"
            rendered=await self._legacy_render(image.text_to_image_with_back,content,label,'价格表')
            await self._legacy_send(MessageSegment.image("base64://"+image.image_to_base64(rendered).decode()),stream)
            return {"success":True,"notice_sent":True}
        except Exception:
            await self._legacy_send("咿呀？查询失败了呢",stream)
            return {"success":False,"notice_sent":True}

    async def _legacy_meta(self,stream):
        try:
            dependencies=Path(self.ctx.paths.data_dir)/'ocgbot/python'
            if dependencies.is_dir():site.addsitedir(str(dependencies))
            from . import pie
            data=await self._ocg_json(self.config.ocg.meta_endpoint,{"type":"day","source":"mycard-athletic"})
            def render():
                pie.font=str(self._legacy_assets().path('fonts/qmzl.ttf'))
                pie.image_path=str(self._legacy_assets().path('images/pie_back.png').parent)
                return pie.render(data)
            rendered=await self._legacy_render(render)
            await self._legacy_send(MessageSegment.image("base64://"+image.image_to_base64(rendered).decode()),stream)
            return {"success":True,"notice_sent":True}
        except Exception:
            logger.exception("Original pie rendering failed")
            await self._legacy_send("咿呀？查询失败了呢",stream)
            return {"success":False,"notice_sent":True}

    async def _legacy_admin(self,text,stream):
        raw=text.strip().removeprefix('/')
        command=next(name for name in ADMIN_COMMANDS if raw.lower().startswith(name.lower()))
        value=raw[len(command):].strip()
        catalog=self._ocg_catalog()
        if command=='更新禁卡表':
            await self._legacy_send('欧尼酱，正在从官网下载禁卡表',stream)
            try:
                base=self._endpoint()
                def fetch_limits():
                    raw=guarded_request(base+'limits.json',timeout=self.config.wiki.timeout,max_bytes=2*1024*1024)
                    current=json.loads(raw)['ja']
                    requested={str(cid):status for field,status in (('forbidden','禁'),('limited','限'),('semi_limited','准限'))
                               for cid in current[field]}
                    if not requested:raise ValueError('Empty banlist')
                    records=[];cids=list(requested)
                    for offset in range(0,len(cids),100):
                        chunk=cids[offset:offset+100]
                        response=guarded_request(base+'cardset',data=json.dumps({'cids':[int(cid) for cid in chunk]}).encode(),
                            headers={'Content-Type':'application/json'},method='POST',timeout=self.config.wiki.timeout,max_bytes=2*1024*1024)
                        mapped=json.loads(response)
                        for cid in chunk:
                            row=mapped[cid];name=row.get('text',{}).get('name') or row.get('cn_name')
                            if not name or not row.get('id'):raise ValueError('Incomplete banlist mapping')
                            records.append({'card_id':row['id'],'name':name,'status':requested[cid]})
                    return records
                records=await asyncio.to_thread(fetch_limits)
                catalog.save('legacy:forbidden',records)
                await self._legacy_send('禁卡表更新成功~',stream)
            except Exception:
                logger.exception('Original banlist refresh failed; previous data retained')
                await self._legacy_send('咿呀？查询失败了呢',stream)
            return True,'已处理禁卡表更新',1
        kind='random' if command.startswith('抽卡') else 'guess'
        settings=catalog.load('settings:'+stream,{})
        if command.endswith('功能'):
            if 'off' in value:enabled=False
            elif 'on' in value:enabled=True
            else:
                await self._legacy_send(f'无效参数: {value}, 请输入 on 或 off 为参数',stream)
                return True,'参数无效',1
            settings[kind+'_enabled']=enabled
            catalog.save('settings:'+stream,settings)
            await self._legacy_send('功能已经开启' if enabled else '功能已经关闭',stream)
        else:
            try:seconds=max(0,int(value))
            except ValueError:
                await self._legacy_send(f'无效参数: {value}, 请输入 正整数 或 0 为参数',stream)
                return True,'参数无效',1
            previous=settings.get(kind+'_cd','未设定')
            settings[kind+'_cd']=seconds
            catalog.save('settings:'+stream,settings)
            await self._legacy_send(f'成功更新冷却时间 {previous} -> {seconds}',stream)
        return True,'已处理原版管理指令',1

    async def _legacy_tool(self,operation,keyword="",page=1,**kwargs):
        self._legacy_init()
        if not self.config.ocg.enabled:return {"success":False,"message":"OCG 卡查功能已关闭。"}
        stream=self._session_from(kwargs);user=str(kwargs.get("user_id") or "")
        if not stream or (operation in ("random","daily","guess","answer") and not user):
            return {"success":False,"message":"缺少宿主提供的会话或玩家身份。"}
        key=(stream,user)
        lock=self._legacy_locks.setdefault(key,asyncio.Lock())
        try:
            async with lock:
                if operation=="random":return await self._legacy_random(stream,user)
                if operation=="daily":return await self._legacy_daily(stream,user)
                if operation=="guess":return await self._legacy_guess_start(stream,user,str(kwargs.get("message_id") or ""),bool(kwargs.get("group_id",True)))
                if operation=="answer":return await self._legacy_guess_answer(keyword,stream,user)
                if operation=="price":return await self._legacy_price(keyword,page,stream)
                if operation=="meta":return await self._legacy_meta(stream)
                if operation=="search":return await self._legacy_search_start(keyword,page,stream,user,group=bool(kwargs.get("group_id",True)))
        except Exception as exc:
            logger.warning("Original OCG operation %s failed: %s",operation,exc)
            await self._legacy_send(str(exc),stream)
            return {"success":False,"notice_sent":True,"message":str(exc)}

    async def _legacy_command(self,text,stream,user,*,group=True,message_id="",bot_id=""):
        self._legacy_init()
        raw=text.strip().removeprefix("/")
        if raw.lower() in HELP_ALIASES:
            rendered=await self._legacy_render(image.text_to_image,HELP_TEXT)
            await self._legacy_send(MessageSegment.image("base64://"+image.image_to_base64(rendered).decode()),stream)
            return True,"已发送原版帮助",1
        command=next((name for name in sorted(COMMANDS,key=len,reverse=True) if raw.lower().startswith(name.lower())),"")
        if not command:return None
        argument=raw[len(command):].strip()
        if command in ("查卡","ck","CK"):
            keyword,page=self._ocg_page_arg(argument)
            await self._legacy_tool("search",keyword,page,stream_id=stream,user_id=user,group_id="group" if group else "")
        elif command in ("随机一卡","抽一张卡"):
            await self._legacy_tool("random",stream_id=stream,user_id=user)
        elif command in ("今日游戏王","今日卡运","今日牌运"):
            await self._legacy_tool("daily",stream_id=stream,user_id=user)
        elif command in ("游戏王猜卡","猜一张卡"):
            await self._legacy_tool("guess",stream_id=stream,user_id=user,group_id="group" if group else "",message_id=message_id)
        elif command=="猜卡重置":
            key=(stream,user)
            if key in self._legacy_rounds:
                self._legacy_end_guess(key);await self._legacy_send("猜卡状态已重置",stream,reply=message_id)
        elif command in ("查询饼图","查饼图","饼图查询"):
            await self._legacy_tool("meta",stream_id=stream)
        elif command in ("集换社查询","价格查询","查价格","查询价格","查卡价"):
            keyword,page=self._ocg_page_arg(argument)
            await self._legacy_tool("price",keyword,page,stream_id=stream)
        elif command=="查卡方式":
            if not argument.isdecimal():await self._legacy_send("请选择正确的方式",stream)
            elif argument not in ("1","2","3"):await self._legacy_send("请选择正确查卡方式",stream)
            else:
                self._ocg_catalog().save("mode:"+stream,int(argument))
                await self._legacy_send(f"查卡方式已更新为方法{argument}",stream)
        return True,"已处理原版 OCG 指令",1

    @HookHandler("chat.receive.before_process",name="ygo_ocg_original_hook",description="原版 OCG 连续查卡、裸数字选择与直接猜卡交互",
                 mode=HookMode.BLOCKING,order=HookOrder.EARLY,timeout_ms=120000)
    async def on_ocg_original_hook(self,message=None,**kwargs):
        if not self.config.ocg.legacy_qq or not self.config.ocg.enabled or not isinstance(message,dict):return None
        self._legacy_init()
        info=message.get('message_info') or message.get('message_base_info') or {}
        platform=str(message.get('platform') or info.get('platform') or kwargs.get('platform') or 'qq').lower()
        if platform!='qq':return None
        user_info=info.get('user_info') or {};group_info=info.get('group_info') or {}
        user=str(user_info.get('user_id') or kwargs.get('user_id') or '')
        stream=str(kwargs.get('stream_id') or message.get('stream_id') or message.get('session_id') or '')
        if not stream or not user:return None
        text=str(message.get('processed_plain_text') or message.get('plain_text') or '').strip()
        raw=message.get('raw_message')
        if not text and isinstance(raw,str):text=raw.strip()
        if not text and isinstance(raw,list):
            # before_process runs before the host creates processed_plain_text.
            if any(isinstance(part,dict) and part.get('type')=='file' for part in raw):return None
            texts=[]
            for part in raw:
                if isinstance(part,dict) and part.get('type')=='text':
                    data=part.get('data','')
                    texts.append(str(data.get('text','')) if isinstance(data,dict) else str(data))
            text=''.join(texts).strip()
        if not text or '[文件]' in text:return None
        normalized=text.removeprefix('/')
        key=(stream,user);group=bool(group_info or kwargs.get('group_id'))
        try:
            if any(normalized.lower().startswith(cmd.lower()) for cmd in ADMIN_COMMANDS):
                group_id=str(group_info.get('group_id') or kwargs.get('group_id') or '')
                if await self._legacy_admin_allowed(user,group_id,platform):await self._legacy_admin(text,stream)
                return {'action':'abort'}
            if normalized in ('猜卡重置',) or normalized.lower() in HELP_ALIASES:
                handled=await self._legacy_command(text,stream,user,group=group,message_id=str(message.get('message_id') or info.get('message_id') or ''))
                return {'action':'abort'} if handled else None
            if key in self._legacy_rounds:
                lock=self._legacy_locks.setdefault(key,asyncio.Lock())
                async with lock:await self._legacy_guess_answer(text,stream,user)
                return {'action':'abort'}
            command=await self._legacy_command(text,stream,user,group=group,message_id=str(message.get('message_id') or info.get('message_id') or ''))
            if command:return {'action':'abort'}
            if await self._legacy_search_reply(text,stream,user,group):return {'action':'abort'}
        except Exception:
            logger.exception('Original OCG hook failed')
            await self._legacy_send('咿呀？查询失败了呢',stream)
            return {'action':'abort'}
        return None
