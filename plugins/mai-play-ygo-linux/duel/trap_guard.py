"""Explain trap resources and guard two verified Psychic Mirror Force mistakes.

66247040 is an alternate-print alias of 66247039 in the installed card database.
Its effect negates/destroys all opposing face-up cards, not only attackers. These
rules do not generalize to other traps, distinct targets, or arbitrary self chains.
"""
from __future__ import annotations

from .board_state import parse_board_state
from .selection_context import integer
from .spheres_guard import guard_spheres_answer

PSYCHIC_MIRROR_FORCE = frozenset({66247039, 66247040})
ACTIVATION_DESCRIPTIONS = frozenset(code * 16 for code in PSYCHIC_MIRROR_FORCE)
# Verified printed IDs from the incident's public GY. Neither has a GY/banished
# destruction replacement. Unknown cards are not presumed to share that fact.
_NO_OUTSIDE_DESTRUCTION_REPLACEMENT = frozenset({10045474, 97268402, 97268403})
_PHASE_EXITS = {4: ('进入战斗阶段', '结束主要阶段'), 256: ('结束主要阶段',)}


def _result(original, answer=None, reason='', skipped_reason='', evidence=None):
    value = original if answer is None else str(answer)
    return {'answer': value, 'original_answer': original, 'changed': value != original,
            'reason': reason, 'skipped_reason': skipped_reason, 'evidence': evidence or {}}


def _state(question, board):
    if board is None:
        return None
    current = parse_board_state(question.get('state', ''))
    return current.data if current.data == board.data else None


def _zone(state, side, zone, *, known=True):
    player = state['players'][side]
    cards = player['zones'][zone]
    if (player['counts'][zone] != len(cards)
            or len({card['sequence'] for card in cards}) != len(cards)
            or any(card['controller'] != side or known and (not card['known'] or card['code'] <= 0)
                   for card in cards)):
        return None
    return cards


def _owned_trap(card, *, faceup):
    position = card['position']
    return (card['known'] and card['code'] in PSYCHIC_MIRROR_FORCE
            and card['controller'] == 0 and card.get('owner') == 0
            and card['sequence'] in range(5) and card.get('disabled') is False
            and bool(position & (5 if faceup else 10))
            and not position & (10 if faceup else 5))


def _outside_resources_verified(state):
    """Do not spend-proof a wipe while a second wipe may exhaust replacement."""
    for zone in ('grave', 'banished'):
        cards = _zone(state, 1, zone)
        if cards is None or any(card['code'] not in _NO_OUTSIDE_DESTRUCTION_REPLACEMENT
                                or card.get('owner') != 1 or not card['position'] & 5
                                or card['position'] & 10 for card in cards):
            return False
    return True


def _idle_menu(question):
    options, actions = {}, {}
    for line in str(question.get('option', '')).splitlines():
        index, sep, label = line.partition(';')
        if not sep or integer(index, 0) <= 0 or str(integer(index)) != index or index in options:
            return {}, {}
        options[index] = label
    for line in str(question.get('action_card', '')).splitlines():
        fields = line.split(';')
        if (len(fields) != 4 or fields[0] not in options or fields[0] in actions
                or integer(fields[1], 0) <= 0 or integer(fields[3]) is None or not fields[2]):
            return {}, {}
        actions[fields[0]] = {'code': int(fields[1]), 'operation': fields[2], 'description': int(fields[3])}
    return options, actions


def _activation_menu(question):
    result = {}
    for line in str(question.get('option', '')).splitlines():
        fields = line.split(';')
        if len(fields) < 10:
            return {}
        index = fields[0]
        if integer(index, 0) <= 0 or str(integer(index)) != index or index in result or integer(fields[1], 0) <= 0:
            return {}
        extra = {}
        for field in fields[5:]:
            key, sep, value = field.partition('=')
            if not sep or key in extra:
                return {}
            extra[key] = value
        if not {'desc', 'controller', 'location', 'sequence', 'forced'} <= extra.keys():
            return {}
        if any(integer(extra[key]) is None for key in ('desc', 'controller', 'location', 'sequence')) or extra['forced'] not in {'0', '1'}:
            return {}
        result[index] = {'code': int(fields[1]), 'description': int(extra['desc']),
                         'controller': int(extra['controller']), 'location': int(extra['location']),
                         'sequence': int(extra['sequence']), 'forced': extra['forced'] == '1'}
    return result


