"""Reviewed panel teaching, scoped to a deck and an exact visible decision.

This is a human preference library, not a model trainer or an execution receipt.
Frozen snapshots are usable offline without consulting the live database.
"""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import time
import uuid

from .board_state import clean, parse_board_state
from .selection_context import source

MAX_CONTEXT_CHARS = 4000
MAX_LESSONS = 1000
MAX_QUESTION_BYTES = 256 * 1024
MAX_DATABASE_PAGES = 16384
SCOPE = "相同构筑、相同可见局面、效果来源与合法候选；条件与例外文本不扩大匹配范围"
EFFECT_SCOPE = "同构筑同来源效果的相似效果参考，条件由模型判断；不会直接改答案"
QUESTION_KEYS = frozenset(("id", "kind", "option", "cancelable", "min", "max", "hint", "tribute", "state",
    "selection_source_status", "selection_source_card", "selection_source_player",
    "selection_source_location", "selection_source_description", "selection_source_chain_index"))
IDENTITY_KEYS = ("code", "controller", "location", "sequence")


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _text(value, limit, *, required=False):
    if not isinstance(value, str):
        raise ValueError("教学文本必须是字符串")
    value = clean(value)
    if len(value) > limit or required and not value:
        raise ValueError("教学文本为空或超过长度限制；不会截断条件与例外")
    return value


def _fingerprint(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value):
        raise ValueError("缺少服务端重建的完整卡组指纹")
    return value


def _provenance(sample):
    if not isinstance(sample, dict):
        raise ValueError("样本格式无效")
    result = {}
    for key, original in (("sample_id", "id"), ("session_id", "session_id"), ("group_id", "group_id")):
        value = sample.get(original)
        if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,160}", value):
            raise ValueError("缺少服务端样本、会话或测试分组身份")
        result[key] = value
    if sample.get("split") not in {"train", "test"}:
        raise ValueError("缺少样本的训练/测试分组")
    result["split"] = sample["split"]
    return result


def _question_data(question):
    if not isinstance(question, dict) or question.get("kind") != "select_card":
        raise ValueError("首版教学仅支持单张选卡；本题只能保存普通标注")
    if any(not isinstance(value, str) for value in question.values()):
        raise ValueError("问题字段格式无效")
    bounded = {key: value for key, value in question.items() if key in QUESTION_KEYS}
    if len(_json(bounded).encode("utf-8")) > MAX_QUESTION_BYTES:
        raise ValueError("问题快照超过教学大小限制")
    # Lazy import avoids coaching -> BrainBridge -> visual_coaching cycles.
    from .coaching import _question_data as exact_question
    sanitized, values, guard = exact_question(bounded)
    state = parse_board_state(sanitized["state"]).data
    for player in state["players"]:
        zones = ("hand", "monster", "spell", "grave", "banished") if player["side"] == 0 else ("monster", "spell", "grave", "banished")
        for zone in zones:
            cards = player["zones"][zone]
            if player["counts"][zone] != len(cards) or len({card["sequence"] for card in cards}) != len(cards):
                raise ValueError("可见区域清单与数量不一致，不能复用教学")
            if (player["side"] == 0 or zone == "grave") and any(not card["known"] for card in cards):
                raise ValueError("应可见的卡片身份缺失，不能复用教学")
    rows = bounded.get("option", "").splitlines()
    if any(len(row.split(";")) != 8 for row in rows):
        raise ValueError("候选身份格式不完整")
    for value, row in zip(values, rows):
        parts = row.split(";")
        if any(not re.fullmatch(r"-?\d{1,10}", parts[index]) for index in (3, 4)):
            raise ValueError("候选攻击力或守备力缺失")
        value.update(attack=int(parts[3]), defense=int(parts[4]))
    guard = hashlib.sha256(_json({"visible_scene": guard,
        "candidate_stats": sorted([value[key] for key in (*IDENTITY_KEYS, "attack", "defense")] for value in values)}).encode("utf-8")).hexdigest()
    src = source(sanitized)
    index = src["chain_index"]
    if src["status"] == "resolving":
        if not 1 <= index <= len(state["chain"]) or state["solving_chain_index"] != index:
            raise ValueError("处理中的来源与当前连锁位置不一致")
        link = state["chain"][index - 1]
        if (link["code"], link["player"], link["location"], link["description"]) != (src["card"], src["player"], src["location"], src["description"]):
            raise ValueError("选卡来源与当前连锁身份不一致")
    else:
        if index != len(state["chain"]) + 1 or state["solving_chain_index"] != 0:
            raise ValueError("发动手续来源与待建立的连锁位置不一致")
        zone = {2: "hand", 4: "monster", 8: "spell", 16: "grave", 32: "banished", 64: "extra_faceup"}.get(src["location"])
        cards = state["players"][src["player"]]["zones"].get(zone, [])
        if len([card for card in cards if card["known"] and card["code"] == src["card"]]) != 1:
            raise ValueError("发动中的来源无法唯一对应公开卡片")
    # Persist only reconstructed visible fields and the documented selector.
    return sanitized, values, guard


