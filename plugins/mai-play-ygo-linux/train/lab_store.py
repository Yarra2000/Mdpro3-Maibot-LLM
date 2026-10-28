"""Local, bounded single-decision examples; importing never labels or trains a model."""
from __future__ import annotations

from collections import Counter
from contextlib import contextmanager
from pathlib import Path
import hashlib
import json
import re
import sqlite3
import time
import unicodedata
import uuid

from ..duel.board_state import parse_board_state
from ..duel.brain_bridge import BrainBridge, SUPPORTED_KINDS


MAX_IMPORT_BYTES = 8 * 1024 * 1024
MAX_QUESTION_BYTES = 256 * 1024
MAX_EXPORT_BYTES = 32 * 1024 * 1024
QUESTION_KEYS = frozenset("id kind option action_card cancelable card card_name choice_ids choice_names effect_description effect_location effect_player effect_sequence exact hint mandatory max min option_description ordering_card position_card_id quantity selection_source_card selection_source_chain_index selection_source_description selection_source_location selection_source_player selection_source_status source stage sum tribute".split())
NUMERIC_KEYS = frozenset("id card effect_description effect_location effect_player effect_sequence hint max min position_card_id quantity selection_source_card selection_source_chain_index selection_source_description selection_source_location selection_source_player sum".split())


