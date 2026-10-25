"""Visible-resource guidance for Lady's Dragonmaid; never executes a choice.

Card attributes come from the configured card database. Legal menus and current
protocol identities remain authoritative; a proposed pair is not a rules proof.
"""
from __future__ import annotations

import copy
import sqlite3
from contextlib import closing

from .board_state import droll_active
from .cards import CardDatabaseError, decode_attribute
from .combo_routes import legal_actions
from .selection_context import candidates, integer, source

LADY = 48658295
SHEOU = 24799107
HOUSE = {41232647, 41232648}
CHANGEOVER = 40110009
KITCHEN = 16960120
CHAMBER = 32600024
PROTECTED = {LADY, SHEOU, *HOUSE}
ATTRIBUTES = {1: "地", 2: "水", 4: "炎", 8: "风", 16: "光", 32: "暗", 64: "神"}
ZONES = {"hand": 2, "monster": 4, "spell": 8, "grave": 16, "banished": 32}


def _identity(card, zone):
    return {"code": card["code"], "controller": 0, "location": ZONES[zone],
            "sequence": card["sequence"]}


class LadysPlanner:
    """One instance per duel; missing observations are never unused-effect proof."""

    def __init__(self, card_db, *, max_chars=2200):
        self.database = card_db
        self.max_chars = max(600, min(int(max_chars), 3000))
        self._metadata = {}
        self.reset()

    def reset(self):
        self.turn = None
        self.seq = 0
        self.pending = None
        self.used_effects = set()
        self.used_cards = set()
        self.history_gap = False
        self._question = None
        self._state = None
        self._output = {}

    def _read_cards(self, codes):
        missing = sorted(set(codes) - set(self._metadata))
        path = getattr(self.database, "path", None)
        if not missing or path is None:
            return
        try:
            with closing(sqlite3.connect("file:" + path.as_posix() + "?mode=ro", uri=True)) as db:
                fields = {row[1] for row in db.execute("PRAGMA table_info(datas)")}
                if not {"id", "setcode"} <= fields:
                    return
                details = self.database.card_details(missing)
                placeholders = ",".join("?" for _ in missing)
                for code, setcode in db.execute(
                    "SELECT id,setcode FROM datas WHERE id IN (" + placeholders + ")", missing
                ):
                    detail = details.get(code)
                    if detail is None:
                        continue
                    packed = int(setcode or 0) & ((1 << 64) - 1)
                    family = any(((packed >> shift) & 0xFFF) == 0x133 for shift in (0, 16, 32, 48))
                    self._metadata[code] = {"name": " ".join(detail.name.split())[:80], "level": detail.level,
                        "attribute": detail.attribute, "race": detail.race, "dragonmaid": family and detail.is_monster}
        except (OSError, ValueError, TypeError, AttributeError, CardDatabaseError, sqlite3.Error):
            return

    def _name(self, code):
        return f"{self._metadata.get(code, {}).get('name') or '卡'}[{code}]"

    def _observe(self, state):
        if self.turn is not None and (state["turn"] < self.turn or state["event_seq"] < self.seq):
            self.reset()
        if self.turn != state["turn"]:
            self.pending = None
            self.used_effects.clear()
            self.used_cards.clear()
            self.history_gap = False
        events = [event for event in state["events"] if event["seq"] > self.seq]
        if ((events and events[0]["seq"] > self.seq + 1)
                or (state["event_seq"] > self.seq and not events)):
            self.history_gap = True
        self.turn = state["turn"]
        self.seq = state["event_seq"]
        for event in events:
            card = event.get("card", {})
            if event["turn"] == self.turn and event["kind"] == "chain_activated" and event["player"] == 0 and card.get("known"):
                self.used_cards.add(card["code"])
        for item in state["chain"]:
            if item["player"] == 0 and item["code"] > 0:
                self.used_cards.add(item["code"])
                self.used_effects.add((item["code"], item["description"]))

    def _own(self, zone):
        return [card for card in self._state["players"][0]["zones"][zone]
                if card["known"] and card["code"] > 0 and card["controller"] == 0]

    def _pairs(self):
        pairs = []
        for field in self._own("monster"):
            fm = self._metadata.get(field["code"], {})
            level = field.get("level")
            field_attribute = field.get("attribute") or fm.get("attribute")
            if not fm.get("dragonmaid") or field["position"] not in (1, 4) or not isinstance(level, int) or level <= 0:
                continue
            for grave in self._own("grave"):
                gm = self._metadata.get(grave["code"], {})
                grave_level = grave.get("level")
                if grave_level is None:
                    grave_level = gm.get("level")
                grave_attribute = grave.get("attribute") or gm.get("attribute")
                common_attribute = (field_attribute or 0) & (grave_attribute or 0)
                if not gm.get("dragonmaid") or not common_attribute or not grave_level or level == grave_level:
                    continue
                cost = (100 if field["code"] == SHEOU else 90 if field["code"] == LADY else 60 if field["code"] in HOUSE else 0)
                cost += 20 if grave["code"] in PROTECTED else 0
                pairs.append({"field": _identity(field, "monster"), "grave": _identity(grave, "grave"),
                              "attribute": common_attribute, "levels": [level, grave_level],
                              "uses_static_identity": not all((field.get("attribute"), field.get("race"), grave.get("attribute"), grave.get("race"))),
                              "protected_cost": field["code"] in PROTECTED, "cost": cost})
        return sorted(pairs, key=lambda pair: (pair["cost"], pair["field"]["code"], pair["grave"]["code"]))

    def _recommend(self, candidate, reason):
        self._output["recommendations"].append({"index": str(candidate["index"]), "code": candidate["code"],
                                               "operation": candidate.get("operation", ""), "reason": reason})

    def render(self, question, board):
        if board is None or question.get("kind") == "select_turn_order":
            self.reset()
            return ""
        state = board.data
        self._observe(state)
        self._question = dict(question)
        self._state = state
        options = legal_actions(question)
        visible = [card["code"] for zone in ZONES for card in self._own(zone)]
        self._read_cards(visible + [row["code"] for row in options] + [LADY, SHEOU, CHANGEOVER, KITCHEN])
        self._output = {"status": "irrelevant", "turn": self.turn, "recommendations": [], "supersedes_fixed_route": False,
                        "material_pairs": [], "protect": [], "risks": [], "continuation": "", "pending": self.pending,
                        "effect_usage": {"observed_card_activations": sorted(self.used_cards),
                            "observed_effect_activations": sorted(self.used_effects), "history_gap": self.history_gap,
                            "unlisted_effects": "unknown"}}
        own_codes = {card["code"] for card in self._own("monster")}
        hand_codes = {card["code"] for card in self._own("hand")}
        self._output["protect"] = sorted(own_codes & PROTECTED)
        src = source(question)
        kind = question.get("kind")
        if kind == "idle_action":
            lady_menu = [row for row in options if row["code"] == LADY and row["operation"] == "SpSummon"]
            pairs = self._pairs() if lady_menu else []
            self._output["material_pairs"] = [pair for pair in pairs if pair["cost"] == pairs[0]["cost"]][:4] if pairs else []
            if lady_menu and ((LADY, LADY * 16) in self.used_effects or LADY in own_codes):
                self._output["status"] = "resource_risk"
                self._output["risks"].append("场上已有贴身或已明确观察本回合贴身①发动；不能把再出同名当成重置同名①次数。没有明确新增收益时保留现有资源。")
            elif lady_menu and pairs and not pairs[0]["protected_cost"]:
                self._output["status"] = "opportunity"
                for candidate in lady_menu:
                    self._recommend(candidate, "存在保留场上融合终场的场墓资源组合，可优先比较贴身展开")
                if own_codes & HOUSE and CHANGEOVER in hand_codes:
                    self._output["continuation"] = "保留场上管家。贴身若能从合法候选拉到下级龙女仆，可再比较更衣用管家+该下级融合耀光，保留贴身；必须实际出现耀光及素材候选，不能预设额外余量。"
                    if droll_active(state) is True:
                        self._output["continuation"] += "锁鸟已生效，拉小红等下级可为融合素材，不要以发动检索为收益。"
            elif lady_menu:
                self._output["status"] = "resource_risk"
                self._output["risks"].append("当前未找到不消耗场上耀光/管家/贴身的已知素材对；不要只因贴身合法就拆终场。只有必要解场、保命或明确更高收益时再比较。")
            recycle = [row for row in options if row["code"] == CHANGEOVER and row["operation"] == "Activate" and row["description"] == CHANGEOVER * 16 + 1]
            if recycle and own_codes & {LADY, SHEOU}:
                self._output["status"] = "resource_risk" if self._output["status"] == "irrelevant" else self._output["status"]
                self._output["risks"].append("更衣②墓地回收会让一只本家回手/额外；优先比较其他下级，不为单纯回收更衣弹走贴身或耀光。必要解场、保命或明确升级仍按实际收益权衡。更衣①融合与②回收是不同效果；不能把①已发动当作不能再次融合。")
        elif kind in {"select_effectyn", "chain_action"} and LADY in own_codes and self._fusion_hosts() and CHANGEOVER in hand_codes:
            if (LADY, LADY * 16) not in self.used_effects and state["phase"] in (4, 256):
                activate = [row for row in options if row["code"] == LADY and row["controller"] == 0
                            and row["location"] == 4 and row["description"] in
                            ((LADY * 16, 221) if kind == "select_effectyn" else (LADY * 16,))]
                if activate:
                    self._output["status"] = "recruit"
                    for row in activate:
                        self._recommend(row, "比较贴身拉下级，作为后续管家+下级融合耀光的资源")
                    self._output["continuation"] = "等真实卡组候选出现再选下级；未观察到发动不证明次数尚可用，通用确认描述221不单独识别效果。锁鸟下不要预设下级还能检索。"
        elif kind == "select_card" and src["status"] in {"activating", "resolving"} and src["player"] == 0:
            if src["card"] == LADY and src["description"] == LADY * 16 and src["location"] == 4 and integer(question.get("hint")) == 509:
                self._recruit(options, own_codes, hand_codes)
            elif src["card"] == CHANGEOVER and src["description"] == CHANGEOVER * 16 + 1 and src["location"] == 16 and integer(question.get("hint")) == 505:
                self._recycle(options)
        self._followup(question, options, src, own_codes, hand_codes)
        self._material_intent(question, own_codes)
        if self._output["status"] == "irrelevant":
            return ""
        self._output["supersedes_fixed_route"] = True
        return self._render()

    def _recruit(self, options, own_codes, hand_codes):
        if not (self._fusion_hosts() and CHANGEOVER in hand_codes):
            return
        usable = [row for row in options if row["controller"] == 0 and row["location"] == 1
                  and self._metadata.get(row["code"], {}).get("dragonmaid")
                  and 1 <= self._metadata[row["code"]]["level"] <= 4]
        if not usable:
            return
        usable.sort(key=lambda row: ((row["code"], row["code"] * 16) in self.used_effects, row["code"] != KITCHEN, row["code"]))
        chosen = usable[0]["code"]
        self._output["status"] = "recruit"
        for row in usable:
            if row["code"] == chosen:
                self._recommend(row, "作为管家+下级的后续融合素材，保留贴身")
        self._output["continuation"] = "实际拉到下级后，再在合法更衣融合候选中比较管家+该下级→耀光；不把贴身当素材。未观察到发动不代表该效果尚未使用。"
        if droll_active(self._state) is True:
            self._output["risks"].append("锁鸟已生效：此处拉下级的已知用途是融合素材，不能宣称还能检索；曾发动同名卡也不等于所有不同效果都已用。")

    def _recycle(self, options):
        own = [row for row in options if row["controller"] == 0 and row["location"] == 4]
        if not any(row["code"] in {LADY, SHEOU} for row in own):
            return
        self._output["status"] = "recycle"
        alternatives = [row for row in own if row["code"] not in PROTECTED and self._metadata.get(row["code"], {}).get("dragonmaid")]
        for row in alternatives:
            self._recommend(row, "更衣回收优先比较其他本家，保留贴身与耀光的场上价值")
        self._output["risks"].append("回收更衣不是额外展开收益；无明确必要不要把贴身弹回额外，也不要为了单纯回收弹走耀光。必要解场、保命或明确升级可以重新权衡。若没有合适替代候选，按当前强制/可取消规则与实际威胁重新判断，不能虚构取消选项。")

    def _fusion_hosts(self):
        return [card for card in self._own("monster") if card["code"] in HOUSE
                and type(card.get("level")) is int and card["level"] >= 5
                and ((card.get("race") or self._metadata.get(card["code"], {}).get("race") or 0) & 0x2000)]

    def _followup(self, question, options, src, own_codes, hand_codes):
        changeover = [row for row in options if row["code"] == CHANGEOVER and row["operation"] == "Activate"
                      and row["description"] == CHANGEOVER * 16]
        bound = (question.get("kind") == "select_card" and src["status"] == "resolving"
                 and src["player"] == 0 and src["card"] == CHANGEOVER
                 and src["description"] == CHANGEOVER * 16 and src["location"] == 8)
        if SHEOU in own_codes and (changeover or bound):
            if self._output["status"] == "irrelevant":
                self._output["status"] = "resource_risk"
            existing = "耀光和贴身" if LADY in own_codes else "耀光"
            self._output["risks"].append(f"场上已有{existing}；不能把合法的再次融合自动当作净收益。优先保留终场，必要解场/保命或明确升级再比较；不要无收益消耗耀光去重做同一终场。")
            return
        if LADY not in own_codes:
            return
        houses = self._fusion_hosts()
        lower = [card for card in self._own("monster")
                 if self._metadata.get(card["code"], {}).get("dragonmaid")
                 and type(card.get("level")) is int and 1 <= card["level"] <= 4]
        if not houses or not lower:
            return
        house = sorted(houses, key=lambda card: (card["code"], card["sequence"]))[0]
        # Prefer a lower monster whose on-summon effect has already been observed;
        # using it as material does not claim that unlisted effects are unused.
        lower.sort(key=lambda card: ((card["code"], card["code"] * 16) not in self.used_effects,
                                     card["code"], card["sequence"]))
        material = lower[0]
        target_identities = [_identity(house, "monster"), _identity(material, "monster")]
        reason = "管家+下级融合耀光，保留贴身；不是用贴身换另一个融合怪兽"
        if question.get("kind") == "idle_action" and CHANGEOVER in hand_codes and changeover:
            self._output["status"] = "fusion_followup"
            for row in changeover:
                self._recommend(row, reason)
        elif bound:
            hint = integer(question.get("hint"))
            wanted = []
            if hint == 509:
                wanted = [row for row in options if row["controller"] == 0 and row["location"] == 64 and row["code"] == SHEOU]
            elif hint == 511:
                wanted = [row for row in options if any(all(row.get(key) == target[key] for key in target) for target in target_identities)]
            if wanted:
                self._output["status"] = "fusion_followup"
                for row in wanted:
                    self._recommend(row, reason)
        if self._output["status"] == "fusion_followup":
            self._output["continuation"] = f"本段目标：用场上{self._name(house['code'])}+{self._name(material['code'])}融合耀光，保留贴身；按每次合法候选选足素材，不能用旧题序号。更衣①没有卡名一回合一次限制，②回收的次数不能混算到①。"
            if not house.get("race"):
                self._output["continuation"] += "管家当前种族未收到，此处仅按卡库原始龙族规划，实际素材合法性由引擎确认。"
            self._output["fusion_materials"] = target_identities

    def _material_intent(self, question, own_codes):
        """An adjacent reply preserves intent only, never authenticates a source."""
        pending = self.pending
        if not pending:
            return
        if LADY in own_codes:
            pending["status"] = "lady_observed"
            return
        if pending["status"] != "intent_only":
            self.pending = None
            self._output["pending"] = None
            return
        qid = integer(question.get("id"))
        previous = integer(pending.get("last_question_id"))
        phase = self._state["phase"]
        src = source(question)
        values = candidates(question)
        allowed = (qid is not None and previous is not None and qid in (previous, previous + 1)
                   and self._state["turn"] == pending["turn"] and phase == pending["phase"]
                   and self._state["chain_depth"] == 0 and pending["material_questions"] < 4)
        material_question = (question.get("kind") == "select_card" and integer(question.get("hint")) == 503
                             and src["status"] == "unknown" and values
                             and all(row["controller"] == 0 and row["location"] in (4, 16) for row in values))
        placement = question.get("kind") == "select_place" and pending["material_questions"] > 0
        if not allowed or not (material_question or placement):
            self.pending = None
            self._output["pending"] = None
            return
        pairs = pending["material_pairs"]
        if material_question:
            # Match immutable candidate identities, not names, old indices, or
            # the generic banish hint alone. Still do not recommend an index.
            pairs = [pair for pair in pairs if any(
                all(row.get(key) == pair[zone][key] for key in pair[zone])
                for row in values for zone in ("field", "grave"))]
            if not pairs:
                self.pending = None
                self._output["pending"] = None
                return
            if qid != previous:
                pending["material_questions"] += 1
        pending["last_question_id"] = question["id"]
        self._output["status"] = "material_intent"
        self._output["material_pairs"] = pairs[:2]
        self._output["recommendations"] = []
        self._output["continuation"] = pending["continuation"]
        self._output["risks"].append(f"此前答复{pending['question_id']}选择了贴身，但这不是手续来源或执行确认。当前仅保留场墓材料目标，不推荐任何素材序号；若实际流程不同，立即按本题真实来源和合法候选重判。")

    def _remember_material_intent(self, question, selected):
        if not self.pending or self._output.get("status") != "material_intent" or question.get("kind") != "select_card":
            return
        chosen = [row for row in candidates(question) if str(row["index"]) in selected]
        pairs = [pair for pair in self.pending["material_pairs"] if all(any(
            all(row.get(key) == pair[zone][key] for key in pair[zone]) for zone in ("field", "grave")) for row in chosen)]
        if chosen and pairs:
            self.pending["material_pairs"] = pairs
        else:
            self.pending = None

    def record(self, question, answer, status="answered"):
        if not self._question or question.get("id") != self._question.get("id") or status != "answered":
            return self.evidence()
        selected = {part.strip() for part in str(answer).split(",")}
        self._remember_material_intent(question, selected)
        chosen = [row for row in self._output.get("recommendations", []) if row["index"] in selected]
        if question.get("kind") == "idle_action" and any(row["code"] == LADY and row["operation"] == "SpSummon" for row in chosen):
            self.pending = {"question_id": question["id"], "answer": str(answer), "card": LADY,
                            "last_question_id": question["id"], "turn": self.turn, "phase": self._state["phase"],
                            "operation_id": f"idle:{question['id']}:{answer}", "material_questions": 0,
                            "status": "intent_only", "material_pairs": copy.deepcopy(self._output["material_pairs"]),
                            "continuation": self._output["continuation"]}
        self._output["pending"] = self.pending
        return self.evidence()

    def evidence(self):
        return copy.deepcopy(self._output)

    def _render(self):
        lines = ["【贴身资源规划：建议而非强制动作】", "先比较对手威胁、必要解场与终场价值；所有步骤仍限当前合法候选。"]
        for pair in self._output["material_pairs"][:2]:
            label = decode_attribute(pair["attribute"])
            lines.append(f"候选资源对：场上{self._name(pair['field']['code'])}（{label}{pair['levels'][0]}）+墓地{self._name(pair['grave']['code'])}（{label}{pair['levels'][1]}）。"
                         + ("属性/种族有缺失，使用卡库原始值，不能冒充当前值；" if pair["uses_static_identity"] else "属性/种族采用当前查询值；")
                         + "这是资源规划，不证明这两张当前一定能合法组成手续。")
        if self._output["recommendations"]:
            lines.append("当前合法候选内优先比较：" + "；".join(f"序号{row['index']} {self._name(row['code'])}：{row['reason']}" for row in self._output["recommendations"][:6]))
        lines.extend(self._output["risks"])
        if self._output["continuation"]:
            lines.append(self._output["continuation"])
        used = sorted(self.used_cards)
        if used:
            lines.append("本回合已观察到发动的我方卡号：" + str(used) + "；包含被无效的发动，未列卡/效果次数未知。")
        # Keep whole statements; never truncate a caveat or condition midway.
        result = []
        for line in lines:
            if len("\n".join(result + [line])) <= self.max_chars:
                result.append(line)
        return "\n".join(result)
