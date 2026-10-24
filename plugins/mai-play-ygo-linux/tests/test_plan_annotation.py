"""Optional plan intent must never change the action sent to WindBot."""
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from duel.brain_bridge import BrainBridge, split_plan_annotation


@pytest.mark.parametrize('raw,body,plan,status', [
    ('1', '1', None, 'absent'),
    ('1,2\nplan=dragonmaid-basic/parlor-sheou', '1,2', 'dragonmaid-basic/parlor-sheou', 'requested'),
    ('1\nplan=dragonmaid-basic/parlor-sheou\nplan=dragonmaid-basic/chamber-sheou', '1', None, 'invalid'),
    ('1\nplan=2', '1', None, 'invalid'),
    ('1\nplan = 2', '1', None, 'invalid'),
    ('1\nPlan: 2', '1', None, 'invalid'),
    ('1\nPLAN： 2', '1', None, 'invalid'),
    ('1\nplan=dragonmaid-basic/parlor-sheou\n2', '1\n2', None, 'invalid'),
    ('plan=dragonmaid-basic/parlor-sheou', '', 'dragonmaid-basic/parlor-sheou', 'requested'),
])
def test_separate_plan_intent(raw, body, plan, status):
    assert split_plan_annotation(raw) == (body, plan, status)


class PlanRecorder:
    def __init__(self):
        self.calls = []

    def record(self, question, answer, status='answered', plan_id=None):
        self.calls.append((answer, status, plan_id))
        return {'requested': plan_id}


def make_bridge(tmp_path):
    async def generate(prompt):
        raise AssertionError('No network in annotation tests')
    bridge = BrainBridge(prefix=tmp_path / 'brain', generate=generate)
    bridge._route_engine = PlanRecorder()
    return bridge


def test_multiselect_metadata_never_enters_wire_answer(tmp_path):
    bridge = make_bridge(tmp_path)
    q = {'id':'1','kind':'select_card','min':'2','max':'2','option':'1;a\n2;b\n3;c'}
    bridge._write_answer(q, '1,2\nplan=dragonmaid-basic/parlor-sheou', prompt='', kind=q['kind'])
    assert (tmp_path / 'brain.a').read_text() == 'id=1\nanswer=1,2\n'
    assert bridge._route_engine.calls == [('1,2', 'answered', 'dragonmaid-basic/parlor-sheou')]
    assert bridge.history()[0]['plan_annotation']['status'] == 'requested'


def test_duplicate_plan_ignored_without_overriding_valid_action(tmp_path):
    bridge = make_bridge(tmp_path)
    q = {'id':'1','kind':'select_card','min':'1','max':'1','option':'1;a\n2;b'}
    bridge._write_answer(q, '1\nplan=2\nplan=3', prompt='', kind=q['kind'])
    assert (tmp_path / 'brain.a').read_text() == 'id=1\nanswer=1\n'
    assert bridge._route_engine.calls == [('1', 'answered', None)]
    assert bridge.history()[0]['plan_annotation']['status'] == 'invalid'


def test_plan_never_rescues_an_invalid_answer(tmp_path):
    bridge = make_bridge(tmp_path)
    q = {'id':'1','kind':'select_card','min':'1','max':'1','option':'1;a\n2;b'}
    bridge._write_answer(q, '99\nplan=dragonmaid-basic/parlor-sheou', prompt='', kind=q['kind'])
    assert not (tmp_path / 'brain.a').exists()
    assert bridge._route_engine.calls == [(None, 'invalid_answer', None)]


@pytest.mark.parametrize('metadata', ['plan = 2', 'Plan: 2', 'PLAN： 2'])
def test_malformed_plan_digits_never_select_extra_cards(tmp_path, metadata):
    bridge = make_bridge(tmp_path)
    q = {'id':'1','kind':'select_card','min':'1','max':'2','option':'1;a\n2;b'}
    bridge._write_answer(q, '1\n' + metadata, prompt='', kind=q['kind'])
    assert (tmp_path / 'brain.a').read_text() == 'id=1\nanswer=1\n'
    assert bridge._route_engine.calls == [('1', 'answered', None)]
