"""WindBot 发送的实时可见局面：校验、再次遮挡隐藏信息并生成每步提示。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Optional

import hashlib
import json
import sqlite3
import unicodedata

from .cards import CardDatabase, CardDatabaseError, decode_attribute, decode_race, format_static_identity
from .turn_effects import parse_turn_effects, public_turn_effect_codes, render_turn_effects


ZONE_NAMES = {"hand": "手牌", "monster": "怪兽区", "spell": "魔陷区", "grave": "墓地", "banished": "除外区", "extra_faceup": "表侧额外"}
ZONE_LOCATIONS = {"hand": 2, "monster": 4, "spell": 8, "grave": 16, "banished": 32, "extra_faceup": 64, "deck": 1, "overlay": 128, "none": 0}
CONTEXT_KEYS = frozenset({"state", "first_player", "turn", "phase", "my_phase", "my_lp", "opp_lp", "hand", "mine", "my_spell", "theirs", "their_spell", "grave_mine", "grave_theirs", "banish_mine", "banish_theirs", "chain", "chain_depth", "their_seen", "last_summon", "last_summon_player", "my_damage"})
EVENT_NAMES = {"new_turn": "新回合", "new_phase": "进入阶段", "draw": "抽牌", "move": "移动", "position_change": "表示变更", "attack": "宣言攻击", "chain_activated": "发动效果", "chain_solved": "连锁项结算", "chain_end": "连锁结束", "summoning_attempt": "尝试通常召唤", "special_summoned": "特殊召唤完成", "lp_change": "距上次快照的LP净变化"}
PHASE_NAMES = {1: "抽牌", 2: "准备", 4: "主要1", 8: "战斗开始", 16: "战斗步骤", 32: "伤害", 64: "伤害计算", 128: "战斗结束", 256: "主要2", 512: "结束"}
_CARD_KEYS = {"zone", "controller", "sequence", "position", "known", "code", "name", "owner", "attack", "defense", "level", "rank", "link", "lscale", "rscale", "attribute", "race", "disabled", "attacked", "special_summoned", "overlays", "counters"}


def clean(value: str) -> str:
    return " ".join("".join(c for c in str(value) if unicodedata.category(c) not in {"Cc", "Cf", "Cs"} or c in "\n\r\t").split())


def integer(value: Any, lower: int = 0, upper: int = 2**31 - 1) -> int:
    if type(value) is not int or not lower <= value <= upper:
        raise ValueError("局面数字无效")
    return value


def droll_active(state: Mapping[str, Any]) -> Optional[bool]:
    """Only current, complete protocol facts establish Droll; old events do not.

    The client persists this fact across its rolling event window. Missing
    packets/reconnection are expressed by complete=False, not guessed from a
    monster's location, an activation, or a generic chain_solved event.
    """
    facts = state.get("turn_facts")
    if (not isinstance(facts, dict) or type(facts.get("version")) is not int or facts["version"] != 1
            or type(facts.get("turn")) is not int or facts["turn"] != state.get("turn")
            or facts.get("complete") is not True or type(facts.get("droll_active")) is not bool):
        return None
    return facts["droll_active"]


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("局面含重复字段")
        result[key] = value
    return result


def _card(raw: Any, side: int, zone: str, *, activation: bool = False) -> dict:
    if not isinstance(raw, dict) or raw.keys() - _CARD_KEYS or raw.get("zone") != zone:
        raise ValueError("局面卡片字段无效")
    sequence = integer(raw.get("sequence"), -1, 10000)
    position = integer(raw.get("position"), 0, 15)
    if integer(raw.get("controller"), 0, 1) != side or type(raw.get("known")) is not bool:
        raise ValueError("局面控制者或可见性无效")
    known = raw["known"] and integer(raw.get("code"), 0, 0x7fffffff) > 0
    visible = zone == "grave" or zone in {"monster", "spell", "banished"} and (side == 0 or bool(position & 5)) or zone == "hand" and side == 0 or zone == "extra_faceup" and bool(position & 5)
    known = known and (visible or activation)
    result = {"zone": zone, "controller": side, "sequence": sequence, "position": position, "known": known, "code": raw["code"] if known else 0}
    if not known:
        return result  # 不解析或转发隐藏卡附带的旧名字、攻守、素材、指示物。
    if not isinstance(raw.get("name", ""), str) or len(raw.get("name", "")) > 512:
        raise ValueError("局面卡名无效")
    result["name"] = clean(raw.get("name", ""))
    result["owner"] = integer(raw.get("owner", -1), -1, 1)
    for key in ("attack", "defense", "level", "rank", "link", "lscale", "rscale"):
        value = raw.get(key)
        result[key] = integer(value, -(2**31), 2**31 - 1) if value is not None else None
    for key in ("attribute", "race"):
        value = raw.get(key)
        # 旧客户端未发送或协议值为 0 时保持未知，不用静态卡库补成“当前”。
        result[key] = (integer(value, 0, 2**32 - 1) or None) if value is not None else None
    for key in ("disabled", "attacked", "special_summoned"):
        value = raw.get(key)
        if value is not None and type(value) is not bool:
            raise ValueError("局面状态无效")
        result[key] = value
    overlays = raw.get("overlays")
    if overlays is not None and (not isinstance(overlays, list) or len(overlays) > 512):
        raise ValueError("素材列表无效")
    result["overlays"] = [integer(code, 0, 0x7fffffff) for code in overlays] if overlays is not None else None
    counters = raw.get("counters")
    if counters is not None:
        if not isinstance(counters, list) or len(counters) > 128:
            raise ValueError("指示物列表无效")
        counters = [{"type": integer(item["type"], 0, 65535), "count": integer(item["count"], 0, 65535)} for item in counters if isinstance(item, dict) and item.keys() == {"type", "count"}]
        if len(counters) != len(raw["counters"]):
            raise ValueError("指示物字段无效")
    result["counters"] = counters
    return result


@dataclass(frozen=True)
class BoardState:
    data: dict

    @property
    def digest(self) -> str:
        return hashlib.sha256(json.dumps(self.data, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()

    def question(self, original: Mapping[str, str]) -> dict:
        """旧字段仅从新快照重建；知识检索不能读到未经遮挡的原始区域行。"""

        result = {key: value for key, value in original.items() if key not in CONTEXT_KEYS}
        result.pop("first_player", None)
        result.update(turn=str(self.data["turn"]), phase=str(self.data["phase"]), my_phase="1" if self.data["turn_player"] == 0 else "0", chain_depth=str(self.data["chain_depth"]), state=json.dumps(self.data, ensure_ascii=False, separators=(",", ":")))
        if self.data["first_player"] is not None:
            result["first_player"] = str(self.data["first_player"])
        for player in self.data["players"]:
            side, zones = player["side"], player["zones"]
            if player["lp"] is not None:
                result["my_lp" if side == 0 else "opp_lp"] = str(player["lp"])
            for zone, key in (("grave", "grave_mine" if side == 0 else "grave_theirs"), ("banished", "banish_mine" if side == 0 else "banish_theirs")):
                if player["counts"][zone] is not None:
                    result[key] = str(player["counts"][zone])
            for zone, key in (("hand", "hand"), ("monster", "mine" if side == 0 else "theirs"), ("spell", "my_spell" if side == 0 else "their_spell")):
                if zone == "hand" and side != 0:
                    continue
                result[key] = "\n".join(f"{c['code']};{c.get('name', '未知卡')};{c.get('attack') or 0};{c.get('defense') or 0};{c['position']}" for c in zones[zone]) or "（空）"
        result["chain"] = "\n".join(f"{c['code']};;{c['player']}" for c in self.data["chain"])
        return result

    def render(self, database: Optional[CardDatabase]) -> str:
        """每次都提供全量可见清单和卡文；同名卡的静态卡文只给一次。"""

        codes = set()
        for player in self.data["players"]:
            for cards in player["zones"].values():
                for card in cards:
                    if card["known"]:
                        codes.add(card["code"])
                        codes.update(code for code in card.get("overlays") or [] if code > 0)
        codes.update(card["code"] for card in self.data["chain"] if card["code"] > 0)
        codes.update(event["card"]["code"] for event in self.data["events"] if event.get("card", {}).get("known"))
        # Older activations need trusted names, not another copy of every full
        # historical card text. Current/recent visible card text remains below.
        lookup_codes = codes | public_turn_effect_codes(self.data.get("turn_effects"), self.data["turn"])
        details = {}
        if database is not None and database.available and lookup_codes:
            try:
                details = database.card_details(sorted(lookup_codes))
            except (CardDatabaseError, sqlite3.Error):
                pass

        def label(code, fallback="未知卡"):
            return f"{clean(details[code].name) if code in details else clean(fallback) or '未知卡'} [{code}]"

        def value(item):
            return "未知" if item is None else str(item)

        lines = ["【当前实时局面（WindBot客户端已收到的状态）】", f"回合 {self.data['turn']}｜回合方 {'我方' if self.data['turn_player'] == 0 else '对手'}｜最近广播阶段 {PHASE_NAMES.get(self.data['phase'], self.data['phase'])}｜连锁深度 {self.data['chain_depth']}｜处理中的连锁项 {self.data['solving_chain_index']}"]
        lines.append("回合方不代表当前响应方；收到本次请求即需要我方决策。阶段广播可能未细分战斗子步骤，当前操作时点以本次合法候选与效果提示为准，不能据此断定尚未攻击或仍在战斗开始时。")
        first = self.data["first_player"]
        lines.append("本局先后手（服务器确认）：" + ("我方先攻，对手后攻" if first == 0 else "我方后攻，对手先攻" if first == 1 else "未知；不能用房间座位或当前行动方代替"))
        lock = droll_active(self.data)
        if lock is True:
            lines.append("本回合锁鸟限制（客户端完整协议结算记录）：已生效，双方本回合不能从卡组把卡加入手卡。")
        elif lock is False:
            lines.append("本回合锁鸟限制（客户端完整协议结算记录）：未生效；仍可能存在其他检索限制，以当前合法候选为准。")
        else:
            lines.append("本回合锁鸟限制：未知（缺少当前回合完整协议事实）；不能由锁鸟进墓、曾发动或连锁结束推断已生效，也不能默认没有限制。")
        for player in self.data["players"]:
            counts = player["counts"]
            lines.append(f"{'我方' if player['side'] == 0 else '对手'}：LP {value(player['lp'])}｜手牌 {value(counts['hand'])}｜卡组 {value(counts['deck'])}｜额外 {value(counts['extra'])}｜墓地 {value(counts['grave'])}｜除外 {value(counts['banished'])}")
            for zone, cards in player["zones"].items():
                if player["side"] == 1 and zone == "hand":
                    continue
                known_count = counts.get("extra" if zone == "extra_faceup" else zone)
                lines.append(ZONE_NAMES[zone] + ("（当前可见部分）" if zone == "extra_faceup" else "") + "：" + ("未知（未收到区域状态）" if known_count is None else "空" if not cards else ""))
                for card in cards:
                    position = {1: "表侧攻击", 2: "里侧攻击", 4: "表侧守备", 8: "里侧守备"}.get(card["position"], f"表示{card['position']}")
                    if not card["known"]:
                        lines.append(f"- 位置{card['sequence']}：未知卡，{position}；不推测身份/效果")
                        continue
                    line = f"- 位置{card['sequence']}：{label(card['code'], card.get('name'))}，{position}，当前攻{value(card['attack'])}/守{value(card['defense'])}"
                    detail = details.get(card["code"])
                    if detail is None or "怪兽" in detail.type_text or card.get("attribute") or card.get("race"):
                        line += f"，当前属性{decode_attribute(card.get('attribute'))}/种族{decode_race(card.get('race'))}"
                        if card.get("attribute") is None or card.get("race") is None:
                            line += "（缺少部分协议当前值）"
                            static = format_static_identity(detail)
                            if static:
                                line += "；" + static + "（仅静态，不代表当前值）"
                    line += "，原持有者" + ("我方" if card["owner"] == 0 else "对手" if card["owner"] == 1 else "未知")
                    line += f"，无效状态{value(card['disabled'])}，已攻击{value(card['attacked'])}，特殊召唤{value(card['special_summoned'])}"
                    line += "，等级/阶级/连接=" + "/".join(value(card[key]) for key in ("level", "rank", "link"))
                    line += f"，灵摆刻度{value(card['lscale'])}/{value(card['rscale'])}"
                    if card["overlays"] is not None:
                        line += "，素材=" + ("、".join(label(code) if code else "未知素材" for code in card["overlays"]) or "无")
                    else:
                        line += "，素材未知"
                    line += "，指示物=" + ("、".join(f"类型{x['type']}×{x['count']}" for x in card["counters"]) or "无") if card["counters"] is not None else "，指示物未知"
                    lines.append(line)
        lines.append("【当前连锁（发动时快照，不等于卡片当前所在区域）】")
        lines.extend(f"- CL{i}：{'我方' if card['player'] == 0 else '对手'} {label(card['code']) if card['code'] else '未知发动卡'}，发动区域{card['location']}，效果描述{card['description']}" for i, card in enumerate(self.data["chain"], 1))
        if not self.data["chain"]:
            lines.append("未收到连锁项" if self.data["chain_depth"] else "空")
        lines.append(render_turn_effects(self.data.get("turn_effects"), self.data["turn"], label=label, database=database))
        lines.append("【最近变化（最多12条，记录当时所知，不是尚待执行的动作）】")
        for event in self.data["events"]:
            line = f"- #{event['seq']} 回合{event['turn']} 阶段{event['phase']} {'我方' if event['player'] == 0 else '对手' if event['player'] == 1 else '未知方'}：{EVENT_NAMES[event['kind']]}"
            if event["kind"] == "move":
                line += f" {event.get('from_player', -1)}方/{event.get('from_zone', 'none')} → {event.get('to_zone', 'none')}"
            if "delta" in event:
                line += f" {event['delta']:+d}"
            card = event.get("card")
            if card is not None:
                line += "｜" + (label(card["code"], card.get("name")) if card["known"] else "当时身份未知")
            lines.append(line)
        if not self.data["events"]:
            lines.append("暂无已记录事件，不能据此认定本回合没有用过效果。")
        lines.append("【可见卡片资料（静态卡文；上面的攻守等是动态记录）】")
        for code in sorted(codes):
            detail = details.get(code)
            if detail is None:
                lines.append(f"- [{code}] 卡库无资料，效果未知。")
                continue
            effect = clean(detail.effect)
            if len(effect) > 1800:
                effect = effect[:1800] + "（卡文过长已截断，不能推断未展示部分）"
            identity = format_static_identity(detail)
            lines.append(f"- {label(code)}｜{clean(detail.type_text)}｜卡面{clean(detail.stats)}"
                         + ("｜" + identity if identity else "") + f"：{effect or '效果未知'}")
        lines.append("以上才是当前局面；开局卡表不是实时余量。未知值不等于0，隐藏卡不能猜成某张牌；历史发动不证明已结算成功，效果使用次数只在明确记录时判断。最终动作仍限当前合法候选。")
        return "\n".join(lines)


def parse_board_state(text: str) -> BoardState:
    if not isinstance(text, str) or len(text.encode("utf-8")) > 1024 * 1024:
        raise ValueError("局面数据过大或不是文本")
    try:
        raw = json.loads(text, object_pairs_hook=_unique, parse_constant=lambda _: (_ for _ in ()).throw(ValueError("无效数字")))
    except (json.JSONDecodeError, RecursionError) as exc:
        raise ValueError("局面JSON无效") from exc
    top = {"version", "turn", "turn_player", "phase", "chain_depth", "solving_chain_index", "players", "event_seq", "events", "chain"}
    if not isinstance(raw, dict) or not top <= raw.keys() or raw.keys() - top - {"first_player", "turn_facts", "turn_effects"} or type(raw["version"]) is not int or raw["version"] != 1:
        raise ValueError("不支持的局面格式")
    data = {key: integer(raw[key]) for key in ("version", "turn", "phase", "chain_depth", "solving_chain_index", "event_seq")}
    data["turn_player"] = integer(raw["turn_player"], 0, 1)
    data["first_player"] = integer(raw["first_player"], 0, 1) if raw.get("first_player") is not None else None
    if "turn_effects" in raw:
        data["turn_effects"] = parse_turn_effects(raw["turn_effects"])
    if "turn_facts" in raw:
        facts = raw["turn_facts"]
        if (not isinstance(facts, dict) or set(facts) != {"version", "turn", "complete", "droll_active"}
                or type(facts.get("version")) is not int or facts["version"] != 1
                or type(facts.get("complete")) is not bool or type(facts.get("droll_active")) is not bool):
            raise ValueError("本回合协议事实格式无效")
        data["turn_facts"] = {"version": 1, "turn": integer(facts["turn"]),
                              "complete": facts["complete"], "droll_active": facts["droll_active"]}
    if not isinstance(raw["players"], list) or len(raw["players"]) != 2:
        raise ValueError("局面必须包含双方")
    players = []
    for side, player in enumerate(raw["players"]):
        if not isinstance(player, dict) or player.keys() != {"side", "lp", "counts", "zones"} or type(player["side"]) is not int or player["side"] != side:
            raise ValueError("玩家字段无效")
        counts = player["counts"]
        if not isinstance(counts, dict) or counts.keys() != {"hand", "deck", "extra", "monster", "spell", "grave", "banished"}:
            raise ValueError("区域数量字段无效")
        counts = {key: integer(value, 0, 10000) if value is not None else None for key, value in counts.items()}
        if not isinstance(player["zones"], dict) or player["zones"].keys() != ZONE_NAMES.keys():
            raise ValueError("区域清单不完整")
        zones = {}
        for zone, cards in player["zones"].items():
            if not isinstance(cards, list) or len(cards) > 512:
                raise ValueError("区域卡片清单无效")
            zones[zone] = [] if side == 1 and zone == "hand" else [_card(card, side, zone) for card in cards]
            count = counts["extra" if zone == "extra_faceup" else zone]
            if not (side == 1 and zone == "hand") and count is not None and (len(cards) > count or zone != "extra_faceup" and len(cards) != count):
                raise ValueError("区域清单与数量不符")
        players.append({"side": side, "lp": integer(player["lp"]) if player["lp"] is not None else None, "counts": counts, "zones": zones})
    data["players"] = players
    if not isinstance(raw["chain"], list) or len(raw["chain"]) > 256:
        raise ValueError("连锁清单无效")
    chain = []
    for item in raw["chain"]:
        if not isinstance(item, dict) or item.keys() != {"code", "player", "location", "sequence", "description"}:
            raise ValueError("连锁项字段无效")
        chain.append({"code": integer(item["code"], 0, 0x7fffffff), "player": integer(item["player"], 0, 1), "location": integer(item["location"], 0, 255), "sequence": integer(item["sequence"], -1, 10000), "description": integer(item["description"], -(2**31), 2**31 - 1)})
    if len(chain) > data["chain_depth"]:
        raise ValueError("连锁深度不符")
    data["chain"] = chain
    if not isinstance(raw["events"], list) or len(raw["events"]) > 12:
        raise ValueError("事件清单无效")
    events, previous = [], 0
    for item in raw["events"]:
        if not isinstance(item, dict) or item.keys() - {"seq", "kind", "player", "turn", "phase", "card", "from_player", "from_zone", "to_zone", "delta"} or item.get("kind") not in EVENT_NAMES:
            raise ValueError("事件字段无效")
        event = {"seq": integer(item["seq"], previous + 1, data["event_seq"]), "kind": item["kind"], "player": integer(item["player"], -1, 1), "turn": integer(item["turn"], 0, data["turn"]), "phase": integer(item["phase"])}
        previous = event["seq"]
        if "card" in item:
            zone = item["card"].get("zone") if isinstance(item["card"], dict) else None
            if zone not in ZONE_LOCATIONS or event["player"] < 0:
                raise ValueError("事件卡片区域无效")
            event["card"] = _card(item["card"], event["player"], zone, activation=event["kind"] == "chain_activated")
        if event["kind"] == "move":
            if item.get("from_zone") not in ZONE_LOCATIONS or item.get("to_zone") not in ZONE_LOCATIONS:
                raise ValueError("移动区域无效")
            event.update(from_player=integer(item["from_player"], -1, 1), from_zone=item["from_zone"], to_zone=item["to_zone"])
        if event["kind"] == "lp_change":
            event["delta"] = integer(item["delta"], -(2**31), 2**31 - 1)
        events.append(event)
    data["events"] = events
    return BoardState(data)
