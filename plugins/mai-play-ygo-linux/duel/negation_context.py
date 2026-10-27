"""Relate negation targets to visible chain entries without choosing for the model.

These are coordinate associations, not persistent card-instance identities. An
engine-provided legal target is not proof that a particular negation will work.
"""
from __future__ import annotations

from typing import Mapping, Sequence

from .board_state import ZONE_LOCATIONS, clean, parse_board_state


# Only known, single-purpose field-monster negation sources enable a generic
# "select target" hint. Never infer the source from a translated card name.
FIELD_NEGATION_SOURCES = frozenset({97268402, 97268403, 10045474})
_LOCATION_NAMES = {1: "卡组", 2: "手牌", 4: "怪兽区", 8: "魔陷区", 16: "墓地", 32: "除外区", 64: "额外卡组", 128: "叠放素材"}


def _identity(card: Mapping, *, chain: bool = False) -> tuple:
    return (card.get("code"), card.get("player" if chain else "controller"),
            card.get("location"), card.get("sequence"))


def _source_bound(source: Mapping, state: Mapping) -> bool:
    index = source.get("chain_index")
    if type(index) is not int or not 1 <= index <= len(state["chain"]):
        return False
    item = state["chain"][index - 1]
    if (source.get("card"), source.get("player"), source.get("location"), source.get("description")) != (
            item["code"], item["player"], item["location"], item["description"]):
        return False
    if source.get("status") == "activating":
        return state["solving_chain_index"] == 0 and index == len(state["chain"])
    return source.get("status") == "resolving" and index == state["solving_chain_index"]


def source_matches_current_chain(question: Mapping[str, str], source: Mapping) -> bool | None:
    """Validate an explicit negation source; None retains legacy presentation."""
    if str(question.get("hint", "")) not in {"573", "551"}:
        return None
    try:
        state = parse_board_state(question.get("state", "")).data
    except (ValueError, TypeError, KeyError, UnicodeError):
        return None
    return len(state["chain"]) == state["chain_depth"] and _source_bound(source, state)


def _current_card(state: Mapping, candidate: Mapping) -> dict | None:
    side = candidate.get("controller")
    if side not in (0, 1):
        return None
    matching = []
    for zone, cards in state["players"][side]["zones"].items():
        if ZONE_LOCATIONS[zone] != candidate.get("location"):
            continue
        matching.extend(card for card in cards if card.get("known") and
                        (card["code"], card["controller"], card["sequence"]) ==
                        (candidate.get("code"), side, candidate.get("sequence")))
    return matching[0] if len(matching) == 1 else None


def _moved_after_activation(state: Mapping, item: Mapping) -> bool:
    """Only departures after an activation in the current chain invalidate it.

    A same-name card can leave and return between chains. Never carry that old
    instance's departure past the last recorded chain end. Within one chain,
    however, multiple matching activations cannot distinguish the old and new
    entities, so retain the earliest match and treat a later move conservatively.
    """
    boundary = max((event["seq"] for event in state["events"]
                    if event["kind"] == "chain_end"), default=-1)
    start = None
    for event in state["events"]:
        card = event.get("card", {})
        if event["seq"] > boundary and event["kind"] == "chain_activated" and event["turn"] == state["turn"] and card.get("known") and (
                card.get("code"), card.get("controller"), ZONE_LOCATIONS.get(card.get("zone")), card.get("sequence")) == _identity(item, chain=True):
            start = event["seq"] if start is None else min(start, event["seq"])
    if start is None:
        return False
    for event in state["events"]:
        if event["seq"] <= start or event["kind"] != "move":
            continue
        if event.get("from_player") != item["player"] or ZONE_LOCATIONS.get(event.get("from_zone")) != item["location"]:
            continue
        card = event.get("card", {})
        if not card.get("known") or card.get("code") == item["code"]:
            return True
    return False


