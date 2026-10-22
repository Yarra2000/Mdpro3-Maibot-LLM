"""赛后复盘知识库的单元测试（SQLite，不依赖模型/宿主）。"""

from __future__ import annotations

from pathlib import Path

from duel.lessons import Lesson, LessonStore


def test_lesson_store_add_search_and_context(tmp_path: Path) -> None:
    store = LessonStore(tmp_path / "lessons.db")
    added = store.add_many(
        [
            Lesson(lesson="对手场上只有一只怪时，先用效果遮蒙者再进战阶", deck="彩虹", tags="阻抗"),
            Lesson(lesson="不要在主阶段把唯一的通召点拿去盖放", deck="彩虹", tags="展开"),
            Lesson(lesson="灰流丽要留给检索，不要随手交给特召", deck="珠泪", tags="手坑"),
        ]
    )
    assert added == 3

    hits = store.search("遮蒙者", limit=5)
    assert hits and "效果遮蒙者" in hits[0].lesson

    deck_hits = store.search("", deck="珠泪", limit=5)
    assert deck_hits and deck_hits[0].deck == "珠泪"

    context = store.context_lines("彩虹", limit=5)
    assert context and any("通召" in line or "遮蒙者" in line for line in context)


def test_lesson_store_skips_too_short(tmp_path: Path) -> None:
    store = LessonStore(tmp_path / "lessons.db")
    assert store.add_many([Lesson(lesson="短"), Lesson(lesson="   ")]) == 0
