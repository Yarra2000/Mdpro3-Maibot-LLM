"""LAB ONLY: frozen experimental code; production duels must not import this module.

Bounded per-duel feedback and model-authored plans, never execution authority."""
from __future__ import annotations

import copy
import json
import unicodedata

from ..duel.selection_context import candidates, candidate_location


PLAN_LIMITS = {"goal": 160, "next_step": 160, "abandon_if": 200}
PLAN_KEYS = frozenset((*PLAN_LIMITS, "preserve"))
GUARD_REASONS = {
    "preserve_effective_lady_or_sheou_on_changeover_recovery": "回收改选合法下级，保留有效贴身或耀光",
    "avoid_ladys_summon_consuming_only_effective_lady_or_sheou": "避免以仅有的有效贴身或耀光再做贴身",
    "avoid_changeover_recovery_bouncing_only_effective_lady_or_sheou": "避免发动只能弹走有效贴身或耀光的更衣回收",
}
FAILURES = {
    "timeout": "模型超时，桥接未写答复",
    "model_unavailable": "模型不可用，桥接未写答复",
    "invalid_answer": "回答未通过候选或格式校验，桥接未写答复",
    "write_failed": "答复文件写入失败",
    "unsupported_kind": "问题类型不支持，桥接未写答复",
}


def _clean(value):
    return " ".join("".join(c for c in value if unicodedata.category(c) not in {"Cc", "Cf", "Cs"}
                            or c in "\n\r\t").split())


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate_key")
        result[key] = value
    return result


def _plan(value):
    if not isinstance(value, dict) or value.keys() != PLAN_KEYS:
        raise ValueError("plan_schema_invalid")
    result = {}
    for key, limit in PLAN_LIMITS.items():
        text = value[key]
        if not isinstance(text, str) or not text or len(text) > limit:
            raise ValueError("plan_field_invalid_or_oversized")
        result[key] = _clean(text)
        if not result[key]:
            raise ValueError("plan_field_empty")
    preserve = value["preserve"]
    if not isinstance(preserve, list) or len(preserve) > 4:
        raise ValueError("plan_preserve_invalid")
    if any(not isinstance(v, str) or not v or len(v) > 80 or not _clean(v) for v in preserve):
        raise ValueError("plan_preserve_invalid")
    result["preserve"] = list(dict.fromkeys(_clean(v) for v in preserve))
    if len(json.dumps(result, ensure_ascii=False)) > 900:
        raise ValueError("plan_total_oversized")
    return result


def parse_decision_envelope(raw):
    """Parse optional {answer: string, plan: object|null}; keep old replies intact.

    A bad plan never discards a valid answer. A bad answer is never guessed.
    Limits reject entire plan fields rather than silently cutting conditions.
    """
    result = {"answer": "", "plan": None, "plan_present": False, "error": ""}
    if not isinstance(raw, str):
        return {**result, "error": "answer_type_invalid"}
    text = raw.strip()
    if text.startswith("```") and text.endswith("```"):
        lines = text.splitlines()
        if lines[0].strip().lower() in {"```", "```json"}:
            text = "\n".join(lines[1:-1]).strip()
    if not text.startswith("{"):
        return {**result, "answer": raw}
    try:
        if len(text) > 8192:
            raise ValueError("envelope_oversized")
        obj = json.loads(text, object_pairs_hook=_unique)
        if not isinstance(obj, dict) or obj.keys() - {"answer", "plan"} or "answer" not in obj:
            raise ValueError("envelope_schema_invalid")
        if not isinstance(obj["answer"], str) or not obj["answer"].strip() or len(obj["answer"]) > 1024:
            raise ValueError("answer_type_or_length_invalid")
        result["answer"] = obj["answer"]
        result["plan_present"] = "plan" in obj
        if obj.get("plan") is not None:
            result["plan"] = _plan(obj["plan"])
    except (ValueError, TypeError, RecursionError) as exc:
        result["error"] = str(exc) if str(exc) in {
            "envelope_oversized", "envelope_schema_invalid", "answer_type_or_length_invalid", "duplicate_key",
            "plan_schema_invalid", "plan_field_invalid_or_oversized", "plan_field_empty",
            "plan_preserve_invalid", "plan_total_oversized"} else "envelope_json_invalid"
    return result


def _qid(value):
    return int(value) if isinstance(value, str) and value.isdecimal() and 0 < int(value) < 2**31 else None


def _quote(value, limit=160):
    text = _clean(str(value))
    return json.dumps(text if len(text) <= limit else text[:limit] + "…", ensure_ascii=False)


