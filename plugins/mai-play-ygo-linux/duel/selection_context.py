"""选卡目的与候选来源；只解释协议中明确提供的值，不猜发动卡或隐藏身份。"""
from __future__ import annotations

from typing import Mapping
from .cards import CardDatabaseError
from .board_state import parse_board_state
from .negation_context import negation_lines, source_matches_current_chain

HINTS = {
    500: '解放', 501: '丢弃手牌', 502: '破坏', 503: '除外', 504: '送去墓地',
    505: '回到手卡', 506: '加入手卡', 507: '放回卡组', 508: '通常召唤',
    509: '特殊召唤', 510: '盖放', 511: '选择融合素材', 512: '选择同调素材',
    513: '选择超量素材', 518: '装备', 519: '取除超量素材', 531: '解放',
    533: '选择连接素材', 549: '选择攻击目标', 550: '选择效果', 551: '选择对象',
    556: '处理效果', 560: '选卡', 568: '选择要处理的卡', 573: '无效',
    574: '应用卡片操作',
}
LOCATIONS = {1: '卡组', 2: '手牌', 4: '怪兽区', 8: '魔陷区', 16: '墓地',
             32: '除外区', 64: '额外卡组', 128: '叠放素材'}


def integer(raw, default=None):
    try:
        return int(raw)
    except (ValueError, TypeError):
        return default


def candidates(question: Mapping[str, str]) -> list[dict]:
    result = []
    for line in str(question.get('option', '')).splitlines()[:255]:
        parts = line.split(';')
        if len(parts) < 3:
            continue
        code = integer(parts[1], 0)
        result.append({'index': integer(parts[0], 0), 'code': code,
                       'name': ' '.join(parts[2].split()) if code > 0 else '身份未知',
                       'controller': integer(parts[5]) if len(parts) > 5 else None,
                       'location': integer(parts[6]) if len(parts) > 6 else None,
                       'sequence': integer(parts[7]) if len(parts) > 7 else None})
    return result


def candidate_location(card: dict) -> str:
    side = {0: '我方', 1: '对方'}.get(card['controller'], '未知控制者的')
    zone = LOCATIONS.get(card['location'], '未知区域')
    return side + zone


def resource_lines(question: Mapping[str, str]) -> list[str]:
    """只统计明确提供的自方已知卡，帮助比较定向送墓的新增收益。"""
    values = candidates(question)
    if purpose(question) != '送去墓地' or not values or not all(card['controller'] == 0 and card['location'] == 1 for card in values):
        return []
    zones = {}
    if 'state' in question:
        try:
            player = parse_board_state(question['state']).data['players'][0]
        except (ValueError, TypeError, KeyError, UnicodeError):
            return ['【送墓前已有的同名资源】实时快照无效，同名数量未知；不能按旧字段推断为0张。']
        for zone, label in [('hand', '我方手牌'), ('grave', '我方墓地')]:
            cards = player['zones'][zone]
            complete = (player['counts'][zone] is not None and len(cards) == player['counts'][zone]
                        and all(card.get('known') and card.get('code', 0) > 0 for card in cards))
            zones[label] = [card['code'] for card in cards] if complete else None
    else:
        for key, label in [('hand', '我方手牌'), ('grave_mine', '我方墓地')]:
            if key not in question:
                continue
            text = str(question[key]).strip()
            if text in ('', '0', '（空）'):
                zones[label] = []
            elif all(';' in line and integer(line.partition(';')[0], 0) > 0 for line in text.splitlines()):
                zones[label] = [integer(line.partition(';')[0], 0) for line in text.splitlines()]
            else:
                # Snapshot compatibility fields contain total counts, not identities.
                zones[label] = None
    if not zones:
        return []
    lines = ['【送墓前已有的同名资源（只统计明确可见区域）】']
    seen = set()
    for card in values:
        if card['code'] <= 0 or card['code'] in seen:
            continue
        seen.add(card['code'])
        counts = '，'.join(f'{label}{codes.count(card["code"])}张' if codes is not None else f'{label}同名数量未知'
                          for label, codes in zones.items())
        lines.append(f'- {card["name"]} [{card["code"]}]：{counts}。')
    lines.append('先判断已有资源能否完成计划，再比较本次送墓新增的墓地作用。已有可用同名卡时，重复送墓必须有额外收益；没有列出的区域与效果使用次数仍未知。')
    return lines


def purpose(question: Mapping[str, str]) -> str:
    hint = integer(question.get('hint'))
    return '解放' if question.get('tribute') == '1' else HINTS.get(hint, '用途未知')