def _set_evidence(question, state, original):
    options, actions = _idle_menu(question)
    selected = actions.get(original)
    if not selected or selected['operation'] != 'SetSpell' or selected['code'] not in PSYCHIC_MIRROR_FORCE or selected['description'] != 0:
        return None, 'not_supported_trap_set'
    if state['turn_player'] != 0 or state['phase'] not in _PHASE_EXITS or state['chain_depth'] or state['chain'] or state['solving_chain_index']:
        return None, 'not_idle_self_main_phase'
    hand, spells = _zone(state, 0, 'hand'), _zone(state, 0, 'spell')
    if hand is None or spells is None or not all(card['sequence'] in range(8) for card in spells):
        return None, 'own_resources_incomplete'
    # Hand-limit/empty-hand tactics are outside this narrowly justified fallback.
    if not 2 <= len(hand) <= 6:
        return None, 'hand_limit_or_empty_hand_benefit_unknown'
    matching_hand = [card for card in hand if card['code'] == selected['code'] and card.get('owner') == 0]
    existing = [card for card in spells if _owned_trap(card, faceup=False)]
    if len(matching_hand) != 1 or not existing:
        return None, 'usable_existing_copy_not_verified'
    opposing = [_zone(state, 1, zone, known=False) for zone in ('monster', 'spell')]
    if any(cards is None for cards in opposing):
        return None, 'opposing_faceup_count_unknown'
    if sum(bool(card['position'] & 5) for cards in opposing for card in cards) >= 5:
        return None, 'new_set_copy_can_activate_this_turn'
    if not _outside_resources_verified(state):
        return None, 'outside_destruction_replacement_unverified'
    phase_labels = _PHASE_EXITS[state['phase']]
    # Do not skip ordinary development to avoid one set. The one exception below
    # reuses the already verified fresh Spheres+Chamber preservation fallback.
    other_actions = []
    for index, label in options.items():
        action = actions.get(index)
        if action:
            if not (action['operation'] == 'SetSpell' and action['description'] == 0
                    and action['code'] in PSYCHIC_MIRROR_FORCE):
                other_actions.append((index, action))
        elif label not in phase_labels:
            return None, 'unknown_idle_alternative'
    preservation = {}
    if other_actions:
        if (len(other_actions) != 2 or {row['code'] for _, row in other_actions} != {24361622, 29301450}
                or any(row['operation'] != 'SpSummon' or row['description'] != 0 for _, row in other_actions)):
            return None, 'other_development_or_resource_benefit_available'
        spheres_index = next(index for index, row in other_actions if row['code'] == 24361622)
        verified = guard_spheres_answer(question, parse_board_state(question['state']), spheres_index)
        if (not verified['changed'] or verified['reason'] != 'avoid_fresh_spheres_chamber_same_name_refresh'
                or verified['evidence'].get('replacement_kind') != 'phase_exit'
                or options.get(verified['answer']) not in phase_labels):
            return None, 'fresh_spheres_preservation_not_verified'
        preservation = {'mode': 'verified_spheres_preservation', 'optional_upgrade_code': 29301450,
                        'tactical_optimality_proven': False, 'spheres_verification': verified['evidence']}
    for label in phase_labels:
        choices = [index for index, value in options.items() if value == label and index not in actions]
        if len(choices) == 1:
            return {'replacement_index': choices[0], 'existing_sequences': [card['sequence'] for card in existing],
                    'hand_count': len(hand), 'card_code': selected['code'], 'replacement_kind': 'phase_exit',
                    **preservation}, ''
    return None, 'no_verified_phase_exit'


