"""Optional rule/validated-lesson retrieval with a bounded per-decision deadline.

The worker may finish after its caller times out. Its result is then discarded;
one in-flight worker prevents an unbounded queue or reuse in a later position.
"""
from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
import hashlib
from pathlib import Path
import threading
import time

from .board_state import clean, parse_board_state, PHASE_NAMES, ZONE_NAMES
from .knowledge_retrieval import RetrievalDocument, HybridRetriever, FastEmbedProvider
from .rule_knowledge import eligible_rules, load_rule_documents
from .selection_context import purpose, source


@dataclass(frozen=True)
class RetrievalContext:
    text: str = ''
    rule_ids: tuple = ()
    lesson_ids: tuple = ()
    audit: dict = field(default_factory=dict)
    lessons_handled: bool = False


def build_retrieval_query(question, card_db=None):
    """Build only from the current observable question, never labels/history text."""
    try:
        state = parse_board_state(question['state'])
        q = state.question(question)
    except (KeyError, TypeError, ValueError, UnicodeError):
        return ''
    kind = q.get('kind', '')
    names = {'idle_action': '主要阶段下一步行动', 'battle_action': '战斗阶段攻击或结束',
             'attack_target': '攻击目标与战斗伤害', 'sort_chain': '同时诱发效果的连锁顺序',
             'select_card': '效果处理选卡', 'select_effectyn': '是否发动当前效果',
             'select_position': '选择怪兽表示形式', 'chain_action': '连锁响应',
             'negate_gate': '无效效果响应', 'select_option': '选择效果处理方式'}
    lines = [names.get(kind, kind), PHASE_NAMES.get(state.data['phase'], '阶段未知'),
             '我方回合' if state.data['turn_player'] == 0 else '对方回合', purpose(q)]
    src = source(q)
    code = src['card']
    if not code and kind in {'select_effectyn', 'negate_gate'}:
        try:
            code = int(q.get('card', 0))
        except (ValueError, TypeError):
            code = 0
    if code > 0:
        lines.append(f'来源卡号 {code} 来源状态 {src["status"]}')
        if card_db is not None:
            try:
                card = card_db.card_details([code]).get(code)
                if card:
                    lines.append(clean(card.name + ' ' + card.effect)[:600])
            except Exception:
                pass
    # Menu numbers are per-question transport identifiers, never retrieval labels.
    menu = []
    for line in str(q.get('option', '')).splitlines()[:16]:
        fields = line.split(';')
        if len(fields) >= 3 and fields[1].isdigit():
            if int(fields[1]) <= 0:
                continue
            menu.append(clean(fields[2])[:80])
        elif len(fields) == 2:
            menu.append(clean(fields[1])[:100])
    if menu:
        lines.append('当前可选内容：' + '；'.join(dict.fromkeys(menu)))
    for player in state.data['players']:
        side = '我方' if player['side'] == 0 else '对方'
        lines.append(f'{side}LP {player.get("lp", "未知")}')
        for zone, cards in player['zones'].items():
            visible = []
            for card in cards[:4]:
                if card.get('known') and card.get('code', 0) > 0:
                    text = clean(card.get('name', ''))
                    if zone == 'monster':
                        text += f' 攻{card.get("attack")} 表示{card.get("position")} 已攻击{card.get("attacked")}'
                    visible.append(text)
            count = player['counts'].get(zone)
            lines.append(f'{side}{ZONE_NAMES.get(zone, zone)} 数量{count if count is not None else "未知"}：' + '、'.join(visible))
    return '\n'.join(lines)[:2000]


