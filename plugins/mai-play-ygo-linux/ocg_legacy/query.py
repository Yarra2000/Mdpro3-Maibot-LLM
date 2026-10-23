"""Original nickname, fuzzy matching, sort and paging using parameterized SQL."""
from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import sqlite3

from .card import Card, Card_Extra, CardResult


def result(cards: list, page: int):
    js = CardResult()
    js.amount = len(cards)
    js.all_cards = cards
    js.pageNum = (len(cards) + 4) // 5
    js.nowNum = page
    js.cards = cards[(page-1)*5:page*5] if 1 <= page <= js.pageNum else None
    return js


def _like(term):
    # Original nickNameMatch inserts % between every character, after stripping spaces.
    return "%" + "%".join(ch.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") for ch in term) + "%"


class LegacyQuery:
    def __init__(self, cdb: Path | None, aliases: list, assets, limits: list | None = None):
        self.cdb, self.aliases, self.assets = cdb, aliases, assets
        self.forbidden = limits if limits is not None else json.loads(assets.path("json/forbidden.json").read_text(encoding="utf-8"))

    def _decorate(self, card):
        card.forbidden = next((entry["status"] for entry in self.forbidden if entry.get("name") == card.name), "-")
        return card

    def _rows(self, path, terms, random=False):
        if path is None or not path.is_file():
            return []
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as connection:
            connection.row_factory = sqlite3.Row
            fields = {row[1] for row in connection.execute("PRAGMA table_info(texts)")}
            if "name" not in fields:
                return []
            extra = ",t.pdesc" if "pdesc" in fields else ""
            if random:
                where, values = "t.name=(SELECT name FROM texts ORDER BY RANDOM() LIMIT 1)", []
            elif isinstance(terms, int):
                where, values = "t.id=?", [terms]
            else:
                where = " OR ".join("t.name LIKE ? ESCAPE '\\'" for _ in terms)
                values = [_like(term) for term in terms]
            rows = connection.execute("SELECT t.id,t.name,t.desc,d.type,d.atk,d.def,d.level,d.race,d.attribute" + extra +
                " FROM texts t LEFT JOIN datas d ON t.id=d.id WHERE " + where + " GROUP BY t.name", values).fetchall()
        cards = []
        for row in rows:
            data = dict(row)
            if data.get("pdesc"):
                data["desc"] = "〖灵摆效果〗\n" + data["pdesc"] + "\n〖怪兽效果〗\n" + data["desc"]
            cards.append(self._decorate(Card(data)))
        return cards

    def search(self, keyword: str, page=1, _as_name=False):
        if not keyword.strip() or len(keyword) > 150 or not 1 <= page <= 10000:
            raise ValueError("请输入需要查询的卡名")
        keyword = keyword.strip()
        if keyword.isdecimal() and len(keyword) <= 10 and not _as_name:
            terms = int(keyword)
        else:
            name = keyword.replace(" ", "").upper()
            exact = [entry["name"] for entry in self.aliases if entry["nk_type"] == 0 and entry["nick_name"].upper() == name]
            if exact:
                terms = exact
            else:
                for entry in self.aliases:
                    if entry["nk_type"] == 1:
                        name = name.replace(entry["nick_name"].upper(), entry["name"])
                terms = [name]
        cards = self._rows(self.cdb, terms)
        # Default original pre-release and custom cards remain available.
        known = {card.cardId for card in cards}
        for relative in ("cdb/test-release.cdb",):
            for card in self._rows(self.assets.path(relative), terms):
                if card.cardId not in known:
                    known.add(card.cardId)
                    cards.append(card)
        custom = self.assets.path("cdb/extra_card.cdb")
        if custom.is_file():
            with closing(sqlite3.connect(custom.resolve().as_uri()+"?mode=ro",uri=True)) as connection:
                connection.row_factory=sqlite3.Row
                if isinstance(terms,int):
                    rows=connection.execute("SELECT * FROM datas WHERE id=? GROUP BY name",(terms,)).fetchall()
                else:
                    rows=connection.execute("SELECT * FROM datas WHERE "+" OR ".join("name LIKE ? ESCAPE '\\'" for _ in terms)+" GROUP BY name",[_like(t) for t in terms]).fetchall()
            cards.extend(self._decorate(Card_Extra(dict(row))) for row in rows if row['id'] not in known)
        if not cards and isinstance(terms,int):
            return self.search(keyword,page,_as_name=True)
        if not isinstance(terms,int):
            cards.sort(key=lambda card:len(card.name))
        return result(cards,page)

    def random(self):
        cards = self._rows(self.cdb, [], random=True)
        if not cards:
            raise ValueError("咿呀？卡组被送进异次元了呢~")
        return result(cards[:1],1)
