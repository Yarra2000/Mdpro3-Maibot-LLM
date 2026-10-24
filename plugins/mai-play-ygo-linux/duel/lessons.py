"""对局复盘知识库：把 LLM 自己赛后总结的「哪一步错了、下次怎么改」存下来。

为什么单独一层：复盘结果既要给下一局决策做参考，又要能被聊天工具检索；
直接塞进 prompt 或日志都会丢。SQLite 足够小、零依赖，也方便按卡组/关键词查。

设计口径：
* **一条教训 = 一个具体局面 + 一个可执行的改法**，不是“这局输了”这种结论；
* 旧条目保留检索；只有逐步证据和候选核验通过的新教训用于自动场景检索；
* 自动检索先检查场景硬条件；可选本地嵌入仅对符合条件的教训排序。
"""

from __future__ import annotations

from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Iterable, List, Optional, Sequence

import json
import sqlite3
import time
import uuid


@dataclass
class Lesson:
    """一条可检索的对局教训。"""

    lesson: str
    deck: str = ""
    opponent: str = ""
    tags: str = ""
    evidence: str = ""
    confidence: float = 0.5
    created_at: float = 0.0
    lesson_id: int = 0
    validated: bool = False
    kind: str = ""
    source_card: int = 0
    hint: str = ""
    phase: str = ""
    required_codes: tuple = ()
    deck_fingerprint: str = ""

    def as_dict(self) -> dict:
        return {**asdict(self),
            "id": self.lesson_id,
            "lesson": self.lesson,
            "deck": self.deck,
            "opponent": self.opponent,
            "tags": self.tags,
            "evidence": self.evidence,
            "confidence": self.confidence,
            "created_at": self.created_at,
        }


