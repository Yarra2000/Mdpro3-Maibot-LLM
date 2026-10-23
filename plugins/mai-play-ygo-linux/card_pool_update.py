"""Versioned encyclopedia snapshots from the documented ygocdb bulk API.

The advertised MD5 hashes cards.json, NOT cards.zip. Download/build runs in a
worker; only the plugin event loop publishes the atomic current.json pointer.
This database is reference data, never an engine/script installation.
"""
from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
from pathlib import Path
import re
import sqlite3
import tempfile
import threading
import time
from typing import Any, Callable
import uuid
import zipfile

from .duel.netguard import guarded_request


DEFAULT_POOL_ENDPOINT = "https://ygocdb.com/api/v0/"
MAX_ARCHIVE = 32 * 1024 * 1024
MAX_JSON = 128 * 1024 * 1024
DATA_FIELDS = ("ot", "alias", "setcode", "type", "atk", "def", "level", "race", "attribute", "category")


def timestamp() -> str:
    return datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds")


@dataclass
class PreparedPool:
    digest: str
    count: int
    temporary: Path | None = None
    skipped: int = 0

    def discard(self) -> None:
        if self.temporary is not None:
            self.temporary.unlink(missing_ok=True)


class CardPoolUpdater:
    def __init__(self, directory: Path, endpoint: str = DEFAULT_POOL_ENDPOINT,
                 fetch: Callable[..., bytes] | None = None):
        endpoint = endpoint.strip().rstrip("/") + "/"
        if not endpoint.startswith("https://") or "?" in endpoint or "#" in endpoint:
            raise ValueError("卡池源必须是没有查询参数的 HTTPS API 根地址。")
        self.directory = directory
        self.endpoint = endpoint
        self.fetch = fetch or guarded_request
        self.state_file = directory / "current.json"
        self.state = self._load_state()

    def _load_state(self) -> dict:
        try:
            state = json.loads(self.state_file.read_text(encoding="utf-8"))
            if not isinstance(state, dict):
                return {}
            name = state.get("file", "")
            if name:
                if not isinstance(name, str) or not re.fullmatch(r"pool-[0-9a-f]{32}-[0-9a-f]{32}\.cdb", name):
                    return {}
                if not re.fullmatch(r"[0-9a-f]{32}", str(state.get("md5", ""))) or not isinstance(state.get("count"), int) or state["count"] < 1:
                    return {}
                self.validate(self.directory / name)
            return state
        except (OSError, ValueError, sqlite3.Error):
            return {}

    @property
    def active_path(self) -> Path | None:
        name = self.state.get("file")
        path = self.directory / name if name else None
        return path if path is not None and path.is_file() else None

    def _save(self, state: dict) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.directory,
                                         prefix="pointer-", suffix=".tmp", delete=False) as handle:
            temporary = Path(handle.name)
            json.dump(state, handle, ensure_ascii=False, indent=2)
        try:
            temporary.replace(self.state_file)
        finally:
            temporary.unlink(missing_ok=True)
        self.state = state

    def record_error(self, error: str) -> None:
        self._save({**self.state, "checked_at": timestamp(), "last_error": error[:500]})

    def prepare(self, cancel: threading.Event, *, timeout: int = 20) -> PreparedPool:
        digest = self.fetch(self.endpoint + "cards.zip.md5", timeout=timeout, max_bytes=128).decode("ascii").strip()
        # The live API returns a JSON string; also accept plain checksums from mirrors.
        if digest.startswith('"'):
            digest = json.loads(digest)
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-fA-F]{32}", digest):
            raise ValueError("上游卡池 MD5 格式无效。")
        digest = digest.lower()
        if cancel.is_set():
            raise InterruptedError("卡池更新已取消。")
        if self.state.get("md5") == digest and self.state.get("source") == self.endpoint and self.active_path:
            try:
                self.validate(self.active_path)
                return PreparedPool(digest, int(self.state["count"]), skipped=int(self.state.get("skipped", 0)))
            except (OSError, ValueError, sqlite3.Error):
                pass  # Repair a damaged local snapshot even if upstream is unchanged.
        compressed = self.fetch(self.endpoint + "cards.zip", timeout=timeout, max_bytes=MAX_ARCHIVE)
        if cancel.is_set():
            raise InterruptedError("卡池更新已取消。")
        with zipfile.ZipFile(io.BytesIO(compressed)) as archive:
            members = archive.infolist()
            entries = [info for info in members if info.filename == "cards.json"]
            if len(members) > 20 or len(entries) != 1 or entries[0].file_size > MAX_JSON:
                raise ValueError("卡池压缩包缺少唯一 cards.json 或解压体积超过上限。")
            # Read a single fixed member; never extract paths from a remote ZIP.
            with archive.open(entries[0]) as handle:
                raw = handle.read(MAX_JSON + 1)
            if len(raw) > MAX_JSON:
                raise ValueError("卡池 JSON 超过体积上限。")
        if hashlib.md5(raw, usedforsecurity=False).hexdigest() != digest:
            raise ValueError("卡池 JSON 的 MD5 校验失败，旧卡池保留。")
        cards = json.loads(raw)
        if not isinstance(cards, dict) or not 1 <= len(cards) <= 100000:
            raise ValueError("卡池 JSON 必须是非空卡片映射，且最多十万条。")
        self.directory.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=self.directory, prefix="build-", suffix=".tmp", delete=False) as handle:
            temporary = Path(handle.name)
        try:
            count = self._build(temporary, cards, cancel)
            if self.active_path and count < self.state.get("count", 0) * 0.9:
                raise ValueError("新卡池数量减少超过 10%，保留旧快照并等待上游恢复。")
            self.validate(temporary)
            if cancel.is_set():
                raise InterruptedError("卡池更新已取消。")
            return PreparedPool(digest, count, temporary, len(cards) - count)
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise

    @staticmethod
    def _build(path: Path, cards: dict, cancel: threading.Event) -> int:
        seen = set()
        with closing(sqlite3.connect(path)) as connection, connection:
            connection.execute("CREATE TABLE texts (id INTEGER PRIMARY KEY,name TEXT NOT NULL,desc TEXT NOT NULL,pdesc TEXT NOT NULL,jp_name TEXT NOT NULL,en_name TEXT NOT NULL)")
            connection.execute("CREATE TABLE datas (id INTEGER PRIMARY KEY,ot INTEGER,alias INTEGER,setcode INTEGER,type INTEGER,atk INTEGER,def INTEGER,level INTEGER,race INTEGER,attribute INTEGER,category INTEGER)")
            for card in cards.values():
                if cancel.is_set():
                    raise InterruptedError("卡池更新已取消。")
                # The public archive includes reference-only entries with no game
                # password/data (currently 44). They cannot be used as game cards.
                if isinstance(card, dict) and type(card.get("id")) is int and card["id"] == 0 and "data" not in card and isinstance(card.get("text"), dict):
                    continue
                if not isinstance(card, dict) or not isinstance(card.get("data"), dict) or not isinstance(card.get("text"), dict):
                    raise ValueError("卡池中存在不完整卡片记录。")
                card_id = card.get("id")
                if isinstance(card_id, bool) or not isinstance(card_id, int) or not 0 < card_id <= 0xFFFFFFFF or card_id in seen:
                    raise ValueError("卡池包含无效或重复卡号。")
                seen.add(card_id)
                text, data = card["text"], card["data"]
                name = card.get("cn_name") or card.get("sc_name") or text.get("name") or card.get("jp_name") or card.get("en_name")
                if not isinstance(name, str) or not name.strip() or len(name) > 500:
                    raise ValueError("卡池中存在无效卡名。")
                descriptions = [text.get(key) or "" for key in ("desc", "pdesc")]
                if any(not isinstance(value, str) or len(value) > 50000 for value in descriptions):
                    raise ValueError("卡池中存在无效卡文。")
                values = []
                for field in DATA_FIELDS:
                    value = data.get(field, 0)
                    if isinstance(value, bool) or not isinstance(value, int):
                        raise ValueError(f"卡片 {card_id} 的 {field} 不是整数。")
                    # setcode is an unsigned 64-bit mask; SQLite stores signed int64.
                    if field == "setcode" and 2**63 <= value < 2**64:
                        value -= 2**64
                    if not -(2**63) <= value < 2**63:
                        raise ValueError(f"卡片 {card_id} 的 {field} 超出整数范围。")
                    values.append(value)
                if data.get("type", 0) <= 0:
                    raise ValueError(f"卡片 {card_id} 缺少有效类型。")
                connection.execute("INSERT INTO texts VALUES (?,?,?,?,?,?)", (card_id, name, *descriptions,
                    str(card.get("jp_name") or text.get("jp_name") or ""), str(card.get("en_name") or text.get("en_name") or "")))
                connection.execute("INSERT INTO datas VALUES (?,?,?,?,?,?,?,?,?,?,?)", (card_id, *values))
        return len(seen)

    @staticmethod
    def validate(path: Path) -> None:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as connection:
            if connection.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise ValueError("卡池数据库完整性校验失败。")
            for table, fields in (("texts", {"id", "name", "desc"}), ("datas", {"id", *DATA_FIELDS})):
                columns = {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}
                if not fields <= columns:
                    raise ValueError("卡池数据库字段不完整。")
            if not connection.execute("SELECT count(*) FROM texts t JOIN datas d ON t.id=d.id").fetchone()[0]:
                raise ValueError("卡池数据库为空。")

    def publish(self, prepared: PreparedPool) -> dict:
        previous = self.state
        path = self.active_path
        updated = prepared.temporary is not None
        if updated:
            name = f"pool-{prepared.digest}-{uuid.uuid4().hex}.cdb"
            path = self.directory / name
            prepared.temporary.replace(path)
        if path is None:
            raise ValueError("没有可激活的卡池。")
        state = {"file": path.name, "md5": prepared.digest, "count": prepared.count,
                 "skipped": prepared.skipped,
                 "source": self.endpoint, "checked_at": timestamp(), "last_error": "",
                 "updated_at": timestamp() if updated else previous.get("updated_at", timestamp())}
        if updated and previous.get("file"):
            state["previous_file"] = previous["file"]
        elif previous.get("previous_file"):
            state["previous_file"] = previous["previous_file"]
        try:
            self._save(state)
        except BaseException:
            if updated:
                path.unlink(missing_ok=True)
            raise
        self._prune_snapshots()
        return {"success": True, "updated": updated, **state}

    def _prune_snapshots(self) -> None:
        # Retain current + previous, with a full-day grace for in-flight readers.
        keep = {self.state.get("file"), self.state.get("previous_file")}
        for path in self.directory.glob("pool-*.cdb"):
            if path.name in keep or not re.fullmatch(r"pool-[0-9a-f]{32}-[0-9a-f]{32}\.cdb", path.name):
                continue
            try:
                if time.time() - path.stat().st_mtime > 86400:
                    path.unlink()
            except OSError:
                pass  # An open Windows reader can temporarily retain an old snapshot.
