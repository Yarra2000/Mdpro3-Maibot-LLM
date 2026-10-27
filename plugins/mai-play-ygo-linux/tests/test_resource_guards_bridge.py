"""Recorded incidents through the real .q/.a path; no provider or live room."""
import asyncio
import copy
import json
import os
from pathlib import Path
import sys
import time

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from duel.brain_bridge import BrainBridge


FIXTURES = Path(__file__).parent / 'fixtures'


class Planner:
    def render(self, question, board):
        return ''

    def evidence(self):
        return {}

    def record(self, question, answer, status='answered'):
        pass


def lines(question):
    return [key + '=' + line for key, value in question.items() for line in str(value).splitlines()]


def prepare(prefix, name):
    if name == 'material':
        case = json.loads((FIXTURES / 'ladys_link_material_20261027.json').read_text(encoding='utf8'))
        question = {**case['questions']['38'], 'state': json.dumps(case['state'], ensure_ascii=False)}
        rows = []
        for original in case['trace']:
            row = copy.deepcopy(original)
            if row['event'] == 'question_emitted':
                q = {**case['questions'][str(row['question_id'])], 'state': question['state']}
                row['question_lines'] = lines(q)
            rows.append(row)
            if row['event'] == 'question_emitted' and str(row['question_id']) == '38':
                break
        # Align only the recorded wall-clock times to this replay's question file.
        now = int(time.time() * 1000)
        for row in rows:
            row['created_at_ms'] = now - rows[-1]['sequence'] + row['sequence']
        Path(str(prefix) + '.trace.jsonl').write_text(''.join(json.dumps(row, ensure_ascii=False) + '\n' for row in rows), encoding='utf8')
    elif name == 'set_with_spheres':
        case = json.loads((FIXTURES / 'spheres_refresh_20261027.json').read_text(encoding='utf8'))
        question = {**case['question'], 'state': json.dumps(case['state'], ensure_ascii=False)}
    else:
        case = json.loads((FIXTURES / 'trap_resources_20261027.json').read_text(encoding='utf8'))['cases'][name]
        question = {**case['question'], 'state': json.dumps(case['state'], ensure_ascii=False)}
    Path(str(prefix) + '.q').write_text('\n'.join(lines(question)) + '\n', encoding='utf8')
    if name == 'material':
        os.utime(str(prefix) + '.q', (now / 1000, now / 1000))
    return question


@pytest.mark.parametrize('name,raw,guarded', [
    ('material', '1', '2'),
    ('duplicate_set_q47', '1', '2'),
    ('set_with_spheres', '3', '4'),
    ('self_chain_q58', '1', '0'),
    ('first_response_q57', '1', '1'),
])
@pytest.mark.parametrize('enabled,tracking', [(True, True), (False, True), (True, False)])
def test_incident_answer_is_written_and_original_is_audited(tmp_path, name, raw, guarded, enabled, tracking):
    prefix = tmp_path / 'incident'
    question = prepare(prefix, name)
    prompts = []

    async def model(prompt):
        prompts.append(prompt)
        return raw

    bridge = BrainBridge(prefix=prefix, generate=model, protect_core_monsters=enabled)
    if tracking:
        bridge._ladys_planner = Planner()
    asyncio.run(bridge._tick())
    expected = guarded if enabled and tracking else raw
    assert Path(str(prefix) + '.a').read_text() == f'id={question["id"]}\nanswer={expected}\n'
    assert len(prompts) == 1
    row = bridge.history()[-1]
    assert row['model_original_answer'] == raw and row['answer'] == expected
    assert row['resource_guard']['changed'] is (expected != raw)
    events = [json.loads(line) for line in Path(str(prefix) + '.decisions.jsonl').read_text(encoding='utf8').splitlines()]
    written = next(row for row in events if row['event'] == 'model_answer_written')
    assert written['model_original_answer'] == raw and written['answer'] == expected
    if name == 'material' and tracking:
        assert '候选2' in prompts[0]


def test_material_receipts_are_rechecked_after_model_returns(tmp_path):
    prefix = tmp_path / 'changed-receipts'
    prepare(prefix, 'material')

    async def model(prompt):
        assert '候选2' in prompt
        # An incomplete concurrent write must invalidate the earlier association.
        with Path(str(prefix) + '.trace.jsonl').open('a', encoding='utf8') as stream:
            stream.write('{"schema":1')
        return '1'

    bridge = BrainBridge(prefix=prefix, generate=model)
    bridge._ladys_planner = Planner()
    asyncio.run(bridge._tick())
    row = bridge.history()[-1]
    assert row['answer'] == row['model_original_answer'] == '1'
    assert not row['resource_guard']['changed']
    assert row['resource_guard']['link_material_guard']['skipped_reason']
