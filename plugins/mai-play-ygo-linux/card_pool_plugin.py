"""MaiBot lifecycle, status and operator commands for automatic OCG updates."""
from __future__ import annotations

import asyncio
from datetime import datetime
import logging
import os
from pathlib import Path
import threading
from typing import Any

from maibot_sdk import Command, Field, PluginConfigBase, Tool

from .card_pool_update import CardPoolUpdater, DEFAULT_POOL_ENDPOINT


logger = logging.getLogger("mai-play-ygo.card_pool")


class CardPoolConfig(PluginConfigBase):
    __ui_label__ = "卡池自动更新"
    __ui_icon__ = "refresh-cw"
    __ui_order__ = 10

    auto_update: bool = Field(default=True, description="自动更新查卡、抽卡和猜卡资料卡池")
    interval_hours: int = Field(default=12, ge=1, le=168, description="自动检查间隔（小时）")
    endpoint: str = Field(default=DEFAULT_POOL_ENDPOINT, description="提供 cards.zip 和 cards.zip.md5 的 HTTPS API 根地址")
    timeout: int = Field(default=20, ge=5, le=120, description="每次网络请求超时（秒）")


class CardPoolTools:
    def _card_pool_updater(self) -> CardPoolUpdater:
        key = (Path(self.ctx.paths.data_dir) / "ocgbot" / "card_pool", self.config.card_pool.endpoint)
        if getattr(self, "_card_pool_key", None) != key:
            self._card_pool_service = CardPoolUpdater(*key)
            self._card_pool_key = key
        return self._card_pool_service

    def _ocg_pool_path(self) -> Path | None:
        try:
            return self._card_pool_updater().active_path or self._resolve_cards_cdb()
        except (ValueError, OSError):
            # A bad update source must not take the existing card database offline.
            return self._resolve_cards_cdb()

    async def _restart_card_pool_updates(self) -> None:
        await self._stop_card_pool_updates()
        if not self.config.card_pool.auto_update or os.environ.get("MAIPLAYYGO_NO_POOL_FETCH") == "1":
            return
        self._card_pool_loop_task = asyncio.create_task(self._card_pool_loop())

    async def _stop_card_pool_updates(self) -> None:
        tasks = {getattr(self, name, None) for name in ("_card_pool_loop_task", "_card_pool_job_task")}
        tasks.discard(None)
        tasks.discard(asyncio.current_task())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._card_pool_loop_task = None
        self._card_pool_job_task = None

    async def _card_pool_loop(self) -> None:
        try:
            interval = self.config.card_pool.interval_hours * 3600
            delay = 5.0
            try:
                state = self._card_pool_updater().state
                checked = datetime.fromisoformat(state["checked_at"])
                age = (datetime.now(checked.tzinfo) - checked).total_seconds()
                delay = max(delay, (min(interval, 3600) if state.get("last_error") else interval) - age)
            except (KeyError, ValueError, OSError):
                pass
            await asyncio.sleep(delay)
            while True:
                result = await self._request_card_pool_update()
                await asyncio.sleep(interval if result["success"] else min(interval, 3600))
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Card pool scheduler stopped")

    async def _request_card_pool_update(self) -> dict:
        task = getattr(self, "_card_pool_job_task", None)
        if task is None or task.done():
            task = asyncio.create_task(self._card_pool_update_job())
            self._card_pool_job_task = task
        # Command timeout/disconnect doesn't cancel a shared update job.
        return await asyncio.shield(task)

    async def _card_pool_update_job(self) -> dict:
        updater = None
        worker = None
        cancel = threading.Event()
        prepared = None
        try:
            updater = self._card_pool_updater()
            worker = asyncio.create_task(asyncio.to_thread(updater.prepare, cancel,
                                                         timeout=self.config.card_pool.timeout))
            prepared = await asyncio.shield(worker)
            result = updater.publish(prepared)
            if result["updated"]:
                self._ocg_catalog_instance = None
                self._wiki_cache_store = {}
                self._wiki_cache_times = {}
                self._ocg_state()
                self._ocg_searches.clear()
            logger.info("Card pool %s: %s cards", "updated" if result["updated"] else "unchanged", result["count"])
            return {**result, "message": ("卡池已更新" if result["updated"] else "卡池已是最新") + f"，共 {result['count']} 张。"}
        except asyncio.CancelledError:
            cancel.set()
            if worker is not None:
                def discard_result(task):
                    try:
                        task.result().discard()
                    except BaseException:
                        pass
                worker.add_done_callback(discard_result)
            raise
        except Exception as exc:
            if updater is not None:
                try:
                    updater.record_error(str(exc))
                except OSError:
                    logger.warning("Failed to persist card pool status", exc_info=True)
            logger.warning("Card pool update failed; previous pool retained: %s", exc)
            return {"success": False, "message": f"更新卡池失败，旧卡池继续使用：{exc}"}
        finally:
            if prepared is not None:
                prepared.discard()

    @Tool("ygo_card_pool_status", brief_description="查看游戏王资料卡池的版本、卡片数量、自动更新状态和最近更新结果。",
          parameters=[], chat_scope="all", visibility="visible", timeout_ms=10000)
    async def tool_card_pool_status(self, **kwargs: Any) -> dict:
        try:
            updater = self._card_pool_updater()
            state = updater.state
            active = updater.active_path
            lines = ["【游戏王资料卡池】", "自动更新：" + ("开启" if self.config.card_pool.auto_update else "关闭"),
                     f"检查间隔：{self.config.card_pool.interval_hours} 小时"]
            if active:
                lines.extend([f"已同步：{state['count']} 张", f"最近更新：{state.get('updated_at', '未知')}",
                              f"版本：{state['md5']}", f"来源：{state.get('source', updater.endpoint)}"])
                if state.get("skipped"):
                    lines.append(f"排除无卡号的资料条目：{state['skipped']} 条")
            else:
                lines.append("尚无同步快照，当前使用配置的本地卡库或在线查卡。")
            lines.append("最近检查：" + state.get("checked_at", "尚未检查"))
            if state.get("last_error"):
                lines.append("最近失败：" + state["last_error"])
            task = getattr(self, "_card_pool_job_task", None)
            if task is not None and not task.done():
                lines.append("更新任务进行中。")
            lines.append("更新用于查卡/抽卡/卡运/猜卡；对局新卡仍需客户端配套脚本。")
            return {"success": True, "auto_update": self.config.card_pool.auto_update,
                    "count": state.get("count", 0), "md5": state.get("md5", ""),
                    "checked_at": state.get("checked_at", ""), "updated_at": state.get("updated_at", ""),
                    "last_error": state.get("last_error", ""), "content": "\n".join(lines)}
        except Exception as exc:
            return {"success": False, "message": str(exc)}

    @Command("ygo_cmd_card_pool_status", description="查看卡池版本及自动更新状态", pattern=r"^\s*/?卡池状态\s*$")
    async def cmd_card_pool_status(self, stream_id: str = "", **kwargs: Any) -> tuple[bool, str, int]:
        return await self._ocg_reply(await self.tool_card_pool_status(), stream_id)

    @Command("ygo_cmd_card_pool_update", description="立即检查并更新游戏王资料卡池", permission="operator",
             pattern=r"^\s*/?(?:更新卡池|同步卡池)\s*$", timeout_ms=120000)
    async def cmd_card_pool_update(self, stream_id: str = "", **kwargs: Any) -> tuple[bool, str, int]:
        await self.ctx.send.text("正在检查卡池更新；有变化时会下载并校验，请稍候。也可用 /卡池状态 查看进度和结果。", stream_id)
        return await self._ocg_reply(await self._request_card_pool_update(), stream_id)