class DecisionKnowledge:
    def __init__(self, retriever, rules, lesson_store=None, *, max_chars=1200,
                 top_k=3, timeout_ms=400, ruleset='ocg'):
        self.retriever = retriever
        self.rules = tuple(rules)
        self.lesson_store = lesson_store
        self.max_chars = min(2000, max(200, int(max_chars)))
        self.top_k = min(4, max(1, int(top_k)))
        self.timeout = min(3., max(.02, float(timeout_ms) / 1000))
        self.ruleset = ruleset
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix='ygo-retrieval')
        self._busy = threading.Lock()
        self._closed = False

    async def prepare(self):
        if self._closed or not self._busy.acquire(blocking=False):
            return {'mode': 'busy'}
        def job():
            try:
                return self.retriever.prepare(self.rules)
            finally:
                self._busy.release()
        return await asyncio.get_running_loop().run_in_executor(self._worker, job)

    def close(self):
        self._closed = True
        close = getattr(self.retriever.provider, 'close', None)
        if close is not None:
            close()
        self._worker.shutdown(wait=False, cancel_futures=True)

    async def context(self, question, *, deck='', fingerprint='', card_db=None):
        started = time.perf_counter()
        query = build_retrieval_query(question, card_db)
        if self._closed or not query:
            return RetrievalContext(audit={'mode': 'closed' if self._closed else 'invalid_state'})
        if not self._busy.acquire(blocking=False):
            return RetrievalContext(audit={'mode': 'busy'})
        # Copy before entering the worker; no SQLite CardDatabase crosses threads.
        q = dict(question)
        def job():
            try:
                docs = list(eligible_rules(self.rules, q, ruleset=self.ruleset))
                if self.lesson_store is not None:
                    for item in self.lesson_store.eligible_for_question(deck, q, fingerprint):
                        docs.append(RetrievalDocument(f'lesson:{item.lesson_id}',
                            item.lesson + ('\n' + item.tags if item.tags else ''),
                            {'type': 'lesson', 'lesson_id': item.lesson_id}))
                hits = self.retriever.rank(query, docs, limit=self.top_k)
                lines, rule_ids, lesson_ids, selected = [], [], [], []
                used = 0
                for hit in hits:
                    doc = hit.document
                    lesson_id = doc.metadata.get('lesson_id')
                    if lesson_id and self.retriever.status.get('mode') != 'hybrid':
                        continue  # Legacy provider owns lesson fallback, exactly once.
                    line = f'- {"已核验教训" if lesson_id else "规则参考"} [{doc.id}]：{doc.text}'
                    addition = len(line) + bool(lines)
                    if used + addition > self.max_chars:
                        continue  # Never cut away a rule's exception/qualifier.
                    lines.append(line)
                    used += addition
                    (lesson_ids if lesson_id else rule_ids).append(lesson_id or doc.id)
                    selected.append({'id': doc.id, 'score': hit.score,
                                     'lexical_score': hit.lexical_score, 'semantic_score': hit.semantic_score,
                                     'source_url': doc.metadata.get('source_url'),
                                     'text_sha256': hashlib.sha256(doc.text.encode()).hexdigest()})
                audit = dict(self.retriever.status)
                audit.update(selected=selected, query_sha256=hashlib.sha256(query.encode()).hexdigest(),
                             eligible_documents=len(docs), elapsed_ms=(time.perf_counter()-started)*1000)
                return RetrievalContext('\n'.join(lines), tuple(rule_ids), tuple(lesson_ids), audit,
                                        self.lesson_store is not None and audit.get('mode') == 'hybrid')
            finally:
                self._busy.release()
        try:
            future = asyncio.get_running_loop().run_in_executor(self._worker, job)
        except RuntimeError:
            self._busy.release()
            return RetrievalContext(audit={'mode': 'closed'})
        try:
            return await asyncio.wait_for(asyncio.shield(future), timeout=self.timeout)
        except asyncio.TimeoutError:
            # Consume any late exception; neither completion nor content is reused.
            future.add_done_callback(lambda f: f.exception() if not f.cancelled() else None)
            return RetrievalContext(audit={'mode': 'timeout', 'elapsed_ms': (time.perf_counter()-started)*1000})
        except asyncio.CancelledError:
            future.add_done_callback(lambda f: f.exception() if not f.cancelled() else None)
            raise
        except Exception as exc:
            return RetrievalContext(audit={'mode': 'error', 'error_type': type(exc).__name__})


def create_decision_knowledge(config, *, plugin_root, data_dir, lesson_store=None, host_embed=None):
    """Construct without a model call; optional packages load only in local mode."""
    if not config.enabled or config.ruleset != 'ocg':
        return None
    cache_path = Path(data_dir) / 'retrieval-vectors.db'
    mode = getattr(config, 'provider', 'maibot')
    if mode == 'maibot':
        if host_embed is None:
            raise ValueError('host_embedding_unavailable')
        from .maibot_embedding import MaiBotEmbeddingProvider
        provider = MaiBotEmbeddingProvider(
            embed=host_embed, loop=asyncio.get_running_loop(), task_name='embedding',
            timeout_seconds=config.api_timeout_seconds, model_revision=config.model_revision)
        # The host may change models behind its task name. Never persist vectors
        # identified only by that task; the adapter guards within-service changes.
        cache_path = None
    elif mode == 'api':
        from .embedding_api import OpenAICompatibleEmbeddingProvider
        provider = OpenAICompatibleEmbeddingProvider(
            base_url=config.api_base_url, api_key=config.api_key, model=config.api_model,
            timeout_seconds=config.api_timeout_seconds, model_revision=config.model_revision,
            dimensions=config.api_dimensions or None)
    elif mode == 'local':
        cache = Path(config.model_cache_dir) if config.model_cache_dir else Path(data_dir) / 'embedding-models'
        provider = FastEmbedProvider(cache_dir=cache, model_revision=config.model_revision)
    else:
        raise ValueError('unsupported_embedding_provider')
    retriever = HybridRetriever(provider, cache_path)
    rules = load_rule_documents(Path(plugin_root) / 'knowledge/rules/core-v1.json', ruleset=config.ruleset)
    return DecisionKnowledge(retriever, rules, lesson_store, max_chars=config.max_context_chars,
                             top_k=config.top_k, timeout_ms=config.timeout_ms, ruleset=config.ruleset)