class LessonStore:
    """SQLite 版知识库；每次操作短连接，避免线程/生命周期问题。"""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = self._connect()
        try:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS lessons (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at REAL NOT NULL,
                    deck TEXT NOT NULL DEFAULT '',
                    opponent TEXT NOT NULL DEFAULT '',
                    tags TEXT NOT NULL DEFAULT '',
                    lesson TEXT NOT NULL,
                    evidence TEXT NOT NULL DEFAULT '',
                    confidence REAL NOT NULL DEFAULT 0.5
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_lessons_deck ON lessons(deck)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_lessons_created ON lessons(created_at)")
            columns = {row[1] for row in conn.execute("PRAGMA table_info(lessons)")}
            for name, definition in {
                "validated": "INTEGER NOT NULL DEFAULT 0", "kind": "TEXT NOT NULL DEFAULT ''",
                "source_card": "INTEGER NOT NULL DEFAULT 0", "hint": "TEXT NOT NULL DEFAULT ''",
                "phase": "TEXT NOT NULL DEFAULT ''", "required_codes": "TEXT NOT NULL DEFAULT '[]'",
                "deck_fingerprint": "TEXT NOT NULL DEFAULT ''",
            }.items():
                if name not in columns:
                    conn.execute(f"ALTER TABLE lessons ADD COLUMN {name} {definition}")
            conn.execute("CREATE TABLE IF NOT EXISTS duel_reviews (id TEXT PRIMARY KEY, created_at REAL NOT NULL, stream_id TEXT NOT NULL, report TEXT NOT NULL)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_reviews_stream ON duel_reviews(stream_id, created_at)")
            conn.commit()
        finally:
            conn.close()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        return conn

    def add_many(self, lessons: Iterable[Lesson]) -> int:
        """批量写入；返回实际写入条数（空文本/过短条目跳过）。"""

        rows = []
        now = time.time()
        for item in lessons:
            text = " ".join(str(item.lesson or "").split())
            if len(text) < 6:
                continue
            rows.append(
                (
                    float(item.created_at or now),
                    str(item.deck or "").strip(),
                    str(item.opponent or "").strip(),
                    str(item.tags or "").strip(),
                    text[:800],
                    str(item.evidence or "").strip()[:1200],
                    max(0.0, min(1.0, float(item.confidence or 0.0))),
                    int(item.validated), item.kind, int(item.source_card), item.hint, item.phase,
                    json.dumps(item.required_codes), item.deck_fingerprint,
                )
            )
        if not rows:
            return 0
        conn = self._connect()
        try:
            added = 0
            for row in rows:
                if row[7] and conn.execute(
                    "SELECT 1 FROM lessons WHERE deck=? AND lesson=? AND kind=? AND source_card=? AND hint=? AND phase=? AND required_codes=? AND deck_fingerprint=? AND validated=1",
                    (row[1], row[4], row[8], row[9], row[10], row[11], row[12], row[13]),
                ).fetchone():
                    continue
                conn.execute("INSERT INTO lessons(created_at,deck,opponent,tags,lesson,evidence,confidence,validated,kind,source_card,hint,phase,required_codes,deck_fingerprint) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)", row)
                added += 1
            conn.commit()
        finally:
            conn.close()
        return added

    def search(self, query: str, *, deck: str = "", limit: int = 5) -> List[Lesson]:
        """按卡组/关键词取最相关的几条；没有命中就返回该卡组最近的条目。"""

        needle = " ".join(str(query or "").split()).lower()
        deck_key = str(deck or "").strip().lower()
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT * FROM lessons ORDER BY created_at DESC LIMIT 300"
            ).fetchall()
        finally:
            conn.close()
        scored = []
        for row in rows:
            if deck_key and deck_key != str(row["deck"] or "").lower():
                continue
            text = " ".join(
                str(row[key] or "") for key in ("deck", "opponent", "tags", "lesson", "evidence")
            ).lower()
            score = 0.0
            if deck_key and deck_key in str(row["deck"] or "").lower():
                score += 4.0
            if needle:
                if needle in text:
                    score += 6.0
                else:
                    # 中文没有空格：按 2 字片段命中，够小规模检索用
                    grams = {needle[i : i + 2] for i in range(max(len(needle) - 1, 0))}
                    score += min(4.0, sum(1 for gram in grams if gram and gram in text) * 0.8)
            score += float(row["confidence"] or 0.0)
            if score > 0:
                scored.append((score, row))
        if not scored and deck_key:
            scored = [
                (1.0, row)
                for row in rows
                if deck_key in str(row["deck"] or "").lower()
            ]
        scored.sort(key=lambda item: (item[0], float(item[1]["created_at"] or 0)), reverse=True)
        result = []
        for _score, row in scored[: max(1, int(limit))]:
            result.append(
                Lesson(
                    lesson=str(row["lesson"] or ""),
                    deck=str(row["deck"] or ""),
                    opponent=str(row["opponent"] or ""),
                    tags=str(row["tags"] or ""),
                    evidence=str(row["evidence"] or ""),
                    confidence=float(row["confidence"] or 0.0),
                    created_at=float(row["created_at"] or 0.0),
                    lesson_id=int(row["id"] or 0),
                    validated=bool(row["validated"]), kind=row["kind"], source_card=row["source_card"],
                    hint=row["hint"], phase=row["phase"], required_codes=tuple(json.loads(row["required_codes"])),
                    deck_fingerprint=row["deck_fingerprint"],
                )
            )
        return result

    def context_lines(self, deck: str = "", *, limit: int = 5) -> List[str]:
        """旧版手动检索的兼容展示；自动决策必须使用 context_for_question。"""

        lessons = self.search("", deck=deck, limit=limit)
        return [
            f"- [{item.deck or '通用'}] {item.lesson}"
            for item in lessons
            if item.lesson.strip()
        ]

    def eligible_for_question(self, deck: str, question: dict, fingerprint: str = "") -> tuple:
        """Hard eligibility shared by legacy and semantic retrieval. No fuzzy bypass."""
        from .decision_review import scene
        from .selection_context import source
        try:
            state, visible = scene(question)
            question = state.question(question)
        except (ValueError, TypeError, KeyError, UnicodeError):
            return ()
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT * FROM lessons WHERE validated=1 AND confidence>=0.75 AND deck=? AND kind=? ORDER BY created_at DESC LIMIT 100",
                (deck, question.get("kind", "")),
            ).fetchall()
        finally:
            conn.close()
        eligible = []
        for row in rows:
            if row["deck_fingerprint"] and row["deck_fingerprint"] != fingerprint:
                continue
            if row["source_card"] and row["source_card"] != source(question)["card"]:
                continue
            if row["hint"] != str(question.get("hint", "")) or row["phase"] != str(question.get("phase", question.get("my_phase", ""))):
                continue
            try:
                required = set(json.loads(row["required_codes"]))
            except (TypeError, ValueError):
                continue
            if not required or not required <= visible:
                continue
            eligible.append(Lesson(
                lesson=row['lesson'], lesson_id=row['id'], deck=row['deck'],
                opponent=row['opponent'], tags=row['tags'], evidence=row['evidence'],
                confidence=row['confidence'], created_at=row['created_at'],
                validated=bool(row['validated']), kind=row['kind'], source_card=row['source_card'],
                hint=row['hint'], phase=row['phase'], required_codes=tuple(required),
                deck_fingerprint=row['deck_fingerprint'],
            ))
        return tuple(eligible)

    def context_for_question(self, deck: str, question: dict, fingerprint: str = "") -> tuple:
        """Local scene matching. Never reuse a previous question's option indices."""
        lines, ids = [], []
        for item in self.eligible_for_question(deck, question, fingerprint):
            line = f"- 教训#{item.lesson_id}：{item.lesson}"
            if sum(map(len, lines)) + len(line) > 1800:
                break
            lines.append(line)
            ids.append(item.lesson_id)
            if len(lines) == 3:
                break
        return tuple(lines), tuple(ids)

    def save_review(self, stream_id: str, report: dict) -> str:
        report_id = uuid.uuid4().hex
        report["review_id"] = report_id
        conn = self._connect()
        try:
            conn.execute("INSERT INTO duel_reviews VALUES(?,?,?,?)", (report_id, time.time(), stream_id, json.dumps(report, ensure_ascii=False)))
            conn.commit()
        finally:
            conn.close()
        return report_id

    def latest_review(self, stream_id: str) -> Optional[dict]:
        conn = self._connect()
        try:
            row = conn.execute("SELECT report FROM duel_reviews WHERE stream_id=? ORDER BY created_at DESC LIMIT 1", (stream_id,)).fetchone()
            return json.loads(row["report"]) if row else None
        finally:
            conn.close()