def source(question: Mapping[str, str]) -> dict:
    status = question.get('selection_source_status')
    known = status in {'resolving', 'activating'}
    if status == 'activating':
        known = (integer(question.get('selection_source_card'), 0) > 0
                 and integer(question.get('selection_source_chain_index'), 0) > 0
                 and integer(question.get('selection_source_player')) in {0, 1}
                 and integer(question.get('selection_source_location')) in LOCATIONS)
    return {'status': status if known else 'unknown',
            'card': integer(question.get('selection_source_card'), 0) if known else 0,
            'player': integer(question.get('selection_source_player')) if known else None,
            'location': integer(question.get('selection_source_location')) if known else None,
            'description': integer(question.get('selection_source_description')) if known else None,
            'chain_index': integer(question.get('selection_source_chain_index')) if known else None}


def context_lines(question: Mapping[str, str], database=None) -> list[str]:
    operation = purpose(question)
    values = candidates(question)
    areas = list(dict.fromkeys(candidate_location(card) for card in values))
    lines = ['【本次选卡任务】', f'操作：{operation}；服务端提示编号 {question.get("hint", "未知")}。',
             '候选所在区域：' + ('、'.join(areas) if areas else '未提供') + '。']
    src = source(question)
    if src['card'] > 0:
        try:
            name = database.name(src['card']) if database is not None else None
        except (CardDatabaseError, AttributeError):
            name = None
        unverified = source_matches_current_chain(question, src) is False
        label = ('协议提供的来源字段（未与实时连锁核实）' if unverified else
                 '正在发动的来源（发动手续尚未完成）' if src['status'] == 'activating' else '处理中的来源')
        lines.append(f'{label}：{name or "卡名未知"} [卡号 {src["card"]}]；连锁项 {src["chain_index"]}；发动方 {src["player"]}；效果描述 {src["description"]}。')
        if unverified:
            lines.append('这些来源字段未通过当前快照校验，不能按它们认定哪张卡正在发动或处理效果；不要将其作为确定的当前来源。')
        elif src['status'] == 'activating':
            lines.append('当前处于发动手续阶段，尚未开始处理该连锁项。这里可能是在支付代价或选择对象；提示编号只说明选卡用途，不能据此断言是代价或已执行操作。是否取对象、何时除外/送墓等须按来源卡文判断。')
    else:
        lines.append('本题没有可靠的处理来源；不能把上次询问或最后一次召唤当成本次发动卡。')
    if operation == '送去墓地':
        lines.append('这是送墓，不自动等于丢弃手牌、破坏或支付代价。按来源效果和候选区域判断用途。')
        if values and all(card['controller'] == 0 and card['location'] == 1 for card in values):
            lines.append('这是从我方卡组定向送墓：比较墓地效果、后续回收/苏生和已满足条件的展开路线；不要套用“丢掉多余废牌”的原则。')
            lines.append('选择前先核对实时手牌与墓地：本来就已具备的启动资源，不要当成仍缺少。比较送墓后新增的可用资源，而不是机械重复路线第一步；不要把候选卡当成已在手里。')
        else:
            lines.append('比较送墓后的收益与失去该资源的代价，不按攻击力高低机械选择。')
    elif operation == '丢弃手牌':
        lines.append('比较丢弃代价：优先保留当前展开点，同时考虑被丢卡的墓地收益。')
    elif operation in {'选择融合素材', '选择同调素材', '选择超量素材', '选择连接素材', '解放'}:
        lines.append('比较素材/解放后仍能保留的终场和资源，不能仅按低攻或第一项选择。')
        if operation == '选择连接素材':
            lines.append('连接素材送墓不等于解放，不能据此触发天球之圣刻印的“被解放”效果。比较能否保留仍有效的贴身龙女、耀光龙女和天球；有明确升级或其他实际收益时仍可使用它们，不猜测尚未提供的召唤目标。')
    elif operation == '回到手卡':
        lines.append('这是回手选目标，先区分移除对方场上威胁与回收我方资源；不能当成检索或苏生。')
        lines.append('逐项比较动作后的双方场面：移走对方卡能解除什么威胁，移走我方卡会失去什么战力、保护或持续压制，回收后本回合还能否使用。')
        lines.append('来自额外卡组的怪兽回手时通常回额外卡组，不能算作新增手牌；已适用的本回合限制也不能假设因此消失。按实际卡文核对。')
        lines.append('回收己方怪兽可以用于躲避效果、触发收益或配合后续行动，但必须有当前局面支持的收益，不能只因为它是关键卡或第一项就选自己。不强制排除合法自选目标。')
    elif operation == '加入手卡':
        lines.append('这是加入手卡，比较实际能增加的启动、续航或应对资源，并核对本回合能否使用；不能套用移除敌方场上目标的收益。')
    elif operation == '特殊召唤':
        lines.append('这是特殊召唤，比较登场后可用的效果、素材、攻防和限制；召唤位置与后续行动必须合法，不按卡片名气机械选择。')
    else:
        lines.append('根据来源效果比较目标收益；用途未明确时不要擅自当成丢弃、检索或堆墓。')
    lines.extend(negation_lines(question, src, values))
    return lines
