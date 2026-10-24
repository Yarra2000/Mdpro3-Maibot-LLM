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
from .board_state import droll_active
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
    elif key == "droll_active":
        if type(arg) is not bool:
            raise ValueError("锁鸟条件必须为布尔值")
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
            if not isinstance(action, dict):raise ValueError("路线动作必须为对象")
            optional_sources = {"source_descriptions", "source_locations", "source_statuses"}
            _exact(action, {"kinds", "cards", "operation", "source", "hints", "locations", "descriptions", "when", "confirm", "optional"} | (set(action) & optional_sources))
            if type(action["optional"]) is not bool:
                raise ValueError("可选资源动作必须为布尔值")
            _refs(action["kinds"], KINDS); _refs(action["cards"], refs)
            _refs(action["source"], refs, empty=True)
            _refs(action["locations"], {1, 2, 4, 8, 16, 32, 64}, empty=True)
            for key in ("hints", "descriptions"):
                if not isinstance(action[key], list) or len(action[key]) > 8:
                    raise ValueError("路线动作数字列表无效")
                for item in action[key]:_number(item, -1, 2**31-1)
            if set(action) & optional_sources:
                if set(action["kinds"]) != {"select_card"} or not action["source"]:
                    raise ValueError("来源效果约束只用于已绑定来源的选卡动作")
                if "source_descriptions" in action:
                    values = action["source_descriptions"]
                    if not isinstance(values, list) or not 1 <= len(values) <= 8:
                        raise ValueError("来源效果描述列表无效")
                    for value in values:_number(value, 0, 2**31-1)
                if "source_locations" in action:_refs(action["source_locations"], {1,2,4,8,16,32,64})
                if "source_statuses" in action:_refs(action["source_statuses"], {"resolving", "activating"})
                if "activating" in action.get("source_statuses", []) and (not action.get("source_descriptions") or not action.get("source_locations")):
                    raise ValueError("发动手续选卡必须绑定来源效果描述和来源区域")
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
    if key == "droll_active":
        active = droll_active(state)
        return None if active is None else active == arg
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
                result.append({"index":parts[0],"code":integer(parts[1],0),"operation":parts[2],"description":integer(parts[3]),"controller":0,"location":None})
        return result
    if kind=="chain_action":return [{**v,"operation":"Activate"} for v in activation_options(question) if v["index"] in menu]
    if kind=="select_effectyn":
        return [{"index":"1","code":integer(question.get("card"),0),"operation":"Activate","description":integer(question.get("effect_description")),"controller":integer(question.get("effect_player")),"location":integer(question.get("effect_location"))}] if "1" in menu else []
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