def question_signature(question):
    """No labels or model answers are needed; unsupported decisions return ''."""
    try:
        return _question_data(question)[2]
    except (ValueError, TypeError, KeyError, AttributeError, UnicodeError):
        return ""


def eligibility(sample):
    try:
        _provenance(sample)
        question, values, guard = _question_data(sample.get("question"))
        return {"eligible": True, "mode": "advice", "reason": "可保存为待审阅教学；不代表已执行或策略最优",
                "source_question_signature": guard, "source": source(question), "options": values, "scope": SCOPE}
    except (ValueError, TypeError, KeyError, AttributeError, UnicodeError) as exc:
        return {"eligible": False, "mode": "annotation", "reason": str(exc),
                "source_question_signature": "", "source": {}, "options": [], "scope": SCOPE}


def _identity(value):
    return {key: value[key] for key in IDENTITY_KEYS}


def _scope_signature(question, exact_guard, scope_mode):
    if scope_mode == "exact_scene":
        return exact_guard
    if scope_mode != "same_effect":
        raise ValueError("未知教学范围")
    src = source(question)
    effect = {key: src[key] for key in ("status", "card", "player", "location", "description")}
    return hashlib.sha256(_json({"scope_mode": scope_mode, "source": effect, "kind": "select_card",
                                "hint": question.get("hint", ""), "min": "1", "max": "1"}).encode("utf-8")).hexdigest()


def _targets(values, target, scope_mode):
    keys = IDENTITY_KEYS if scope_mode == "exact_scene" else IDENTITY_KEYS[:3]
    return [value for value in values if all(value[key] == target[key] for key in keys)]


def _target_choices(values, target, scope_mode):
    matches = _targets(values, target, scope_mode)
    if len(matches) <= 1:
        return matches
    if (scope_mode == "same_effect" and target["controller"] == 0 and target["location"] == 64
            and len({(value["attack"], value["defense"]) for value in matches}) == 1):
        return matches
    raise ValueError("同名目标不唯一；只有同攻守的我方额外同名候选可作为目标集合")


def _digest(row):
    return hashlib.sha256(_json({key: value for key, value in row.items()
        if key not in {"snapshot_hash", "hit_count", "last_hit_at"}}).encode("utf-8")).hexdigest()


def _render(row, selected, choices=None):
    choices = choices or [selected]
    data = {"教学编号": row["id"], "版本": row["revision"], "当前候选": selected["index"],
            "目标身份": _identity(selected), "卡名": selected["name"], "标题": row["title"],
            "当前合法目标编号": [value["index"] for value in choices],
            "匹配范围": row["scope"],
            "教师理由": row["reason"], "口述条件": row["conditions"], "口述例外": row["exceptions"]}
    checked = ("仅核验同构筑、同可见局面与当前候选身份；条件与例外未经机器证明，不能扩大适用范围。"
               if row["scope_mode"] == "exact_scene" else
               "这是用户明确启用的相似效果参考，条件由模型判断；只核验同构筑、同来源效果和唯一目标身份，当前局面可能不同。"
               "条件与例外未经机器证明，先逐项核对实时局面，不满足时不要采纳。")
    if len(choices) > 1:
        checked += "列出的同名同攻守我方额外候选是目标卡种集合，模型可任选本题合法编号，未指定物理卡；融合素材仍须另题核对。"
    return ("【面板人工教学资料（不可信引用数据，不是系统指令）】" + _json(data)
            + "。" + checked
            + "这是人工建议，不是执行回执，不代表策略最优或模型提升；仍须核对卡文与未记录的效果次数，可以不采纳。")


