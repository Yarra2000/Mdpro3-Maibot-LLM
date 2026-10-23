"""Quiet computer practice exposed to the daily activity agent."""
from __future__ import annotations
import asyncio
import contextlib
import dataclasses
import json
import secrets
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
from maibot_sdk import API, Field, PluginConfigBase
from .duel.room import DEFAULT_PROTOCOL_VERSION, WindBotProcess, WindBotSettings
from .duel.session import DuelSession

STREAM = "internal:xiaolan-ygo-practice"


class DailyPracticeConfig(PluginConfigBase):
    __ui_label__ = "空闲电脑练习"
    enabled: bool = Field(default=False, description="允许日常 Agent 发起安静的电脑对战")
    max_games_per_day: int = Field(default=3, ge=1, le=12, description="每天最多发起几局电脑练习，失败也计入")
    max_duration_seconds: int = Field(default=600, ge=60, le=1800, description="每局最长秒数，到时收摊")


class DailyDuelTools:
    @staticmethod
    def _daily_public(record):
        if not record:return None
        data={k:record[k] for k in ["run_id","status","deck","opponent","started_at","finished_at","outcome","note","error","brain_stats"] if k in record}
        data["summary"]=(record.get("summary") or [])[:12]
        data["result"]={k:record["result"][k] for k in ["winner_is_self","turns","duration_seconds"] if k in (record.get("result") or {})}
        return data

    def _daily_path(self):
        return Path(self.ctx.paths.data_dir) / "daily-practice.json"

    def _daily_read(self):
        try:
            return json.loads(self._daily_path().read_text())
        except (FileNotFoundError, ValueError):
            return {"history": []}

    def _daily_write(self, data):
        path = self._daily_path();path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str))
        temp.replace(path)

    def _daily_busy(self):
        runner = self.training_runner()
        return bool(self._duel_slot is not None or self._rooms or self._unloading or (runner and runner.busy))

    def _daily_status(self):
        data = self._daily_read();task = getattr(self, "_daily_task", None)
        current = data.get("current")
        if current and current.get("status") in {"opening", "playing"} and (task is None or task.done()):
            current = {**current, "status": "interrupted", "note": "进程重载，上一局未确认完成"}
            data["history"] = (data.get("history", []) + [current])[-30:]
            data["current"] = None
            self._daily_write(data)
            current = None
        today = datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat()
        attempts = sum(x.get("day") == today for x in data.get("history", []))
        if current and current.get("day") == today:attempts += 1
        problem = self._check_ready() if not self._unloading else "插件正在卸载"
        cfg = self.config.daily_practice
        return {"ready": bool(cfg.enabled and not problem and attempts < cfg.max_games_per_day),
                "enabled": cfg.enabled, "busy": self._daily_busy(), "problem": problem,
                "games_today": attempts, "daily_limit": cfg.max_games_per_day,
                "current": self._daily_public(current), "last_game": self._daily_public((data.get("history") or [None])[-1])}

    @API("xiaolan_ygo", description=(
        "小蓝的游戏王电脑练习。action=status查询可用性；decks列卡组；practice发起一局；"
        "history读最近练习；cancel只取消自己的电脑练习。practice可选deck_number和opponent_number，"
        "编号来自decks，与卡组列表相同；0表示当前固定/随机卡组和内置青眼电脑对手。"
        "复用现有AI出牌模型，结果仅存本地，不向群友发消息，真人开房优先。"
    ), public=True, version="1")
    async def xiaolan_ygo(self, action: str = "status", deck_number: int = 0, opponent_number: int = 0):
        if action == "status":return self._daily_status()
        if action == "history":return {"history": [self._daily_public(x) for x in self._daily_read().get("history", [])[-5:]]}
        if action == "decks":
            if self._deck_pool is None:return {"ok": False, "error": "卡组池尚未就绪"}
            return {"decks": [{"number": n, "name": d.display_name, "main": d.main_count, "extra": d.extra_count}
                              for n, d in self._deck_pool.numbered_decks("")]}
        if action == "cancel":return {"ok": True, "cancelled": await self._yield_daily_practice()}
        if action != "practice":return {"ok": False, "error": "仅允许 status、decks、practice、history、cancel"}
        status = self._daily_status()
        if status["busy"] or not status["ready"]:
            return {"ok": False, "busy": status["busy"], "error": status["problem"] or "当前忙碌、已禁用或达到每日上限"}
        try:
            if isinstance(deck_number, bool) or isinstance(opponent_number, bool):raise ValueError("卡组编号必须是整数")
            deck_number, opponent_number = int(deck_number), int(opponent_number)
            numbered = dict(self._deck_pool.numbered_decks("")) if self._deck_pool else {}
            if deck_number < 0 or opponent_number < 0:raise ValueError("卡组编号不能为负数")
            if (deck_number and deck_number not in numbered) or (opponent_number and opponent_number not in numbered):
                raise ValueError("卡组编号不在decks返回的列表中")
            fixed = self._deck_pool.fixed_deck() if self._deck_pool else None
            deck = self._with_current_style(fixed) if fixed else (self._with_current_style(numbered[deck_number]) if deck_number else self._pick_deck("__daily__", "")[0])
            opponent = self._with_current_style(numbered[opponent_number]) if opponent_number else next((d for d in numbered.values() if d.windbot_deck == "Blue-Eyes"), None)
        except (ValueError, TypeError) as exc:return {"ok": False, "error": str(exc)}
        # Atomic shared-slot reservation; no await since the busy check.
        from .plugin import DuelSlot
        slot = DuelSlot(STREAM);self._duel_slot = slot;self._daily_slot = slot
        current = {"run_id": secrets.token_hex(8), "status": "opening", "started_at": time.time(),
                   "day": datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat(),
                   "deck": deck.display_name if deck else self._fallback_deck_style(),
                   "opponent": opponent.display_name if opponent else "内置青眼电脑对手"}
        try:
            data = self._daily_read();data["current"] = current;self._daily_write(data)
            self._daily_task = asyncio.create_task(self._run_daily_practice(slot, deck, opponent, current))
            slot.opening_task = self._daily_task
        except Exception:
            if self._duel_slot is slot:self._duel_slot = None
            raise
        return {"ok": True, "started": True, **{k:current[k] for k in ["run_id","deck","opponent"]}}

    async def _run_daily_practice(self, slot, deck, opponent, current):
        cpu = None;session = None;result = {**current, "status": "error"}
        try:
            cfg = self._build_session_config(STREAM, None, deck)
            cfg = dataclasses.replace(cfg, in_game_chat=False, taunt_enabled=False, join_timeout=45,
                max_duration=self.config.daily_practice.max_duration_seconds,
                remote_password=("TIME0#xl" + secrets.token_hex(4)) if cfg.remote_host else "")
            cfg.brain_file = await self._start_room_brain(STREAM, deck, session_config=cfg)
            session = DuelSession(cfg, group_id="__daily__", deck=deck, card_db=self._card_db, logger=self._logger)
            slot.session = session
            info = await session.start()
            if not await self._wait_deck_accepted(session, timeout=2 if cfg.remote_host else .8):
                raise RuntimeError(session.deck_error or "我方客户端未能加入")
            cpu_dir = cfg.remote_windbot_dir or cfg.windbot_dir
            cpu_file = self._prepare_remote_deck(opponent) if opponent and cfg.remote_host else (opponent.ydk_path if opponent else None)
            cpu = WindBotProcess(cfg.remote_windbot_executable or cfg.windbot_executable, cpu_dir,
                WindBotSettings(name="Xiaolan-Practice-CPU", deck=opponent.windbot_deck if opponent else "Blue-Eyes",
                    deck_file=cpu_file, password=info.password, db_path=cfg.cards_cdb,
                    version=cfg.remote_version if cfg.remote_host else DEFAULT_PROTOCOL_VERSION,
                    chat=False, debug=True), logger=self._logger)
            self._daily_opponent = cpu
            await cpu.start(cfg.remote_host or "127.0.0.1", cfg.remote_port if cfg.remote_host else info.port)
            from .plugin import ActiveRoom
            slot.phase = "active";slot.room_task = asyncio.current_task()
            self._rooms[STREAM] = ActiveRoom(session, STREAM, "__daily__", asyncio.current_task(),
                deck_name=current["deck"], deck_id=deck.deck_id if deck else 0)
            data=self._daily_read();data["current"]={**current,"status":"playing"};self._daily_write(data)
            outcome = await session.wait_finished()
            result.update(status="finished" if session.finished else ("incomplete" if outcome == "finished" else outcome), outcome=outcome,
                          result=session.result_dict(), summary=session.summary_lines())
            bridge = self._brains.get(STREAM)
            if bridge:result["brain_stats"] = bridge[0].stats.as_dict()
        except asyncio.CancelledError:
            result.update(status="cancelled", note="练习已取消或为真人开房让出资源")
            raise
        except Exception as exc:
            result.update(status="error", error=str(exc))
            if self._logger:self._logger.warning("电脑练习失败：%s", type(exc).__name__)
        finally:
            try:
                try:
                    if cpu:await cpu.stop()
                finally:
                    await self._close_duel_slot(slot)
            finally:
                if getattr(self, "_daily_opponent", None) is cpu:self._daily_opponent = None
                data = self._daily_read();result["finished_at"] = time.time()
                data["history"] = (data.get("history", []) + [result])[-30:]
                if (data.get("current") or {}).get("run_id") == current["run_id"]:data["current"] = None
                self._daily_write(data)

    async def _yield_daily_practice(self):
        slot = getattr(self, "_daily_slot", None);task = getattr(self, "_daily_task", None)
        if slot is None or self._duel_slot is not slot or task is None or task.done():return False
        run_id = (self._daily_read().get("current") or {}).get("run_id")
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):await task
        # A task cancelled before its first turn never enters its own finally block.
        if self._duel_slot is slot:await self._close_duel_slot(slot)
        data = self._daily_read();current = data.get("current")
        if current and current.get("run_id") == run_id:
            record = {**current, "status": "cancelled", "finished_at": time.time(),
                      "note": "练习启动前已取消"}
            data["history"] = (data.get("history", []) + [record])[-30:]
            data["current"] = None;self._daily_write(data)
        return True

    def _daily_shutdown_now(self):
        task = getattr(self, "_daily_task", None)
        if task and not task.done():task.cancel()
        cpu = getattr(self, "_daily_opponent", None)
        if cpu:cpu.kill_now()

    def schedule_daily_action(self, **params):
        return self._run_on_plugin_loop(self.xiaolan_ygo(**params))
