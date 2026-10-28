"""Local card-table projection. Hidden identities never reach the browser."""
from __future__ import annotations

from ..duel.board_state import parse_board_state
from ..duel.cards import decode_attribute, decode_race
from ..duel.selection_context import LOCATIONS, candidates, integer

ZONES = ('hand', 'monster', 'spell', 'grave', 'banished', 'extra_faceup')
PHASES = {1: '抽卡阶段', 2: '准备阶段', 4: '主要阶段 1', 8: '战斗开始',
          16: '战斗阶段', 32: '伤害步骤', 64: '伤害计算', 128: '战斗结束', 256: '主要阶段 2', 512: '结束阶段'}
POSITIONS = {1: '表侧攻击', 2: '里侧攻击', 4: '表侧守备', 8: '里侧守备'}


def build_board_view(question, card_db=None):
    """Return JSON data only; no image fetching and no interpretation of raw HTML."""
    empty = {'schema': 1, 'available': False, 'reason': '局面不可用；不从旧字段推测卡片身份。',
             'players': [], 'chain': [], 'candidates': [], 'selection': {'kind': '', 'min': 0, 'max': 0, 'single': False}}
    if not isinstance(question, dict):
        return empty
    if question.get('kind') == 'select_turn_order':
        return {**empty, 'reason': '尚未发起手牌；请依据我方构筑判断先后手。',
                'candidates': [{'answer': '1', 'label': '先攻', 'card': None}, {'answer': '2', 'label': '后攻', 'card': None}],
                'selection': {'kind': 'select_turn_order', 'min': 1, 'max': 1, 'single': True}}
    try:
        board = parse_board_state(question.get('state', ''))
    except (ValueError, TypeError, KeyError, AttributeError, UnicodeError):
        return empty
    state = board.data
    q = board.question(question)
    code_set = {c['code'] for player in state['players'] for zone in ZONES
                for c in player['zones'][zone] if c['known']}
    code_set.update(link['code'] for link in state['chain'] if link['code'] > 0)
    menu = candidates(q) if q.get('kind') == 'select_card' else []
    safe_menu = []
    locations = {2: 'hand', 4: 'monster', 8: 'spell', 16: 'grave', 32: 'banished', 64: 'extra_faceup'}
    for option in menu:
        visible = option['controller'] == 0 and option['code'] > 0
        if option['controller'] == 1:
            zone = locations.get(option['location'])
            visible = any(c['known'] and c['code'] == option['code'] and c['sequence'] == option['sequence']
                          for c in state['players'][1]['zones'].get(zone, []))
        if visible:
            code_set.add(option['code'])
        safe_menu.append({**option, 'known': visible, 'code': option['code'] if visible else 0,
                          'name': option['name'] if visible else '未知卡'})
    try:
        details = card_db.card_details(sorted(code_set)) if card_db is not None else {}
    except Exception:
        details = {}

    def card_view(card, key):
        known = card.get('known') is True and card.get('code', 0) > 0
        code = card['code'] if known else 0
        detail = details.get(code) if known else None
        result = {'key': key, 'known': known, 'code': code, 'name': '未知卡',
                  'position': POSITIONS.get(card.get('position'), ''), 'effect': '',
                  'attack': None, 'defense': None, 'level': None, 'attribute': '', 'race': '', 'type': '', 'stats': ''}
        if card.get('zone') in ('spell', 'banished'):
            result['position'] = '表侧' if card.get('position', 0) & 5 else ('盖放' if card['zone'] == 'spell' else '里侧')
        if known:
            result.update(name=str(getattr(detail, 'name', '') or card.get('name') or f'卡片 {code}')[:160],
                          effect=str(getattr(detail, 'effect', '') or '本地卡库暂缺这张卡的卡文。')[:8000],
                          attack=card.get('attack'), defense=card.get('defense'), level=card.get('level'),
                          attribute=decode_attribute(card.get('attribute')), race=decode_race(card.get('race')),
                          type=str(getattr(detail, 'type_text', '')), stats=str(getattr(detail, 'stats', '')))
        return result

    players = []
    for player in state['players']:
        side = player['side']
        zones = {zone: [card_view(c, f'{side}:{zone}:{c["sequence"]}') for c in player['zones'][zone]] for zone in ZONES}
        players.append({'side': side, 'label': '我方' if side == 0 else '对方', 'lp': player['lp'],
                        'counts': dict(player['counts']), 'zones': zones})
    choices = []
    for option in safe_menu:
        view = card_view(option, 'candidate:' + str(option['index']))
        choices.append({'answer': str(option['index']), 'label': view['name'], 'card': view,
                        'location': LOCATIONS.get(option['location'], '未知区域'), 'controller': option['controller']})
    if not menu:
        for line in str(q.get('option', '')).splitlines()[:255]:
            index, sep, label = line.partition(';')
            if sep and index.isdecimal():
                choices.append({'answer': index, 'label': label[:300], 'card': None})
    lower, upper = integer(q.get('min'), 1), integer(q.get('max'), 1)
    return {'schema': 1, 'available': True, 'reason': '', 'turn': state['turn'],
            'turn_player': state['turn_player'], 'phase': PHASES.get(state['phase'], '未知阶段'),
            'players': players, 'chain': [{**card_view({'code': c['code'], 'known': c['code'] > 0}, f'chain:{i}'),
                                          'player': c['player']} for i, c in enumerate(state['chain'], 1)],
            'candidates': choices, 'selection': {'kind': q.get('kind', ''), 'min': lower, 'max': upper,
                                               'single': lower == upper == 1}}
