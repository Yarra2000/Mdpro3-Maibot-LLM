"""Capture real BrainBridge prompts or run bounded, answer-blind model evaluation.

Live mode uses the explicitly supplied plugin's independent model configuration.
It never opens a duel, sends chat messages, edits configuration or learns labels.
Each case gets a fresh bridge: this is a one-step benchmark, not a played game.
Run separate processes with --plugin-root for baseline/candidate comparisons.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import re
from pathlib import Path
import sys
import tempfile
import time
import tomllib

from decision_eval import DEFAULT_CORPUS, evaluate_responses, export_cases, load_corpus


def write_json(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def write_rows(path, rows):
    Path(path).write_text(''.join(json.dumps(row, ensure_ascii=False) + '\n' for row in rows), encoding='utf-8')


def action_without_plan(raw):
    # Do NOT normalize the action. Strict scoring and effective wire scoring are
    # deliberately separate. Plan metadata is measured in the audit instead.
    lines = raw.splitlines()
    if not any(re.match(r'^plan(?:\s|[=:：]|$)', line.strip(), re.IGNORECASE) for line in lines):
        return raw
    return '\n'.join(line for line in lines
                     if not re.match(r'^plan(?:\s|[=:：]|$)', line.strip(), re.IGNORECASE))


async def run_cases(corpus, output, *, bridge_type, card_db=None, knowledge=None,
                    deck_preview=None, generate=None, timeout=15.6, style='normal', limit=16,
                    route_engine_enabled=True, retrieval=None):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    raw_rows, wire_rows, audit, prompts = [], [], [], []
    selected = export_cases(corpus)[:limit]
    failures = 0
    with tempfile.TemporaryDirectory(prefix='decision-eval-', dir=output) as scratch:
        for case in selected:
            raw = ''
            error = None
            captured = None

            async def ask(prompt):
                nonlocal raw, error, captured
                # Only the answer-blind export reaches prompt construction.
                supplements = '\n'.join(case['context']) if isinstance(case['context'], list) else case['context']
                texts = case['card_texts']
                texts = '\n'.join(texts) if isinstance(texts, list) else str(texts)
                captured = ('【本题公开目标与事实】\n' + supplements + '\n【题库绑定的卡文资料】\n'
                            + texts + '\n\n' + prompt)
                if generate is None:
                    return None
                try:
                    raw = await generate(captured)
                    if not isinstance(raw, str) or not raw.strip():
                        error = 'empty_response'
                        return None
                    return raw
                except asyncio.TimeoutError:
                    error = 'timeout'
                    raise
                except Exception as exc:
                    # Never persist vendor response bodies, URLs or secrets.
                    error = 'model_error'
                    if type(exc).__name__ == 'DirectModelError':
                        for code in (401, 402, 403, 404, 429):
                            if f'HTTP {code}' in str(exc):
                                error = f'http_{code}'
                                break
                    raise

            prefix = Path(scratch) / case['id']
            async def retrieve(question):
                return await retrieval.context(question, card_db=card_db,
                    fingerprint=deck_preview.fingerprint if deck_preview else '')
            bridge = bridge_type(prefix=prefix, generate=ask, card_db=card_db,
                                 combo_knowledge=knowledge, deck_preview=deck_preview,
                                 timeout=timeout, cache_size=0, style=style,
                                 route_engine_enabled=route_engine_enabled,
                                 **({'knowledge_retriever': retrieve} if retrieval is not None else {}))
            question = case['question']
            Path(str(prefix) + '.q').write_text('\n'.join(
                f'{key}={line}' for key, value in question.items() for line in value.splitlines()
            ) + '\n', encoding='utf-8')
            started = time.perf_counter()
            await bridge._tick()
            elapsed = (time.perf_counter() - started) * 1000
            history = bridge.history()
            entry = history[-1] if history else {}
            if captured is None:
                raise RuntimeError(f"No model prompt generated for case {case['id']}")
            prompts.append({'id':case['id'], 'prompt':captured,
                            'knowledge_retrieval':dict(getattr(bridge, '_retrieval_audit', {})),
                            'prompt_sha256':hashlib.sha256(captured.encode()).hexdigest()})
            if generate is None:
                continue
            if bridge.stats.timed_out and error is None:
                error = 'timeout'
            if not entry.get('answer') and error is None:
                error = 'invalid_answer'
            common = {'id':case['id'], 'latency_ms':elapsed}
            # Invalid normalization is still eligible for strict-format scoring.
            raw_rows.append({**common, 'answer':action_without_plan(raw),
                             **({'error':error} if error and error != 'invalid_answer' else {})})
            wire_rows.append({**common, 'answer':entry.get('answer'), **({'error':error} if error else {})})
            audit.append({'id':case['id'], 'raw_answer':raw, 'effective_answer':entry.get('answer'),
                          'status':entry.get('status'), 'error':error,
                          'plan_annotation':entry.get('plan_annotation'),
                          'combo_route':entry.get('combo_route'), 'latency_ms':elapsed})
            # Checkpoint after every request so interruption does not discard data.
            write_rows(output / 'raw-responses.jsonl', raw_rows)
            write_rows(output / 'effective-responses.jsonl', wire_rows)
            write_json(output / 'audit.json', audit)
            failures = failures + 1 if error else 0
            if error in {'http_401','http_402','http_403','http_404','http_429'} or failures >= 2:
                break
    write_rows(output / 'prompts.jsonl', prompts)
    report = {'schema_version':1, 'mode':'live' if generate else 'prompts',
              'case_count':len(selected), 'model_calls':len(raw_rows), 'prompts':len(prompts),
              'independent_cases':True, 'cache_enabled':False, 'external_lesson_replay_memory':False,
              'limitations':['Development corpus, not a held-out test or a win-rate estimate.',
                             'Fresh bridge per case; plan persistence is covered separately by sequence tests.']}
    if generate:
        # Full corpus denominator preserves unattempted cases as missing.
        report['strict'] = evaluate_responses(corpus, raw_rows)
        report['effective'] = evaluate_responses(corpus, wire_rows)
    write_json(output / 'report.json', report)
    return report


async def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--corpus', type=Path, default=DEFAULT_CORPUS)
    parser.add_argument('--plugin-root', type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--card-db', type=Path, required=True)
    parser.add_argument('--deck', type=Path)
    parser.add_argument('--config', type=Path, help='Local config; never included in output')
    parser.add_argument('--mode', choices=['prompts','live'], default='prompts')
    parser.add_argument('--retrieval', choices=['off', 'lexical', 'hybrid'], default='off')
    parser.add_argument('--model-cache', type=Path)
    parser.add_argument('--limit', type=int, default=16)
    args = parser.parse_args(argv)
    if not 1 <= args.limit <= 64:
        parser.error('--limit must be between 1 and 64')
    sys.path.insert(0, str(args.plugin_root.resolve()))
    from duel.brain_bridge import BrainBridge
    from duel.cards import CardDatabase
    from duel.combo_knowledge import load_knowledge
    from duel.deck_preview import load_deck_preview
    from duel.direct_model import DirectModelClient, DirectModelSettings

    corpus = load_corpus(args.corpus)
    card_db = CardDatabase(args.card_db)
    client = None
    config, llm = {}, {}
    timeout, style, tokens = 15.6, 'normal', 256
    if args.config:
        try:
            config = tomllib.loads(args.config.read_text(encoding='utf-8'))
            llm, duel = config.get('llm', {}), config.get('duel', {})
            timeout = max(float(llm.get('decision_timeout_ms',16000)) / 1000 - .4, .5)
            style = str(llm.get('decision_style','normal'))
            tokens = int(duel.get('brain_max_tokens',256))
        except Exception:
            raise RuntimeError('Invalid configuration; values suppressed') from None
    combo = config.get('combo_knowledge', {})
    knowledge = load_knowledge(args.plugin_root / 'knowledge', card_db,
                               max_recipes=int(combo.get('max_recipes',2)),
                               max_chars=int(combo.get('max_context_chars',1800))) if combo.get('enabled',True) else None
    if combo.get('enabled',True) and knowledge is None:
        raise RuntimeError('No card-database-bound Combo knowledge; refusing an unrepresentative comparison')
    preview = load_deck_preview(args.deck, card_db) if args.deck and llm.get('deck_preview_enabled',True) else None
    retrieval = None
    if args.retrieval != 'off':
        from duel.decision_knowledge import DecisionKnowledge
        from duel.knowledge_retrieval import HybridRetriever, FastEmbedProvider
        from duel.rule_knowledge import load_rule_documents
        provider = FastEmbedProvider(cache_dir=args.model_cache) if args.retrieval == 'hybrid' else None
        retrieval = DecisionKnowledge(HybridRetriever(provider, args.output / 'vectors.db'),
            load_rule_documents(args.plugin_root / 'knowledge/rules/core-v1.json'))
        await retrieval.prepare()
    if args.mode == 'live':
        if not args.config or not llm.get('decision_api_enabled'):
            raise RuntimeError('Live evaluation requires an explicit independent-model configuration')
        client = DirectModelClient(DirectModelSettings(llm.get('decision_api_base_url',''),
                                   llm.get('decision_api_key',''), llm.get('decision_api_model',''),
                                   llm.get('decision_api_extra_body','{}')))

    async def generate(prompt):
        result = await client.generate(prompt, max_tokens=tokens, timeout=timeout)
        return result.get('response')

    try:
        report = await run_cases(corpus, args.output, bridge_type=BrainBridge, card_db=card_db,
                    knowledge=knowledge, deck_preview=preview, generate=generate if client else None,
                    timeout=timeout, style=style, limit=args.limit,
                    route_engine_enabled=bool(combo.get('track_routes',True)), retrieval=retrieval)
        report['settings'] = {'style':style, 'timeout_seconds':timeout, 'max_tokens':tokens,
                              'model':llm.get('decision_api_model') if client else None,
                              'deck_preview':'roster_only' if preview else 'absent',
                              'knowledge_revision':knowledge.revision if knowledge else None,
                              'route_engine_enabled':bool(combo.get('track_routes',True))}
        report['settings']['retrieval'] = args.retrieval
        write_json(args.output / 'report.json', report)
        print(json.dumps({k:report[k] for k in ('mode','case_count','model_calls','prompts','settings')},ensure_ascii=False))
    finally:
        if retrieval:
            retrieval.close()
        if client:
            await client.close()
        card_db.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(asyncio.run(main()))