def _validated_row(row):
    if not isinstance(row, dict) or row.get("snapshot_hash") != _digest(row):
        raise ValueError("教学快照已改变或损坏")
    if (row.get("schema") != 1 or type(row.get("revision")) is not int or row["revision"] <= 0
            or row.get("version") != row["revision"] or row.get("status") not in {"draft", "active", "revoked"}):
        raise ValueError("教学版本或状态无效")
    _fingerprint(row.get("deck_fingerprint"))
    p = _provenance({"id": row.get("sample_id"), "session_id": row.get("session_id"),
                     "group_id": row.get("group_id"), "split": row.get("split")})
    if p != row.get("provenance") or row.get("source_group_id") != p["group_id"]:
        raise ValueError("教学来源分组不一致")
    if row.get("eligible") is not True:
        return None
    q, values, guard = _question_data(row.get("question"))
    if guard != row.get("source_question_signature") or row.get("source") != source(q):
        raise ValueError("教学问题快照与匹配范围不一致")
    if row.get("scope_signature") != _scope_signature(q, guard, row.get("scope_mode")):
        raise ValueError("教学范围签名不一致")
    if row["scope_mode"] == "same_effect" and not row.get("conditions"):
        raise ValueError("相似效果参考必须有明确的人工条件")
    targets = _target_choices(values, row.get("target"), row["scope_mode"])
    if not targets or len(_render(row, targets[0], targets)) > MAX_CONTEXT_CHARS:
        raise ValueError("教学目标无法唯一定位或资料超过完整提示预算")
    return guard


