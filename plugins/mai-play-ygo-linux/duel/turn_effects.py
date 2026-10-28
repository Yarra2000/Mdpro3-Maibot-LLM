"""A bounded public-activation ledger, not a generic once-per-turn rules engine."""
from __future__ import annotations

import sqlite3
import unicodedata

from .cards import CardDatabaseError

MAX_ENTRIES = 512
_TOP_KEYS = {"version", "turn", "complete", "overflow", "entries"}
_ENTRY_KEYS = {"id", "chain_id", "chain_index", "player", "code", "description", "location", "sequence", "phase",
               "status", "chained", "resolved", "activation_negated", "effect_negated"}
_FLAGS = ("chained", "resolved", "activation_negated", "effect_negated")
_STATUSES = {"activated", "resolving", "resolved", "activation_negated", "effect_negated", "unknown"}
_LOCATIONS = {0: "未知区域", 1: "卡组", 2: "手牌", 4: "怪兽区", 8: "魔陷区", 16: "墓地", 32: "除外区", 64: "额外", 128: "叠放素材"}


def _integer(value, lower=0, upper=2**31 - 1):
    if type(value) is not int or not lower <= value <= upper:
        raise ValueError("本回合效果台账数字无效")
    return value


def parse_turn_effects(raw):
    """Validate only the protocol contract; matching the current turn is separate.

    A stale but structurally valid ledger must not invalidate otherwise useful
    current board data. Arbitrary text/card names are never accepted here.
    """
    if not isinstance(raw, dict) or raw.keys() != _TOP_KEYS:
        raise ValueError("本回合效果台账字段无效")
    if type(raw["version"]) is not int or raw["version"] != 1:
        raise ValueError("不支持的本回合效果台账版本")
    if any(type(raw[key]) is not bool for key in ("complete", "overflow")):
        raise ValueError("本回合效果台账完整性无效")
    if raw["complete"] and raw["overflow"]:
        raise ValueError("溢出台账不能声明完整")
    if not isinstance(raw["entries"], list) or len(raw["entries"]) > MAX_ENTRIES:
        raise ValueError("本回合效果台账条数无效")
    result = {"version": 1, "turn": _integer(raw["turn"]), "complete": raw["complete"],
              "overflow": raw["overflow"], "entries": []}
    previous, links = 0, set()
    for item in raw["entries"]:
        if not isinstance(item, dict) or item.keys() != _ENTRY_KEYS:
            raise ValueError("本回合效果条目字段无效")
        if type(item["status"]) is not str or item["status"] not in _STATUSES:
            raise ValueError("本回合效果状态无效")
        if any(type(item[key]) is not bool for key in _FLAGS):
            raise ValueError("本回合效果协议标记无效")
        entry = {"id": _integer(item["id"], previous + 1),
                 "chain_id": _integer(item["chain_id"], 1), "chain_index": _integer(item["chain_index"], 1, 256),
                 "player": _integer(item["player"], 0, 1), "code": _integer(item["code"]),
                 "description": _integer(item["description"], -(2**31), 2**31 - 1),
                 "location": _integer(item["location"], 0, 255), "sequence": _integer(item["sequence"], -1, 10000),
                 "phase": _integer(item["phase"], 0, 65535), "status": item["status"],
                 **{key: item[key] for key in _FLAGS}}
        previous = entry["id"]
        link = (entry["chain_id"], entry["chain_index"])
        if link in links:
            raise ValueError("本回合效果台账连锁项重复")
        links.add(link)
        expected = ("activation_negated" if entry["activation_negated"] else "effect_negated" if entry["effect_negated"]
                    else "resolved" if entry["resolved"] else None)
        if (expected is not None and entry["status"] != expected
                or expected is None and entry["status"] not in {"activated", "resolving", "unknown"}):
            raise ValueError("本回合效果台账状态互相矛盾")
        if result["complete"] and (entry["status"] == "unknown" or entry["code"] == 0):
            raise ValueError("存在未知效果的台账不能声明完整")
        result["entries"].append(entry)
    return result


def public_turn_effect_codes(ledger, turn):
    """Only current, publicly announced activation IDs may trigger card lookups."""
    if ledger is None or ledger["turn"] != turn:
        return set()
    return {entry["code"] for entry in ledger["entries"] if entry["code"] > 0}


def _clean(value, limit):
    text = " ".join("".join(c for c in value if unicodedata.category(c) not in {"Cc", "Cf", "Cs"}
                            or c in "\n\r\t").split())
    return text if len(text) <= limit else text[:limit] + "（提示已截断）"


def render_turn_effects(ledger, turn, *, label, database=None):
    """Describe public protocol facts without asserting successful application/HOPT."""
    lines = ["【本回合双方效果台账（公开发动协议记录）】"]
    if ledger is None:
        return "\n".join(lines + ["未知：客户端未提供台账；不能把未记录当作没发动或没用过效果。"])
    if ledger["turn"] != turn:
        return "\n".join(lines + [f"未知：台账属于回合{ledger['turn']}，当前回合{turn}；本步不沿用这些旧记录。"])
    if ledger["overflow"]:
        lines.append("记录不完整：台账容量溢出，以下仅保留已观察的部分；缺失记录未知。")
    elif not ledger["complete"]:
        lines.append("记录不完整：未从本回合开始完整观察，或协议记录存在缺口；未列出的发动与次数未知。")
    else:
        lines.append("已从本回合开始记录公开的连锁发动；非入连锁手续、永续适用等不在这份台账内。")
    hints = {}
    description_of = getattr(database, "effect_description", None) if getattr(database, "available", False) else None
    for entry in ledger["entries"]:
        code, description = entry["code"], entry["description"]
        key = (code, description)
        if key not in hints:
            hint = None
            if code > 0 and callable(description_of):
                try:
                    hint = description_of(code, description)
                except (CardDatabaseError, sqlite3.Error, OSError, ValueError, TypeError):
                    pass
            hints[key] = _clean(hint, 160) if isinstance(hint, str) and hint.strip() else "效果提示未知"
        card = _clean(label(code), 96) if code else "未知发动卡"
        if entry["activation_negated"]:
            status = "发动被无效"
        elif entry["effect_negated"]:
            status = "效果被无效"
        elif entry["status"] == "resolving":
            status = "正在处理，尚未确认处理结束"
        elif entry["status"] == "unknown":
            status = "后续处理未知"
        elif entry["resolved"]:
            status = "处理结束已观察，未观察到无效记录"
        else:
            status = "发动已观察，后续处理未确认"
        if entry["resolved"] and (entry["activation_negated"] or entry["effect_negated"]):
            status += "；处理结束已观察"
        location = _LOCATIONS.get(entry["location"], f"区域{entry['location']}")
        lines.append(f"- E{entry['id']} 链{entry['chain_id']}/CL{entry['chain_index']} "
                     f"{'我方' if entry['player'] == 0 else '对手'} {card}｜效果描述{description}：{hints[key]}"
                     f"｜发动位置{location}/{entry['sequence']}，阶段{entry['phase']}"
                     f"｜{'入链已确认' if entry['chained'] else '入链确认未记录'}；{status}。")
    if not ledger["entries"]:
        lines.append("当前台账无条目；不能据此断言任意卡或效果本回合未使用。")
    lines.append("处理结束不等于效果成功适用；未观察到无效不保证未被无效。缺少条目不等于没用过。"
                 "发动被无效与效果被无效对次数限制可能不同，须结合对应卡文和当前合法候选，不能仅凭台账通用判断一回合一次。")
    return "\n".join(lines)
