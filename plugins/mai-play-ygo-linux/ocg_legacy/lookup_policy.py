"""Bounded lookup reuse and planner guidance, separate from human QQ commands."""
from __future__ import annotations

import asyncio
from collections import OrderedDict
import hashlib
import time

from maibot_sdk import HookHandler
from maibot_sdk.types import HookMode, HookOrder


def file_revision(path):
    if path is None:
        return None
    try:
        stat = path.stat()
        return str(path), stat.st_mtime_ns, stat.st_size
    except OSError:
        return str(path), None


class LookupPolicy:
    def _lookup_state(self):
        if not hasattr(self, '_lookup_queries'):
            self._lookup_queries = OrderedDict()
            self._lookup_query_lock = asyncio.Lock()
            self._lookup_send_lock = asyncio.Lock()
            self._lookup_requests = OrderedDict()
            self._lookup_sent = OrderedDict()
            self._lookup_recent = OrderedDict()
            self._lookup_visuals = OrderedDict()

    @staticmethod
    def _lookup_prune(records, maximum=128):
        now = time.monotonic()
        for key in list(records):
            if records[key][0] <= now:
                records.pop(key, None)
        while len(records) > maximum:
            records.popitem(last=False)

    async def _lookup_search_cached(self, keyword, page):
        self._lookup_state()
        query = self._legacy_query()
        paths = [getattr(query, 'cdb', None)]
        assets = getattr(query, 'assets', None)
        if assets is not None:
            paths.extend(assets.path(name) for name in ('cdb/test-release.cdb', 'cdb/extra_card.cdb'))
        revision = (tuple(file_revision(path) for path in paths), hashlib.sha256(
            repr((getattr(query, 'aliases', None), getattr(query, 'forbidden', None))).encode()).hexdigest())
        # Keep the query's numeric/name distinction: '01' is an ID, '0 1' is a
        # name search. Stronger normalization here would mix different results.
        key = revision, keyword, page
        async with self._lookup_query_lock:
            self._lookup_prune(self._lookup_queries)
            cached = self._lookup_queries.get(key)
            if cached:
                self._lookup_queries.move_to_end(key)
                return cached[1], True
            found = await asyncio.to_thread(query.search, keyword, page)
            # Broad searches can contain the entire catalog; don't retain those.
            if found.amount <= 100:
                self._lookup_queries[key] = (time.monotonic() + (300 if found.amount else 45), found)
                self._lookup_prune(self._lookup_queries)
            return found, False

    def _lookup_remember(self, stream, keyword, response):
        self._lookup_state()
        if stream:
            self._lookup_prune(self._lookup_recent)
            recent = list(self._lookup_recent.get(stream, (0, []))[1])
            card = response.get('card') or {}
            label = (f"{card.get('name')}（{card.get('id')}），完整资料已返回" if card else
                     '有候选，按现有资料确认' if response.get('success') else '无结果或失败，勿反复重试')
            recent = [(term, value) for term, value in recent if term != keyword]
            recent.append((str(keyword)[:80], label))
            self._lookup_recent[stream] = (time.monotonic() + 300, recent[-6:])
            self._lookup_prune(self._lookup_recent)
        return response

    @HookHandler('chat.receive.before_process', name='ygo_card_lookup_request_context',
                 description='记录真人消息边界，避免同次查卡重复展示',
                 mode=HookMode.BLOCKING, order=HookOrder.EARLY, timeout_ms=1000)
    async def on_card_lookup_request_context(self, message=None, **kwargs):
        if not isinstance(message, dict):
            return None
        info = message.get('message_info') or message.get('message_base_info') or {}
        if not isinstance(info, dict):
            return None
        user_info = info.get('user_info') or {}
        extra = info.get('additional_config') or {}
        if not isinstance(user_info, dict) or not isinstance(extra, dict):
            return None
        user = str(user_info.get('user_id') or kwargs.get('user_id') or '')
        stream = str(kwargs.get('stream_id') or message.get('stream_id') or message.get('session_id') or '')
        identity = str(message.get('message_id') or info.get('message_id') or '')
        platform = str(message.get('platform') or info.get('platform') or kwargs.get('platform') or 'qq')
        if not stream or not user or not identity or platform.lower() != 'qq' or user == str(extra.get('self_id') or ''):
            return None
        self._lookup_state()
        self._lookup_requests[(stream, user)] = (time.monotonic() + 600, identity)
        self._lookup_prune(self._lookup_requests)
        return None

    def _lookup_request_identity(self, stream, user):
        self._lookup_state()
        self._lookup_prune(self._lookup_requests)
        request = self._lookup_requests.get((stream, user))
        return request[1] if request else None

    @HookHandler('maisaka.planner.before_request', name='ygo_card_lookup_planner_context',
                 description='查卡按需使用已有资料，内部查询静默，避免重复展示',
                 mode=HookMode.BLOCKING, order=HookOrder.LATE, timeout_ms=1000)
    async def on_card_lookup_planner_context(self, messages=None, tool_definitions=None, session_id='', **kwargs):
        names = {'ygo_card_search', 'ygo_card_inspect', 'ygo_card_image', 'ygo_ocg'}
        if not isinstance(messages, list) or not isinstance(tool_definitions, list) or not any(
            isinstance(tool, dict) and isinstance(tool.get('function'), dict)
            and tool['function'].get('name') in names for tool in tool_definitions
        ):
            return None
        self._lookup_state()
        self._lookup_prune(self._lookup_recent)
        recent = self._lookup_recent.get(str(session_id), (0, []))[1]
        note = ('[查卡调用约束] 普通聊天、卡名被提到、吐槽工具频繁时，不要为了插话逐个查卡。'
                '先使用已有查卡/抽卡资料；仅当用户所需关键事实缺失时查询。内部补知识保持 show_to_chat=false，'
                '只有用户明确让你查卡、展示或再发卡图才设为true；外观确有需要才read_image或inspect。'
                '一次已返回完整资料/visual就据此回答，勿再串联search、inspect、image查询同一卡；'
                '无结果不要改用同义工具或猜测多个卡名连查。此约束仅针对查卡，抽卡/猜卡按用户请求正常使用。')
        if recent:
            note += '\n近期查询（优先复用对话里的结果）：' + '；'.join(f'{term}：{value}' for term, value in recent)
        return {'action': 'continue', 'modified_kwargs': {
            'messages': [*messages, {'role': 'system', 'content': note}]}}
