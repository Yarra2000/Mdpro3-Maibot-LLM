"""公共服务器卡表过滤的单元测试（不联网）。"""

from __future__ import annotations

from pathlib import Path

import pytest

from duel.remote import RemoteDeckError, filter_deck, load_banlist


PLUGIN = Path(__file__).resolve().parent.parent
BLUE_EYES = PLUGIN / "clients/windbot/Decks/AI_BlueEyes.ydk"
LFLIST = PLUGIN / "clients/ygopro/Data/lflist.conf"


def _ids(path: Path) -> list[int]:
    return [int(line.strip()) for line in path.read_text(encoding="utf-8").splitlines() if line.strip().isdigit()]


def test_banlist_reads_the_default_table() -> None:
    limits = load_banlist(LFLIST)
    assert limits[58820923] == 0, "No.95 银河眼暗物质龙在默认表里是禁卡"


def test_filter_removes_banned_and_fills_main(tmp_path: Path) -> None:
    out = tmp_path / "blue_eyes.ydk"
    result = filter_deck(BLUE_EYES, out, lflist_path=LFLIST)
    assert result.path == out and out.is_file()
    assert result.main == 40, "主卡组要补满 40 张"
    assert result.extra <= 15
    assert 58820923 not in _ids(out), "禁卡不能留在过滤后的卡表里"
    # 二次过滤应当稳定（不会再把 40 张洗成别的数量）
    again = filter_deck(out, tmp_path / "again.ydk", lflist_path=LFLIST)
    assert again.main == result.main
    assert again.extra == result.extra


def test_filter_rejects_missing_source(tmp_path: Path) -> None:
    with pytest.raises(RemoteDeckError):
        filter_deck(tmp_path / "nope.ydk", tmp_path / "out.ydk", lflist_path=LFLIST)
