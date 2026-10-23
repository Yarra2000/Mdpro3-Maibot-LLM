"""Card facts and real image understanding, shared by model tools and QQ lookup."""
from __future__ import annotations

import asyncio
import base64
from datetime import datetime
import hashlib
import io
import logging
import unicodedata

from PIL import Image

from ..ocg_catalog import SHANGHAI
from . import send
from .query import result

logger=logging.getLogger('mai-play-ygo.card-knowledge')


def card_key(value):
    return ''.join(unicodedata.normalize('NFKC',str(value)).casefold().split())


def card_facts(card):
    return {'id':card.cardId,'name':card.name,'type':card.type,
            'effect':card.effect,'info':send.getResult(card)}


class CardKnowledgeTools:
    async def _legacy_card_visual(self,path):
        """Only successful image-bearing VLM calls count as seeing the artwork."""
        def encode():
            with Image.open(path) as picture:
                picture=picture.convert('RGB')
                picture.thumbnail((768,1120))
                out=io.BytesIO();picture.save(out,format='JPEG',quality=90)
                return out.getvalue()
        raw=await asyncio.to_thread(encode)
        digest=hashlib.sha256(raw).hexdigest()
        cache=self._ocg_catalog()
        encoded=base64.b64encode(raw).decode('ascii')
        prompt=[{'role':'user','content':[
            {'type':'text','text':'请只根据这张游戏王卡的中央插画描述实际可见的主体、外形、颜色、姿态、服饰、道具和背景。'
             '不要用卡名、属性、效果文字推测画面；看不清的细节明确说明。用简短中文描述，不要编造设定或回答卡片规则。'},
            {'type':'image','image_format':'jpeg','image_base64':encoded}]}]
        async with self._legacy_visual_locks.setdefault(digest,asyncio.Lock()):
            saved=cache.load('card-visual:'+digest,{})
            if isinstance(saved,dict) and saved.get('description'):
                return {**saved,'status':'recognized','cached':True},encoded
            async with self._legacy_visual_gate:
                response=await asyncio.wait_for(self.ctx.llm.generate(prompt,model='vlm',temperature=.2,max_tokens=4000),timeout=55)
            description=str(response.get('response') or response.get('content') or '').strip() if isinstance(response,dict) else ''
            if not isinstance(response,dict) or not response.get('success') or not description:
                return {'status':'failed','description':'','error':'视觉模型未返回有效结果'},encoded
            visual={'description':description[:3000],'model':str(response.get('model') or response.get('model_name') or ''),
                    'image_sha256':digest}
            cache.save('card-visual:'+digest,visual)
            return {**visual,'status':'recognized','cached':False},encoded

    async def _legacy_publish_card_context(self,cards,stream,user,*,keyword='',visual=None,image_base64=''):
        if not stream or not cards:return False
        text=(f'【游戏王 OCG 查卡资料】\n查询：{keyword}\n玩家 QQ：{user}\n'
              f"时间：{datetime.now(SHANGHAI).isoformat(timespec='seconds')}\n"+
              '\n\n'.join(card_facts(card)['info'] for card in cards))
        parts=[{'type':'text','data':text}]
        if visual:
            if visual.get('status')=='recognized':
                caption='卡图已由视觉模型读取：'+visual['description']
                text+='\n'+caption
                parts.append({'type':'image','data':caption,'binary_data_base64':image_base64})
            else:
                note='\n卡片资料已知；本次卡图尚未完成视觉识别，请勿编造外观。'
                text+=note;parts[0]['data']+=note
        try:
            reply=await self.ctx.maisaka.append_context(stream,parts,visible_text=text,
                source_kind='plugin:mai-play-ygo-linux:card-lookup')
            return bool(reply.get('success')) if isinstance(reply,dict) else bool(reply)
        except Exception:
            logger.exception('Unable to publish OCG lookup context')
            return False

    async def _legacy_inspect_resolved(self,card,stream,user,*,keyword='',group=True):
        facts=card_facts(card)
        picture=await self._legacy_pic(card.cardId)
        sent=await self._legacy_present(result([card],1),
            self._ocg_catalog().load('mode:'+stream,1) if group else 1,stream,group=group,picture_path=picture) if stream else False
        visual={'status':'unavailable','description':''};encoded=''
        if picture:
            try:visual,encoded=await self._legacy_card_visual(picture)
            except Exception:
                logger.warning('Card image understanding failed for %s',card.cardId,exc_info=True)
                visual={'status':'failed','description':'','error':'卡图视觉识别失败或超时'}
        synced=await self._legacy_publish_card_context([card],stream,user,keyword=keyword,visual=visual,image_base64=encoded)
        return {'success':True,'notice_sent':bool(sent),'card':facts,'card_id':card.cardId,
                'content':facts['info'],'visual':visual,'image_available':bool(picture),
                'image_sent':bool(sent and picture),'context_synced':synced,
                'next_step':'根据卡片资料回答；外观仅可使用 visual.description 中已识别的内容。'}

    async def _legacy_lookup_tool(self,keyword,page=1,**kwargs):
        """Model lookup resolves exact matches without entering a human-only selector."""
        self._legacy_init()
        if not self.config.ocg.enabled:return {'success':False,'message':'OCG 卡查功能已关闭。'}
        stream=self._session_from(kwargs);user=str(kwargs.get('user_id') or '')
        try:
            page=int(page)
            js=await asyncio.to_thread(self._legacy_query().search,str(keyword).strip(),page)
            if not js.amount:return {'success':False,'count':0,'results':[],'message':'未找到相关卡片。'}
            if js.cards is None:return {'success':False,'message':'页码超出最大值','pages':js.pageNum}
            exact=[card for card in js.all_cards if card_key(card.name)==card_key(keyword) or str(card.cardId)==str(keyword).strip()]
            chosen=exact[0] if len(exact)==1 else js.cards[0] if js.amount==1 else None
            if chosen:
                return await self._legacy_inspect_resolved(chosen,stream,user,keyword=keyword,
                    group=bool(kwargs.get('group_id',True)))
            rows=[card_facts(card) for card in js.cards]
            return {'success':True,'notice_sent':False,'count':js.amount,'results':rows,'page':page,'pages':js.pageNum,
                    'requires_selection':True,'content':'\n\n'.join(row['info'] for row in rows),
                    'next_step':'候选不唯一。根据用户原意确定卡片后，用具体卡号调用 ygo_card_inspect 继续读取卡图；无法确定则询问用户，勿编造外观。'}
        except Exception as exc:
            logger.warning('OCG model lookup failed: %s',exc)
            return {'success':False,'message':str(exc),'results':[]}

    def _legacy_queue_card_visual(self,card,stream,user,keyword=''):
        """Human command output stays immediate; visual context arrives in background."""
        async def finish():
            try:
                path=await self._legacy_pic(card.cardId)
                if not path:return
                visual,encoded=await self._legacy_card_visual(path)
                await self._legacy_publish_card_context([card],stream,user,keyword=keyword,visual=visual,image_base64=encoded)
            except asyncio.CancelledError:raise
            except Exception:logger.warning('Background lookup image understanding failed',exc_info=True)
        task=asyncio.create_task(finish())
        self._legacy_visual_tasks.add(task)
        task.add_done_callback(self._legacy_visual_tasks.discard)
