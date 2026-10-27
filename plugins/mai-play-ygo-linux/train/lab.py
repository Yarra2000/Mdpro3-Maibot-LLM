"""Authenticated panel integration for local decision examples and bounded tests."""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile

from ..duel.board_state import parse_board_state
from ..duel.brain_bridge import BrainBridge
from ..duel.cards import CardDatabase
from ..duel.combo_knowledge import load_knowledge
from ..duel.direct_model import DirectModelClient, DirectModelSettings
from .lab_runner import LabRunner, LIMITATION
from .lab_store import LabStore, MAX_IMPORT_BYTES


class DecisionLab:
    """HTTP reads are local; paid work is marshalled to the plugin event loop."""

    def __init__(self, plugin):
        self.plugin = plugin
        self.workspace = Path(plugin.ctx.paths.data_dir)
        self.store = LabStore(self.workspace)
        self.runner = LabRunner(workspace=self.workspace, store=self.store, generate=None)

    def _settings(self):
        llm = self.plugin.config.llm
        if not llm.decision_api_enabled:
            raise ValueError("测试页需要先在插件配置中启用独立出牌 API，以保证每次测试的请求上限")
        settings = DirectModelSettings(llm.decision_api_base_url, llm.decision_api_key,
                                       llm.decision_api_model, llm.decision_api_extra_body)
        settings.request_config()
        return settings, int(self.plugin.config.duel.brain_max_tokens), float(llm.decision_timeout_ms)

    def model_info(self):
        try:
            settings, _, _ = self._settings()
            return {"available": True, "label": settings.model, "detail": "使用插件独立出牌 API；单任务最多 32 次请求"}
        except Exception:
            return {"available": False, "label": "独立出牌 API 未配置", "detail": "在插件模型配置中启用并填写独立出牌 API，再回到此页"}

    def _sources(self):
        root = (self.workspace / "brain").resolve()
        if not root.is_dir() or not root.is_relative_to(self.workspace.resolve()) or (self.workspace / "brain").is_symlink():
            return {}
        # The browser only receives opaque IDs, never a server path to read.
        candidates = []
        for path in root.glob("*.decisions.jsonl"):
            try:
                if path.is_symlink() or path.resolve().parent != root or not path.is_file():
                    continue
                stat = path.stat()
                if stat.st_size <= MAX_IMPORT_BYTES:
                    candidates.append((stat.st_mtime, path, stat.st_size))
            except OSError:
                continue
        result = {}
        for stamp, path, size in sorted(candidates, reverse=True)[:100]:
            sid = hashlib.sha256(path.name.encode()).hexdigest()[:32]
            result[sid] = {"id": sid, "label": path.name, "bytes": size, "updated_at": stamp, "path": path}
        return result

    def _db(self):
        current = getattr(self.plugin, "_card_db", None)
        return CardDatabase(current.path if current else None)

    def _knowledge(self, db):
        cfg = self.plugin.config.combo_knowledge
        return load_knowledge(Path(__file__).resolve().parents[1] / "knowledge", db,
                              max_recipes=cfg.max_recipes, max_chars=cfg.max_context_chars) if cfg.enabled else None

    def _bridge_options(self):
        return {"style": getattr(self.plugin.config.llm, "decision_style", "normal"),
                "route_engine_enabled": getattr(self.plugin.config.combo_knowledge, "track_routes", True),
                "protect_core_monsters": getattr(self.plugin.config.combo_knowledge, "protect_core_monsters", True)}

    def _detail(self, sid):
        sample = self.store.detail(sid)
        if sample is None:
            raise ValueError("样本不存在或已被删除")
        db = self._db()
        try:
            q = sample["question"]
            sample["board_text"] = ("尚未发起手牌；先后手只依据我方完整构筑。" if q["kind"] == "select_turn_order"
                                    else parse_board_state(q["state"]).render(db))
            bridge = BrainBridge(prefix=self.workspace / "lab" / "display", generate=None, card_db=db)
            sample["choices_text"] = bridge._build_prompt(q) or "当前题型无法生成说明，请查看原始问题。"
            sample["title"] = "第 " + q["id"] + " 步 · " + q["kind"]
            return sample
        finally:
            db.close()

    def get(self, path, query):
        if path == "/api/lab":
            mode = query.get("labeled", "all")
            if mode not in {"all", "yes", "no"}:
                raise ValueError("标注筛选无效")
            listing = self.store.list_samples(limit=int(query.get("limit", 100)), offset=int(query.get("offset", 0)),
                                              labeled=None if mode == "all" else mode == "yes")
            for sample in listing["items"]:
                sample["title"] = "第 " + str(sample.get("question_id", sample.get("id", ""))) + " 步 · " + sample["kind"]
            status = self.runner.status()
            return {"ok": True, "samples": listing["items"], "total": listing["total"], "counts": listing["counts"],
                    "sources": [{k: v for k, v in row.items() if k != "path"} for row in self._sources().values()],
                    "runs": self.runner.list_runs(), "active_run": self.runner.get_run(status["run_id"]) if status["active"] else None,
                    "model": self.model_info(), "mode_notes": LIMITATION,
                    "limits": {"max_samples": 8, "max_calls": 32, "max_upload_bytes": MAX_IMPORT_BYTES}}
        if path.startswith("/api/lab/sample/"):
            return {"ok": True, "sample": self._detail(path.removeprefix("/api/lab/sample/"))}
        if path.startswith("/api/lab/run/"):
            run = self.runner.get_run(path.removeprefix("/api/lab/run/"))
            if run is None:
                raise ValueError("测试任务不存在")
            return {"ok": True, "run": run}
        if path == "/api/lab/export":
            return self._export(query.get("split", "train"))
        raise ValueError("未知训练测试接口")

    def _export(self, split):
        # Runs on the HTTP worker, never the production event loop; no provider.
        db = self._db()
        try:
            knowledge = self._knowledge(db)
            options = self._bridge_options()
            with tempfile.TemporaryDirectory(prefix="export-", dir=self.workspace / "lab") as tmp:
                directory = Path(tmp)
                def prompt_for(sample):
                    async def capture():
                        prompts = []
                        async def local_capture(prompt):
                            prompts.append(prompt)
                            return None  # No model, no human label in model input.
                        preview = self.runner._preview(sample, directory, db)
                        bridge = BrainBridge(prefix=directory / "brain", generate=local_capture, card_db=db,
                                             combo_knowledge=knowledge, deck_preview=preview, cache_size=0, **options)
                        q = sample["question"]
                        question_text = "\n".join(k + "=" + line for k, value in q.items() for line in value.splitlines()) + "\n"
                        (directory / "brain.q").write_text(question_text, encoding="utf-8")
                        await bridge._tick()
                        if len(prompts) != 1:
                            raise ValueError("存在无法生成提示的样本，导出已停止")
                        return prompts[0]
                    return asyncio.run(capture())
                content = self.store.export_labeled(prompt_for, split=split)
                return {"ok": True, "filename": "xiaolan-" + split + ".jsonl", "content": content,
                        "count": len(content.splitlines()), "scope": "single_decision"}
        finally:
            db.close()

    def post(self, path, body):
        if path == "/api/lab/import":
            if "source_id" in body:
                sid = body["source_id"]
                sources = self._sources()
                if not isinstance(sid, str) or sid not in sources:
                    raise ValueError("来源不存在或超出导入限制，请刷新列表")
                source = sources[sid]
                fd = os.open(source["path"], os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0))
                with os.fdopen(fd, "rb") as handle:
                    payload = handle.read(MAX_IMPORT_BYTES + 1)
                result = self.store.import_data(payload, source=source["label"], session_id="server-" + sid)
            else:
                filename = body.get("filename", "upload.jsonl")
                if not isinstance(filename, str) or not re.fullmatch(r"[^/\\\x00-\x1f]{1,160}\.(?:json|jsonl)", filename, re.I):
                    raise ValueError("请上传 JSON 或 JSONL 文件")
                content = body.get("content")
                if not isinstance(content, str):
                    raise ValueError("导入内容必须是 JSON 文本")
                result = self.store.import_data(content, source=filename)
            return {"ok": True, **result}
        match = re.fullmatch(r"/api/lab/sample/([^/]+)/(label|delete)", path)
        if match:
            sid, action = match.groups()
            if action == "delete":
                return {"ok": True, "deleted": self.store.delete(sid)}
            row = self.store.label(sid, accepted_answers=body.get("accepted_answers"), notes=body.get("note", ""), split=body.get("split"))
            return {"ok": True, "sample": row}
        # Estimation/start/cancel share one loop and cannot overlap a start check.
        return self.plugin._run_on_plugin_loop(self.action(path, body))

    def _estimate(self, body):
        ids = body.get("sample_ids")
        if not isinstance(ids, list) or not 1 <= len(ids) <= 8:
            raise ValueError("请一次选择 1 至 8 道题")
        settings, tokens, timeout = self._settings()
        self.runner.timeout_ms = timeout
        self.runner.bridge_options = self._bridge_options()
        estimate = self.runner.estimate(body.get("sample_ids"), repeats=body.get("rounds", 1), mode=body.get("mode", "single"))
        original = estimate["snapshot_hash"]
        # Changing provider credentials or model after estimation requires a new estimate.
        cfg = self.plugin.config.combo_knowledge
        frozen = [original, settings.base_url, settings.api_key, settings.model, settings.extra_body, tokens,
                  cfg.enabled, getattr(cfg, "max_recipes", None), getattr(cfg, "max_context_chars", None)]
        estimate["snapshot_hash"] = hashlib.sha256(json.dumps(frozen, ensure_ascii=False).encode()).hexdigest()
        return estimate, original, settings, tokens, timeout

    async def action(self, path, body):
        if getattr(self.plugin, "_unloading", False):
            raise ValueError("插件正在重载，请稍后再试")
        if path == "/api/lab/run/estimate":
            return {"ok": True, "estimate": self._estimate(body)[0]}
        if path == "/api/lab/run":
            if self.runner.status()["active"]:
                raise ValueError("已有测试正在运行，请等待完成或取消")
            if getattr(self.plugin, "_duel_slot", None) or getattr(self.plugin, "_rooms", {}):
                raise ValueError("当前有人在打牌，请等本局结束后再启动模型测试")
            estimate, digest, settings, tokens, timeout = self._estimate(body)
            if body.get("snapshot_hash") != estimate["snapshot_hash"]:
                raise ValueError("样本或模型配置已变化，请重新估算后启动")
            async def generate(prompt):
                if getattr(self.plugin, "_duel_slot", None) or getattr(self.plugin, "_rooms", {}):
                    raise ValueError("有新的对局开始，测试已停止")
                client = DirectModelClient(settings)
                try:
                    result = await client.generate(prompt, max_tokens=tokens, timeout=timeout / 1000)
                    return result["response"]
                finally:
                    await client.close()
            db = self._db()
            try:
                self.runner.generate = generate
                self.runner.card_db = db
                self.runner.combo_knowledge = self._knowledge(db)
                run_id = await self.runner.start(body.get("sample_ids"), repeats=body.get("rounds", 1), mode=body.get("mode", "single"),
                                                 expected_snapshot_hash=digest, confirm_calls=body.get("confirm_calls"))
            except BaseException:
                db.close()
                raise
            self.runner._task.add_done_callback(lambda _: db.close())
            self.runner._run["model"] = {"label": settings.model, "max_tokens": tokens}
            self.runner._run["plugin_version"] = "1.2.40"
            self.runner._save(self.runner._run)
            return {"ok": True, "run": self.runner.get_run(run_id)}
        match = re.fullmatch(r"/api/lab/run/([0-9a-f]{32})/cancel", path)
        if match:
            await self.runner.stop(match[1])
            return {"ok": True, "run": self.runner.get_run(match[1])}
        raise ValueError("未知训练测试接口")

    async def shutdown(self):
        await self.runner.shutdown()
