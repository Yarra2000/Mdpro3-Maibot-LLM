"""External replay observations, deliberately separate from validated review lessons.

YRP3D packet framing: u8 type, u32 LE length, payload (ygopro-yrp3d-encode).
Only explicit single-card selection + effect movement during the same resolving
chain link becomes an example. No guesses from deck order, wins or later draws.
"""
from __future__ import annotations

from collections import Counter
from contextlib import contextmanager
from pathlib import Path
import hashlib
import json
import sqlite3
import struct
import time

from .board_state import parse_board_state
from .selection_context import candidates, integer, source

EXTENSIONS = {".yrp", ".yrp2", ".yrp3d"}
MAX_BYTES = 20 * 1024 * 1024
_PUBLIC_ZONES = {4: "monster", 8: "spell", 16: "grave", 32: "banished"}
_DESTINATIONS = {503: 32, 504: 16, 505: 2, 506: 2}


def _public(location, position):
    return location == 16 or location in (4, 8, 32) and bool(position & 5)


def parse_observations(data: bytes, suffix: str, *, yrp_runner=None) -> dict:
    """Strict, bounded stream parsing; unsupported replay dialects stay pending."""
    if not data or len(data) > MAX_BYTES:
        raise ValueError("录像为空或超过20MB")
    if suffix not in EXTENSIONS:
        raise ValueError("支持 .yrp、.yrp2、.yrp3d 录像")
    if suffix != ".yrp3d":
        if data[:4] not in (b"yrp1", b"yrp2", b"YRP1", b"YRP2"):
            raise ValueError("文件头不是已知的 YRP 录像")
        if yrp_runner is not None:
            reconstructed, evidence = yrp_runner(data)
            report = parse_observations(reconstructed, '.yrp3d')
            selected = evidence.get('response_evidence', {})
            report['cases'] = [case for case in report['cases']
                               if selected.get(str(case['offset']),{}).get('selected_card') == case['selected']['code']]
            for case in report['cases']:
                case['response_ordinal'] = selected[str(case['offset'])]['response']
                case['evidence_origin'] = 'native_response_replay'
            report.update(status='observed' if report['cases'] else 'no_cases', format='yrp2',
                          native_replay={key:value for key,value in evidence.items() if key != 'response_evidence'})
            report['note'] = ('已按原始应答核验重放，未补造操作；证据偏移是重建事件流的偏移。'
                              + ('未观察到结局，不能推断胜负。' if not evidence['end_observed'] else ''))
            return report
        return {"status": "needs_engine", "packets": 0, "duels": 0, "cases": [],
                "note": "应答式录像已保存；尚需匹配内核重放，未提取动作经验。"}
    offset = packets = duel = turn = phase = turn_player = 0
    started = usable = False
    chains, hints, public = {}, {}, Counter()
    resolving = pending = None
    cases, players = [], {}
    while offset < len(data):
        if offset + 5 > len(data):
            raise ValueError("录像包头不完整")
        kind = data[offset]
        size = struct.unpack_from("<I", data, offset + 1)[0]
        end = offset + 5 + size
        if size > MAX_BYTES or end > len(data):
            raise ValueError("录像包长度无效或文件被截断")
        body = data[offset + 5:end]
        packet_offset = offset
        offset = end
        packets += 1
        if packets > 150000:
            raise ValueError("录像包数量超过上限")
        # Chat, names, embedded private decks and UPDATE_DATA never enter examples.
        if kind == 4:
            if len(body) not in (17, 18):
                raise ValueError("不支持的 START 布局")
            started = usable = True
            duel += 1
            turn = phase = 0
            chains, hints, public = {}, {}, Counter()
            resolving = pending = None
        elif not started:
            continue
        elif kind == 235 and len(body) == 604:
            def name(at):
                value = body[at:at + 100].decode("utf-16-le", errors="replace").split("\0", 1)[0]
                return "".join(c for c in value if c.isprintable())[:30]
            players[str(duel)] = [name(0), name(300)]
        elif kind == 40:
            if len(body) != 1 or body[0] not in (0, 1):
                raise ValueError("不支持的回合布局")
            turn += 1
            turn_player = body[0]
            pending = None
        elif kind == 41:
            if len(body) != 2:
                raise ValueError("不支持的阶段布局")
            phase = struct.unpack("<H", body)[0]
            pending = None
        elif kind == 70:
            if len(body) != 16:
                raise ValueError("不支持的连锁布局")
            code = struct.unpack_from("<I", body)[0] & 0x7fffffff
            description = struct.unpack_from("<I", body, 11)[0]
            index = body[15]
            chains[index] = {"card": code, "player": body[8], "location": body[5],
                             "description": description, "negated": False}
            pending = None
        elif kind == 72:
            if len(body) != 1:
                raise ValueError("不支持的连锁结算布局")
            resolving = chains.get(body[0])
            hints.clear()
            pending = None
        elif kind in (75, 76):
            if len(body) != 1:
                raise ValueError("不支持的连锁无效布局")
            if body[0] in chains:
                chains[body[0]]["negated"] = True
            pending = None
        elif kind == 2:
            if len(body) == 6 and body[0] == 3 and body[1] in (0, 1):
                hints[body[1]] = struct.unpack_from("<I", body, 2)[0]
        elif kind == 15:
            pending = None
            if len(body) < 5 or len(body) != 5 + body[4] * 8:
                raise ValueError("不支持的选卡布局")
            player, cancelable, minimum, maximum, count = body[:5]
            hint = hints.pop(player, 0)
            if not (usable and resolving and not resolving["negated"] and player in (0, 1)
                    and resolving["player"] == player and minimum == maximum == 1
                    and count >= 2 and hint in _DESTINATIONS and phase and turn):
                continue
            choices = []
            for i in range(count):
                code, controller, location, sequence, position = struct.unpack_from("<IBBBB", body, 5 + i * 8)
                choices.append((code & 0x7fffffff, controller, location))
            # Mixed-side/mixed-zone questions need a richer importer; don't infer them.
            if any(code <= 0 or owner != player for code, owner, loc in choices) or len({c[2] for c in choices}) != 1:
                continue
            requirements = [[0 if p == player else 1, loc, code, n]
                            for (p, loc, code), n in sorted(public.items()) if n > 0]
            if len(requirements) > 60:
                continue
            pending = {"duel": duel, "turn": turn, "phase": phase, "player": player,
                       "turn_player": 0 if turn_player == player else 1,
                       "source": dict(resolving), "hint": hint, "choices": choices,
                       "required_public": requirements, "offset": packet_offset, "moves": []}
        elif kind in (10, 11, 12, 13, 14, 16, 18, 19, 20, 21, 22, 23, 24, 25, 26):
            # Another decision breaks the direct selection -> move evidence link.
            pending = None
        elif kind == 50:
            if len(body) != 16:
                raise ValueError("不支持的卡片移动布局")
            code = struct.unpack_from("<I", body)[0] & 0x7fffffff
            old_player, old_loc, old_seq, old_pos, new_player, new_loc, new_seq, new_pos = body[4:12]
            reason = struct.unpack_from("<I", body, 12)[0]
            if pending and (code, old_player, old_loc) in pending["choices"]:
                if (new_player == pending["player"] and new_loc == _DESTINATIONS[pending["hint"]]
                        and reason & 0x40 and not reason & 0x80 and (new_loc != 32 or new_pos & 5)):
                    pending["moves"].append({"code": code, "from": old_loc, "to": new_loc,
                                             "offset": packet_offset})
                else:
                    pending = None
            if code:
                old_key = (old_player, old_loc, code)
                if _public(old_loc, old_pos):
                    public[old_key] = max(0, public[old_key] - 1)
                if _public(new_loc, new_pos):
                    public[(new_player, new_loc, code)] += 1
            elif _public(old_loc, old_pos) or _public(new_loc, new_pos):
                usable = False
                pending = None
                public.clear()
        elif kind == 53:
            if len(body) != 9:
                raise ValueError("不支持的表示形式布局")
            code, player, loc, seq, previous, current = struct.unpack("<IBBBBB", body)
            key = (player, loc, code & 0x7fffffff)
            if code and _public(loc, previous) != _public(loc, current):
                public[key] = public[key] + 1 if _public(loc, current) else max(0, public[key] - 1)
        elif kind == 73:
            if len(body) != 1:
                raise ValueError("不支持的连锁完成布局")
            if pending and resolving is chains.get(body[0]) and not resolving["negated"] and len(pending["moves"]) == 1:
                item = {key: value for key, value in pending.items() if key not in ("choices", "moves")}
                item["selected"] = pending["moves"][0]
                cases.append(item)
                if len(cases) > 1000:
                    raise ValueError("录像案例过多，请拆分文件")
            resolving = pending = None
        elif kind in (74, 5):
            chains, hints = {}, {}
            resolving = pending = None
            if kind == 5:
                started = False
        elif kind in (35, 36, 55, 161, 162):
            # Cannot reliably reconstruct resource locations after these operations.
            usable = False
            public.clear()
            pending = None
    if not duel:
        raise ValueError("未找到支持的对局开始消息；可能是其他版本或压缩录像")
    return {"status": "observed" if cases else "no_cases", "packets": packets,
            "duels": duel, "players": players, "cases": cases,
            "note": "仅提取结算中单选卡与效果移动直接对应的案例；未知手牌、未选动作与操作理由未还原。"}


