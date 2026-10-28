"""A visible-scene fusion preference, not a proof of tactical dominance.

The client does not expose a complete fusion-material pool, every lingering
battle restriction, or a complete effect-use ledger. Unknown facts stay unknown;
the narrow House -> Sheou preference records those limits instead of inventing
them. Other fusion targets and material selections remain the model's choice.
"""
from __future__ import annotations

from .board_state import parse_board_state
from .selection_context import integer, source

DARK_END = 62002838
CHANGEOVER = 40110009
SHEOU = 24799107
HOUSES = frozenset({41232647, 41232648})
LOWERS = frozenset({13171876, 13171877, 40398073, 16960120, 32600024, 88453933})
FUSION_SOURCES = {DARK_END: (DARK_END * 16 + 1, 4), CHANGEOVER: (CHANGEOVER * 16, 8)}
# Known examples, not a declaration that every other card is harmless.
MATERIAL_EXTENSIONS = frozenset({39980304, 58199906})
BATTLE_RESPONSES = frozenset({12607053, 36361633})
BATTLE_TEXT = ('不能被战斗破坏', '不会被战斗破坏', '不能成为攻击对象', '不能作为攻击对象',
               '不能进行攻击', '不能攻击', '不能作攻击宣言', '不能进行攻击宣言',
               '战斗伤害变成0', '战斗伤害变为0')


def _observed_flags(state):
    flags = set()
    observed = [(link['player'], link['code']) for link in state['chain']]
    for event in state['events']:
        if event['turn'] != state['turn'] or event['kind'] != 'chain_activated':
            continue
        observed.append((event['player'], event.get('card', {}).get('code')))
    for player, code in observed:
        if (player == 0 and code in MATERIAL_EXTENSIONS | {SHEOU}) or (player == 1 and code in BATTLE_RESPONSES):
            flags.add((player, code))
    return flags


class FusionChoiceMemory:
    """Remember only observed contraindications; missing events prove nothing."""
    def __init__(self):
        self.turn = None
        self.event_seq = None
        self.flags = set()
        self.anomaly = None

    def observe(self, board):
        if board is None:
            return
        state = board.data
        if self.turn is None or state['turn'] > self.turn:
            self.flags.clear()
            self.anomaly = None
        elif state['turn'] < self.turn:
            self.anomaly = 'turn_regressed'
            return
        elif self.event_seq is not None and state['event_seq'] < self.event_seq:
            self.flags.update(_observed_flags(state))
            self.anomaly = 'event_sequence_regressed'
            return
        self.turn, self.event_seq = state['turn'], state['event_seq']
        self.flags.update(_observed_flags(state))

    def evidence(self):
        return {'turn': self.turn, 'event_seq': self.event_seq, 'anomaly': self.anomaly,
                'observed_activations': [{'player': player, 'code': code} for player, code in sorted(self.flags)]}


def _result(original, answer=None, reason='', skipped_reason='', evidence=None):
    answer = str(original) if answer is None else str(answer)
    return {'answer': answer, 'original_answer': str(original), 'changed': answer != str(original),
            'reason': reason, 'skipped_reason': skipped_reason, 'evidence': evidence or {}}


def _options(question):
    rows = []
    indices, identities = set(), set()
    for line in str(question.get('option', '')).splitlines():
        fields = line.split(';')
        if len(fields) != 8:
            return []
        numbers = [integer(fields[i]) for i in (0, 1, 3, 4, 5, 6, 7)]
        if any(value is None for value in numbers):
            return []
        index, code, attack, defense, controller, location, sequence = numbers
        identity = (code, controller, location, sequence)
        if index <= 0 or str(index) != fields[0] or code <= 0 or sequence < 0 or index in indices or identity in identities:
            return []
        indices.add(index); identities.add(identity)
        rows.append({'index': str(index), 'code': code, 'attack': attack, 'defense': defense,
                     'controller': controller, 'location': location, 'sequence': sequence})
    return rows


def _context(question, board):
    if (board is None or question.get('kind') != 'select_card' or question.get('hint') != '509'
            or question.get('min') != '1' or question.get('max') != '1' or question.get('tribute') == '1'):
        return None
    current = parse_board_state(question.get('state', ''))
    if current.data != board.data:
        return None
    state = current.data; src = source(question)
    expected = FUSION_SOURCES.get(src['card'])
    if (not expected or src['status'] != 'resolving' or src['player'] != 0
            or (src['description'], src['location']) != expected
            or len(state['chain']) != state['chain_depth']
            or not 1 <= src['chain_index'] <= len(state['chain'])
            or state['solving_chain_index'] != src['chain_index']):
        return None
    link = state['chain'][src['chain_index'] - 1]
    if any(link[key] != src[key2] for key, key2 in
           [('code', 'card'), ('player', 'player'), ('location', 'location'), ('description', 'description')]):
        return None
    rows = _options(question)
    if not rows or any(row['controller'] != 0 or row['location'] != 64 for row in rows):
        return None
    sheou = [row for row in rows if row['code'] == SHEOU]
    houses = [row for row in rows if row['code'] in HOUSES]
    return (state, src, link, rows, sheou, houses) if sheou and houses else None


