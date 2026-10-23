"""Bind room claims in chat to live plugin state, without deciding to duel."""
from __future__ import annotations

import re
import time

from maibot_sdk import HookHandler
from maibot_sdk.types import HookMode, HookOrder


TOPIC_TTL = 1800.0
_CONNECTION = re.compile(r"(?:房间号|房号|房间密码|口令|密码|服务器(?:地址)?|地址|端口)\s*(?:是|为|[:：=])?\s*[`\"'“]?\s*[A-Za-z0-9][A-Za-z0-9.:_/-]*", re.I)
_CLAIM = re.compile(r"(?:房间|房|对局)(?:已经|已|刚刚|刚才|现在)?(?:都)?(?:开好|建好|创建成功|准备好)|(?:开房|建房)(?:成功|完成)|(?:已经|已)(?:开|建)(?:好|了)(?:房|一间房)|^(?:嗯[！!，, ]*)?(?:开好了|建好了)")
_PROGRESS = re.compile(r"(?:正在|刚刚在|刚才在|已经在|还在|开房中).{0,8}(?:开房|建房|创建房间)|(?:正在|已经在)(?:创建|准备)(?:房间|对局)|开房中")
_NEGATIVE = re.compile(r"未|没有|没能|没|尚未|还没|不曾|没法|不能|无法|失败|不成功|没成功")


def room_claim_kind(text):
    """Detect asserted room state/connection values, allowing questions and refusals."""
    for clause in re.split(r"(?<=[?？])|[，,。！!；;\n]", text):
        if _CONNECTION.search(clause):
            return 'connection'
        if _NEGATIVE.search(clause) or re.search(r"[?？]|(?:吗|么|是否)", clause):
            continue
        if _CLAIM.search(clause):
            return 'ready'
        if _PROGRESS.search(clause):
            return 'opening'
    return ''


class DuelReplyFacts:
    def _touch_duel_topic(self, stream_id):
        if not stream_id:
            return
        if not hasattr(self, '_duel_topics'):
            self._duel_topics = {}; self._duel_outcomes = {}
        now = time.monotonic()
        self._duel_topics = {s: end for s, end in self._duel_topics.items() if end > now}
        self._duel_topics[stream_id] = now + TOPIC_TTL
        while len(self._duel_topics) > 256:
            self._duel_topics.pop(next(iter(self._duel_topics)))
        self._duel_outcomes = {s: result for s, result in self._duel_outcomes.items() if s in self._duel_topics}

    def _has_duel_topic(self, stream_id):
        return getattr(self, '_duel_topics', {}).get(stream_id, 0) > time.monotonic()

    def _record_duel_outcome(self, stream_id, result):
        self._touch_duel_topic(stream_id)
        if stream_id:
            self._duel_outcomes[stream_id] = {
                'success': bool(result.get('success')),
                'reason': str(result.get('content') or '')[:320] if not result.get('success') else '',
            }

    def _live_duel_facts(self, stream_id):
        room = getattr(self, '_rooms', {}).get(stream_id)
        slot = getattr(self, '_duel_slot', None)
        own_slot = slot is not None and slot.stream_id == stream_id
        info = getattr(getattr(room, 'session', None), 'info', None)
        if own_slot and slot.phase == 'closing':
            return 'closing', '当前这局正在关闭或收尾，没有可供新玩家加入的房间。'
        if room is not None and info is not None:
            task = getattr(room, 'task', None)
            if task is None or not task.done():
                return 'ready', '当前本群确有已创建的对局房间。真实连接信息：\n' + info.connection_hint('')
        if own_slot and slot.phase == 'opening':
            return 'opening', '开房流程正在运行，但尚未确认创建成功，暂时没有可发布的连接信息。'
        if not self._has_duel_topic(stream_id):
            return '', ''
        if slot is not None or getattr(self, '_rooms', {}):
            return 'absent', '当前本群没有已创建的房间，其他群的对局正在占用名额；可用 /查房 查询。'
        outcome = getattr(self, '_duel_outcomes', {}).get(stream_id)
        if outcome and not outcome['success']:
            return 'absent', '当前没有创建成功的房间。最近一次开房工具返回：' + outcome['reason']
        if outcome:
            return 'absent', '之前创建的房间已结束或关闭，当前没有可加入的房间。'
        return 'absent', '当前没有实际创建的房间。约战资格或聊天中的承诺不等于房间已创建。'

    def _duel_fact_prompt(self, stream_id):
        state, fact = self._live_duel_facts(stream_id)
        if not state:
            return ''
        return ('[游戏王房间实时事实] ' + fact + '\n'
                '以这些实时事实和实际工具结果为准，不沿用聊天历史中的开房承诺或旧房间号码。'
                '没有真实连接信息时不得生成房间号、地址、口令或宣称已开好。'
                '是否接受约战、是否调用工具仍由聊天模型判断；失败可如实说明，不要假装重试。')

    @HookHandler('maisaka.planner.before_request', name='ygo_room_planner_facts',
                 description='向聊天规划提供真实房间状态和工具失败结果，不替模型决定约战',
                 mode=HookMode.BLOCKING, order=HookOrder.LATE, timeout_ms=1000)
    async def on_duel_room_planner_facts(self, session_id='', messages=None, **kwargs):
        note = self._duel_fact_prompt(str(session_id))
        if not note or not isinstance(messages, list):
            return None
        return {'action': 'continue', 'modified_kwargs': {
            'messages': [*messages, {'role': 'system', 'content': note}],
        }}

    @HookHandler('maisaka.replyer.before_request', name='ygo_room_reply_facts',
                 description='向回复模型提供实时房间事实，过期或失败后仍可如实回答进度',
                 mode=HookMode.BLOCKING, order=HookOrder.LATE, timeout_ms=1000)
    async def on_duel_room_reply_facts(self, session_id='', extra_prompt='', **kwargs):
        note = self._duel_fact_prompt(str(session_id))
        if not note:
            return None
        return {'action': 'continue', 'modified_kwargs': {
            'extra_prompt': '\n\n'.join(p for p in (str(extra_prompt or ''), note) if p),
        }}

    @HookHandler('maisaka.reply.before_post_process', name='ygo_room_reply_guard',
                 description='发送前校验开房成功与连接信息，避免发布不存在的房间或错误口令',
                 mode=HookMode.BLOCKING, order=HookOrder.LATE, timeout_ms=1000)
    async def on_duel_room_reply_guard(self, session_id='', response='', **kwargs):
        state, fact = self._live_duel_facts(str(session_id))
        kind = room_claim_kind(str(response)) if state else ''
        if not kind:
            return None
        if state == 'ready' and kind != 'connection':
            return None
        if state == 'opening' and kind == 'opening':
            return None
        # Connection information is emitted from SessionInfo, never from a
        # model's guessed number. Preserve ordinary chat, acceptance/refusal
        # and questions. Do not start a room or consume any request here.
        replacement = fact if state == 'ready' else {
            'opening': '房间正在创建，还没有确认成功；连接信息请等实际开房结果。',
            'closing': '这局正在收尾，当前没有可加入的房间。',
        }.get(state, '目前还没有创建成功的房间，也没有可用的房间号。')
        logger = getattr(self, '_logger', None)
        if logger is not None:
            logger.warning('已纠正与真实状态不符的房间回复：状态=%s，类型=%s', state, kind)
        return {'action': 'continue', 'modified_kwargs': {
            'response': replacement, 'skip_post_process': True,
            'enable_splitter': False, 'enable_chinese_typo': False,
        }}