class ComboRouteEngine:
    """One instance per BrainBridge. All progress is observational, not causal proof."""
    def __init__(self, knowledge):
        self.routes=[(r,json.loads(r.plan)) for r in knowledge.recipes if r.plan]
        self.revision=getattr(knowledge,"revision","")
        self.max_chars=min(max(getattr(knowledge,"max_chars",1800),512),1800)
        self.reset("new_duel")

    def reset(self, reason):
        self.names={}
        self.turn=None;self.seq=0;self.pending=None;self.current=None
        self.progress={};self.blocked={};self.completed=set();self.activations={}
        self.journal=deque(maxlen=64);self.status=reason;self.recommendations=[];self.gap=False
        self.reservations=[];self.goals=[]
        self._question_id=None

    def _note(self, event, **values):
        self.journal.append({"event":event,"turn":self.turn,**values})

    def evidence(self):
        return copy.deepcopy({"mode":"guided","revision":self.revision,"status":self.status,"active":self.current,
            "progress":self.progress,"pending":self.pending,"recommendations":self.recommendations,
            "reservations":self.reservations,
            "goals":self.goals,
            "observed_activations":self.activations,"history_gap":self.gap,"recent":list(self.journal)[-6:]})

    def render(self, question, board):
        self.recommendations=[];self.reservations=[];self.goals=[];self.current=None;self._question_id=question.get("id")
        if question.get("kind")=="select_turn_order":
            self.reset("pregame_reset");return ""
        if board is None:
            self.pending=None;self.status="state_unavailable"
            return "【Combo路线进度】实时局面缺失或无效，暂停路线推进；不从旧区域行猜测资源。"
        state=board.data
        if self.turn is not None and (state["turn"]<self.turn or state["event_seq"]<self.seq):self.reset("new_game_reset")
        if self.turn!=state["turn"]:
            self.pending=None;self.progress={};self.blocked={};self.completed=set();self.activations={}
        self.turn=state["turn"]
        events=[e for e in state["events"] if e["seq"]>self.seq]
        self.gap=bool((events and events[0]["seq"]>self.seq+1) or state["event_seq"]>self.seq and not events)
        if self.gap:self._note("observation_gap")
        if self.pending and self.gap:self.pending["history_gap"]=True
        for event in events:
            card=event.get("card",{})
            if event["turn"]==self.turn and event["kind"]=="chain_activated" and event["player"]==0 and card.get("known"):
                key=str(card["code"]);self.activations[key]=self.activations.get(key,0)+1
        for player in state["players"]:
            if player["side"]==0:
                self.names.update({c["code"]:c.get("name","") for cards in player["zones"].values() for c in cards if c["known"]})
        if self.pending:
            pending=self.pending
            if condition(pending["expected"],state) is True:
                self._note("checkpoint_observed",route=pending["route"],node=pending["node"],question_id=pending["question_id"])
                self.pending=None
            else:
                activations=[e["seq"] for e in events if e["kind"]=="chain_activated" and e["player"]==0 and e.get("card",{}).get("code")==pending["source"]]
                if activations:pending["activation_seq"]=max(activations)
                if not pending["history_gap"] and state["chain_depth"]==0 and pending["activation_seq"] is not None and any(e["kind"]=="chain_end" and e["seq"]>pending["activation_seq"] for e in events):
                    if not pending["optional"]:
                        self.blocked[(pending["route"],pending["node"])]=True
                    self._note("expected_resource_not_observed",route=pending["route"],node=pending["node"],optional=pending["optional"],reason="连锁结束但资源检查点未达成；原因未知，不宣称一定被无效")
                    self.pending=None
        self.seq=state["event_seq"]
        legal=legal_actions(question);choices=[]
        for recipe,plan in self.routes:
            if recipe.identifier in self.completed:continue
            if int(state["phase"]) not in recipe.phases or recipe.turn_player!="either" and (recipe.turn_player=="self")!=(state["turn_player"]==0):continue
            known=self.progress.get(recipe.identifier)
            if known is None and condition(plan["entry"],state) is not True:continue
            nodes={n["id"]:n for n in plan["nodes"]};cursor=known or plan["start"]
            for _ in range(len(nodes)+1):
                if cursor in {"done","stop"}:break
                node=nodes[cursor]
                if condition(node["complete"],state) is True:
                    self._note("resource_checkpoint",route=recipe.identifier,node=cursor);cursor=node["next"];continue
                if self.blocked.get((recipe.identifier,cursor)):
                    cursor=node["on_blocked"];continue
                branch=next((b for b in node["branches"] if condition(b["when"],state) is True),None)
                if branch:cursor=branch["next"];continue
                break
            self.progress[recipe.identifier]=cursor
            if cursor in {"done","stop"}:
                self.completed.add(recipe.identifier);self._note("route_"+cursor,route=recipe.identifier);continue
            node=nodes[cursor]
            if condition(node["requires"],state) is not True:continue
            if len(self.goals) < 2:
                self.goals.append({"route":recipe.identifier,"node":node["id"],"goal":node["title"],
                                   "protect":list(node["protect"]),
                                   "unbound_selection":question.get("kind")=="select_card" and source(question)["status"]=="unknown"})
            if node['protect'] and len(self.reservations)<2:
                known=[c['code'] for zone in ('hand','monster') for c in state['players'][0]['zones'][zone] if c['known'] and c['code'] in node['protect']]
                hand={c['code'] for c in state['players'][0]['zones']['hand'] if c['known']}
                costs=[c['index'] for c in legal if c['code'] in node['protect'] and c['code'] in hand and c['operation']=='Activate']
                self.reservations.append({'route':recipe.identifier,'goal':node['title'],'known_materials':known,'potential_hand_effects':costs})
            recs=[]
            for candidate in legal:
                action=next((a for a in node["actions"] if matches(a,candidate,question,state)),None)
                if action is not None:recs.append({**candidate,"expected":action["confirm"],"optional":action["optional"]})
            if recs:choices.append((recipe,node,recs))
        if not choices:
            self.status="awaiting_confirmation" if self.pending else "no_matching_action"
            return self._bounded(self._render_status())
        recipe,node,recs=choices[0]
        self.current={"route":recipe.identifier,"node":node["id"],"goal":node["title"]}
        self.recommendations=[{**c,"route":recipe.identifier,"node":node["id"]} for c in recs]
        self.status="guided_choice"
        protect="、".join(f"{self.names.get(c) or '卡'}[{c}]" for c in node["protect"])
        lines=["【Combo路线引擎：当前步骤】",f"路线 {recipe.identifier}｜检查点 {node['id']}：{node['title']}",
               "当前候选内的路线建议："+"；".join(f"序号{c['index']}，卡号{c['code']}，{c['operation'] or '选择此卡'}" for c in recs)]
        if protect:lines.append("后续所需资源："+protect+"；不要为无收益效果耗尽，合法融合等计划内消耗需另行核对。")
        lines.extend(["这只是候选匹配建议，不保证路线最优；模型可因威胁、代价或更好分支改选。不能据此跳过强制效果或合法性检查。",self._render_status()])
        return self._bounded("\n".join(lines))

    def _bounded(self, text):
        suffix="\n（路线提示已截断；下文完整局面与合法候选仍保留）"
        return text if len(text)<=self.max_chars else text[:self.max_chars-len(suffix)]+suffix

    def _render_status(self):
        lines=["【Combo路线进度】状态："+self.status]
        if self.pending:
            lines.append(f"已写答复 {self.pending['question_id']}，等待资源检查点；不代表引擎已执行或效果已结算。")
            lines.append(f"上次答复所指向的待验证目标：{self.pending['goal']}；这只是此前选择的意图，当前是否仍可达成须按真实局面和合法候选核对。")
        if self.activations:lines.append("本回合已观察到我方发动（卡号:次数）："+json.dumps(self.activations,ensure_ascii=False)+"；包含可能被无效的发动，不能当作效果成功次数，未列效果次数未知。")
        if self.gap:lines.append("事件窗口存在缺口，不能据此认定没有用过效果，也不据缺失事件断言被无效。")
        if self.status != "guided_choice":
            for goal in self.goals:
                lines.append(f"待完成路线目标 {goal['route']} / {goal['node']}：{goal['goal']}；这只是目标，尚未确认完成。")
                if goal['protect']:lines.append("该步骤需保留资源卡号："+str(goal['protect'])+"；仅目标内的合法素材消耗另行核对。")
                if goal['unbound_selection']:
                    lines.append("当前无法可靠绑定这次召唤手续的来源，未推荐素材序号；请依据真实合法候选核对上述目标所需素材，不把上次模型答复当成已执行动作。")
        for reserve in self.reservations:
            lines.append(f"资源保护 {reserve['route']}：为目标“{reserve['goal']}”保留对应资源，当前手牌/场上已知候选{reserve['known_materials']}。计划内素材消耗仍由引擎合法组合决定。")
            if reserve['potential_hand_effects']:
                lines.append(f"候选{reserve['potential_hand_effects']}涉及所保留资源的手卡效果；先核对丢弃等代价是否会切断融合或后续路线。出现致命威胁或更好路线时可重新规划。")
        for item in list(self.journal)[-2:]:lines.append("进度记录："+json.dumps(item,ensure_ascii=False))
        return "\n".join(lines)

    def record(self, question, answer, status="answered"):
        if question.get("id")!=self._question_id:return self.evidence()
        self._note("answer_"+status,question_id=question.get("id"),answer=answer)
        if status!="answered":return self.evidence()
        chosen={v.strip() for v in str(answer).split(',')}
        matched=[c for c in self.recommendations if c["index"] in chosen]
        if matched and self.current:
            src=source(question)["card"] if question.get("kind")=="select_card" else matched[0]["code"]
            self.pending={**self.current,"question_id":question.get("id"),"expected":matched[0]["expected"],"optional":matched[0]["optional"],"source":src,"activation_seq":None,"history_gap":False}
            self.status="awaiting_confirmation"
        elif self.recommendations:
            self._note("model_chose_other",route=self.current["route"],node=self.current["node"],answer=answer)
        return self.evidence()
