"""Per-duel Combo checkpoints and legal-menu guidance; never asserts engine execution.

Plans contain data only. No expressions, Python evaluation or model-written code.
The game engine remains authoritative and the model retains the final choice.
"""
from __future__ import annotations

from collections import deque
import copy
import json
import re

from .activation_context import activation_options
from .board_state import ZONE_LOCATIONS
from .selection_context import candidates, integer, source

ZONES = {"hand", "monster", "spell", "grave", "banished"}
KINDS = {"idle_action", "chain_action", "select_effectyn", "select_card"}
OPERATIONS = {"", "Summon", "SpSummon", "Activate", "SetSpell"}


def _exact(value, keys):
    if not isinstance(value, dict) or set(value) != set(keys):
        raise ValueError("路线计划字段缺失或含未知字段")


def _number(value, lo=0, hi=10000):
    if type(value) is not int or not lo <= value <= hi:
        raise ValueError("路线计划数值无效")


def _refs(value, refs, *, empty=False):
    if not isinstance(value, list) or len(value) > 32 or (not empty and not value) or any(type(v) not in {str,int} for v in value) or len(set(value)) != len(value) or not set(value) <= refs:
        raise ValueError("路线计划引用无效")


def validate_condition(value, refs, depth=0):
    if depth > 5 or not isinstance(value, dict) or len(value) != 1:
        raise ValueError("路线条件无效或嵌套过深")
    key, arg = next(iter(value.items()))
    if key in {"all", "any"}:
        if not isinstance(arg, list) or len(arg) > 8:
            raise ValueError("路线条件列表无效")
        for child in arg:
            validate_condition(child, refs, depth+1)
    elif key == "not":
        validate_condition(arg, refs, depth+1)
    elif key == "cards":
        _exact(arg, {"refs", "zones", "min", "max"})
        _refs(arg["refs"], refs)
        _refs(arg["zones"], ZONES)
        _number(arg["min"], 0, 100); _number(arg["max"], arg["min"], 100)
    elif key == "phases":
        _refs(arg, {1, 2, 4, 8, 16, 32, 64, 128, 256, 512})
    elif key == "chain_empty":
        if type(arg) is not bool:
            raise ValueError("连锁条件必须为布尔值")
    else:
        raise ValueError("未知路线条件")