def _dump(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _text(value, limit):
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError("文本字段类型错误或超过长度限制")
    return " ".join("".join(c for c in value if unicodedata.category(c) not in {"Cc", "Cf", "Cs"}
                            or c in "\n\r\t").split())


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("JSON包含重复字段")
        result[key] = value
    return result


def _session(value, fallback):
    if value is None:
        return fallback
    value = _text(value, 160)
    if not value:
        raise ValueError("session_id不能为空")
    return value if re.fullmatch(r"[A-Za-z0-9_.:-]{1,160}", value) else "session-" + hashlib.sha256(value.encode()).hexdigest()[:24]


def _deck_counts(record):
    raw = record.get("deck_counts", record.get("deck_preview"))
    if isinstance(raw, dict) and all(k in raw for k in ("main", "extra", "side")):
        result = {}
        for key in ("main", "extra", "side"):
            values = raw[key]
            if isinstance(values, list):
                if any(type(code) is not int or not 0 < code < 2**31 for code in values):
                    raise ValueError("构筑卡号无效")
                counts = Counter(str(code) for code in values)
            elif isinstance(values, dict):
                counts = values
            else:
                raise ValueError("构筑必须为卡号数组或计数表")
            if any(not str(code).isdecimal() or not 0 < int(code) < 2**31 or type(n) is not int or not 1 <= n <= 60 for code, n in counts.items()):
                raise ValueError("构筑计数无效")
            result[key] = {str(int(code)): n for code, n in counts.items()}
    else:
        # Extract ONLY numeric card counts from the documented roster section.
        # Never retain a pasted system prompt, card text, strategy or source path.
        roster = raw.get("roster", "") if isinstance(raw, dict) else ""
        if not roster:
            prompt = record.get("prompt", "")
            if isinstance(prompt, str) and "【本局整体卡组预览】" in prompt:
                roster = prompt.split("【本局整体卡组预览】", 1)[1].split("【开局打法提要", 1)[0]
        if not isinstance(roster, str) or not roster.strip():
            return None
        if len(roster) > 20000:
            raise ValueError("构筑资料过长")
        result = {key: {} for key in ("main", "extra", "side")}
        totals = {}; current = None
        for line in roster.strip().splitlines():
            line = line.strip()
            match = re.fullmatch(r"(主卡组|额外卡组|副卡组(?:（[^）]*）)?)：[ ]*(\d+) 张", line)
            if match:
                current = "main" if match[1] == "主卡组" else "extra" if match[1] == "额外卡组" else "side"
                if current in totals:
                    raise ValueError("构筑区域重复")
                totals[current] = int(match[2]); continue
            match = re.fullmatch(r"- .{1,512} \[(\d+)\] ×(\d+)", line)
            if not match or current is None:
                raise ValueError("构筑清单格式不完整")
            code, count = int(match[1]), int(match[2])
            if not 0 < code < 2**31 or not 1 <= count <= 60 or str(code) in result[current]:
                raise ValueError("构筑卡号或计数无效")
            result[current][str(code)] = count
        if set(totals) != set(result) or any(sum(result[k].values()) != totals[k] for k in result):
            raise ValueError("构筑区域数量不符")
    if not 40 <= sum(result["main"].values()) <= 60 or any(sum(result[k].values()) > 15 for k in ("extra", "side")):
        raise ValueError("完整构筑要求主卡组40至60张，额外及副卡组各不超过15张")
    return result


def _question(raw, deck):
    if not isinstance(raw, dict) or raw.get("kind") not in SUPPORTED_KINDS:
        raise ValueError("不支持的问题类型")
    if len(_dump(raw).encode()) > MAX_QUESTION_BYTES:
        raise ValueError("单题超过256KiB")
    result = {}
    for key in QUESTION_KEYS & raw.keys():
        value = raw[key]
        if type(value) is int:
            value = str(value)
        if not isinstance(value, str) or len(value) > 48000:
            raise ValueError("问题字段类型错误或过长")
        if key in NUMERIC_KEYS and not re.fullmatch(r"-?\d{1,12}", value):
            raise ValueError("问题数字字段无效")
        lines = value.splitlines()
        if len(lines) > 255 or any(len(line) > 2048 for line in lines):
            raise ValueError("候选条数或长度超限")
        result[key] = "\n".join(_text(line, 2048) for line in lines)
    if not result.get("id", "").isdecimal():
        raise ValueError("缺少合法问题编号")
    options = result.get("option", "").splitlines()
    if not options and result["kind"] not in {"negate_gate", "attack_target"}:
        raise ValueError("缺少合法候选菜单")
    if options:
        indices = [line.partition(";")[0] for line in options]
        if indices != [str(i) for i in range(1, len(indices)+1)]:
            raise ValueError("候选序号须按客户端协议连续排列")
    if result["kind"] == "select_turn_order":
        if result.get("stage") != "pregame" or [line.partition(";")[0] for line in options] != ["1","2"]:
            raise ValueError("先后攻样本必须为pregame阶段且候选恰为1、2")
        if deck is None:
            raise ValueError("先后攻样本缺少完整构筑")
        return result
    try:
        state_raw = raw.get("state")
        state = parse_board_state(_dump(state_raw) if isinstance(state_raw, dict) else state_raw)
    except (ValueError, TypeError, AttributeError, KeyError):
        raise ValueError("缺少有效完整实时局面，不能用于训练") from None
    for player in state.data["players"]:
        if any(value is None for value in player["counts"].values()):
            raise ValueError("区域数量未知，局面资料不完整")
        for zone in ("monster", "spell", "grave", "banished") + (("hand",) if player["side"] == 0 else ()):
            if player["counts"][zone] != len(player["zones"][zone]):
                raise ValueError("区域数量与可见区域条目不一致")
        if len(player["zones"]["extra_faceup"]) > player["counts"]["extra"]:
            raise ValueError("额外卡组数量不一致")
    # Rebuild legacy zone strings exclusively from the sanitized snapshot.
    result = state.question(result)
    if result["kind"] == "select_card":
        safe = []
        for line in options:
            parts = line.split(";")
            if len(parts) != 8:
                raise ValueError("选卡候选缺少控制者、区域或序位")
            try:
                code, side, location, sequence = (int(parts[i]) for i in (1,5,6,7))
            except ValueError:
                raise ValueError("选卡候选身份字段无效") from None
            if not 0 <= code < 2**31 or side not in (0,1) or location not in {1,2,4,8,16,32,64,128} or not 0 <= sequence <= 10000:
                raise ValueError("选卡候选区域无效")
            zone = {2:"hand",4:"monster",8:"spell",16:"grave",32:"banished",64:"extra_faceup"}.get(location)
            seen = [c for c in state.data["players"][side]["zones"].get(zone, []) if c["sequence"] == sequence]
            hidden = code == 0 or side == 1 and (location in (1,2) or location == 64 and not seen
                         or any(not c["known"] for c in seen))
            if hidden:
                parts[1:5] = ["0", "身份未知", "0", "0"]
            safe.append(";".join(parts))
        result["option"] = "\n".join(safe)
    return result


def _answer(value):
    return _text(value, 2048) if isinstance(value, str) else None


def _normalize_label(question, value):
    value = _text(value, 1024)
    answer = BrainBridge._normalize_answer(question["kind"], value, question)
    if answer is None:
        raise ValueError("人工答案不符合本题候选、数量或答复格式")
    if question["kind"] == "select_counter":
        indices = [part.partition(":")[0] for part in answer.split(",")]
        if len(indices) != len(set(indices)):
            raise ValueError("指示物答案不能重复同一候选")
    if question["kind"] == "select_sum":
        selected = [] if answer == "0" else [int(v) for v in answer.split(",")]
        if not int(question.get("min", 0)) <= len(selected) <= int(question.get("max", 255)):
            raise ValueError("人工答案不符合本题素材数量")
        options = question["option"].splitlines()
        contributions = []
        for i in selected:
            parts = options[i-1].split(";")
            contributions.append({int(parts[3]), int(parts[4])} - {0})
        for line in question.get("mandatory", "").splitlines():
            parts = line.split(";"); contributions.append({int(parts[2]), int(parts[3])} - {0})
        possible = {0}; target = int(question.get("sum", 0))
        if not 0 <= target <= 10000 or any(not vals or any(v < 0 or v > 10000 for v in vals) for vals in contributions):
            raise ValueError("素材和值资料无效")
        for values in contributions:
            possible = {min(10001, a+b) for a in possible for b in values}
        if (target not in possible if question.get("exact") == "1" else not any(v >= target for v in possible)):
            raise ValueError("人工答案不满足素材和值")
    return answer


class LabStore:
    def __init__(self, data_dir, *, max_samples=5000, max_import_bytes=MAX_IMPORT_BYTES):
        self.path = Path(data_dir) / "lab" / "samples.sqlite3"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.max_samples = max(1, min(int(max_samples), 10000))
        self.max_import_bytes = max(1024, min(int(max_import_bytes), MAX_IMPORT_BYTES))
        with self._db() as db:
            db.executescript("PRAGMA auto_vacuum=FULL; PRAGMA max_page_count=16384;"
                "CREATE TABLE IF NOT EXISTS sessions(session_id TEXT PRIMARY KEY,group_id TEXT NOT NULL,split TEXT NOT NULL);"
                "CREATE TABLE IF NOT EXISTS samples(id TEXT PRIMARY KEY,fingerprint TEXT UNIQUE NOT NULL,session_id TEXT NOT NULL,"
                "source TEXT NOT NULL,kind TEXT NOT NULL,question TEXT NOT NULL,deck_counts TEXT,recorded_answer TEXT,model_original_answer TEXT,"
                "accepted_answers TEXT NOT NULL DEFAULT '[]',notes TEXT NOT NULL DEFAULT '',created_at REAL NOT NULL);"
                "CREATE INDEX IF NOT EXISTS lab_session ON samples(session_id);")

    @contextmanager
    def _db(self, *, write=False):
        db = sqlite3.connect(str(self.path), timeout=5)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA max_page_count=16384")
        try:
            if write:
                # Serialize the read/check/write sequence, including dedup,
                # capacity checks and whole-session split changes.
                db.execute("BEGIN IMMEDIATE")
            with db:
                yield db
        except sqlite3.DatabaseError as exc:
            if getattr(exc, "sqlite_errorcode", None) == sqlite3.SQLITE_FULL:
                raise ValueError("样本数据库达到容量上限，请删除无用样本") from None
            raise
        finally:
            db.close()

    def import_data(self, payload, *, source="upload", session_id=None):
        source = _text(source, 200)
        if isinstance(payload, bytes):
            if len(payload) > self.max_import_bytes:
                raise ValueError("导入文件超过大小限制")
            payload = payload.decode("utf-8-sig")
        raw = payload if isinstance(payload, str) else _dump(payload)
        if len(raw.encode()) > self.max_import_bytes:
            raise ValueError("导入文件超过大小限制")
        if isinstance(payload, str):
            try:
                parsed = json.loads(payload, object_pairs_hook=_object)
            except ValueError:
                try:
                    parsed = [json.loads(line, object_pairs_hook=_object) for line in payload.splitlines() if line.strip()]
                except (ValueError, TypeError):
                    raise ValueError("请上传JSON或JSONL内容，不接受文件路径或命令") from None
        else:
            parsed = payload
        if isinstance(parsed, dict):
            parsed = parsed.get("samples", parsed.get("history", parsed.get("records", [parsed])))
        if not isinstance(parsed, list) or not parsed or len(parsed) > 10000:
            raise ValueError("导入必须包含1至10000条记录")
        fallback = "import-" + hashlib.sha256(raw.encode()).hexdigest()[:24]
        rows = []; pending = {}
        for record in parsed:
            if not isinstance(record, dict):
                rows.append({}); continue
            event = record.get("event")
            if event in {"model_answer_written", "model_failed"}:
                key = (_session(session_id or record.get("session_id"), fallback), str(record.get("question_id")))
                previous = pending.get(key)
                if previous is not None:
                    previous["recorded_answer"] = record.get("answer") if event == "model_answer_written" else None
                    previous["model_original_answer"] = record.get("model_original_answer", record.get("answer"))
                continue
            if event and event != "model_question":
                continue
            item = dict(record); rows.append(item)
            question = record.get("question")
            key = (_session(session_id or record.get("session_id"), fallback), str(record.get("question_id", question.get("id") if isinstance(question,dict) else "")))
            pending[key] = item
        result = {"inserted": 0, "duplicates": 0, "rejected": 0, "errors": [], "ids": []}
        with self._db(write=True) as db:
            for index, record in enumerate(rows):
                try:
                    deck = _deck_counts(record)
                    question = _question(record.get("question"), deck)
                    sid = _session(session_id or record.get("session_id"), fallback)
                    fingerprint = hashlib.sha256(_dump({"question": {k:v for k,v in question.items() if k != "id"}, "deck":deck}).encode()).hexdigest()
                    existing = db.execute("SELECT id,session_id FROM samples WHERE fingerprint=?", (fingerprint,)).fetchone()
                    current = db.execute("SELECT group_id,split FROM sessions WHERE session_id=?", (sid,)).fetchone()
                    if current is None:
                        split = "test" if int(hashlib.sha256(sid.encode()).hexdigest()[:8],16) % 5 == 0 else "train"
                        db.execute("INSERT INTO sessions VALUES(?,?,?)", (sid,sid,split)); group_id=sid
                    else:
                        group_id=current["group_id"]
                    if existing:
                        canonical = db.execute("SELECT group_id,split FROM sessions WHERE session_id=?", (existing["session_id"],)).fetchone()
                        db.execute("UPDATE sessions SET group_id=?,split=? WHERE group_id=?", (canonical["group_id"],canonical["split"],group_id))
                        result["duplicates"] += 1; result["ids"].append(existing["id"]); continue
                    if db.execute("SELECT count(*) FROM samples").fetchone()[0] >= self.max_samples:
                        raise ValueError("样本库容量已满，请先删除无用样本")
                    identifier = uuid.uuid4().hex
                    db.execute("INSERT INTO samples(id,fingerprint,session_id,source,kind,question,deck_counts,recorded_answer,model_original_answer,notes,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                        (identifier,fingerprint,sid,source,question["kind"],_dump(question),_dump(deck) if deck else None,
                         _answer(record.get("recorded_answer",record.get("answer"))),
                         _answer(record.get("model_original_answer",record.get("answer"))),
                         _text(record.get("notes", ""),2000),time.time()))
                    result["inserted"] += 1; result["ids"].append(identifier)
                except (ValueError, TypeError, KeyError, AttributeError, OverflowError) as exc:
                    result["rejected"] += 1
                    if len(result["errors"]) < 50:
                        result["errors"].append({"row":index+1,"reason":str(exc)[:200]})
        return result

    @staticmethod
    def _row(row, *, detail=True):
        if row is None:
            return None
        result = dict(row)
        result.pop("fingerprint", None)
        result["accepted_answers"] = json.loads(result["accepted_answers"])
        result["labeled"] = bool(result["accepted_answers"])
        result["deck_counts"] = json.loads(result["deck_counts"]) if result["deck_counts"] else None
        if detail:
            result["question"] = json.loads(result["question"])
        else:
            result["question_id"] = json.loads(result["question"])["id"]
            result.pop("question", None)
        return result

    def detail(self, sample_id):
        with self._db() as db:
            row=db.execute("SELECT s.*,g.split,g.group_id FROM samples s JOIN sessions g USING(session_id) WHERE s.id=?", (sample_id,)).fetchone()
            return self._row(row)

    def timeline(self, session_id, *, limit=500):
        """Bounded same-session navigation; no private questions in the list."""
        with self._db() as db:
            rows = db.execute("SELECT id,kind,question FROM samples WHERE session_id=? "
                              "ORDER BY CAST(json_extract(question,'$.id') AS INTEGER),created_at,id LIMIT ?",
                              (session_id, max(1, min(int(limit), 500)))).fetchall()
        return [{"id": row["id"], "kind": row["kind"], "question_id": json.loads(row["question"])["id"]}
                for row in rows]

    def list_samples(self, *, limit=50, offset=0, labeled=None, session_id=None, split=None):
        limit=max(1,min(int(limit),100));offset=max(0,int(offset));clauses=[];args=[]
        if labeled is not None: clauses.append("s.accepted_answers "+("!=" if labeled else "=")+" '[]'")
        if session_id is not None: clauses.append("s.session_id=?");args.append(session_id)
        if split is not None:
            if split not in {"train","test"}:raise ValueError("split必须是train或test")
            clauses.append("g.split=?");args.append(split)
        where=" WHERE "+" AND ".join(clauses) if clauses else ""
        base=" FROM samples s JOIN sessions g USING(session_id)"
        with self._db() as db:
            rows=db.execute("SELECT s.*,g.split,g.group_id"+base+where+" ORDER BY s.created_at DESC,s.id LIMIT ? OFFSET ?", (*args,limit,offset)).fetchall()
            total=db.execute("SELECT count(*)"+base+where,args).fetchone()[0]
            counts=dict(db.execute("SELECT count(*) AS total,sum(s.accepted_answers!='[]') AS labeled,sum(g.split='train') AS train,sum(g.split='test') AS test,count(DISTINCT g.group_id) AS sessions"+base).fetchone())
            counts={key:value or 0 for key,value in counts.items()};counts["unlabeled"]=counts["total"]-counts["labeled"]
            return {"items":[self._row(row,detail=False) for row in rows],"total":total,"counts":counts}

    def label(self, sample_id, expected_answer=None, *, accepted_answers=None, notes="", split=None):
        values = accepted_answers if accepted_answers is not None else expected_answer
        if isinstance(values,str):values=[values]
        if not isinstance(values,list) or len(values)>16:raise ValueError("人工答案应为最多16项的列表")
        if split is not None and split not in {"train","test"}:raise ValueError("split必须是train或test")
        notes=_text(notes,2000)
        with self._db(write=True) as db:
            row=db.execute("SELECT * FROM samples WHERE id=?",(sample_id,)).fetchone()
            if row is None:raise KeyError("样本不存在")
            question=json.loads(row["question"])
            try:normalized=list(dict.fromkeys(_normalize_label(question,value) for value in values))
            except (IndexError,TypeError,KeyError,OverflowError):raise ValueError("人工答案或候选资料无效") from None
            db.execute("UPDATE samples SET accepted_answers=?,notes=? WHERE id=?",(_dump(normalized),notes,sample_id))
            if split:
                group=db.execute("SELECT group_id FROM sessions WHERE session_id=?",(row["session_id"],)).fetchone()[0]
                db.execute("UPDATE sessions SET split=? WHERE group_id=?",(split,group))
        return self.detail(sample_id)

    def delete(self, sample_id):
        with self._db(write=True) as db:
            return db.execute("DELETE FROM samples WHERE id=?",(sample_id,)).rowcount>0

    def export_rows(self, split):
        if split not in {"train","test"}:raise ValueError("split必须是train或test")
        with self._db() as db:
            rows=db.execute("SELECT s.*,g.split,g.group_id FROM samples s JOIN sessions g USING(session_id) WHERE s.accepted_answers!='[]' AND g.split=? ORDER BY s.session_id,s.created_at,s.id",(split,)).fetchmany(501)
        if len(rows)>500:raise ValueError("单次导出超过500条，请缩小数据集")
        result=[self._row(row) for row in rows]
        if len(_dump(result).encode())>MAX_EXPORT_BYTES:raise ValueError("导出超过32MiB")
        return result

    def export_labeled(self, prompt_builder, *, split):
        if not callable(prompt_builder):raise ValueError("需要本地真实提示构建器")
        lines=[];size=0
        for row in self.export_rows(split):
            prompt=prompt_builder(row)
            if not isinstance(prompt,str) or not prompt.strip():raise ValueError("提示构建失败")
            item={"messages":[{"role":"user","content":prompt},{"role":"assistant","content":row["accepted_answers"][0]}],
                  "metadata":{"sample_id":row["id"],"session_id":row["session_id"],"split":split,
                              "accepted_answers":row["accepted_answers"],"notes":row["notes"],"label_source":"human","scope":"single_decision"}}
            line=_dump(item)+"\n";size+=len(line.encode())
            if size>MAX_EXPORT_BYTES:raise ValueError("导出超过32MiB")
            lines.append(line)
        return "".join(lines)
