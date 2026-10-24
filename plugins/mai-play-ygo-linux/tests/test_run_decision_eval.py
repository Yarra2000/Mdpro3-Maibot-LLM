"""Real bridge prompt path, isolated model adapter, and non-inflated scoring."""
from pathlib import Path
import copy
import json
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tools'))
from decision_eval import load_corpus
from run_decision_eval import action_without_plan, run_cases
from duel.brain_bridge import BrainBridge
from duel.direct_model import DirectModelError
from test_combo_routes import book, board, CODES


@pytest.mark.parametrize('raw,expected', [('1\n','1\n'), (' 1',' 1'),
    ('1\nplan=dragonmaid-basic/parlor-sheou','1'), ('1\nplan = 2','1')])
def test_raw_scoring_never_normalizes_actions(raw, expected):
    assert action_without_plan(raw) == expected


async def test_real_prompt_has_no_grading_labels_or_case_identifier(tmp_path):
    corpus = copy.deepcopy(load_corpus())
    case = corpus['cases'][0]
    case['grading']['rationale'] = 'EVALUATOR_ONLY_SECRET_123'
    case['title'] = 'EVALUATOR_ONLY_TITLE_456'
    report = await run_cases(corpus, tmp_path, bridge_type=BrainBridge, limit=1)
    prompt = json.loads((tmp_path / 'prompts.jsonl').read_text(encoding='utf-8'))['prompt']
    assert 'EVALUATOR_ONLY' not in prompt and case['id'] not in prompt
    assert '【当前实时局面' in prompt
    assert '【题库绑定的卡文资料】' in prompt
    assert report['model_calls'] == 0 and report['mode'] == 'prompts'
    assert 'strict' not in report and 'effective' not in report


async def test_raw_and_wire_answers_scored_separately_and_missing_not_passed(tmp_path):
    async def model(prompt):
        return '1 这是理由'
    report = await run_cases(load_corpus(), tmp_path, bridge_type=BrainBridge, generate=model, limit=1)
    assert report['model_calls'] == 1
    assert report['strict']['cases'][0]['status'] == 'invalid_format'
    assert report['effective']['cases'][0]['status'] == 'accepted'
    assert report['effective']['summary']['missing'] == 15


async def test_http_402_stops_without_retry_and_without_leaking_vendor_error(tmp_path):
    calls = []
    async def model(prompt):
        calls.append(prompt)
        raise DirectModelError('HTTP 402 private-response-body SECRET_TOKEN')
    report = await run_cases(load_corpus(), tmp_path, bridge_type=BrainBridge, generate=model)
    assert len(calls) == 1 and report['model_calls'] == 1
    assert report['effective']['cases'][0]['status'] == 'error'
    assert report['effective']['summary']['missing'] == 15
    for path in tmp_path.iterdir():
        if path.is_file():
            assert 'SECRET_TOKEN' not in path.read_text(encoding='utf-8')


async def test_repeated_empty_answers_stop_and_never_count_as_success(tmp_path):
    async def model(prompt):
        return ''
    report = await run_cases(load_corpus(), tmp_path, bridge_type=BrainBridge, generate=model)
    assert report['model_calls'] == 2
    assert report['effective']['summary']['legal_rate'] == 0
    assert report['strict']['summary']['missing'] == 14


async def test_plan_is_selected_through_real_bridge_and_held_for_next_question(tmp_path):
    knowledge = book()
    knowledge.render = lambda question: ('', ())
    captured = []
    async def model(prompt):
        captured.append(prompt)
        return '2\nplan=dragonmaid-basic/parlor-sheou'
    prefix = tmp_path / 'brain'
    bridge = BrainBridge(prefix=prefix, generate=model, combo_knowledge=knowledge, cache_size=0)
    q = {'kind':'idle_action', 'option':'1;寝室通常召唤\n2;客厅通常召唤\n3;结束',
         'action_card':f'1;{CODES["chamber"]};Summon;0\n2;{CODES["parlor"]};Summon;0',
         'state':json.dumps(board(hand=['chamber','parlor','tinkhec']).data)}
    for qid in ('1','2'):
        q['id'] = qid
        Path(str(prefix) + '.q').write_text('\n'.join(f'{k}={line}' for k,v in q.items() for line in v.splitlines()), encoding='utf-8')
        await bridge._tick()
    assert len(captured) == 2 and '【计划选择答复格式】' in captured[0]
    assert (tmp_path / 'brain.a').read_text() == 'id=2\nanswer=2\n'
    evidence = bridge.history()[-1]['combo_route']
    assert evidence['selected_plan']['route'] == 'dragonmaid-basic/parlor-sheou'
    assert evidence['selection_source'] == 'explicit_model_plan'
    assert evidence['progress']['dragonmaid-basic/parlor-sheou'] == 'deploy'
    assert evidence['pending']['route'] == 'dragonmaid-basic/parlor-sheou'
    journal = [json.loads(line) for line in (tmp_path / 'brain.decisions.jsonl').read_text(encoding='utf-8').splitlines()]
    written = [row for row in journal if row.get('event') == 'model_answer_written']
    assert written[-1]['combo_route'] == evidence
    assert written[-1]['plan_annotation']['requested_id'] == 'dragonmaid-basic/parlor-sheou'