def validate_plan(plan, refs):
    _exact(plan, {"entry", "start", "nodes"})
    validate_condition(plan["entry"], refs)
    nodes = plan["nodes"]
    if not isinstance(nodes, list) or not 1 <= len(nodes) <= 12:
        raise ValueError("路线节点数量无效")
    ids = [n.get("id") for n in nodes if isinstance(n, dict)]
    if len(ids) != len(nodes) or any(not isinstance(i, str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,63}",i) or i in {"done","stop"} for i in ids) or len(set(ids)) != len(ids) or plan["start"] not in ids:
        raise ValueError("路线节点标识无效")
    destinations = set(ids) | {"done", "stop"}
    for node in nodes:
        _exact(node, {"id", "title", "requires", "complete", "actions", "branches", "next", "on_blocked", "protect"})
        if not isinstance(node["title"], str) or not 1 <= len(node["title"]) <= 180 or any(ord(c)<32 for c in node["title"]):
            raise ValueError("路线节点标题无效")
        for key in ("requires", "complete"):
            validate_condition(node[key], refs)
        _refs(node["protect"], refs, empty=True)
        if node["next"] not in destinations or node["on_blocked"] not in destinations:
            raise ValueError("路线转移引用无效")
        if not isinstance(node["branches"], list) or len(node["branches"]) > 4:
            raise ValueError("路线分支数量无效")
        for branch in node["branches"]:
            _exact(branch, {"when", "next"}); validate_condition(branch["when"], refs)
            if branch["next"] not in destinations:
                raise ValueError("路线分支引用无效")
        if not isinstance(node["actions"], list) or len(node["actions"]) > 12:
            raise ValueError("路线动作数量无效")
        for action in node["actions"]:
            required = {"kinds", "cards", "operation", "source", "hints", "locations", "descriptions", "when", "confirm", "optional"}
            extensions = {"source_descriptions", "source_statuses", "source_locations"}
            if not isinstance(action, dict) or not required <= action.keys() or action.keys() - required - extensions:
                raise ValueError("路线动作字段缺失或含未知字段")
            if type(action["optional"]) is not bool:
                raise ValueError("可选资源动作必须为布尔值")
            _refs(action["kinds"], KINDS); _refs(action["cards"], refs)
            _refs(action["source"], refs, empty=True)
            _refs(action["locations"], {1, 2, 4, 8, 16, 32, 64}, empty=True)
            for key in ("hints", "descriptions", "source_descriptions"):
                values = action.get(key, [])
                if not isinstance(values, list) or len(values) > 8:
                    raise ValueError("路线动作数字列表无效")
                for item in values:_number(item, -1, 2**31-1)
            if extensions & action.keys():
                if action["kinds"] != ["select_card"] or not action["source"]:
                    raise ValueError("来源约束仅用于明确来源的选卡动作")
                if "source_statuses" in action:
                    _refs(action["source_statuses"], {"resolving", "activating"})
                    if "activating" in action["source_statuses"] and (not action.get("source_descriptions") or not action.get("source_locations")):
                        raise ValueError("发动手续选卡必须绑定来源效果和来源区域")
                if "source_locations" in action:
                    _refs(action["source_locations"], {1, 2, 4, 8, 16, 32, 64})
            if action["operation"] not in OPERATIONS:
                raise ValueError("未知路线动作类型")
            if "select_card" in action["kinds"] and (not action["source"] or not action["hints"] or not action["locations"]):
                raise ValueError("选卡路线必须绑定来源、用途和候选区域")
            validate_condition(action["when"], refs)
            validate_condition(action["confirm"], refs)
    # Each progression path must terminate. Waiting belongs to a pending action,
    # never to a self-loop that silently runs forever.
    visited, visiting = set(), set()
    def visit(identifier):
        if identifier in {"done", "stop"} or identifier in visited:return
        if identifier in visiting:raise ValueError("路线转移包含环")
        visiting.add(identifier)
        node = nodes[ids.index(identifier)]
        for target in [node["next"], node["on_blocked"]] + [b["next"] for b in node["branches"]]:visit(target)
        visiting.remove(identifier);visited.add(identifier)
    for identifier in ids:visit(identifier)


def compile_plan(plan, cards):
    """Resolve aliases once, retain an immutable serialized snapshot in Recipe."""
    def walk(value, key=""):
        if isinstance(value, dict):return {k:walk(v,k) for k,v in value.items()}
        if isinstance(value, list):
            if key in {"refs", "cards", "source", "protect"}:return [cards[v]["code"] for v in value]
            return [walk(v) for v in value]
        return value
    return json.dumps(walk(plan), ensure_ascii=False, sort_keys=True)


def condition(value, state):
    """Three-valued predicates. Unknown never satisfies a requirement or its negation."""
    key, arg = next(iter(value.items()))
    if key in {"all", "any"}:
        results = [condition(child,state) for child in arg]
        if key == "all":return False if False in results else None if None in results else True
        return True if True in results else None if None in results else False
    if key == "not":
        result=condition(arg,state);return None if result is None else not result
    if key == "phases":return state["phase"] in arg
    if key == "chain_empty":return (state["chain_depth"] == 0) == arg
    if key == "cards":
        player=state["players"][0];lower=0;unknown=False
        for zone in arg["zones"]:
            values=player["zones"][zone];count=player["counts"][zone]
            lower+=sum(c["known"] and c["code"] in arg["refs"] for c in values)
            unknown |= count is None or len(values)!=count or any(not c["known"] for c in values)
        if lower>arg["max"]:return False
        if unknown:return True if lower>=arg["min"] and arg["max"]==100 else None
        return arg["min"]<=lower<=arg["max"]
    return None


def legal_actions(question):
    """Only structured identities; never parse an action from a label/card name."""
    kind=question.get("kind");menu={line.partition(';')[0] for line in question.get("option","").splitlines()}
    if kind=="idle_action":
        result=[]
        for line in question.get("action_card","").splitlines():
            parts=line.split(';')
            if len(parts)==4 and parts[0] in menu:
                result.append({"index":parts[0],"code":integer(parts[1],0),"operation":parts[2],"description":integer(parts[3]),"controller":0,"location":None,"sequence":None})
        return result
    if kind=="chain_action":return [{**v,"operation":"Activate"} for v in activation_options(question) if v["index"] in menu]
    if kind=="select_effectyn":
        return [{"index":"1","code":integer(question.get("card"),0),"operation":"Activate","description":integer(question.get("effect_description")),"controller":integer(question.get("effect_player")),"location":integer(question.get("effect_location")),"sequence":integer(question.get("effect_sequence"))}] if "1" in menu else []
    if kind=="select_card":return [{**v,"index":str(v["index"]),"operation":"","description":None} for v in candidates(question) if str(v["index"]) in menu]
    return []


def matches(action, candidate, question, state):
    if question.get("kind") not in action["kinds"] or candidate["code"] not in action["cards"] or candidate["controller"]!=0:return False
    if action["operation"] and action["operation"]!=candidate["operation"]:return False
    if action["locations"] and candidate["location"] not in action["locations"]:return False
    if action["descriptions"] and candidate["description"] not in action["descriptions"]:return False
    if action["hints"] and integer(question.get("hint")) not in action["hints"]:return False
    if action["source"]:
        src=source(question)
        if src["status"] not in action.get("source_statuses", ["resolving"]) or src["player"]!=0 or src["card"] not in action["source"]:return False
        if action.get("source_descriptions") and src["description"] not in action["source_descriptions"]:return False
        if action.get("source_locations") and src["location"] not in action["source_locations"]:return False
    return condition(action["when"],state) is True


def _effect_identity(question, candidate):
    if question.get("kind") == "select_card":
        src = source(question)
        return {"card":src["card"], "description":src["description"], "location":src["location"],
                "chain_index":src["chain_index"], "sequence":None}
    return {"card":candidate["code"], "description":candidate.get("description"),
            "location":candidate.get("location"), "sequence":candidate.get("sequence"), "chain_index":None}


def _same_effect(previous, current):
    # A card ID alone cannot join two questions: one card may have several effects.
    if previous.get("card") != current.get("card") or previous.get("description") is None or current.get("description") is None:
        return False
    return all(previous.get(key) is None or current.get(key) is None or previous[key] == current[key]
               for key in ("description", "location", "sequence", "chain_index"))


class ComboRouteEngine:
    """One instance per BrainBridge. All progress is observational, not causal proof."""
    def __init__(self, knowledge):
        self.routes=[(r,json.loads(r.plan)) for r in knowledge.recipes if r.plan]
        self.revision=getattr(knowledge,"revision","")
        self.max_chars=min(max(getattr(knowledge,"max_chars",1800),512),1800)
        self.max_recipes=min(max(getattr(knowledge,"max_recipes",3),1),3)
        self.reset("new_duel")

    def reset(self, reason):
        previous_plan=getattr(self,"selected_plan",None)
        self.names={}
        self.turn=None;self.seq=0;self.pending=None;self.current=None
        self.progress={};self.blocked={};self.completed=set();self.activations={}
        self.journal=deque(maxlen=64);self.status=reason;self.recommendations=[];self.gap=False
        self.reservations=[]
        self.comparison_candidates=[];self.selected_plan=None
        self.selection_source=None;self.reevaluation_reason=reason if previous_plan else None
        self._question_id=None
        self._last_chain_end=0
        if previous_plan:self._note("plan_reevaluation",route=previous_plan["route"],reason=reason)

    def _note(self, event, **values):
        self.journal.append({"event":event,"turn":self.turn,**values})

    def evidence(self):
        return copy.deepcopy({"mode":"guided","revision":self.revision,"status":self.status,"active":self.current,
            "active_meaning":"first_displayed_candidate_not_model_selection",
            "comparison_candidates":self.comparison_candidates,"selected_plan":self.selected_plan,
            "selection_source":self.selection_source,"reevaluation_reason":self.reevaluation_reason,
            "progress":self.progress,"pending":self.pending,"recommendations":self.recommendations,
            "reservations":self.reservations,
            "observed_activations":self.activations,"history_gap":self.gap,"recent":list(self.journal)[-6:]})

    def render(self, question, board):
        self.recommendations=[];self.reservations=[];self.current=None;self.comparison_candidates=[];self._question_id=question.get("id")
        if question.get("kind")=="select_turn_order":
            self.reset("pregame_reset");return ""
        if board is None:
            had_selected_plan=bool(self.selected_plan)
            self.pending=None;self.status="state_unavailable"
            self.progress={};self.blocked={};self.completed=set()
            self._reevaluate("state_unavailable")
            reassessment="并重新评估计划" if had_selected_plan else ""
            return f"【Combo路线进度】实时局面缺失或无效，暂停路线推进{reassessment}；不从旧区域行猜测资源。"
        state=board.data
        if self.turn is not None and (state["turn"]<self.turn or state["event_seq"]<self.seq):self.reset("new_game_reset")
        if self.turn!=state["turn"]:
            self.pending=None;self.progress={};self.blocked={};self.completed=set();self.activations={}
            # Entering the first observed turn is initialization, not a change
            # to model intent. Preserve a real reset reason, if reset cleared a
            # selected plan, without manufacturing one for a cold start.
            if self.turn is not None:self._reevaluate("new_turn")
        self.turn=state["turn"]
        events=[e for e in state["events"] if e["seq"]>self.seq]
        self.gap=bool((events and events[0]["seq"]>self.seq+1) or state["event_seq"]>self.seq and not events)
        if self.gap:self._note("observation_gap")
        if self.pending and self.gap:self.pending["history_gap"]=True
        for event in events:
            card=event.get("card",{})
            if event["turn"]==self.turn and event["kind"]=="chain_activated" and event["player"]==0 and card.get("known"):
                key=str(card["code"]);self.activations[key]=self.activations.get(key,0)+1
            if event["kind"] == "chain_end":self._last_chain_end=event["seq"]
        for player in state["players"]:
            if player["side"]==0:
                self.names.update({c["code"]:c.get("name","") for cards in player["zones"].values() for c in cards if c["known"]})
        if self.pending:
            pending=self.pending
            if condition(pending["expected"],state) is True:
                self._note("checkpoint_observed",route=pending["route"],node=pending["node"],question_id=pending["question_id"])
                self.pending=None
            else:
                identity = pending.get("effect_identity", {})
                chain_matches = [(i, item) for i, item in enumerate(state["chain"], 1)
                                 if item["player"] == 0 and item["code"] == pending["source"]
                                 and all(identity.get(k) is None or identity[k] == item[k] for k in ("description", "location", "sequence"))
                                 and (identity.get("chain_index") is None or identity["chain_index"] == i)]
                if len(chain_matches) == 1:
                    identity["chain_index"] = chain_matches[0][0]
                activations=[e["seq"] for e in events if e["kind"]=="chain_activated" and e["player"]==0 and e.get("card",{}).get("code")==pending["source"]
                             and (not state["chain"] or len(chain_matches) == 1)
                             and (identity.get("location") is None or identity["location"] == ZONE_LOCATIONS.get(e.get("card", {}).get("zone")))
                             and (identity.get("sequence") is None or identity["sequence"] == e.get("card", {}).get("sequence"))]
                if activations:pending["activation_seq"]=max(activations)
                if not pending["history_gap"] and state["chain_depth"]==0 and pending["activation_seq"] is not None and any(e["kind"]=="chain_end" and e["seq"]>pending["activation_seq"] for e in events):
                    if not pending["optional"]:
                        self.blocked[(pending["route"],pending["node"])]=True
                    self._note("expected_resource_not_observed",route=pending["route"],node=pending["node"],optional=pending["optional"],reason="连锁结束但资源检查点未达成；原因未知，不宣称一定被无效")
                    self.pending=None
        self.seq=state["event_seq"]
        legal=legal_actions(question);choices=[];viable={};invalid={};rerouted={}
        for recipe,plan in self.routes:
            if recipe.identifier in self.completed:
                invalid[recipe.identifier]="plan_completed_or_stopped";continue
            if int(state["phase"]) not in recipe.phases or recipe.turn_player!="either" and (recipe.turn_player=="self")!=(state["turn_player"]==0):
                invalid[recipe.identifier]="plan_outside_current_window";continue
            known=self.progress.get(recipe.identifier)
            if known is None and condition(plan["entry"],state) is not True:continue
            nodes={n["id"]:n for n in plan["nodes"]};cursor=known or plan["start"]
            for _ in range(len(nodes)+1):
                if cursor in {"done","stop"}:break
                node=nodes[cursor]
                if condition(node["complete"],state) is True:
                    self._note("resource_checkpoint",route=recipe.identifier,node=cursor);cursor=node["next"];continue
                if self.blocked.get((recipe.identifier,cursor)):
                    rerouted[recipe.identifier]="plan_checkpoint_blocked"
                    cursor=node["on_blocked"];continue
                branch=next((b for b in node["branches"] if condition(b["when"],state) is True),None)
                if branch:
                    rerouted[recipe.identifier]="plan_branch_changed"
                    cursor=branch["next"];continue
                break
            self.progress[recipe.identifier]=cursor
            if cursor in {"done","stop"}:
                self.completed.add(recipe.identifier);self._note("route_"+cursor,route=recipe.identifier)
                invalid[recipe.identifier]="plan_"+cursor;continue
            node=nodes[cursor]
            # A route that has not reached its first checkpoint still needs its
            # entry resources; do not retain an old opening after those vanish.
            if cursor==plan["start"] and condition(plan["entry"],state) is not True:
                invalid[recipe.identifier]="plan_entry_resources_unavailable_or_unknown";continue
            if condition(node["requires"],state) is not True:
                invalid[recipe.identifier]="plan_resources_unavailable_or_unknown";continue
            viable[recipe.identifier]=(recipe,node)
            if node['protect']:
                known=[c['code'] for zone in ('hand','monster') for c in state['players'][0]['zones'][zone] if c['known'] and c['code'] in node['protect']]
                hand={c['code'] for c in state['players'][0]['zones']['hand'] if c['known']}
                costs=[c['index'] for c in legal if c['code'] in node['protect'] and c['code'] in hand and c['operation']=='Activate']
                self.reservations.append({'route':recipe.identifier,'goal':node['title'],'known_materials':known,'potential_hand_effects':costs})
            recs=[]
            for candidate in legal:
                action=next((a for a in node["actions"] if matches(a,candidate,question,state)),None)
                if action is not None:recs.append({**candidate,"expected":action["confirm"],"optional":action["optional"]})
            if recs:choices.append((recipe,node,recs,nodes))
        selected=self.selected_plan and self.selected_plan["route"]
        if selected and selected not in viable:
            self._reevaluate(invalid.get(selected,"plan_no_longer_matches"))
        elif selected in rerouted:
            self._reevaluate(rerouted[selected])
        elif selected:
            self.selected_plan.update(node=viable[selected][1]["id"],checkpoint=viable[selected][1]["title"])
        selected=self.selected_plan and self.selected_plan["route"]
        # Retained intent changes presentation order only, never legal actions.
        choices.sort(key=lambda choice:choice[0].identifier!=selected)
        self.reservations.sort(key=lambda item:item["route"]!=selected)
        self.reservations=self.reservations[:2]
        if not choices:
            self.status="awaiting_confirmation" if self.pending else "no_matching_action"
            return self._bounded(self._render_status())
        self.status="guided_choice"
        return self._render_comparison(choices,state)

    def _reevaluate(self, reason):
        if self.selected_plan:
            self._note("plan_reevaluation",route=self.selected_plan["route"],reason=reason)
            self.reevaluation_reason=reason
        else:
            self.reevaluation_reason=None
        self.selected_plan=None;self.selection_source=None

    @staticmethod
    def _clip(text, limit):
        return text if len(text)<=limit else text[:limit-1]+"…"

    def _candidate(self, recipe, node, recs, nodes, state):
        def destination(identifier):
            return nodes[identifier]["title"] if identifier in nodes else {"done":"观察到资源检查点后结束本路线，不保证终场收益","stop":"停止本路线，按完整局面重新规划"}[identifier]
        known=[c["code"] for zone in ("hand","monster") for c in state["players"][0]["zones"][zone] if c["known"] and c["code"] in node["protect"]]
        return {"route":recipe.identifier,"goal":getattr(recipe,"title",recipe.identifier),
                "node":node["id"],"checkpoint":node["title"],
                "legal_indices":[c["index"] for c in recs],"shown_indices":[],
                "protect":node["protect"],"known_materials":known,
                "next_goal":destination(node["next"]),"on_blocked":destination(node["on_blocked"]),
                "retained_selection":bool(self.selected_plan and self.selected_plan["route"]==recipe.identifier)}

    def _candidate_text(self, candidate, compact=False):
        width=18 if compact else 48
        # Keep whole menu indices. An index omitted to fit the hint is not an
        # explicitly advertised plan action, even though it remains legal.
        shown=[]
        for index in candidate["legal_indices"]:
            if len(",".join(shown+[index]))>(54 if compact else 120):break
            shown.append(index)
        candidate["shown_indices"]=shown
        omitted=len(candidate["legal_indices"])-len(shown)
        resources=",".join(map(str,dict.fromkeys(candidate["known_materials"]))) or "未观察到指定素材"
        if not candidate["protect"]:resources="路线未指定；不表示资源可随意消耗"
        text="\n".join([
            f"plan={candidate['route']}｜目标：{self._clip(candidate['goal'],width)}",
            f"检查点 {candidate['node']}：{self._clip(candidate['checkpoint'],width)}",
            "当前合法匹配序号："+",".join(shown)+(f"（另{omitted}项未展示，可按完整候选自主选择）" if omitted else ""),
            "需留资源："+self._clip(resources,54 if compact else 90)+( "（材料备选，不要求每张都保留）" if candidate["protect"] else ""),
            "后续目标："+self._clip(candidate["next_goal"],width),
            "受阻退路："+self._clip(candidate["on_blocked"],width)])
        candidate["display_truncated"]=bool(omitted or any(len(candidate[k])>width for k in ("goal","checkpoint","next_goal","on_blocked")) or len(resources)>(54 if compact else 90))
        return text

    def _render_comparison(self, choices, state):
        header=[f"【Combo路线引擎：当前步骤】可比较计划（最多{self.max_recipes}条）",
                "顺序不是收益排名；按威胁、代价与退路比较，不保证最优或完成。确认计划可在答案后附 plan=路线ID；也可自主改选。"]
        if self.selected_plan:
            header.append(f"本回合模型已选：{self.selected_plan['route']}；需结合当前局面核对。")
        if self.reevaluation_reason:
            header.append("重新评估："+self.reevaluation_reason)
        text="\n".join(header);truncated=False
        suffix="\n（路线提示已截断；完整局面与合法候选仍保留）"
        for recipe,node,recs,nodes in choices[:self.max_recipes]:
            candidate=self._candidate(recipe,node,recs,nodes,state)
            block=self._candidate_text(candidate)
            if len(text)+len(block)+len(suffix)+1>self.max_chars:
                block=self._candidate_text(candidate,compact=True)
            if len(text)+len(block)+len(suffix)+1>self.max_chars:
                truncated=True;break
            text+="\n"+block;self.comparison_candidates.append(candidate)
            self.recommendations.extend({**c,"route":recipe.identifier,"node":node["id"]} for c in recs)
            truncated |= candidate["display_truncated"]
        if self.comparison_candidates:
            first=self.comparison_candidates[0]
            self.current={"route":first["route"],"node":first["node"],"goal":first["checkpoint"]}
        status=self._render_status()
        if len(text)+len(status)+len(suffix)+1<=self.max_chars:text+="\n"+status
        else:truncated=True
        if len(choices)>len(self.comparison_candidates):truncated=True
        return text+(suffix if truncated else "")

    def _bounded(self, text):
        suffix="\n（路线提示已截断；下文完整局面与合法候选仍保留）"
        return text if len(text)<=self.max_chars else text[:self.max_chars-len(suffix)]+suffix

    def _render_status(self):
        lines=["【Combo路线进度】状态："+self.status]
        if self.selected_plan:lines.append(f"本回合模型明确选择 {self.selected_plan['route']}，当前检查点 {self.selected_plan['node']}；当前窗口没有匹配建议时仍需独立响应。")
        if self.reevaluation_reason:lines.append("计划需重新评估："+self.reevaluation_reason)
        if self.pending:lines.append(f"已写答复 {self.pending['question_id']}，等待资源检查点；不代表引擎已执行或效果已结算。")
        if self.activations:lines.append("本回合已观察到我方发动（卡号:次数）："+json.dumps(self.activations,ensure_ascii=False)+"；包含可能被无效的发动，不能当作效果成功次数，未列效果次数未知。")
        if self.gap:lines.append("事件窗口存在缺口，不能据此认定没有用过效果，也不据缺失事件断言被无效。")
        for reserve in self.reservations:
            lines.append(f"资源保护 {reserve['route']}：当前手牌/场上已知材料候选{reserve['known_materials']}；这是备选资源组，不要求每张都保留。融合本身的素材消耗仍由引擎合法组合决定。")
            if reserve['potential_hand_effects']:
                lines.append(f"候选{reserve['potential_hand_effects']}涉及所保留大龙的手卡效果；先核对丢弃等代价是否会切断融合。出现致命威胁或更好路线时可重新规划。")
        for item in list(self.journal)[-2:]:lines.append("进度记录："+json.dumps(item,ensure_ascii=False))
        return "\n".join(lines)

    def record(self, question, answer, status="answered", plan_id=None):
        if question.get("id")!=self._question_id:return self.evidence()
        self._note("answer_"+status,question_id=question.get("id"),answer=answer)
        if status!="answered":return self.evidence()
        values=[v.strip() for v in str(answer).split(',')];chosen=set(values)
        # A partial intersection is not a matching multi-card answer.
        valid=bool(values) and len(chosen)==len(values) and all(re.fullmatch(r"\d+",v) for v in values)
        if question.get("kind")=="select_card":
            lo=integer(question.get("min"),1);hi=integer(question.get("max"),1)
            valid=valid and lo is not None and hi is not None and lo<=len(values)<=hi
        else:valid=valid and len(values)==1
        compatible=[c for c in self.comparison_candidates if valid and chosen<=set(c["legal_indices"])]
        explicit=next((c for c in compatible if c["route"]==plan_id and chosen<=set(c["shown_indices"])),None)
        if plan_id is not None:
            if explicit:
                previous=self.selected_plan and self.selected_plan["route"]
                self.selected_plan={"route":explicit["route"],"goal":explicit["goal"],"node":explicit["node"],"checkpoint":explicit["checkpoint"],"turn":self.turn,"question_id":question.get("id")}
                self.selection_source="explicit_model_plan";self.reevaluation_reason=None
                self._note("plan_switched" if previous and previous!=plan_id else "plan_selected",route=plan_id,previous=previous,question_id=question.get("id"))
            else:
                reason="plan_not_displayed" if not any(c["route"]==plan_id for c in self.comparison_candidates) else "answer_not_advertised_for_plan"
                self._note("plan_selection_rejected",route=plan_id,reason=reason,answer=answer)
        selected=self.selected_plan and self.selected_plan["route"]
        retained=next((c for c in compatible if c["route"]==selected),None)
        candidate=explicit or retained or (compatible[0] if compatible else None)
        if selected and not retained and not explicit:
            self.reevaluation_reason="action_deviates_from_selected_plan"
            self._note("selected_plan_deviation",route=selected,answer=answer,reason="保留此前意图供重评，不改写模型动作，也不把偏离自动判错")
        matched=[c for c in self.recommendations if candidate and c["route"]==candidate["route"] and c["index"] in chosen]
        if matched:
            src=source(question)["card"] if question.get("kind")=="select_card" else matched[0]["code"]
            identity = _effect_identity(question, matched[0])
            previous = self.pending
            continuation = bool(previous and question.get("kind") == "select_card"
                                and previous["route"] == candidate["route"] and previous["node"] == candidate["node"]
                                and previous.get("chain_epoch") == self._last_chain_end
                                and _same_effect(previous.get("effect_identity", {}), identity))
            if continuation:
                identity = {key: value if value is not None else previous["effect_identity"].get(key)
                            for key, value in identity.items()}
            expected=[]
            for item in matched:
                if item["expected"] not in expected:expected.append(item["expected"])
            self.pending={"route":candidate["route"],"node":candidate["node"],"goal":candidate["checkpoint"],
                          "question_id":question.get("id"),"expected":expected[0] if len(expected)==1 else {"all":expected},
                          "optional":all(c["optional"] for c in matched),"source":src,
                          "effect_identity":identity,"chain_epoch":self._last_chain_end,
                          "activation_seq":previous["activation_seq"] if continuation else None,
                          "history_gap":previous["history_gap"] if continuation else False,
                          "intent_source":"explicit_model_plan" if explicit else "retained_model_plan" if retained else "action_match_only"}
            self.status="awaiting_confirmation"
        elif self.recommendations:
            self._note("model_chose_other",route=self.current["route"],node=self.current["node"],answer=answer)
        return self.evidence()
