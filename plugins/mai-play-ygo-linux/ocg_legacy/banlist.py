"""Refresh lookup-only OCG limit labels without changing any duel rule files."""
from __future__ import annotations

import asyncio
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import json
import logging
import os
import threading
import time

from maibot_sdk import Command

from ..duel.netguard import guarded_request
from ..ocg_catalog import SHANGHAI


logger = logging.getLogger("mai-play-ygo.banlist")
STATE_KEY = "legacy:banlist_update"
RECORDS_KEY = "legacy:forbidden"
MAX_ENTRIES = 5000
LIMIT_FIELDS = (("forbidden", "禁"), ("limited", "限"), ("semi_limited", "准限"))


class FetchCancelled(Exception):
    """A detached read-only worker was asked to stop before its next request."""


@dataclass(frozen=True)
class BanlistSnapshot:
    records: list[dict]
    source_date: str = ""


def _check_cancel(cancel):
    if cancel.is_set():
        raise FetchCancelled("Banlist update cancelled")


def _positive_id(value):
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise ValueError("禁限表包含无效编号")
    text = str(value)
    if not text.isascii() or not text.isdecimal() or len(text) > 20 or int(text) <= 0:
        raise ValueError("禁限表包含无效编号")
    return int(text)


def _digest(records):
    if not isinstance(records, list):
        return None
    try:
        normalized = sorted((int(row["card_id"]), str(row["name"]), str(row["status"])) for row in records)
    except (KeyError, TypeError, ValueError):
        return None
    return hashlib.sha256(json.dumps(normalized, ensure_ascii=False).encode()).hexdigest()


def _failures(state):
    try:
        return max(0, min(1000, int(state.get("failures", 0))))
    except (TypeError, ValueError):
        return 0


def retry_seconds(failures):
    return min(3600, 300 * 2 ** min(4, max(0, failures - 1)))


def _checked_time(state):
    try:
        value = datetime.fromisoformat(str(state.get("checked_at") or ""))
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value
    except ValueError:
        return None


def _display_time(value, fallback):
    parsed = _checked_time({"checked_at": value})
    return parsed.astimezone(SHANGHAI).strftime("%Y-%m-%d %H:%M:%S（北京时间）") if parsed else fallback


def _consume_worker(task):
    try:
        task.exception()
    except BaseException:
        pass