def negation_lines(question: Mapping[str, str], source: Mapping, candidates: Sequence[Mapping]) -> list[str]:
    """Return factual CL-to-option links for an explicit negation selection.

    ``source`` and ``candidates`` are parsed by selection_context. No answer is
    changed, no candidate is removed, and legacy chain strings are not used to
    invent missing positions or the current effect source.
    """
    hint = str(question.get("hint", ""))
    if question.get("kind") != "select_card" or question.get("tribute") == "1" or hint not in {"573", "551"}:
        return []
    try:
        state = parse_board_state(question.get("state", "")).data
    except (ValueError, TypeError, KeyError, UnicodeError):
        if hint == "551":
            return []
        return ["【无效目标与当前连锁】", "实时快照缺失或无效，无法可靠对应连锁项与候选；不能凭旧连锁文字、卡名或候选顺序猜目标。"]
    complete_chain = len(state["chain"]) == state["chain_depth"]
    bound = complete_chain and source.get("player") == 0 and _source_bound(source, state)
    field_negation = bound and source.get("card") in FIELD_NEGATION_SOURCES
    if hint == "551" and not field_negation:
        return []
    lines = ["【无效目标与当前连锁】",
             "先明确本次无效要阻止哪一项效果；若正在应对对方的发动，优先比较能阻止该项的合法目标。不要只因另一只怪攻击力高、名气大或排在第一项，就让正在处理的效果继续通过。",
             "合法可选不等于无效一定生效：仍须按来源卡文核对无效范围、目标当前状态与抗性。已无效、存在有效抗性、发动区域不适用或无法可靠对应时，不能机械选择发动怪；可以有明确局面收益地选择预防性无效。"]
    if not complete_chain:
        lines.append("连锁快照不完整，不能确定 CL 编号或把现存列表的最后一项当作本次来源；不生成目标对应关系。")
        return lines
    if bound:
        limit = source["chain_index"] - 1
        lines.append(f"本次无效来源：我方 CL{source['chain_index']}，卡号 {source['card']}；只比较它之前尚待处理的对方连锁项，不把我方本次无效自身当作要阻止的效果。")
    else:
        limit = state["solving_chain_index"] or len(state["chain"])
        lines.append("本题来源未与实时连锁可靠绑定。下面仅展示当前候选与可见连锁的字段关联，不断言本次无效是在响应其中某项，也不推断具体无效卡。")
    pending = [(i, item) for i, item in enumerate(state["chain"], 1) if i <= limit and item["player"] == 1]
    if not pending:
        lines.append("未见可对应的待处理对方连锁项；这不等于不能选目标。可按当前场面比较预防性无效，不要凭已结算历史或最近一次召唤虚构响应对象。")
        return lines
    exact_count = 0
    for index, item in reversed(pending):
        label = f"- CL{index}：对方卡号 {item['code']}，发动于{_LOCATION_NAMES.get(item['location'], '未知区域')}，位置{item['sequence']}，效果描述 {item['description']}"
        if item["code"] <= 0 or item["sequence"] < 0:
            lines.append(label + "；身份或位置不足，不能对应具体候选。")
            continue
        if field_negation and item["location"] != 4:
            lines.append(label + "；不是怪兽区发动，不能把当前场上的同名怪视为这一发动实体，也不能据此认定场上无效会阻止这项。")
            continue
        matches = [card for card in candidates if type(card.get("index")) is int and card["index"] > 0
                   and _identity(card) == _identity(item, chain=True)]
        if len(matches) != 1:
            suffix = "多个候选具有相同字段，关联不唯一" if matches else "未找到卡号、控制者、区域、位置全部一致的合法候选"
            same_code = [str(card.get("index")) for card in candidates if card.get("code") == item["code"]]
            lines.append(label + "；" + suffix + ("；同卡号候选 " + "、".join(same_code) + " 也不能按名称强行对应" if same_code else "") + "。")
            continue
        candidate = matches[0]
        current = _current_card(state, candidate)
        association = label + f" → 候选 {candidate['index']}：{clean(candidate.get('name', '未知卡'))}"
        if _moved_after_activation(state, item):
            lines.append(association + "；但发动后记录到相关区域的离场/移动，不能确认仍是同一发动实体，不据此认定能阻止该项。")
        elif current is None or not current["position"] & 5:
            lines.append(association + "；仅候选字段相符，当前可见局面未确认该卡仍在原处表侧存在或身份唯一；无效状态未知。")
        elif current["disabled"] is True:
            lines.append(association + "；当前已处于无效状态，不能自动把再次无效算作新增阻断收益。")
        elif current["disabled"] is None:
            lines.append(association + "；当前无效状态未知，不能当作尚未无效。")
        else:
            exact_count += 1
            lines.append(association + "；当前在相同位置表侧可见，尚未显示无效。若本次意图阻止该项，应优先比较这个候选；是否真的能无效仍需核对来源效果与抗性。")
    lines.append("关联依据是当前协议提供的卡号、控制者、区域和位置，不能证明未记录的离场重置或推断隐藏卡；不同位置的同名卡不能互相替代。")
    if not exact_count:
        lines.append("没有确认同时满足位置对应、当前表侧可见且未显示无效的候选；不要强行选一个看似同名的怪。仍按完整卡文、实际合法候选和所需数量作答。")
    return lines
