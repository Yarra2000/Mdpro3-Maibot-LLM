"""Coaching reaches the actual decision prompt without taking over its answer."""
import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from test_board_state import snapshot
from duel.brain_bridge import BrainBridge


def question(qid='1'):
    return {'id': qid, 'kind': 'select_card', 'min': '1', 'max': '1', 'cancelable': '0',
            'hint': '509', 'selection_source_status': 'resolving', 'selection_source_card': '102',
            'selection_source_player': '0', 'selection_source_location': '4',
            'selection_source_description': '1632', 'selection_source_chain_index': '1',
            'state': json.dumps(snapshot()),
            'option': '1;501;candidate A;3000;2000;0;64;0\n2;502;candidate B;2500;2000;0;64;1'}


def write_question(prefix, value):
    body = '\n'.join(f'{key}={line}' for key, value in value.items() for line in str(value).splitlines())
    Path(str(prefix)+'.q').write_text(body+'\n', encoding='utf-8')


@pytest.mark.asyncio
async def test_coaching_is_in_prompt_and_audit_but_model_can_choose_other(tmp_path):
    prompts=[]
    async def generate(prompt, **kwargs):
        prompts.append(prompt)
        return '2'
    provider=Mock(return_value=(['教学#7：条件成立时考虑当前候选1；条件不符时重新判断。'], [7]))
    prefix=tmp_path/'room'
    bridge=BrainBridge(prefix=prefix, generate=generate, coaching_provider=provider)
    write_question(prefix, question())
    await bridge._tick()
    provider.assert_called_once()
    assert '群友口述纠错' in prompts[0] and '教学#7' in prompts[0] and '未证明最优' in prompts[0]
    assert 'answer=2' in Path(str(prefix)+'.a').read_text()
    assert bridge.history()[0]['coaching_ids']==[7] and bridge.history()[0]['answer']=='2'
    journal=[json.loads(line) for line in Path(str(prefix)+'.decisions.jsonl').read_text(encoding='utf-8').splitlines()]
    assert all(r['coaching_ids']==[7] for r in journal if r['event'] in ('model_question','model_answer_written'))


@pytest.mark.asyncio
async def test_removed_advice_changes_prompt_and_does_not_reuse_cached_answer(tmp_path):
    prompts=[]
    async def generate(prompt, **kwargs):
        prompts.append(prompt)
        return '1' if len(prompts)==1 else '2'
    provider=Mock(side_effect=[(['教学#7：参考选择A'],[7]),([],[])])
    prefix=tmp_path/'room'
    bridge=BrainBridge(prefix=prefix, generate=generate, coaching_provider=provider)
    write_question(prefix, question('1')); await bridge._tick()
    write_question(prefix, question('2')); await bridge._tick()
    assert len(prompts)==2 and '教学#7' not in prompts[1]
    assert bridge.history()[-1]['coaching_ids']==[] and bridge.history()[-1]['answer']=='2'


@pytest.mark.asyncio
@pytest.mark.parametrize('invalid', ['invalid_snapshot','provider_error'])
async def test_coaching_failure_does_not_stop_ordinary_decision(tmp_path, invalid):
    provider=Mock(side_effect=RuntimeError('coaching storage unavailable'))
    async def generate(prompt, **kwargs):
        assert '教学#' not in prompt
        return '2'
    prefix=tmp_path/'room'; q=question()
    if invalid=='invalid_snapshot':q['state']='{}'
    bridge=BrainBridge(prefix=prefix, generate=generate, coaching_provider=provider)
    write_question(prefix,q); await bridge._tick()
    assert bridge.history()[-1]['answer']=='2' and bridge.history()[-1]['coaching_ids']==[]
    if invalid=='invalid_snapshot':provider.assert_not_called()


@pytest.mark.asyncio
async def test_failed_answer_retains_its_coaching_audit_but_next_unsupported_question_does_not(tmp_path):
    async def generate(prompt, **kwargs):return '99'
    prefix=tmp_path/'room'
    bridge=BrainBridge(prefix=prefix, generate=generate, coaching_provider=lambda q:(['教学#4'],[4]))
    write_question(prefix,question('1')); await bridge._tick()
    assert bridge.history()[-1]['status']=='invalid_answer' and bridge.history()[-1]['coaching_ids']==[4]
    write_question(prefix,{'id':'2','kind':'unsupported_test'}); await bridge._tick()
    assert bridge.history()[-1]['status']=='unsupported_kind' and bridge.history()[-1]['coaching_ids']==[]