class BanlistUpdateTools:
    def _banlist_init(self):
        if not hasattr(self, "_banlist_generation"):
            self._banlist_generation = 0
            self._banlist_stopping = False
            self._banlist_loop_task = None
            self._banlist_job_task = None
            self._banlist_cancel = None
            self._banlist_wake = asyncio.Event()
            self._banlist_retry_until = 0.0

    def _banlist_auto_enabled(self):
        ocg = self.config.ocg
        return bool(ocg.enabled and ocg.legacy_qq and ocg.banlist_auto_update
                    and os.environ.get("MAIPLAYYGO_NO_BANLIST_FETCH") != "1"
                    and os.environ.get("MAIPLAYYGO_NO_POOL_FETCH") != "1")

    def _banlist_interval(self):
        return max(1, min(168, int(self.config.ocg.banlist_interval_hours))) * 3600

    def _banlist_state(self, catalog=None):
        state = (catalog or self._ocg_catalog()).load(STATE_KEY, {})
        return state if isinstance(state, dict) else {}

    def _fetch_banlist_records(self, endpoint, timeout, cancel):
        """Network-only worker: validate everything and return, never publish."""
        _check_cancel(cancel)
        raw = guarded_request(endpoint + "limits.json", timeout=timeout, max_bytes=2 * 1024 * 1024)
        _check_cancel(cancel)
        payload = json.loads(raw)
        current = payload.get("ja") if isinstance(payload, dict) else None
        if not isinstance(current, dict):
            raise ValueError("禁限表缺少 OCG ja 数据")
        requested = {}
        for field, status in LIMIT_FIELDS:
            entries = current.get(field)
            if not isinstance(entries, (list, dict)) or len(entries) > MAX_ENTRIES:
                raise ValueError("禁限表条目结构或数量异常")
            for value in entries:
                cid = str(_positive_id(value))
                previous = requested.get(cid)
                if previous is not None and previous != status:
                    raise ValueError("同一编号出现冲突的禁限状态")
                requested[cid] = status
        if not requested or len(requested) > MAX_ENTRIES:
            raise ValueError("禁限表为空或条目数量异常")
        records = []
        ids = {}
        names = {}
        cids = list(requested)
        for offset in range(0, len(cids), 100):
            _check_cancel(cancel)
            chunk = cids[offset:offset + 100]
            body = guarded_request(endpoint + "cardset",
                data=json.dumps({"cids": [int(cid) for cid in chunk]}).encode(),
                headers={"Content-Type": "application/json"}, method="POST", timeout=timeout,
                max_bytes=2 * 1024 * 1024)
            _check_cancel(cancel)
            mapped = json.loads(body)
            if not isinstance(mapped, dict):
                raise ValueError("禁限表卡名映射结构异常")
            for cid in chunk:
                row = mapped.get(cid)
                if not isinstance(row, dict):
                    raise ValueError("禁限表卡名映射不完整")
                text = row.get("text") if isinstance(row.get("text"), dict) else {}
                name = text.get("name") or row.get("cn_name")
                if not isinstance(name, str) or not name.strip() or len(name) > 512:
                    raise ValueError("禁限表卡名映射不完整")
                name = name.strip()
                card_id = _positive_id(row.get("id"))
                status = requested[cid]
                # Endpoint CIDs and game card IDs are different namespaces.
                # Validate the mapping's consistency, never guess equality.
                if card_id in ids and ids[card_id] != (name, status):
                    raise ValueError("卡号映射存在冲突")
                if name in names and names[name] != status:
                    raise ValueError("同一卡名出现冲突的禁限状态")
                if card_id not in ids:
                    records.append({"card_id": card_id, "name": name, "status": status})
                ids[card_id] = (name, status)
                names[name] = status
        date = current.get("date")
        source_date = str(date)[:80] if isinstance(date, (str, int)) and not isinstance(date, bool) else ""
        _check_cancel(cancel)
        return BanlistSnapshot(records, source_date)

    async def _restart_banlist_updates(self):
        await self._stop_banlist_updates()
        self._banlist_stopping = False
        self._banlist_retry_until = 0.0
        self._banlist_wake.clear()
        if self._banlist_auto_enabled():
            self._banlist_loop_task = asyncio.create_task(self._banlist_update_loop())

    async def _stop_banlist_updates(self):
        self._banlist_init()
        self._banlist_stopping = True
        self._banlist_generation += 1
        if self._banlist_cancel is not None:
            self._banlist_cancel.set()
        self._banlist_wake.set()
        tasks = {self._banlist_loop_task, self._banlist_job_task}
        tasks.discard(None)
        tasks.discard(asyncio.current_task())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._banlist_loop_task = None
        self._banlist_job_task = None

    def _banlist_due_delay(self, state=None, now=None):
        self._banlist_init()
        state = self._banlist_state() if state is None else state
        now = now or datetime.now(timezone.utc)
        checked = _checked_time(state)
        delay = 0.0
        if state.get("source") == self._endpoint() and checked and checked <= now + timedelta(minutes=5):
            interval = retry_seconds(_failures(state)) if _failures(state) else self._banlist_interval()
            delay = max(0.0, (checked + timedelta(seconds=interval) - now).total_seconds())
        return max(delay, self._banlist_retry_until - time.monotonic(), 0.0)

    async def _banlist_update_loop(self):
        try:
            while not self._banlist_stopping and self._banlist_auto_enabled():
                self._banlist_wake.clear()
                try:
                    delay = self._banlist_due_delay()
                except Exception:
                    # The job records/reports storage failures and keeps a local
                    # backoff even when no durable state can be saved.
                    delay = max(0.0, self._banlist_retry_until - time.monotonic())
                try:
                    await asyncio.wait_for(self._banlist_wake.wait(), timeout=max(5.0, delay))
                    continue
                except asyncio.TimeoutError:
                    pass
                # A manual refresh may have completed at the timeout boundary.
                # Re-read its persisted deadline instead of fetching twice.
                try:
                    if self._banlist_due_delay() > 0:
                        continue
                except Exception:
                    pass
                await self._request_banlist_update(trigger="auto")
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Lookup banlist scheduler stopped")

    async def _request_banlist_update(self, trigger="manual"):
        self._banlist_init()
        if self._banlist_stopping or getattr(self, "_unloading", False):
            return {"success": False, "updated": False, "message": "禁限标记更新服务已停止。"}
        if not self.config.ocg.enabled or not self.config.ocg.legacy_qq:
            return {"success": False, "updated": False, "message": "原版 OCG 查卡功能未启用。"}
        if self._banlist_job_task is None or self._banlist_job_task.done():
            self._banlist_job_task = asyncio.create_task(self._banlist_update_job(
                self._banlist_generation, "auto" if trigger == "auto" else "manual"))
        # A command timeout cannot cancel a refresh shared with other callers.
        return await asyncio.shield(self._banlist_job_task)

    def _banlist_can_publish(self, generation, endpoint, cancel):
        return (not cancel.is_set() and generation == self._banlist_generation
                and not self._banlist_stopping and not getattr(self, "_unloading", False)
                and endpoint == self._endpoint())

    async def _banlist_update_job(self, generation, trigger):
        cancel = threading.Event()
        self._banlist_cancel = cancel
        catalog = worker = None
        endpoint = ""
        previous = {}
        try:
            endpoint = self._endpoint()
            timeout = self.config.wiki.timeout
            catalog = self._ocg_catalog()
            previous = self._banlist_state(catalog)
            worker = asyncio.create_task(asyncio.to_thread(self._fetch_banlist_records, endpoint, timeout, cancel))
            prepared = await asyncio.shield(worker)
            if not self._banlist_can_publish(generation, endpoint, cancel):
                raise asyncio.CancelledError
            digest = _digest(prepared.records)
            updated = digest != _digest(catalog.load(RECORDS_KEY))
            now = datetime.now(timezone.utc)
            counts = Counter(row["status"] for row in prepared.records)
            state = {"source": endpoint, "records_source": endpoint, "ruleset": "ja", "source_date": prepared.source_date, "trigger": trigger,
                     "checked_at": now.isoformat(), "updated_at": now.isoformat() if updated else previous.get("updated_at", now.isoformat()),
                     "next_check_at": (now + timedelta(seconds=self._banlist_interval())).isoformat(),
                     "count": len(prepared.records), "counts": {field: counts[status] for field, status in LIMIT_FIELDS},
                     "digest": digest, "failures": 0, "last_error": ""}
            # One short transaction, on the plugin event loop. A cancelled
            # worker can finish fetching but has no reference to this publisher.
            catalog.save_many({RECORDS_KEY: prepared.records, STATE_KEY: state})
            self._banlist_retry_until = 0.0
            logger.info("Lookup banlist %s: %s entries", "updated" if updated else "unchanged", state["count"])
            return {"success": True, "updated": updated, **state}
        except asyncio.CancelledError:
            cancel.set()
            if worker is not None:
                worker.add_done_callback(_consume_worker)
            raise
        except Exception as exc:
            if not self._banlist_can_publish(generation, endpoint, cancel):
                cancel.set()
                if worker is not None:
                    worker.add_done_callback(_consume_worker)
                raise asyncio.CancelledError from None
            failures = min(1000, (_failures(previous) if previous.get("source") == endpoint else 0) + 1)
            delay = retry_seconds(failures)
            self._banlist_retry_until = time.monotonic() + delay
            now = datetime.now(timezone.utc)
            state = {**previous, "source": endpoint, "ruleset": "ja", "checked_at": now.isoformat(), "trigger": trigger,
                     "next_check_at": (now + timedelta(seconds=delay)).isoformat(),
                     "failures": failures, "last_error": str(exc)[:300] or type(exc).__name__}
            state.setdefault("count", 0)
            if catalog is not None:
                try:
                    catalog.save(STATE_KEY, state)
                except Exception:
                    logger.warning("Unable to save lookup banlist failure state", exc_info=True)
            logger.warning("Lookup banlist refresh failed; previous records retained: %s", state["last_error"])
            return {**state, "success": False, "updated": False, "retry_after": delay,
                    "message": "禁限标记更新失败，旧表继续使用。"}
        finally:
            if self._banlist_cancel is cancel:
                self._banlist_cancel = None
            self._banlist_wake.set()

    async def tool_banlist_status(self, **kwargs):
        try:
            self._banlist_init()
            state = self._banlist_state()
            auto = self._banlist_auto_enabled()
            records = self._ocg_catalog().load(RECORDS_KEY, [])
            count = len(records) if isinstance(records, list) else 0
            running = self._banlist_job_task is not None and not self._banlist_job_task.done()
            next_check = (datetime.now(timezone.utc) + timedelta(seconds=max(5.0, self._banlist_due_delay(state)))).isoformat() if auto else ""
            lines = ["【查卡禁限标记】", "自动更新：" + ("开启" if auto else "关闭"),
                     f"检查间隔：{self.config.ocg.banlist_interval_hours} 小时", "规则来源：OCG（ja）",
                     "来源：" + str(state.get("source") or self._endpoint()) + "limits.json",
                     "最近检查：" + _display_time(state.get("checked_at"), "尚未检查"),
                     "最近变更：" + _display_time(state.get("updated_at"), "尚未更新"),
                     f"已保存条目：{count}", "下次自动检查：" + _display_time(next_check, "未安排")]
            if state.get("source_date"):
                lines.append("上游标注日期：" + str(state["source_date"]))
            if state.get("records_source") and state["records_source"] != state.get("source"):
                lines.append("保留数据来源：" + str(state["records_source"]))
            if state.get("last_error"):
                lines.append("最近失败：" + str(state["last_error"]))
            if running:
                lines.append("更新任务进行中。")
            lines.append("更新用于查卡展示的禁／限／准限标记；对局 Data/lflist.conf 保持独立。")
            return {**state, "success": True, "auto_update": auto, "interval_hours": self.config.ocg.banlist_interval_hours,
                    "count": count, "running": running, "next_check_at": next_check, "content": "\n".join(lines)}
        except Exception as exc:
            return {"success": False, "message": "读取禁限标记状态失败：" + str(exc)[:200]}

    @Command("ygo_cmd_banlist_status", description="查看查卡禁限标记的更新状态", pattern=r"^\s*/?禁卡表状态\s*$")
    async def cmd_banlist_status(self, stream_id="", **kwargs):
        return await self._ocg_reply(await self.tool_banlist_status(), stream_id)