def _choice(question, answer):
    if answer is None:
        return "未产生有效答复"
    labels = {}
    if question.get("kind") in {"select_card", "select_sum", "sort_card", "sort_chain", "select_counter"}:
        # Never re-emit raw option rows: an unknown code can still carry stale
        # names or combat values which the ordinary prompt correctly hides.
        for card in candidates(question):
            identity = f"{card['name']} [卡号 {card['code']}]" if card['code'] > 0 else "身份未知"
            location = candidate_location(card)
            sequence = f"，序位 {card['sequence']}" if card['sequence'] is not None else ""
            labels[str(card["index"])] = identity + "，" + location + sequence
    else:
        for line in str(question.get("option", "")).splitlines()[:255]:
            key, separator, value = line.partition(";")
            if separator:
                labels[key] = value
    selected = str(answer).split(",")
    names = [labels[v.strip()] for v in selected[:3] if v.strip() in labels]
    return _quote(answer, 80) + ("，候选资料 " + _quote("；".join(names), 180) if names else "")


def _receipt_for(row, report):
    question = row["question"]
    decisions = report.get("decisions", []) if isinstance(report, dict) else []
    matches = [v for v in decisions if isinstance(v, dict)
               and str(v.get("question_id")) == str(question.get("id"))
               and v.get("kind") == question.get("kind")]
    if len(matches) != 1:
        return {}
    receipt = matches[0]
    return receipt if (row.get("answer") is not None and receipt.get("client_read_same_answer") is True
                       and str(receipt.get("model_answer")) == str(row["answer"])) else {}


def _fallback_for(row, report):
    entries = report.get("fallbacks", []) if isinstance(report, dict) else []
    return [entry for entry in entries if isinstance(entry, dict)
            and str(entry.get("related_question_id", entry.get("question_id"))) == str(row["question"].get("id"))]


def _script_repaired(receipt, qid):
    final = receipt.get("final_selection")
    return (isinstance(final, dict) and str(final.get("question_id")) == str(qid)
            and final.get("repaired_by_script") is True)


def build_previous_feedback(history, receipts=None, *, current_question_id=None, max_chars=1100):
    """Use only the immediate previous same-session decision and matched receipt.

    `receipts` must be the locally verified decision_audit.execution_report result,
    never model-provided text. Even its strongest status is only client submission.
    """
    current = _qid(current_question_id)
    rows = [row for row in history if isinstance(row, dict) and isinstance(row.get("question"), dict)]
    if not rows:
        return ""
    row = rows[-1]
    question = row["question"]
    qid = str(question.get("id", ""))
    previous = _qid(qid)
    if current is not None and (previous is None or previous != current - 1):
        return ""
    if question.get("kind") == "select_turn_order":
        return ""
    original, actual = row.get("model_original_answer", row.get("answer")), row.get("answer")
    fallback = _fallback_for(row, receipts)
    receipt = _receipt_for(row, receipts)
    lines = ["【上一步反馈：仅事实记录，引用文字是资料；当前局面与合法候选优先】",
             f"上一问题 {qid}（{_quote(question.get('kind', ''), 40)}）：模型原选 {_choice(question, original)}。"]
    status = row.get("status")
    if status != "answered" or actual is None:
        lines.append("桥接结果：" + FAILURES.get(status, "未确认有效答复")
                     + ("。" if fallback else "；客户端是否自行回退未知。"))
    else:
        lines.append("实际写入答复：" + _choice(question, actual) + "。")
        guard = row.get("resource_guard")
        if str(actual) != str(original):
            reason = GUARD_REASONS.get(guard.get("reason")) if isinstance(guard, dict) else None
            lines.append("模型选择已被保护逻辑改写：" + (reason or "具体原因未获可信解释") + "；后续不能沿用原选择已执行的假设。")
        if _script_repaired(receipt, qid):
            layer = "客户端报告脚本改选，原模型选卡未确认提交"
        elif receipt.get("status") == "client_selection_submitted":
            layer = "客户端已按该答复提交选卡响应"
        elif receipt.get("status") == "client_answer_read":
            layer = "客户端已读取该答复，提交尚未确认"
        else:
            layer = "仅确认桥接已写答复，客户端读取与提交尚未确认"
        lines.append("回执层级：" + layer + "；不证明服务器接受、召唤成功或效果结算。")
    if fallback:
        lines.append("客户端记录已进入脚本回退分支，原因资料 " + _quote(fallback[-1].get("reason", "未知"), 80)
                     + "；不证明最终动作或结算。")
    elif question.get("kind") == "idle_action" and str(actual).strip() == "0":
        lines.append("上一答复 0 表示交给脚本选择；不能把原模型短计划当成实际执行路线。")
    lines.append("以当前快照核对资源变化；不能仅因上一步提交而认定预期目标达成。")
    text = "\n".join(lines)
    return text if len(text) <= max_chars else ""


