"""Observed partial D19: explain bounce tradeoffs, preserve legal model choices."""
from pathlib import Path
import json
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from duel.brain_bridge import BrainBridge
from duel.cards import CardDetail
from duel.selection_context import context_lines


FIXTURE=json.loads((Path(__file__).parent/'fixtures/typhon-self-bounce-2026-10-23.json').read_text(encoding='utf-8'))


class FixtureCards:
    available=True
    def name(self,code):return FIXTURE['cards'][str(code)]['name']
    def card_details(self,codes):
        return {code:CardDetail(code,**FIXTURE['cards'][str(code)]) for code in codes if str(code) in FIXTURE['cards']}


def test_observed_bounce_prompt_compares_removal_and_recovery_without_forcing_pick(tmp_path):
    q=FIXTURE['question'];bridge=BrainBridge(prefix=tmp_path/'test',generate=None,card_db=FixtureCards())
    prompt=bridge._build_prompt(q)
    assert '1. 灾厄之星 提·丰（卡号 93039339，我方怪兽区' in prompt
    assert '2. 半龙女仆·龙女管家（卡号 41232647，对方怪兽区' in prompt
    assert '3. 半龙女仆·贴身龙女（卡号 48658295，对方怪兽区' in prompt
    assert '回手选目标' in prompt and '持续压制' in prompt and '回额外卡组' in prompt
    assert '不能把怪兽召唤' in prompt and '双方不能把攻击力3000以上' in prompt
    assert '比较拿到或登场后' not in prompt
    assert '不强制排除合法自选目标' in prompt
    assert all(bridge._normalize_answer('select_card',choice,q)==choice for choice in ('1','2','3'))
    assert bridge._normalize_answer('select_card','4',q) is None


def test_search_summon_and_bounce_have_different_resource_directions():
    texts={hint:'\n'.join(context_lines({**FIXTURE['question'],'hint':hint},FixtureCards())) for hint in ('505','506','509')}
    assert '移除对方场上威胁' in texts['505']
    assert '这是加入手卡' in texts['506'] and '这是特殊召唤' in texts['509']
    assert '移除对方场上威胁' not in texts['506']+texts['509']
