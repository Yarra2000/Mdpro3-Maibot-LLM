"""Fusion preference and prompt relevance through the real question/answer files."""
import asyncio
import copy
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from duel.brain_bridge import BrainBridge
from duel.combo_knowledge import ComboKnowledge, Recipe, Requirement


class Planner:
    def render(self, question, board): return ''
    def evidence(self): return {}
    def record(self, question, answer, status='answered'): pass


def question():
    value = json.loads((Path(__file__).parent / 'fixtures/dark_fusion_choice_20261028.json').read_text(encoding='utf-8'))
    return {**value['question'], 'state': json.dumps(value['state'], ensure_ascii=False)}


def write_question(prefix, value):
    Path(str(prefix) + '.q').write_text(''.join(f'{key}={line}\n' for key, text in value.items()
                                                for line in str(text).splitlines()), encoding='utf-8')


def fallback_book():
    recipe = Recipe('dragonmaid-basic/chamber-tidying', '无法融合时：寝室检索整理建立干扰', 1,
                    frozenset({'select_card'}), 'self', frozenset({4}),
                    (Requirement(frozenset({32600024}), ('mine',), 1),),
                    ('无法融合时检索整理。',), (), ())
    return ComboKnowledge((recipe,), 'test-relevance')


@pytest.mark.parametrize('raw,enabled,tracking,expected', [
    ('5', True, True, '1'), ('3', True, True, '1'),
    ('6', True, True, '6'), ('1', True, True, '1'),
    ('5', False, True, '5'), ('5', True, False, '5'),
])
def test_actual_fusion_question_prompt_written_answer_and_audit(tmp_path, raw, enabled, tracking, expected):
    prefix = tmp_path / 'fusion'
    q = question(); write_question(prefix, q); prompts = []
    async def generate(prompt):
        prompts.append(prompt)
        return raw
    bridge = BrainBridge(prefix=prefix, generate=generate, protect_core_monsters=enabled)
    bridge._combo_knowledge = fallback_book()
    if tracking:
        bridge._ladys_planner = Planner()
    asyncio.run(bridge._tick())
    assert Path(str(prefix) + '.a').read_text(encoding='utf-8') == f'id=28\nanswer={expected}\n'
    assert len(prompts) == 1 and '本次融合目标比较' in prompts[0]
    assert '无法融合时' not in prompts[0]
    assert '被解就自动换管家' in prompts[0]
    record = bridge.history()[-1]
    assert record['model_original_answer'] == raw and record['answer'] == expected
    assert 'dragonmaid-basic/chamber-tidying' not in record['combo_recipe_ids']
    if expected != raw:
        evidence = record['resource_guard']['evidence']
        for key in ('tactical_optimality_proven', 'effect_history_complete',
                    'normal_material_pool_verified', 'attack_permission_verified'):
            assert evidence[key] is False
    written = next(json.loads(line) for line in Path(str(prefix) + '.decisions.jsonl').read_text(encoding='utf-8').splitlines()
                   if json.loads(line)['event'] == 'model_answer_written')
    assert written['model_original_answer'] == raw and written['answer'] == expected


def test_cache_keeps_raw_model_answer_and_reapplies_current_switch(tmp_path):
    prefix = tmp_path / 'cached'; q = question(); calls = []
    async def generate(prompt): calls.append(prompt); return '5'
    bridge = BrainBridge(prefix=prefix, generate=generate)
    bridge._ladys_planner = Planner()
    write_question(prefix, q); asyncio.run(bridge._tick())
    assert bridge.history()[-1]['answer'] == '1'
    bridge._protect_core_monsters = False
    write_question(prefix, {**q, 'id': '29'}); asyncio.run(bridge._tick())
    assert bridge.stats.cached == 1 and len(calls) == 1
    assert bridge.history()[-1]['answer'] == bridge.history()[-1]['model_original_answer'] == '5'


def test_observed_material_restriction_survives_failed_model_and_short_window(tmp_path):
    prefix = tmp_path / 'observed'; q = question(); current = json.loads(q['state'])
    older = copy.deepcopy(current)
    event = copy.deepcopy(current['events'][-1])
    event.update(seq=100, kind='chain_activated', player=0)
    event['card'].update(code=39980304, controller=0, owner=0, zone='spell',
                         known=True, position=5, sequence=2)
    older.update(event_seq=100, chain=[], chain_depth=0, solving_chain_index=0, events=[event])
    calls = []
    async def generate(prompt):
        calls.append(prompt)
        return None if len(calls) == 1 else '5'
    bridge = BrainBridge(prefix=prefix, generate=generate)
    bridge._ladys_planner = Planner()
    before = {'id': '27', 'kind': 'select_yesno', 'option': '1;发动\n2;不发动',
              'state': json.dumps(older, ensure_ascii=False)}
    write_question(prefix, before); asyncio.run(bridge._tick())
    assert bridge.stats.answered == 0
    write_question(prefix, q); asyncio.run(bridge._tick())
    record = bridge.history()[-1]
    assert record['answer'] == record['model_original_answer'] == '5'
    assert record['resource_guard']['fusion_choice']['skipped_reason'] == 'observed_extra_material_effect'
