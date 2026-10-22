"""公共服务器（远程房间）模式：卡表过滤与房间参数。

和「本地开房」最大的区别是**服务器会按它自己的禁限卡表检查卡组**。本地内核可以用
``no_check_deck`` 绕过检查，公共服务器不会——它直接回一条 ``STOC_ERROR_MSG``（``msg=2``，
附带卡号）然后把客户端踢出房间，WindBot 只会静默退出。所以远程模式在开局前先按本机
``lflist.conf`` 把卡组洗一遍：

* 禁卡（限制 0）剔除；
* 准限/限制卡按 1/2 张截断；
* 主卡组不足 40 张时，用这副牌里仍可用的卡补满，再用一组常见合法卡兜底；
* 主卡组最多 60、额外/副卡组最多 15。

它不是服务器那张表的替代品（服务器可能比本机多禁几张新卡），但能挡掉绝大多数
「开局就被踢」的情况；真被服务器拒了，插件会把 WindBot 日志里的卡号报出来。

本模块只做纯数据转换，不联网、不依赖 SDK。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

import re


class RemoteDeckError(RuntimeError):
    """远程卡表无法整理成合法卡组时抛出。"""


#: 补足主卡组用的兜底卡（都是长期合法的常见卡；实际使用时仍按 lflist 的限量过滤）。
FALLBACK_CARDS: Tuple[int, ...] = (
    89631139,  # 青眼白龙
    38517737,  # 青眼亚白龙
    71039903,  # 太古的白石
    45467446,  # 白色灵龙
    79814787,  # 青眼立体龙
    8240199,   # 青色眼睛的贤士
    35261759,  # 强欲而贪欲之壶
    38120068,  # 抵价购物
    39701395,  # 调和的宝札
)


@dataclass(frozen=True)
class FilteredDeck:
    """过滤结果。"""

    path: Path
    main: int
    extra: int
    side: int
    removed: Tuple[int, ...]
    added: Tuple[int, ...]


def load_banlist(lflist_path: Path) -> Dict[int, int]:
    """读 ``lflist.conf`` 的**第一张表**，返回 ``{卡号: 限制张数}``。

    公共服务器自己的表可能不同；这里用本机表做第一层过滤。第一张表通常是当前默认表
    （文件开头是 ``!2025.4`` 这种），后面的 TCG/MD 分表不参与。
    """

    path = Path(lflist_path)
    if not path.is_file():
        raise RemoteDeckError(f"找不到禁限卡表：{path}")
    limits: Dict[int, int] = {}
    started = False
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("!"):
            if started:
                break
            started = True
            continue
        if not started:
            continue
        match = re.match(r"^(\d{1,10})\s+([0-3])\b", line)
        if match:
            card_id = int(match.group(1))
            limits.setdefault(card_id, int(match.group(2)))
    if not limits:
        raise RemoteDeckError(f"禁限卡表里没有读到任何条目：{path}")
    return limits


@dataclass
class _DeckSections:
    main: List[int]
    extra: List[int]
    side: List[int]


def _read_ydk(path: Path) -> _DeckSections:
    main: List[int] = []
    extra: List[int] = []
    side: List[int] = []
    current: Optional[List[int]] = None
    for raw in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if line.startswith("#main"):
            current = main
        elif line.startswith("#extra"):
            current = extra
        elif line.startswith("!side"):
            current = side
        elif line.isdigit() and current is not None:
            current.append(int(line))
    return _DeckSections(main, extra, side)


def _write_ydk(path: Path, sections: _DeckSections, *, source: Path) -> None:
    lines = [
        f"#created by mai-play-ygo-linux remote filter (from {source.name})",
        "#main",
        *[str(card) for card in sections.main],
        "#extra",
        *[str(card) for card in sections.extra],
        "!side",
        *[str(card) for card in sections.side],
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _limit(limits: Dict[int, int], card_id: int) -> int:
    return int(limits.get(card_id, 3))


def _cap(cards: Iterable[int], limits: Dict[int, int]) -> List[int]:
    """去掉禁卡，并按限量截断。"""

    out: List[int] = []
    counts: Dict[int, int] = {}
    for card_id in cards:
        limit = _limit(limits, card_id)
        if limit <= 0:
            continue
        used = counts.get(card_id, 0)
        if used >= limit:
            continue
        counts[card_id] = used + 1
        out.append(card_id)
    return out


def filter_deck(
    source: Path,
    destination: Path,
    *,
    lflist_path: Path,
    main_min: int = 40,
    main_max: int = 60,
    extra_max: int = 15,
    side_max: int = 15,
    fallback: Sequence[int] = FALLBACK_CARDS,
) -> FilteredDeck:
    """把一副 ``.ydk`` 洗成公共服务器能接受的卡组，写到 ``destination``。

    Raises:
        RemoteDeckError: 源文件/禁限表读不了，或补不满 40 张主卡组。
    """

    source = Path(source)
    if not source.is_file():
        raise RemoteDeckError(f"找不到卡组文件：{source}")
    limits = load_banlist(lflist_path)
    sections = _read_ydk(source)
    original = list(sections.main) + list(sections.extra) + list(sections.side)

    main = _cap(sections.main, limits)
    extra = _cap(sections.extra, limits)
    side = _cap(sections.side, limits)

    # 1) 先用这副牌里仍在限量内的卡补主卡组（保持原来的构筑倾向）
    counts: Dict[int, int] = {}
    for card_id in main:
        counts[card_id] = counts.get(card_id, 0) + 1
    for card_id in list(dict.fromkeys(sections.main)):
        while len(main) < main_min and counts.get(card_id, 0) < _limit(limits, card_id):
            main.append(card_id)
            counts[card_id] = counts.get(card_id, 0) + 1

    # 2) 还差就用兜底卡补（同样受 lflist 限量约束）
    for card_id in fallback:
        while len(main) < main_min and counts.get(card_id, 0) < _limit(limits, card_id):
            main.append(card_id)
            counts[card_id] = counts.get(card_id, 0) + 1

    if len(main) < main_min:
        raise RemoteDeckError(
            f"主卡组只能补到 {len(main)} 张（至少 {main_min} 张），请换一副卡组或更新卡表"
        )
    main = main[:main_max]
    extra = extra[:extra_max]
    side = side[:side_max]

    _write_ydk(destination, _DeckSections(main, extra, side), source=source)
    kept = set(main + extra + side)
    removed = tuple(card_id for card_id in original if card_id not in kept)
    added = tuple(card_id for card_id in main if card_id not in sections.main)
    return FilteredDeck(
        path=Path(destination),
        main=len(main),
        extra=len(extra),
        side=len(side),
        removed=removed,
        added=added,
    )
