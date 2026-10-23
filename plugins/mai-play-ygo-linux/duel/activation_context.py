"""完整发动窗口与服务端效果描述编号；不凭菜单顺序猜效果。"""
from __future__ import annotations

import sqlite3
from typing import Mapping
from .cards import CardDatabaseError
from .selection_context import integer, candidate_location


def description_text(database, description: int) -> tuple[int, str]:
    """卡片描述是 card_id*16+offset；未知系统提示保留未知。"""
    unsigned = description & 0xFFFFFFFF
    code = unsigned >> 4
    if description == -1 or unsigned < 10000 or database is None:
        return 0, '效果文字未解析'
    try:
        text = database.effect_description(code, description)
    except (CardDatabaseError, sqlite3.Error, AttributeError, ValueError):
        text = None
    return code, text or '效果文字未解析；结合该卡全文与当前窗口判断，不能按菜单次序猜效果'


def menu_descriptions(question: Mapping[str, str], database) -> tuple[dict[str, str], list[int]]:
    labels, codes = {}, []
    for line in str(question.get('option_description', '')).splitlines():
        index, sep, raw = line.partition(';')
        desc = integer(raw)
        if not sep or not index.isdecimal() or desc is None:
            continue
        code, text = description_text(database, desc)
        labels[index] = f'{text}（描述编号 {desc}）'
        if code > 0:
            codes.append(code)
    return labels, codes


def activation_options(question: Mapping[str, str]) -> list[dict]:
    result = []
    for line in str(question.get('option', '')).splitlines():
        parts = line.split(';')
        if len(parts) < 5:
            continue
        extra = dict(part.split('=', 1) for part in parts[5:] if '=' in part)
        code = integer(parts[1], 0)
        result.append({'index':parts[0], 'code':code, 'name':parts[2] if code > 0 else '身份未知',
                       'description':integer(extra.get('desc'), -1),
                       'controller':integer(extra.get('controller')), 'location':integer(extra.get('location')),
                       'sequence':integer(extra.get('sequence')), 'forced':extra.get('forced') == '1'})
    return result


def chain_lines(question: Mapping[str, str], database) -> tuple[list[str], list[int]]:
    values = activation_options(question)
    mandatory = question.get('cancelable') == '0'
    lines = ['你是游戏王对局的出牌决策者。现在决定这个窗口是否发动效果。',
             '本题覆盖全部发动候选，包括单张效果、空连锁、召唤响应、准备/战斗等窗口。',
             '可以接在自己的效果后继续连锁；没有对方威胁不等于应跳过自己的诱发或展开效果。',
             '同一时点有多个诱发效果时，这一问只选接下来加入连锁的一个；其余合法效果由引擎继续询问。先规划全部效果的加入顺序，再选择当前这一个。',
             '加入顺序与结算顺序相反：较高连锁序号先结算。不要为等待另一效果先结算而跳过当前唯一的诱发窗口。',
             '先比较发动的实际收益、代价、后续资源与保留该效果的价值；不要因为可以发动就立即使用。',
             '没有正在处理的对方威胁时，不要自动消耗干扰；自己的展开/苏生仍可以在合适时机主动发动。',
             '空连锁不代表没有威胁。对方宣言攻击或将造成致命伤害时，优先用当前合法效果保命；比较实际可阻止的伤害与发动代价，不要为留资源而直接输掉对局。',
             '这是选择是否发动，尚未支付代价或选择对象。之后必须以服务端给出的合法候选执行。',
             '本次有强制效果，必须选择标记为强制的候选，不能跳过。' if mandatory else '可以回复 0 表示此窗口不发动；这个选择不会交回脚本擅自发动。',
             '【全部可发动效果】']
    ids = []
    for card in values:
        code, text = description_text(database, card['description'])
        # Description IDs can identify effects, but only the explicit candidate is an activation choice.
        lines.append(f'{card["index"]}. {card["name"]} [卡号 {card["code"]}]，{candidate_location(card)}，'
                     f'{"强制" if card["forced"] else "可选"}：{text}（描述编号 {card["description"]}）')
        ids.append(card['code'])
        if code > 0:
            ids.append(code)
    lines.append('只回复一个序号' + ('（必须是强制候选）。' if mandatory else '，或 0 不发动。'))
    return lines, ids
