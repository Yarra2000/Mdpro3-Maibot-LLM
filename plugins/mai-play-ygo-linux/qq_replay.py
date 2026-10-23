"""QQ replay ingestion and explicit, stream-scoped observational learning."""
from __future__ import annotations

from pathlib import Path
import asyncio
import base64
import re

from maibot_sdk import Command, Field, PluginConfigBase

from .duel.netguard import guarded_urlopen
from .duel.replay_learning import EXTENSIONS, MAX_BYTES, ReplayStore


class ReplayLearningConfig(PluginConfigBase):
    enabled: bool = Field(default=True, description="自动接收QQ录像文件并解析，不会自动启用动作参考")
    use_examples: bool = Field(default=True, description="对局时参考本会话由管理员启用、条件匹配的录像案例")
    max_files: int = Field(default=100, ge=1, le=1000, description="录像库存储文件数上限；重复上传不重复占用")
    max_storage_mb: int = Field(default=512, ge=20, le=4096, description="录像原件容量上限（MB）；单文件最多20MB")
    yrp_enabled: bool = Field(default=True, description='用独立内核重放YGOMobile 0x1362 YRP2录像，失败不生成经验')
    yrp_engine_dir: str = Field(default='clients/replay-core', description='独立录像内核运行包目录，包含校验清单、卡库和脚本；相对插件目录')


def extract_replay_file(message):
    """Pair each file's name and payload; never mix multiple attachments."""
    raw = message.get("raw_message")
    segments = raw if isinstance(raw, list) else [{"type": "text", "data": raw}] if isinstance(raw, str) else []
    texts = []
    for segment in segments:
        if not isinstance(segment, dict):
            continue
        data = segment.get("data")
        if segment.get("type") == "file" and isinstance(data, dict):
            name = str(data.get("name") or data.get("file") or "")
            if Path(name).suffix.lower() in EXTENSIONS:
                return name, str(data.get("base64") or ""), str(data.get("url") or "")
        if segment.get("type") == "text":
            texts.append(data if isinstance(data, str) else str((data or {}).get("text") or ""))
    texts.append(str(message.get("processed_plain_text") or ""))
    for text in texts:
        match = re.search(r"\[文件\]\s*([^，,\n]+)", text)
        if match and Path(match[1].strip()).suffix.lower() in EXTENSIONS:
            link = re.search(r"链接[:：]\s*(https?://\S+)", text)
            return match[1].strip(), "", link[1].rstrip("，,。.)）") if link else ""
    return None


def download_replay(url):
    blob = guarded_urlopen(url, timeout=10, max_bytes=MAX_BYTES + 1)
    if len(blob) > MAX_BYTES:
        raise ValueError("录像超过20MB")
    return blob


def receipt(item):
    report = item["report"]
    prefix = "本会话已收到过同一份录像" if item.get("duplicate") else "已收到录像"
    lines = [f"{prefix}「{item['name']}」，编号 #{item['id']}。"]
    if report["status"] == "needs_engine":
        lines.append(report["note"])
    else:
        replay = report.get('native_replay')
        if replay:
            lines.append(f"YRP原始应答已验证{replay['responses']}条；" + ('已观察到结束。' if replay['end_observed'] else '仅确认已录下的操作段，结局未知。'))
        counts = [sum(c["player"] == p for c in report["cases"]) for p in (0, 1)]
        lines.append(f"解析{report['duels']}局，提取可追溯选卡案例：1方{counts[0]}条、2方{counts[1]}条。")
        for duel, names in report.get("players", {}).items():
            lines.append(f"第{duel}局：1方={names[0] or '未知'}；2方={names[1] or '未知'}。")
        lines.append("1/2是该局内编号；多局录像换先后手时可能换人，请按局号选择。")
        if report["cases"]:
            lines.append(f"管理员发送 /学习录像 {item['id']} 1 1 启用第1局的1方；第二个数字为1/2方，第三个数字为局号。")
        else:
            lines.append("暂无满足证据条件的案例，尚未学习动作（只选一张且仅有一个候选的强制窗口不计策略案例）。")
    enabled = item.get("enabled", {})
    if enabled:
        lines.append("当前参考：" + "、".join(f"第{d}局{p+1}方" for d, p in enabled.items()))
    lines.append("录像案例是操作参考，不代表最优解；不会自动改写Combo或训练模型参数。/录像学习 查看记录。")
    return "\n".join(lines)


