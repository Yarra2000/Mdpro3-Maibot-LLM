"""对局复盘知识库：把 LLM 自己赛后总结的「哪一步错了、下次怎么改」存下来。

为什么单独一层：复盘结果既要给下一局决策做参考，又要能被聊天工具检索；
直接塞进 prompt 或日志都会丢。SQLite 足够小、零依赖，也方便按卡组/关键词查。

设计口径：
* **一条教训 = 一个具体局面 + 一个可执行的改法**，不是“这局输了”这种结论；
* 置信度低/泛泛而谈的条目不进库（由复盘提示词约束，存的时候再做长度过滤）；
* 只按卡组/关键词做轻量检索，不引入向量库——量很小，多一次网络调用不划算。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List, Optional, Sequence

import json
import sqlite3
import time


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

    def as_dict(self) -> dict:
        return {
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
                )
            )
        if not rows:
            return 0
        conn = self._connect()
        try:
            conn.executemany(
                "INSERT INTO lessons(created_at, deck, opponent, tags, lesson, evidence, confidence) "
                "VALUES(?,?,?,?,?,?,?)",
                rows,
            )
            conn.commit()
        finally:
            conn.close()
        return len(rows)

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
                )
            )
        return result

    def context_lines(self, deck: str = "", *, limit: int = 5) -> List[str]:
        """给决策 prompt 用的短行；只取「局面 → 改法」，不要长证据。"""

        lessons = self.search("", deck=deck, limit=limit)
        return [
            f"- [{item.deck or '通用'}] {item.lesson}"
            for item in lessons
            if item.lesson.strip()
        ]