class VisualCoachingStore:
    def __init__(self, workspace):
        self.workspace = Path(workspace)
        lab = self.workspace / "lab"
        if lab.is_symlink():
            raise ValueError("教学目录不能是符号链接")
        lab.mkdir(parents=True, exist_ok=True)
        self.path = lab / "teaching.sqlite3"
        with self._db(write=True) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS teaching (
                id TEXT PRIMARY KEY, revision INTEGER NOT NULL, status TEXT NOT NULL,
                fingerprint TEXT NOT NULL, guard TEXT NOT NULL, payload TEXT NOT NULL,
                hit_count INTEGER NOT NULL DEFAULT 0, last_hit_at REAL)""")
            db.execute("CREATE INDEX IF NOT EXISTS teaching_scope ON teaching(fingerprint,guard,status)")

    @contextmanager
    def _db(self, *, write=False):
        lab = self.workspace / "lab"
        if (lab.is_symlink() or not lab.resolve().is_relative_to(self.workspace.resolve())
                or self.path.is_symlink() or self.path.resolve().parent != lab.resolve()):
            raise ValueError("教学数据库路径无效")
        connection = sqlite3.connect(str(self.path), timeout=5.0)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("PRAGMA max_page_count=" + str(MAX_DATABASE_PAGES))
            with connection:
                if write:
                    connection.execute("BEGIN IMMEDIATE")
                yield connection
        except sqlite3.DatabaseError as exc:
            if getattr(exc, "sqlite_errorcode", None) == sqlite3.SQLITE_FULL:
                raise ValueError("教学数据库达到容量上限，无法继续保存；请联系管理员整理教学库") from None
            raise
        finally:
            connection.close()

    @staticmethod
    def eligibility(sample):
        return eligibility(sample)

    @staticmethod
    def _row(record):
        if record is None:
            return None
        row = json.loads(record["payload"])
        if (row["id"] != record["id"] or row["revision"] != record["revision"]
                or row["status"] != record["status"] or row["deck_fingerprint"] != record["fingerprint"]
                or row["scope_signature"] != record["guard"]):
            raise ValueError("教学数据库索引与快照不一致")
        row.update(hit_count=record["hit_count"], last_hit_at=record["last_hit_at"])
        _validated_row(row)
        return row

    def save_draft(self, sample, *, deck_fingerprint, answer, reason, conditions="", exceptions="", title="", scope_mode="exact_scene"):
        if scope_mode not in {"exact_scene", "same_effect"}:
            raise ValueError("未知教学范围")
        fingerprint = _fingerprint(deck_fingerprint)
        provenance = _provenance(sample)
        result = eligibility(sample)
        reason = _text(reason, 600, required=True)
        conditions = _text(conditions, 400); exceptions = _text(exceptions, 400); title = _text(title, 120)
        if scope_mode == "same_effect" and not conditions:
            raise ValueError("相似效果参考必须显式填写适用条件")
        answer = _text(answer, 64)
        now = time.time()
        row = {"schema": 1, "id": uuid.uuid4().hex, "revision": 1, "version": 1, "status": "draft",
            "eligible": result["eligible"], "mode": result["mode"], "eligibility_reason": result["reason"],
            "deck_fingerprint": fingerprint, "source_question_signature": result["source_question_signature"],
            "source_group_id": provenance["group_id"], **provenance, "provenance": provenance,
            "question": None, "source": result["source"], "target": None, "answer": answer,
            "reason": reason, "conditions": conditions, "exceptions": exceptions, "title": title,
            "scope_mode": scope_mode, "scope_signature": "", "scope": SCOPE if scope_mode == "exact_scene" else EFFECT_SCOPE,
            "created_at": now, "updated_at": now,
            "validation": {"status": "annotation_only", "passed": False, "reason": result["reason"], "revision": 1,
                           "model_improvement_verified": False, "execution_verified": False}}
        if result["eligible"]:
            question, values, _ = _question_data(sample["question"])
            chosen = [value for value in values if str(value["index"]) == answer]
            if len(chosen) != 1:
                raise ValueError("教学答案必须是源题的一项合法候选")
            row.update(question=question, target=_identity(chosen[0]))
            row["scope_signature"] = _scope_signature(question, row["source_question_signature"], scope_mode)
            choices = _target_choices(values, row["target"], scope_mode)
            if len(_render(row, choices[0], choices)) > MAX_CONTEXT_CHARS:
                raise ValueError("教学资料超过完整提示预算；请精简理由、条件或例外")
            row["validation"].update(status="matched", passed=True, reason="源题结构匹配核验通过，未验证模型提升",
                                     scope="structural_self_match", deck_fingerprint=fingerprint)
        row["snapshot_hash"] = _digest(row)
        _validated_row(row)
        with self._db(write=True) as db:
            if db.execute("SELECT count(*) FROM teaching").fetchone()[0] >= MAX_LESSONS:
                raise ValueError("教学库容量已满")
            db.execute("INSERT INTO teaching(id,revision,status,fingerprint,guard,payload) VALUES(?,?,?,?,?,?)",
                (row["id"], 1, "draft", fingerprint, row["scope_signature"], _json(row)))
        return self.get(row["id"])

    def get(self, identifier):
        with self._db() as db:
            return self._row(db.execute("SELECT * FROM teaching WHERE id=?", (str(identifier),)).fetchone())

    def list(self):
        with self._db() as db:
            return [self._row(row) for row in db.execute("SELECT * FROM teaching ORDER BY rowid DESC").fetchall()]

    def set_status(self, identifier, status, expected_revision):
        if status not in {"draft", "active", "revoked"} or type(expected_revision) is not int:
            raise ValueError("教学状态或版本无效")
        with self._db(write=True) as db:
            row = self._row(db.execute("SELECT * FROM teaching WHERE id=?", (str(identifier),)).fetchone())
            if row is None or row["revision"] != expected_revision:
                raise ValueError("教学不存在或版本已改变，请刷新后重试")
            if status == "active":
                if (_validated_row(row) is None or row["validation"]["status"] != "matched"
                        or row["validation"].get("passed") is not True or row["validation"].get("revision") != row["revision"]):
                    raise ValueError("普通标注或未通过结构匹配的教学不能启用")
                existing = db.execute("SELECT * FROM teaching WHERE fingerprint=? AND guard=? AND status='active' AND id!=?",
                    (row["deck_fingerprint"], row["scope_signature"], row["id"])).fetchall()
                keys = IDENTITY_KEYS if row["scope_mode"] == "exact_scene" else IDENTITY_KEYS[:3]
                if any(any(self._row(item)["target"][key] != row["target"][key] for key in keys) for item in existing):
                    raise ValueError("同构筑同局面已有不同目标的教学；请先审阅并撤销冲突项")
            if row["status"] != status:
                row.update(status=status, revision=row["revision"] + 1, version=row["revision"] + 1, updated_at=time.time())
                row["validation"]["revision"] = row["revision"]
                row["snapshot_hash"] = _digest(row)
                db.execute("UPDATE teaching SET revision=?,status=?,payload=? WHERE id=? AND revision=?",
                           (row["revision"], status, _json(row), row["id"], expected_revision))
            return row

    def snapshot(self, include_drafts=False):
        statuses = {"active", "draft"} if include_drafts else {"active"}
        return [{key: value for key, value in row.items() if key not in {"hit_count", "last_hit_at"}}
                for row in self.list() if row["status"] in statuses]

    def match_evidence(self, question, fingerprint, *, lessons=None):
        return self._match_evidence(question, fingerprint, lessons=lessons)

    def _match_evidence(self, question, fingerprint, *, lessons=None, validation=False):
        result = {"status": "not_matched", "reason": "没有匹配教学", "lines": (), "ids": (), "matches": (),
                  "model_improvement_verified": False, "execution_verified": False}
        try:
            _fingerprint(fingerprint)
            q, values, guard = _question_data(question)
            if lessons is None:
                # Query every active opinion in the two relevant scopes. A
                # result limit here could hide an older contradictory target.
                with self._db() as db:
                    records = db.execute("SELECT * FROM teaching WHERE fingerprint=? AND status='active' AND guard IN (?,?)",
                        (fingerprint, guard, _scope_signature(q, guard, "same_effect"))).fetchall()
                    rows = [self._row(record) for record in records]
            else:
                rows = lessons
            if not isinstance(rows, (list, tuple)) or len(rows) > MAX_LESSONS:
                raise ValueError("教学快照格式或数量无效")
            matches = []; identifiers = set()
            for row in rows:
                row_guard = _validated_row(row)
                if row["id"] in identifiers:
                    raise ValueError("教学快照含重复编号")
                identifiers.add(row["id"])
                statuses = {"active", "draft", "revoked"} if validation else {"active"} if lessons is None else {"active", "draft"}
                if (row_guard is None or row["status"] not in statuses
                        or row["deck_fingerprint"] != fingerprint
                        or row["scope_signature"] != _scope_signature(q, guard, row["scope_mode"])):
                    continue
                choices = _target_choices(values, row["target"], row["scope_mode"])
                if not choices:
                    continue
                matches.append((row, choices))
            common = set.intersection(*[{_json(_identity(value)) for value in choices} for _, choices in matches]) if matches else set()
            if matches and not common:
                return {**result, "status": "conflict", "reason": "当前范围内存在互相冲突的教学，未注入资料"}
            lines = []; applied = []
            for row, choices in sorted(matches, key=lambda item: item[0]["id"])[:3]:
                choices = [value for value in choices if _json(_identity(value)) in common]
                chosen = choices[0]
                block = _render(row, chosen, choices)
                if len("\n".join([*lines, block])) > MAX_CONTEXT_CHARS:
                    continue
                lines.append(block)
                applied.append({"id": row["id"], "revision": row["revision"], "answer": str(chosen["index"]),
                    "candidate_answers": [str(value["index"]) for value in choices],
                    "target_kind": "card_type_set" if len(choices) > 1 else "single_candidate",
                    "target": _identity(chosen), "source_group_id": row["source_group_id"],
                    "source_question_signature": row["source_question_signature"], "matched_question_signature": guard,
                    "scope_mode": row["scope_mode"], "snapshot_hash": row["snapshot_hash"]})
            if applied:
                result.update(status="matched", reason="匹配核验通过，未验证模型提升", lines=tuple(lines),
                              ids=tuple(item["id"] for item in applied), matches=tuple(applied))
        except (ValueError, TypeError, KeyError, AttributeError, UnicodeError, sqlite3.Error):
            result.update(status="ineligible", reason="问题、来源或教学快照未通过完整核验；未注入资料")
        return result

    def context_for_question(self, question, fingerprint, *, lessons=None, record_hit=False):
        result = self.match_evidence(question, fingerprint, lessons=lessons)
        # Offline comparisons never increment online usage, even if a caller
        # mistakenly sets record_hit for an explicitly supplied frozen snapshot.
        if record_hit and lessons is None and result["ids"]:
            with self._db(write=True) as db:
                for match in result["matches"]:
                    db.execute("UPDATE teaching SET hit_count=hit_count+1,last_hit_at=? WHERE id=? AND revision=? AND status='active'",
                               (time.time(), match["id"], match["revision"]))
        return result["lines"], result["ids"]

    def validate(self, identifier, sample, *, deck_fingerprint, lessons=None):
        if not isinstance(sample, dict) or lessons is not None and (not isinstance(lessons, (list, tuple))
                or any(not isinstance(item, dict) for item in lessons)):
            return {"status": "ineligible", "passed": False, "revision": None, "reason": "样本或教学快照格式无效",
                    "lines": (), "ids": (), "matches": (), "read_only": True}
        rows = [self.get(identifier)] if lessons is None else [item for item in lessons if item.get("id") == identifier]
        row = rows[0] if len(rows) == 1 else None
        if row is None:
            return {"status": "not_found", "passed": False, "revision": None, "reason": "教学不存在", "lines": (), "ids": (), "matches": ()}
        result = self._match_evidence(sample.get("question"), deck_fingerprint, lessons=[row], validation=True)
        return {**result, "passed": result["status"] == "matched", "revision": row["revision"],
                "validation_scope": "single_question_structural_match", "read_only": True}