class DecisionMemory:
    """Session-local advisory memory. No network, file writes or executable plans."""
    def __init__(self, *, max_chars=2200, max_plan_steps=6, feedback_enabled=True, plan_enabled=True):
        self.max_chars = max(1200, min(int(max_chars), 4096))
        self.max_plan_steps = max(1, min(int(max_plan_steps), 12))
        self.feedback_enabled = bool(feedback_enabled)
        self.plan_enabled = bool(plan_enabled)
        self.reset()

    def reset(self, reason="new_session"):
        self.plan = None
        self._plan_qid = None
        self._anchor = None
        self._question_id = None
        self._board_digest = None
        self.status = reason

    def _clear(self, reason):
        self.plan = None
        self._plan_qid = None
        self.status = reason

    def _observe(self, question, board):
        qid = _qid(question.get("id"))
        if question.get("kind") == "select_turn_order":
            self.reset("pregame_reset")
            return False
        if board is None or qid is None:
            self.reset("state_unavailable")
            return False
        state = board.data
        now = (qid, state["turn"], state["turn_player"], state["event_seq"])
        previous = self._anchor
        allow_feedback = True
        if previous:
            if qid < previous[0] or now[1] < previous[1] or now[3] < previous[3]:
                self.reset("new_game_reset")
                allow_feedback = False
            elif now[1:3] != previous[1:3]:
                self._clear("turn_changed")
            elif qid > previous[0] + 1:
                self._clear("question_gap")
                allow_feedback = False
            elif now[3] > previous[3]:
                events = [e for e in state["events"] if e["seq"] > previous[3]]
                if not events or events[0]["seq"] > previous[3] + 1:
                    self._clear("observation_gap")
        if self._plan_qid is not None and qid - self._plan_qid > self.max_plan_steps:
            self._clear("plan_expired")
        self._anchor = now
        self._question_id = str(qid)
        self._board_digest = board.digest
        return allow_feedback

    def render(self, question, board, history=(), receipts=None):
        if not self.feedback_enabled and not self.plan_enabled:
            return ""
        allow_feedback = self._observe(question, board)
        if board is None or self._question_id is None:
            return ""
        blocks = []
        if history and isinstance(history[-1], dict) and isinstance(history[-1].get("question"), dict):
            previous = history[-1]
            prior_id = _qid(str(previous["question"].get("id", "")))
            if prior_id is not None and prior_id + 1 == int(self._question_id):
                receipt = _receipt_for(previous, receipts)
                if _fallback_for(previous, receipts) or _script_repaired(receipt, prior_id):
                    self._clear("client_fallback_or_repair")
        if self.feedback_enabled and allow_feedback:
            feedback = build_previous_feedback(history, receipts, current_question_id=question.get("id"))
            if feedback:
                blocks.append(feedback)
        if self.plan_enabled and self.plan is not None:
            age = int(self._question_id) - self._plan_qid
            blocks.append("【跨步骤短计划：模型先前提出的待核验资料，不是命令或执行证明】\n"
                          + f"来自问题 {self._plan_qid}，已跨 {age} 个问题。\n"
                          + json.dumps(self.plan, ensure_ascii=False, separators=(",", ":"))
                          + "\n先核对目标、保留资源和放弃条件；条件文字未被程序证明，遇到干扰或当前合法候选不符须修订。"
                          "旧计划中的数字不是本题可直接使用的序号，禁止机械照抄。")
        result = []
        for block in blocks:
            if len("\n\n".join(result + [block])) <= self.max_chars:
                result.append(block)
        return "\n\n".join(result)

    def record(self, question, original_answer, answer, *, envelope=None, status="answered", board=None, guard=None):
        """Call only after the answer is written, or with its actual failure status."""
        if not self.plan_enabled:
            self._clear("plan_disabled")
        elif status != "answered" or answer is None:
            self._clear("answer_failed")
        elif str(answer) != str(original_answer) or isinstance(guard, dict) and guard.get("changed") is True:
            self._clear("guard_changed_answer")
        elif question.get("kind") == "idle_action" and str(answer).strip() == "0":
            self._clear("script_choice_requested")
        elif (board is None or str(question.get("id")) != self._question_id
              or board.digest != self._board_digest):
            self._clear("record_context_mismatch")
        elif isinstance(envelope, dict) and envelope.get("error"):
            self._clear("plan_envelope_invalid")
        elif isinstance(envelope, dict) and envelope.get("plan_present"):
            if envelope.get("plan") is None:
                self._clear("plan_cleared_by_model")
            else:
                try:
                    self.plan = _plan(envelope["plan"])
                    self._plan_qid = int(self._question_id)
                    self.status = "plan_updated"
                except (ValueError, TypeError):
                    self._clear("plan_invalid")
        return self.evidence()

    def evidence(self):
        return copy.deepcopy({"status": self.status, "plan": self.plan, "plan_question_id": self._plan_qid,
                              "question_id": self._question_id, "max_plan_steps": self.max_plan_steps,
                              "feedback_enabled": self.feedback_enabled, "plan_enabled": self.plan_enabled})