class ReplayStore:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS replays (id INTEGER PRIMARY KEY, stream TEXT NOT NULL, sha TEXT NOT NULL, name TEXT NOT NULL, created REAL NOT NULL, size INTEGER NOT NULL, report TEXT NOT NULL, UNIQUE(stream, sha))")
            conn.execute("CREATE TABLE IF NOT EXISTS replay_cases (id INTEGER PRIMARY KEY, replay_id INTEGER NOT NULL, player INTEGER NOT NULL, source INTEGER NOT NULL, description INTEGER NOT NULL, hint INTEGER NOT NULL, phase INTEGER NOT NULL, card_hashes TEXT NOT NULL, body TEXT NOT NULL)")
            conn.execute("CREATE INDEX IF NOT EXISTS replay_case_source ON replay_cases(source,description,hint,phase)")
            conn.execute("CREATE TABLE IF NOT EXISTS replay_selections (replay_id INTEGER NOT NULL, duel INTEGER NOT NULL, player INTEGER NOT NULL, PRIMARY KEY(replay_id,duel))")

    @contextmanager
    def connect(self):
        conn = sqlite3.connect(self.root / "replays.db", timeout=5)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def ingest(self, data: bytes, name: str, stream: str, database=None, *, max_files=100, max_storage_mb=512, yrp_runner=None):
        if not stream:
            raise ValueError("缺少当前会话，无法归属录像")
        name = Path(name.replace("\\", "/")).name[:120]
        sha = hashlib.sha256(data).hexdigest()
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM replays WHERE stream=? AND sha=?", (stream, sha)).fetchone()
            retry_pending = row is not None and yrp_runner is not None and json.loads(row['report'])['status']=='needs_engine'
            if row and not (retry_pending and json.loads(row['report'])['status']=='needs_engine'):
                return {**dict(row), "report": json.loads(row["report"]), "duplicate": True}
        report = parse_observations(data, Path(name).suffix.lower(), yrp_runner=yrp_runner)
        # Bind current card texts without loading private decks from embedded replays.
        hashes = {}
        if database is not None and database.available:
            from .combo_knowledge import card_fingerprint
            codes = {c["source"]["card"] for c in report["cases"]} | {c["selected"]["code"] for c in report["cases"]} | {r[2] for c in report["cases"] for r in c["required_public"]}
            for detail in database.card_details(sorted(codes)).values():
                hashes[str(detail.card_id)] = card_fingerprint(detail)
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            # Recheck duplicate after lock: hook and message events may overlap.
            row = conn.execute("SELECT * FROM replays WHERE stream=? AND sha=?", (stream, sha)).fetchone()
            if row and not (retry_pending and json.loads(row['report'])['status']=='needs_engine'):
                return {**dict(row), "report": json.loads(row["report"]), "duplicate": True}
            count, total = conn.execute("SELECT COUNT(*), COALESCE(SUM(size),0) FROM replays").fetchone()
            if not row and (count >= max_files or total + len(data) > max_storage_mb * 1024 * 1024):
                raise ValueError("录像库存储已达上限，请管理员清理后重试")
            # Fixed content-addressed path: uploaded filename never controls a path.
            path = self.root / (sha + ".replay")
            existed = path.exists()
            if not existed:
                with path.open("xb") as handle:
                    handle.write(data)
            try:
                if row:
                    replay_id = row['id']
                    conn.execute('UPDATE replays SET report=? WHERE id=?',(json.dumps(report,ensure_ascii=False),replay_id))
                    conn.execute('DELETE FROM replay_cases WHERE replay_id=?',(replay_id,))
                    conn.execute('DELETE FROM replay_selections WHERE replay_id=?',(replay_id,))
                else:
                    cursor = conn.execute("INSERT INTO replays(stream,sha,name,created,size,report) VALUES(?,?,?,?,?,?)",
                                          (stream, sha, name, time.time(), len(data), json.dumps(report, ensure_ascii=False)))
                    replay_id = cursor.lastrowid
                for case in report["cases"]:
                    bound_codes = {case["source"]["card"], case["selected"]["code"]} | {r[2] for r in case["required_public"]}
                    case_hashes = {str(code): hashes.get(str(code), "") for code in bound_codes}
                    conn.execute("INSERT INTO replay_cases(replay_id,player,source,description,hint,phase,card_hashes,body) VALUES(?,?,?,?,?,?,?,?)",
                                 (replay_id, case["player"], case["source"]["card"], case["source"]["description"], case["hint"], case["phase"], json.dumps(case_hashes), json.dumps(case)))
                conn.commit()
            except Exception:
                conn.rollback()
                if not existed:
                    path.unlink(missing_ok=True)
                raise
        return {"id": replay_id, "name": name, "report": report, "duplicate": False, 'reprocessed':bool(retry_pending)}

    def list(self, stream: str, replay_id=0):
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM replays WHERE stream=? AND (?=0 OR id=?) ORDER BY id DESC LIMIT 10", (stream, replay_id, replay_id)).fetchall()
            result = []
            for row in rows:
                enabled = {str(r[0]): r[1] for r in conn.execute("SELECT duel,player FROM replay_selections WHERE replay_id=? ORDER BY duel", (row["id"],))}
                result.append({**dict(row), "report": json.loads(row["report"]), "enabled": enabled})
        return result

    def select_player(self, stream: str, replay_id: int, player: int | None, duel: int | None = None):
        if player not in (None, 0, 1):
            raise ValueError("只能选择1方、2方或0停用")
        with self.connect() as conn:
            row = conn.execute("SELECT report FROM replays WHERE id=? AND stream=?", (replay_id, stream)).fetchone()
            if not row:
                raise ValueError("本会话没有这条录像")
            report = json.loads(row[0])
            if duel is not None and (type(duel) is not int or not 1 <= duel <= report["duels"]):
                raise ValueError("局号超出此录像范围")
            if player is not None and duel is None and report["duels"] > 1:
                raise ValueError("多局录像可能交换玩家编号，请加局号，例如 /学习录像 12 1 2 表示第2局的1方")
            requested_duel = duel
            duel = duel or 1
            count = sum(case["player"] == player and case["duel"] == duel for case in report["cases"])
            if player is not None and not count:
                raise ValueError("该方暂无可用案例；这份录像不能据此学习动作")
            if player is not None:
                bound_count = 0
                for case in conn.execute("SELECT body,card_hashes FROM replay_cases WHERE replay_id=? AND player=?", (replay_id, player)):
                    if json.loads(case["body"])["duel"] == duel and all(json.loads(case["card_hashes"]).values()):
                        bound_count += 1
                if not bound_count:
                    raise ValueError("案例缺少当前卡库的卡文绑定，不能启用。请检查卡库后删除此录像并重新上传")
                count = bound_count
            if player is None:
                conn.execute("DELETE FROM replay_selections WHERE replay_id=? AND (? IS NULL OR duel=?)", (replay_id, requested_duel, requested_duel))
            else:
                conn.execute("INSERT INTO replay_selections(replay_id,duel,player) VALUES(?,?,?) ON CONFLICT(replay_id,duel) DO UPDATE SET player=excluded.player", (replay_id, duel, player))
        return count

    def delete(self, stream, replay_id):
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT sha FROM replays WHERE id=? AND stream=?", (replay_id, stream)).fetchone()
            if not row:
                raise ValueError("本会话没有这条录像")
            conn.execute("DELETE FROM replay_cases WHERE replay_id=?", (replay_id,))
            conn.execute("DELETE FROM replay_selections WHERE replay_id=?", (replay_id,))
            conn.execute("DELETE FROM replays WHERE id=? AND stream=?", (replay_id, stream))
            if not conn.execute("SELECT 1 FROM replays WHERE sha=?", (row[0],)).fetchone():
                (self.root / (row[0] + ".replay")).unlink(missing_ok=True)
        return True

    def context_for_question(self, stream: str, question: dict, database=None):
        if question.get("kind") != "select_card" or database is None or not database.available:
            return (), ()
        src = source(question)
        if src["status"] != "resolving" or src["player"] != 0:
            return (), ()
        try:
            state = parse_board_state(question["state"])
        except (KeyError, ValueError, TypeError):
            return (), ()
        index = src["chain_index"]
        if (not index or index != state.data["solving_chain_index"] or index > len(state.data["chain"])
                or integer(question.get("min")) != 1 or integer(question.get("max")) != 1):
            return (), ()
        link = state.data["chain"][index - 1]
        if any(link[key] != src[target] for key, target in (("code", "card"), ("player", "player"), ("location", "location"), ("description", "description"))):
            return (), ()
        visible = Counter((p["side"], loc, c["code"]) for p in state.data["players"]
                          for loc, zone in _PUBLIC_ZONES.items() for c in p["zones"][zone] if c["known"] and _public(loc, c["position"]))
        with self.connect() as conn:
            rows = conn.execute("SELECT c.*,r.id AS replay_number,s.duel AS selected_duel FROM replay_cases c JOIN replays r ON r.id=c.replay_id JOIN replay_selections s ON s.replay_id=r.id AND s.player=c.player WHERE r.stream=? AND c.source=? AND c.description=? AND c.hint=? AND c.phase=? ORDER BY c.id DESC LIMIT 200",
                                (stream, src["card"], src["description"], integer(question.get("hint")), state.data["phase"])).fetchall()
        lines, ids, seen = [], [], set()
        from .combo_knowledge import card_fingerprint
        current = {str(code): card_fingerprint(detail) for code, detail in database.card_details(
            sorted({code for row in rows for code in map(int, json.loads(row["card_hashes"]))})).items()} if rows else {}
        for row in rows:
            case = json.loads(row["body"])
            if case["duel"] != row["selected_duel"]:
                continue
            if state.data["turn_player"] != case["turn_player"]:
                continue
            bound = json.loads(row["card_hashes"])
            if any(not h or current.get(code) != h for code, h in bound.items()):
                continue
            if src["location"] != case["source"]["location"]:
                continue
            if not all(visible[(side, loc, code)] >= n for side, loc, code, n in case["required_public"]):
                continue
            picked = case["selected"]
            options = [c for c in candidates(question) if c["code"] == picked["code"] and c["controller"] == 0 and c["location"] == picked["from"]]
            if not options or picked["code"] in seen:
                continue
            seen.add(picked["code"])
            indexes = ",".join(str(c["index"]) for c in options)
            lines.append(f"录像#{row['replay_number']} 案例#{row['id']}，第{case['duel']}局第{case['turn']}回合：来源卡{src['card']}结算中，观察到卡{picked['code']}从区域{picked['from']}到{picked['to']}；当前同卡候选序号{indexes}。原录像手牌条件和操作理由未知，不能据此认定最优；重新比较当前手牌、墓地已有资源与Combo目标。")
            ids.append(row["id"])
            if len(lines) == 2:
                break
        return tuple(lines), tuple(ids)
