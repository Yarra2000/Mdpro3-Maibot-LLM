"""公共服务器卡表过滤的单元测试（不联网）。"""

from __future__ import annotations

from pathlib import Path

import pytest

from duel.remote import RemoteDeckError, filter_deck, load_banlist


@pytest.fixture
def banlist(tmp_path: Path) -> Path:
    """固定禁限表夹具，不依赖部署包，也不声称是服务器当前卡表。"""
    path = tmp_path / "lflist.conf"
    path.write_text("!fixture\n58820923 0\n89631139 1\n!ignored\n58820923 3\n", encoding="utf-8")
    return path


@pytest.fixture
def source_deck(tmp_path: Path) -> Path:
    """合成卡号只用于过滤算法，不作为真实对局牌组。"""
    path = tmp_path / "source.ydk"
    main = [code for code in range(10000000, 10000012) for _ in range(3)] + [89631139] * 3
    path.write_text("#main\n" + "\n".join(map(str, main)) + "\n#extra\n58820923\n!side\n", encoding="utf-8")
    return path


def _ids(path: Path) -> list[int]:
    return [int(line.strip()) for line in path.read_text(encoding="utf-8").splitlines() if line.strip().isdigit()]


def test_banlist_reads_the_default_table(banlist: Path) -> None:
    limits = load_banlist(banlist)
    assert limits[58820923] == 0, "只读取第一张表，不被后面的表覆盖"


def test_filter_removes_banned_and_fills_main(tmp_path: Path, banlist: Path, source_deck: Path) -> None:
    out = tmp_path / "blue_eyes.ydk"
    result = filter_deck(source_deck, out, lflist_path=banlist)
    assert result.path == out and out.is_file()
    assert result.main == 40, "主卡组要补满 40 张"
    assert result.extra <= 15
    assert 58820923 not in _ids(out), "禁卡不能留在过滤后的卡表里"
    assert _ids(out).count(89631139) <= 1, "限制卡不能超过夹具规定的张数"
    assert result.added, "过滤后不足 40 张时必须补入卡片"
    # 二次过滤应当稳定（不会再把 40 张洗成别的数量）
    again = filter_deck(out, tmp_path / "again.ydk", lflist_path=banlist)
    assert again.main == result.main
    assert again.extra == result.extra


def test_filter_rejects_missing_source(tmp_path: Path, banlist: Path) -> None:
    with pytest.raises(RemoteDeckError):
        filter_deck(tmp_path / "nope.ydk", tmp_path / "out.ydk", lflist_path=banlist)
