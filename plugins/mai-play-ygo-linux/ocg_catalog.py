"""OCG card lookup and durable preferences, independent of the bot framework.

All CDB connections are short lived and read only; mutable data belongs to the
host data directory, never the watched plugin/client directories.
"""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import random
import sqlite3
from typing import Any


SHANGHAI = timezone(timedelta(hours=8))
PAGE_SIZE = 5


def normal_name(text: str) -> str:
    return "".join(ch.casefold() for ch in text if ch.isalnum())


class OcgCatalog:
    def __init__(self, cdb: Path | None, data_dir: Path, nickname_path: Path):
        self.cdb = cdb
        self.data_dir = data_dir
        self.state_path = data_dir / "ocgbot.sqlite3"
        self.aliases = json.loads(nickname_path.read_text(encoding="utf-8"))

    def _connection(self):
        if self.cdb is None or not self.cdb.is_file():
            raise ValueError("本地卡库不可用，请在运行环境中配置 cards.cdb。")
        connection = sqlite3.connect(self.cdb.resolve().as_uri() + "?mode=ro", uri=True)
        connection.row_factory = sqlite3.Row
        return connection

    def _state(self):
        self.data_dir.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.state_path)
        connection.execute("CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        return connection

    def load(self, key: str, default: Any = None) -> Any:
        with closing(self._state()) as connection:
            row = connection.execute("SELECT value FROM state WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def save(self, key: str, value: Any) -> None:
        self.save_many({key: value})

    def save_many(self, values: dict[str, Any]) -> None:
        """Publish related preferences together, or keep the previous snapshot."""
        rows = [(key, json.dumps(value, ensure_ascii=False)) for key, value in values.items()]
        with closing(self._state()) as connection, connection:
            connection.executemany("INSERT OR REPLACE INTO state VALUES (?, ?)", rows)

    def terms(self, keyword: str) -> list[str]:
        exact = [x["name"] for x in self.aliases
                 if x["nk_type"] == 0 and x["nick_name"].casefold() == keyword.casefold()]
        if exact:
            return list(dict.fromkeys(exact))
        for alias in self.aliases:
            if alias["nk_type"] == 1 and alias["nick_name"] in keyword:
                keyword = keyword.replace(alias["nick_name"], alias["name"])
        return [keyword]

    @staticmethod
    def card(row: sqlite3.Row) -> dict:
        fields = set(row.keys())
        return {"id": row["id"], "cn_name": row["name"],
                "jp_name": row["jp_name"] if "jp_name" in fields else "",
                "en_name": row["en_name"] if "en_name" in fields else "",
                "text": {"desc": row["desc"] or "", "pdesc": row["pdesc"] if "pdesc" in fields else ""},
                "data": {key: int(row[key] or 0) for key in
                         ("type", "atk", "def", "level", "race", "attribute")}}

    def search(self, keyword: str, page: int = 1) -> dict:
        keyword = keyword.strip()
        if not keyword or len(keyword) > 150:
            raise ValueError("请输入 1～150 字的卡名或卡号。")
        if page < 1 or page > 10000:
            raise ValueError("页码必须在 1～10000 之间。")
        terms = self.terms(keyword)
        clauses, values = [], []
        for term in terms:
            clauses.append("t.name LIKE ? ESCAPE '\\'")
            escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            values.append("%" + escaped + "%")
        if keyword.isdecimal() and len(keyword) <= 10:
            clauses.append("t.id = ?")
            values.append(int(keyword))
        where = "(" + " OR ".join(clauses) + ")"
        with closing(self._connection()) as connection:
            columns = {row[1] for row in connection.execute("PRAGMA table_info(texts)")}
            extra = "".join(",t." + name for name in ("pdesc", "jp_name", "en_name") if name in columns)
            for name in ("jp_name", "en_name"):
                if name in columns:
                    clauses.append(f"t.{name} LIKE ? ESCAPE '\\'")
                    values.append("%" + keyword.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%")
            where = "(" + " OR ".join(clauses) + ")"
            total = connection.execute(f"SELECT count(*) FROM texts t JOIN datas d ON t.id=d.id WHERE {where}", values).fetchone()[0]
            rows = connection.execute(
                "SELECT t.id,t.name,t.desc,d.type,d.atk,d.def,d.level,d.race,d.attribute" + extra + " "
                f"FROM texts t JOIN datas d ON t.id=d.id WHERE {where} "
                "ORDER BY CASE WHEN t.name=? THEN 0 ELSE 1 END,t.id LIMIT ? OFFSET ?",
                [*values, keyword, PAGE_SIZE, (page - 1) * PAGE_SIZE]).fetchall()
        return {"cards": [self.card(row) for row in rows], "total": total,
                "page": page, "pages": (total + PAGE_SIZE - 1) // PAGE_SIZE, "source": "本地对局卡库"}

    def random_card(self, seed: str | None = None) -> dict:
        with closing(self._connection()) as connection:
            columns = {row[1] for row in connection.execute("PRAGMA table_info(texts)")}
            extra = "".join(",t." + name for name in ("pdesc", "jp_name", "en_name") if name in columns)
            # Exclude aliases, tokens and client-only custom cards from casual draws.
            ids = [row[0] for row in connection.execute(
                "SELECT t.id FROM texts t JOIN datas d ON t.id=d.id "
                "WHERE t.id>0 AND t.id<100000000 AND d.alias=0 AND (d.type & 16384)=0 ORDER BY t.id")]
            if not ids:
                raise ValueError("卡库里没有可抽取的卡片。")
            rng = random.Random(int(hashlib.sha256(seed.encode()).hexdigest(), 16)) if seed else random.SystemRandom()
            card_id = rng.choice(ids)
            row = connection.execute(
                "SELECT t.id,t.name,t.desc,d.type,d.atk,d.def,d.level,d.race,d.attribute" + extra + " "
                "FROM texts t JOIN datas d ON t.id=d.id WHERE t.id=?", (card_id,)).fetchone()
        return self.card(row)

    def daily(self, identity: str, day: str | None = None) -> dict:
        if not identity:
            raise ValueError("缺少玩家身份，无法生成个人卡运。")
        day = day or datetime.now(SHANGHAI).date().isoformat()
        key = "daily:" + hashlib.sha256(f"{day}:{identity}".encode()).hexdigest()
        saved = self.load(key)
        if saved:
            return saved
        seed = f"{day}:{identity}"
        digest = hashlib.sha256(seed.encode()).digest()
        activities = ["同调", "仪式", "融合", "超量", "连接", "灵摆", "开包", "摸鱼", "锻炼", "说书"]
        result = {"date": day, "score": int.from_bytes(digest[:4], "big") % 101,
                  "good": [a for i, a in enumerate(activities) if digest[i] % 4 == 3],
                  "avoid": [a for i, a in enumerate(activities) if digest[i] % 4 == 0],
                  "card": self.random_card(seed)}
        self.save(key, result)
        return result


def parse_prices(data: Any) -> dict:
    if not isinstance(data, dict) or not isinstance(data.get("data"), list):
        raise ValueError("集换社接口格式发生变化或需要认证。")
    rows = [{key: str(item.get(key, ""))[:200] for key in
             ("number", "rarity", "min_price", "name_cn", "name_origin")}
            for item in data["data"][:10] if isinstance(item, dict)]
    return {"results": rows, "page": data.get("current_page", 1),
            "pages": data.get("last_page", 1), "total": data.get("total", len(rows))}


def parse_metagame(data: Any) -> dict:
    if not isinstance(data, list):
        raise ValueError("萌卡统计接口格式发生变化。")
    counts: dict[str, int] = {}
    updated = set()
    for item in data:
        if not isinstance(item, dict):
            continue
        count = int(item.get("count", 0))
        if count < 0:
            raise ValueError("萌卡统计含负数。")
        name = str(item.get("name") or "未分类")[:100]
        counts[name] = counts.get(name, 0) + count
        if item.get("recent_time"):
            updated.add(str(item["recent_time"])[:32])
    total = sum(counts.values())
    if not total:
        raise ValueError("萌卡没有返回有效样本。")
    ordered = sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))
    top = ordered[:10]
    if len(ordered) > 10:
        top.append(("其他", sum(count for _, count in ordered[10:])))
    return {"total": total, "updated": sorted(updated),
            "results": [{"name": name, "count": count, "share": count / total} for name, count in top]}