def _chain_evidence(question, state, original):
    menu = _activation_menu(question)
    selected = menu.get(original)
    if not selected or selected['code'] not in PSYCHIC_MIRROR_FORCE:
        return None, 'not_supported_trap_activation'
    if question.get('cancelable') != '1' or any(row['forced'] for row in menu.values()):
        return None, 'cancel_not_verified_legal'
    if (selected['controller'] != 0 or selected['location'] != 8 or selected['sequence'] not in range(5)
            or selected['description'] not in ACTIVATION_DESCRIPTIONS):
        return None, 'activation_source_or_effect_unverified'
    if (state['turn_player'] != 1 or state['phase'] not in {8, 16}
            or state['chain_depth'] != 1 or len(state['chain']) != 1 or state['solving_chain_index'] != 0):
        return None, 'not_single_pending_attack_response'
    first = state['chain'][0]
    if (first['player'] != 0 or first['code'] not in PSYCHIC_MIRROR_FORCE or first['location'] != 8
            or first['description'] != selected['description'] or first['sequence'] == selected['sequence']):
        return None, 'pending_source_or_effect_mismatch'
    spells = _zone(state, 0, 'spell')
    if spells is None:
        return None, 'own_backrow_incomplete'
    first_cards = [card for card in spells if card['code'] == first['code'] and card['sequence'] == first['sequence']]
    second_cards = [card for card in spells if card['code'] == selected['code'] and card['sequence'] == selected['sequence']]
    if (len(first_cards) != 1 or not _owned_trap(first_cards[0], faceup=True)
            or len(second_cards) != 1 or not _owned_trap(second_cards[0], faceup=False)):
        return None, 'first_or_second_copy_state_unverified'
    attacks = [event for event in state['events'] if event['kind'] == 'attack'
               and event['player'] == 1 and event['turn'] == state['turn'] and event['phase'] == state['phase']]
    if not attacks:
        return None, 'current_attack_not_observed'
    attack = attacks[-1]
    tail = [event for event in state['events'] if event['seq'] >= attack['seq']]
    if (len(tail) != 3 or [event['kind'] for event in tail] != ['attack', 'position_change', 'chain_activated']
            or tail[-1]['seq'] != state['event_seq']
            or any(right['seq'] != left['seq'] + 1 for left, right in zip(tail, tail[1:]))
            or any(event['turn'] != state['turn'] or event['phase'] != state['phase'] for event in tail)):
        return None, 'attack_window_has_intervening_or_unknown_events'
    for event in tail[1:]:
        card = event.get('card', {})
        if (event['player'] != 0 or card.get('zone') != 'spell'
                or (card.get('code'), card.get('controller'), card.get('sequence')) != (first['code'], 0, first['sequence'])
                or not _owned_trap(card, faceup=True)):
            return None, 'activation_event_source_mismatch'
    attacker = attack.get('card', {})
    opponents = _zone(state, 1, 'monster')
    if opponents is None or not attacker.get('known') or attacker.get('zone') != 'monster':
        return None, 'attacker_identity_unverified'
    match = [card for card in opponents if (card['code'], card['controller'], card['sequence']) ==
             (attacker.get('code'), 1, attacker.get('sequence')) and card['position'] & 5]
    if len(match) != 1:
        return None, 'attacker_moved_or_not_visible'
    if not _outside_resources_verified(state):
        return None, 'outside_destruction_replacement_unverified'
    return {'first_chain_index': 1, 'first_code': first['code'], 'first_sequence': first['sequence'],
            'second_code': selected['code'], 'second_sequence': selected['sequence'],
            'description': selected['description'], 'attack_event_seq': attack['seq'],
            'activation_event_seq': tail[-1]['seq'], 'replacement_kind': 'decline_optional_duplicate',
            'outside_resources_checked': ['grave', 'banished']}, ''