class ReplayLearningTools:
    def _replay_store(self):
        return ReplayStore(Path(self.ctx.paths.data_dir) / "replay_learning")

    async def _receive_replay_file(self, message, stream_id=""):
        if not self.config.replay_learning.enabled:
            return None
        found = extract_replay_file(message)
        if found is None:
            return None
        target = stream_id or str(message.get("session_id") or "")
        if not target:
            return {"continue_processing": False}
        name, encoded, url = found
        # One import at a time, fail fast instead of filling the QQ hook queue.
        if getattr(self, "_replay_importing", False):
            await self.ctx.send.text("正在解析另一份录像，请稍后重新发送。", target)
            return {"continue_processing": False}
        self._replay_importing = True
        try:
            if encoded:
                if len(encoded) > (MAX_BYTES + 2) // 3 * 4:
                    raise ValueError("录像超过20MB")
                blob = base64.b64decode(encoded, validate=True)
            elif url:
                blob = await asyncio.to_thread(download_replay, url)
            else:
                raise ValueError("适配器未提供文件内容或下载链接，请以群文件重新发送")
            cfg = self.config.replay_learning
            runner = self._yrp_runner()
            item = await asyncio.to_thread(self._replay_store().ingest, blob, name, target, self._card_db,
                                           max_files=cfg.max_files, max_storage_mb=cfg.max_storage_mb, yrp_runner=runner)
            text = receipt(item)
        except Exception as exc:
            # Signed QQ URLs or proxy credentials may appear in network exceptions.
            if self._logger is not None:
                self._logger.warning("录像导入失败：%s", type(exc).__name__)
            detail = str(exc) if isinstance(exc, ValueError) and not re.search(r"https?://|token|key=", str(exc), re.I) else type(exc).__name__
            text = f"录像读取或解析失败：{detail[:180]}。没有启用新的动作经验。"
        finally:
            self._replay_importing = False
        await self.ctx.send.text(text, target)
        return {"continue_processing": False}

    @Command("ygo_replay_status", description="查看本会话上传录像的解析和学习状态",
             pattern=r"^\s*/录像学习(?:\s+(?P<replay_id>\d+))?\s*$")
    async def cmd_replay_status(self, stream_id="", replay_id="", **kwargs):
        items = await asyncio.to_thread(self._replay_store().list, stream_id, int(replay_id or 0))
        if replay_id and items:
            text = receipt(items[0])
            for c in items[0]["report"]["cases"][:8]:
                provenance = f"原始应答#{c['response_ordinal']}，重建流偏移" if c.get('evidence_origin') == 'native_response_replay' else '证据偏移'
                text += f"\n第{c['duel']}局第{c['turn']}回合 {c['player']+1}方：来源卡{c['source']['card']}，提示{c['hint']}，选择卡{c['selected']['code']}。{provenance}{c['offset']}→{c['selected']['offset']}。"
        else:
            text = "【本会话录像学习】\n" + ("\n".join(
                f"#{r['id']} {r['name']}：{len(r['report']['cases'])}条观察案例；" + ("参考" + "、".join(f"第{d}局{p+1}方" for d,p in r["enabled"].items()) if r["enabled"] else "未启用")
                for r in items) or "暂无录像，直接发送 .yrp3d / .yrp 文件。")
        sent = await self.ctx.send.text(text, stream_id)
        return bool(sent), "已发送录像学习状态", 1

    @Command("ygo_replay_learn", description="启用指定录像一局中一方的观察案例；0停用",
             pattern=r"^\s*/学习录像\s+(?P<replay_id>\d+)\s+(?P<player>[012])(?:\s+(?P<duel>\d+))?\s*$", permission="operator")
    async def cmd_replay_learn(self, stream_id="", replay_id="", player="", duel="", **kwargs):
        try:
            picked = int(player) - 1 if player != "0" else None
            count = await asyncio.to_thread(self._replay_store().select_player, stream_id, int(replay_id), picked, int(duel) if duel else None)
            text = (f"录像#{replay_id}" + (f"第{duel}局" if duel else "全部局") + "已停用，本群后续决策不再检索这些案例。") if picked is None else f"录像#{replay_id}已启用第{duel or 1}局{player}方的{count}条观察案例，仅在本群匹配效果来源、提示、候选区域和已知公开资源时提供参考；仍由模型判断当前选择。"
        except (ValueError, TypeError) as exc:
            text = f"未启用录像学习：{exc}"
        sent = await self.ctx.send.text(text, stream_id)
        return bool(sent), "已处理录像学习设置", 1

    @Command("ygo_replay_delete", description="删除本会话录像原件与学习案例，释放容量",
             pattern=r"^\s*/删除录像\s+(?P<replay_id>\d+)\s*$", permission="operator")
    async def cmd_replay_delete(self, stream_id="", replay_id="", **kwargs):
        try:
            await asyncio.to_thread(self._replay_store().delete, stream_id, int(replay_id))
            text = f"已删除本会话录像#{replay_id}及案例；其他会话单独上传的副本不受影响。"
        except (ValueError, TypeError) as exc:
            text = str(exc)
        sent = await self.ctx.send.text(text, stream_id)
        return bool(sent), "已处理录像删除", 1

    def _replay_context_provider(self, stream_id):
        # Capture a store per duel, but read switches and enabled rows each step.
        root = Path(self.ctx.paths.data_dir) / "replay_learning"
        store = None
        def provide(question):
            nonlocal store
            cfg = self.config.replay_learning
            if not cfg.enabled or not cfg.use_examples or not (root / "replays.db").is_file():
                return (), ()
            if store is None:
                store = ReplayStore(root)
            return store.context_for_question(stream_id, question, self._card_db)
        return provide

    def _yrp_runner(self):
        cfg = self.config.replay_learning
        if not cfg.yrp_enabled:
            return None
        root = Path(cfg.yrp_engine_dir)
        if not root.is_absolute():
            root = Path(__file__).resolve().parent / root
        if not (root / 'manifest.json').is_file():
            return None
        from .duel.yrp_runner import reconstruct_yrp
        database = getattr(self._card_db, 'path', None)
        return lambda data: reconstruct_yrp(data, root, database)
