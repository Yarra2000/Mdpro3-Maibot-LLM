"""Card facts and real image understanding, shared by model tools and QQ lookup."""
from __future__ import annotations

import asyncio
import base64
from datetime import datetime
import hashlib
import io
import logging
import time
import unicodedata

from PIL import Image

from ..ocg_catalog import SHANGHAI
from . import send
from .query import result
from .lookup_policy import LookupPolicy, file_revision

logger=logging.getLogger('mai-play-ygo.card-knowledge')


def card_key(value):
    return ''.join(unicodedata.normalize('NFKC',str(value)).casefold().split())


def card_facts(card):
    return {'id':card.cardId,'name':card.name,'type':card.type,
            'effect':card.effect,'info':send.getResult(card)}


class CardKnowledgeTools(LookupPolicy):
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

    async def _legacy_inspect_resolved(self,card,stream,user,*,keyword='',group=True,show_to_chat=False,read_image=False,request_identity=None):
        facts=card_facts(card)
        self._lookup_state()
        show=show_to_chat is True; inspect=read_image is True or show
        ticket=(stream,user,request_identity,card.cardId) if request_identity else None
        picture=await self._legacy_pic(card.cardId) if inspect else None
        self._lookup_prune(self._lookup_visuals)
        known=self._lookup_visuals.get((stream,card.cardId))
        if known:
            saved_facts,saved_path,saved_revision,saved_visual,saved_encoded=known[1]
            if saved_facts!=facts or file_revision(saved_path)!=saved_revision or (inspect and picture!=saved_path):
                known=None
        sent=False;duplicate=False
        if show and stream:
            async with self._lookup_send_lock:
                self._lookup_prune(self._lookup_sent)
                duplicate=ticket is not None and ticket in self._lookup_sent
                if not duplicate:
                    sent=await self._legacy_present(result([card],1),
                        self._ocg_catalog().load('mode:'+stream,1) if group else 1,stream,group=group,picture_path=picture)
                    if sent and ticket is not None:
                        self._lookup_sent[ticket]=(time.monotonic()+600,True)
                        self._lookup_prune(self._lookup_sent)
        visual={'status':'unavailable' if inspect else 'not_requested','description':''};encoded=''
        if known:
            picture=saved_path
            visual={**saved_visual,'cached':True};encoded=saved_encoded
        elif picture:
            try:visual,encoded=await self._legacy_card_visual(picture)
            except Exception:
                logger.warning('Card image understanding failed for %s',card.cardId,exc_info=True)
                visual={'status':'failed','description':'','error':'卡图视觉识别失败或超时'}
        if picture and visual.get('status')=='recognized':
            self._lookup_visuals[(stream,card.cardId)]=(time.monotonic()+300,
                (facts,picture,file_revision(picture),visual,encoded))
            self._lookup_prune(self._lookup_visuals)
        # Quiet tool results already enter planner history. Don't inject a second
        # copy of the same card or an extra image into the conversation.
        synced=await self._legacy_publish_card_context([card],stream,user,keyword=keyword,visual=visual,image_base64=encoded) if sent else False
        return {'success':True,'notice_sent':bool(sent),'card':facts,'card_id':card.cardId,
                'content':facts['info'],'visual':visual,'image_available':bool(picture),
                'image_sent':bool(sent and picture),'context_synced':synced,'display_suppressed':duplicate,
                'previously_sent':duplicate,'show_to_chat':show,
                'next_step':'完整资料已返回，请据此回答，无需换用其他查卡工具重复查询。'
                +('本次已展示到当前会话。' if sent else '本次未向会话发送消息。')
                +'外观只使用已识别的visual，确需外观且尚未识别才调用inspect。'
                +(' 同一条真人消息已展示过这张卡，不要重复发图。' if duplicate else '')}

    async def _legacy_lookup_tool(self,keyword,page=1,*,show_to_chat=False,read_image=False,**kwargs):
        """Model lookup resolves exact matches without entering a human-only selector."""
        self._legacy_init()
        if not self.config.ocg.enabled:return {'success':False,'message':'OCG 卡查功能已关闭。'}
        stream=self._session_from(kwargs);user=str(kwargs.get('user_id') or '')
        # Freeze the source before querying or fetching art; a newer request may
        # arrive during either await and must retain its own display opportunity.
        request_identity=self._lookup_request_identity(stream,user)
        try:
            page=int(page)
            js,cached=await self._lookup_search_cached(str(keyword).strip(),page)
            if not js.amount:return self._lookup_remember(stream,keyword,{'success':False,'count':0,'results':[],
                'lookup_cached':cached,'notice_sent':False,'message':'未找到相关卡片，请确认准确卡名；不要换同义工具重复查询。'})
            if js.cards is None:return {'success':False,'message':'页码超出最大值','pages':js.pageNum}
            exact=[card for card in js.all_cards if card_key(card.name)==card_key(keyword) or str(card.cardId)==str(keyword).strip()]
            chosen=exact[0] if len(exact)==1 else js.cards[0] if js.amount==1 else None
            if chosen:
                reply=await self._legacy_inspect_resolved(chosen,stream,user,keyword=keyword,
                    group=bool(kwargs.get('group_id',True)),show_to_chat=show_to_chat,read_image=read_image,
                    request_identity=request_identity)
                reply['lookup_cached']=cached
                return self._lookup_remember(stream,keyword,reply)
            rows=[card_facts(card) for card in js.cards]
            return self._lookup_remember(stream,keyword,{'success':True,'notice_sent':False,'count':js.amount,'results':rows,'page':page,'pages':js.pageNum,
                    'lookup_cached':cached,
                    'requires_selection':True,'content':'\n\n'.join(row['info'] for row in rows),
                    'next_step':'候选不唯一。现有资料足够时直接回答；只有确需卡图或外观时，根据原意确定卡号后用ygo_card_inspect。'
                    '用户明确要展示才show_to_chat=true；无法确定卡片则询问用户，不要逐个候选查图。'})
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