def _complete(state, side, zone, *, known=True):
    player = state['players'][side]; cards = player['zones'][zone]
    if (player['counts'][zone] != len(cards) or len({card['sequence'] for card in cards}) != len(cards)
            or any(card['controller'] != side or known and (not card['known'] or card['code'] <= 0)
                   for card in cards)):
        return None
    return cards


def _events_cover_turn(state):
    starts = [event['seq'] for event in state['events'] if event['kind'] == 'new_turn' and event['turn'] == state['turn']]
    if not starts:
        return False
    start = max(starts)
    return [event['seq'] for event in state['events'] if event['seq'] >= start] == list(range(start, state['event_seq'] + 1))


def _preference(question, context, database=None, memory=None):
    state, src, link, rows, sheou, houses = context
    uncertainty = {'tactical_optimality_proven': False, 'normal_material_pool_verified': False,
                   'attack_permission_verified': False, 'effect_history_complete': False,
                   'event_window_covers_turn': _events_cover_turn(state),
                   'preference_kind': 'visible_scene_strategy', 'source_card': src['card']}
    observed = _observed_flags(state)
    if memory is not None:
        remembered = memory.evidence()
        if remembered.get('anomaly'):
            uncertainty['observed_effect_memory'] = remembered
            return None, 'observed_effect_memory_regressed', uncertainty
        if remembered['turn'] != state['turn'] or remembered['event_seq'] != state['event_seq']:
            return None, 'observed_effect_memory_not_current', uncertainty
        observed.update((item['player'], item['code']) for item in remembered['observed_activations'])
    uncertainty['observed_contraindications'] = [{'player': player, 'code': code} for player, code in sorted(observed)]
    if src['card'] != DARK_END or state['turn_player'] != 0 or state['phase'] != 4 or state['chain_depth'] != 1:
        return None, 'outside_narrow_dark_end_main1_preference', uncertainty
    own = {zone: _complete(state, 0, zone) for zone in ('hand', 'monster', 'spell', 'grave', 'banished')}
    opposing = _complete(state, 1, 'monster')
    enemy_spells = _complete(state, 1, 'spell', known=False)
    if any(cards is None for cards in own.values()) or opposing is None or enemy_spells is None:
        return None, 'visible_resources_incomplete', uncertainty
    if any(card.get('owner') != 0 for cards in own.values() for card in cards):
        return None, 'borrowed_or_unknown_own_resources', uncertainty
    materials = own['hand'] + own['monster']
    dark = [card for card in own['monster'] if card['code'] == DARK_END and card['sequence'] == link['sequence']]
    lower = [card for card in materials if card['code'] in LOWERS]
    if len(materials) != 2 or len(dark) != 1 or len(lower) != 1:
        return None, 'other_resources_or_existing_finish_board', uncertainty
    if (dark[0].get('level') != 8 or dark[0].get('race') != 8192
            or not 1 <= (lower[0].get('level') or 0) <= 4 or lower[0].get('race') != 8192
            or any(card.get('rank') not in (None, 0) or card.get('link') not in (None, 0) or card.get('disabled') is not False
                   for card in materials)
            or any(card['position'] not in (1, 4) for card in own['monster'])):
        return None, 'material_identity_stats_or_effect_state_unknown', uncertainty
    if any(card['position'] & 5 for card in own['spell'] + enemy_spells):
        return None, 'active_spell_trap_interaction', uncertainty
    if any(card['code'] in MATERIAL_EXTENSIONS for cards in own.values() for card in cards):
        return None, 'visible_extra_material_resource', uncertainty
    if (0, SHEOU) in observed:
        return None, 'observed_sheou_activation_this_turn', uncertainty
    if any((0, code) in observed for code in MATERIAL_EXTENSIONS):
        return None, 'observed_extra_material_effect', uncertainty
    if any((1, code) in observed for code in BATTLE_RESPONSES):
        return None, 'observed_battle_restriction_or_protection', uncertainty
    if any(row['attack'] != 3500 for row in sheou) or any(row['attack'] != 3000 for row in houses):
        return None, 'fusion_candidate_attack_values_changed', uncertainty
    threats = [card for card in opposing if card['position'] == 1 and type(card.get('attack')) is int
               and 3000 <= card['attack'] < 3500]
    if not threats:
        return None, 'no_visible_3000_to_3500_battle_threshold', uncertainty
    if database is not None:
        try:
            details = database.card_details(list({card['code'] for card in opposing}))
        except Exception:
            return None, 'opposing_battle_text_unavailable', uncertainty
        if any(card['code'] not in details for card in opposing):
            return None, 'opposing_battle_text_unavailable', uncertainty
        if any(any(text in details[card['code']].effect for text in BATTLE_TEXT) for card in opposing):
            return None, 'known_battle_protection_or_restriction_text', uncertainty
    # Same-name copies remain distinct options. Use a current, stable legal ID.
    target = min(sheou, key=lambda row: int(row['index']))
    evidence = {**uncertainty, 'selected_sheou': target,
                'visible_materials': [{key: card[key] for key in ('code', 'controller', 'zone', 'sequence')} for card in materials],
                'house_remains_in_extra_candidates': [row['index'] for row in houses],
                'visible_attack_thresholds': [{'code': card['code'], 'sequence': card['sequence'], 'attack': card['attack']} for card in threats],
                'unknown_opponent_backrow_count': sum(not card['known'] for card in enemy_spells),
                'battle_text_checked': database is not None}
    return target['index'], '', evidence