def guard_trap_answer(question, board, answer, *, enabled=True):
    """Only replace a proved duplicate with a currently legal non-spending action."""
    original = str(answer)
    if not enabled:
        return _result(original, skipped_reason='disabled')
    try:
        state = _state(question, board)
        if state is None:
            return _result(original, skipped_reason='question_board_unavailable_or_mismatch')
        if question.get('kind') == 'idle_action':
            evidence, skipped = _set_evidence(question, state, original)
            if evidence:
                return _result(original, evidence['replacement_index'], 'preserve_redundant_psychic_mirror_set', evidence=evidence)
        elif question.get('kind') == 'chain_action':
            evidence, skipped = _chain_evidence(question, state, original)
            if evidence:
                return _result(original, '0', 'avoid_duplicate_pending_psychic_mirror', evidence=evidence)
        else:
            skipped = 'not_guarded_trap_question'
        return _result(original, skipped_reason=skipped)
    except (ValueError, TypeError, KeyError, AttributeError, IndexError):
        return _result(original, skipped_reason='malformed_or_incomplete_guard_input')


def render_trap_advice(question, board):
    """Card-specific guidance; uncertainty never becomes a blanket self-chain ban."""
    try:
        state = _state(question, board)
        if state is None:
            return ''
        if question.get('kind') == 'idle_action':
            _, menu = _idle_menu(question)
            selected = [index for index, row in menu.items() if row['operation'] == 'SetSpell' and row['code'] in PSYCHIC_MIRROR_FORCE]
            existing = [card for card in state['players'][0]['zones']['spell'] if _owned_trap(card, faceup=False)]
            if not selected or not existing:
                return ''
            detail = ('后场已有同名盖卡；候选 ' + '、'.join(selected) + ' 是再盖另一张。'
                      '先保留手牌与后场空间，重复盖放必须有新增收益。核对手牌上限、空手/丢弃代价、回手或其他效果收益，以及两张本回合可发动性是否不同；对方存在墓地代破等资源时，准备第二次清场可能有收益。不要因此跳过仍可进行的召唤或展开。')
            evidence, _ = _set_evidence(question, state, selected[0])
            if evidence and evidence.get('mode') == 'verified_spheres_preservation':
                detail += ('本题另有经验证的保天球与寝室资源分支，可用当前阶段出口保留第二张陷阱；'
                           '这可能放弃本次S:P升级，不表示该分支已被证明是战术最优。')
        elif question.get('kind') == 'chain_action':
            menu = _activation_menu(question)
            if not any(row['code'] in PSYCHIC_MIRROR_FORCE for row in menu.values()):
                return ''
            pending = [item for item in state['chain'] if item['player'] == 0 and item['code'] in PSYCHIC_MIRROR_FORCE]
            if not pending:
                return ''
            detail = ('当前可见连锁已有我方同名效果。若第一张仍有效、正在覆盖同次攻击/同一批表侧卡，'
                      '不要仅因还能发动就自连锁第二张；后开先结算，通常只把两张花在同一件事上。'
                      '第一张已被无效、对方追加响应、不同攻击或新出现的独立收益须重新判断；'
                      '例如对方墓地复活之福音能代替龙族破坏，后开的一张可先消耗代破，前一张再清场；第一张未无效不等于第二张没有收益。'
                      '未识别的墓地/除外资源不按无代破处理。连锁/来源不明时不机械跳过，强制效果或不可取消时按合法选项作答。')
        else:
            return ''
        return '\n'.join(['【神圣心灵防护罩的重复资源检查】', detail,
                          '本卡无效并破坏对方全部表侧表示卡，含魔法/陷阱，不只是攻击怪兽。先无效场上效果不保证消除墓地代破或一切抗性，需结合公开卡文。对方表侧卡达5张以上时，本卡发动和效果不会被无效，且盖放当回合也可发动；发动后直到下个回合结束自己怪兽不能直接攻击。'])
    except (ValueError, TypeError, KeyError, AttributeError, IndexError):
        return ''
