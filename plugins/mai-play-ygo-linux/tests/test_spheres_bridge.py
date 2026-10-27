"""Replay the incident through the real question/answer files and audit journal."""
import asyncio
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from duel.brain_bridge import BrainBridge


class Planner:
    def render(self, question, board):
        return ""

    def evidence(self):
        return {}

    def record(self, question, answer, status='answered'):
        pass


def fixture_question():
    case = json.loads((Path(__file__).parent / 'fixtures/spheres_refresh_20261027.json').read_text(encoding='utf8'))
    return {**case['question'], 'state': json.dumps(case['state'], ensure_ascii=False)}


def write_question(prefix, question):
    text = '\n'.join(f'{key}={line}' for key, value in question.items() for line in str(value).splitlines())
    Path(str(prefix) + '.q').write_text(text + '\n', encoding='utf8')


@pytest.mark.parametrize('enabled,tracking,expected', [(True, True, '4'), (False, True, '1'), (True, False, '1')])
def test_real_files_preserve_model_answer_and_record_effective_spheres_action(tmp_path, enabled, tracking, expected):
    seen = []

    async def model(prompt):
        seen.append(prompt)
        return '1'

    prefix = tmp_path / 'incident'
    bridge = BrainBridge(prefix=prefix, generate=model, protect_core_monsters=enabled)
    if tracking:
        bridge._ladys_planner = Planner()
    write_question(prefix, fixture_question())
    asyncio.run(bridge._tick())
    assert Path(str(prefix) + '.a').read_text() == f'id=43\nanswer={expected}\n'
    assert len(seen) == 1
    events = [json.loads(line) for line in Path(str(prefix) + '.decisions.jsonl').read_text(encoding='utf8').splitlines()]
    answer = next(row for row in events if row['event'] == 'model_answer_written')
    assert answer['model_original_answer'] == '1'
    assert answer['answer'] == expected
    assert answer['resource_guard']['changed'] is (expected != '1')
    if expected != '1':
        assert answer['resource_guard']['reason'] == 'avoid_fresh_spheres_chamber_same_name_refresh'
        assert '【已有天球' in seen[0]


def test_cached_model_output_is_rechecked_without_becoming_the_original_answer(tmp_path):
    calls = []

    async def model(prompt):
        calls.append(prompt)
        return '1'

    prefix = tmp_path / 'cached'
    bridge = BrainBridge(prefix=prefix, generate=model, protect_core_monsters=True)
    bridge._ladys_planner = Planner()
    question = fixture_question()

    async def scenario():
        for qid in ('43', '44'):
            question['id'] = qid
            write_question(prefix, question)
            await bridge._tick()
            assert f'answer=4\n' in Path(str(prefix) + '.a').read_text()

    asyncio.run(scenario())
    assert len(calls) == 1 and bridge.stats.cached == 1
    assert all(row['answer'] == '4' and row['model_original_answer'] == '1' for row in bridge.history())