def guard_fusion_choice_answer(question, board, answer, *, enabled=True, database=None, memory=None):
    """Apply the enabled visible-scene preference; never claim missing facts."""
    original = str(answer)
    if not enabled:
        return _result(original, skipped_reason='disabled')
    try:
        context = _context(question, board)
        if context is None:
            return _result(original, skipped_reason='not_verified_fusion_target_menu')
        selected = [row for row in context[3] if row['index'] == original]
        if len(selected) != 1 or selected[0]['code'] not in HOUSES:
            return _result(original, skipped_reason='original_not_house_target')
        target, skipped, evidence = _preference(question, context, database, memory)
        if target is None:
            return _result(original, skipped_reason=skipped, evidence=evidence)
        return _result(original, target, reason='prefer_sheou_over_house_visible_battle_threshold', evidence=evidence)
    except (ValueError, TypeError, KeyError, AttributeError, IndexError):
        return _result(original, skipped_reason='malformed_or_incomplete_fusion_context')


def render_fusion_choice_advice(question, board, database=None, *, memory=None):
    try:
        context = _context(question, board)
        if context is None:
            return ''
        state, src, link, rows, sheou, houses = context
        target, skipped, evidence = _preference(question, context, database, memory)
        lines = ['【本次融合目标比较：耀光与管家】',
                 '这是选择要融合召唤的目标（509），不是选择素材（511）；后续素材仍逐题按引擎候选核对。',
                 '耀光当前候选：' + '、'.join(row['index'] for row in sheou) + '；管家当前候选：' + '、'.join(row['index'] for row in houses) + '。',
                 '两者都合法不代表收益相同。普通起场且缺少即时管家联动时，优先比较耀光的3500打点、准备阶段续航和条件满足时的无效；空场也应先考虑建立阻抗，而非机械选管家。',
                 '管家需要其他龙族回手等实际联动来兑现破坏，准备阶段还需核对自己本家目标及相邻等级的手墓资源。若融合后只剩自身，不能把刚消耗的小龙当成仍在场配合。',
                 '耀光不是被解就自动换管家；其无效效果须满足卡文和处理条件，回退管家也必须实际留在额外。当前管家候选证明此刻有对应资源，但不保证之后仍在或效果必定成功。',
                 '未知本回合效果次数不能当作未用；可见素材不等于完整可用素材池，额外素材效果、攻击限制、已存在的耀光/贴身和明确管家解场收益都要重新比较。狂怒龙等其他合法目标仍可按其具体收益选择。']
        if target is not None:
            lines.append('本题的保守策略偏好是序号' + target + '耀光：可见手场资源仅暗龙与一只下级，缺少其他联动身体；当前有3000至不足3500的攻击表示怪兽，耀光卡面打点高于管家，值得优先比较。')
            lines.append('这项偏好不是最优性证明：未确认完整素材池、全部攻击限制或完整效果使用历史；不能据此声称一定能攻击、一定能无效或只存在一种素材方案。')
        else:
            lines.append('本题不执行上述狭窄偏好，只保留目标比较建议；原因：' + skipped + '。')
        return '\n'.join(lines)
    except (ValueError, TypeError, KeyError, AttributeError, IndexError):
        return ''
