"""Optional retrieval lifecycle must not interrupt an opening/running duel."""
from __future__ import annotations

import asyncio
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

pytest.importorskip("maibot_sdk")
from pydantic import ValidationError
from test_plugin_lifecycle import make_plugin


class Service:
    def __init__(self):
        self.entered = asyncio.Event()
        self.release = asyncio.Event()
        self.closed = 0
        self.calls = []

    async def prepare(self):
        self.entered.set()
        await self.release.wait()
        return {"mode": "hybrid"}

    async def context(self, question, **kwargs):
        self.calls.append((question, kwargs))
        return "synthetic retrieved context"

    def close(self):
        self.closed += 1


class Bridge:
    def __init__(self, **kwargs):
        self.settings = kwargs
        self.style = "normal"
        self.stats = SimpleNamespace(as_dict=lambda: {})
        self.stopped = asyncio.Event()

    async def run(self):
        await self.stopped.wait()

    def stop(self):
        self.stopped.set()


def config(**retrieval):
    return {"plugin": {"config_version": "1.9.0"}, "knowledge_retrieval": retrieval, "card_pool": {"auto_update": False},
            "webui": {"enabled": False}, "llm": {"deck_preview_enabled": False},
            "duel": {"brain_idle_choice": True}}


def test_config_defaults_and_bounds(tmp_path):
    instance, _ = make_plugin(tmp_path)
    cfg = instance.config.knowledge_retrieval
    assert cfg.model_dump() == {"enabled": False, "provider": "maibot",
                                "api_base_url": "", "api_key": "", "api_model": "",
                                "api_timeout_seconds": 2.0, "api_dimensions": 0,
                                "model_cache_dir": "", "model_revision": "registry",
                                "ruleset": "ocg", "top_k": 3, "max_context_chars": 1200, "timeout_ms": 400}
    for key, value in (("top_k", 0), ("top_k", 5), ("timeout_ms", 19), ("timeout_ms", 3001),
                       ("max_context_chars", 199), ("max_context_chars", 2001),
                       ("provider", "unknown"), ("api_timeout_seconds", .09),
                       ("api_timeout_seconds", 11), ("api_dimensions", -1), ("api_dimensions", 8193)):
        with pytest.raises(ValidationError):
            type(cfg).model_validate({key: value})
    assert type(cfg).model_validate({"timeout_ms": 2000}).timeout_ms == 2000


@pytest.mark.asyncio
async def test_default_disabled_does_not_construct_or_prepare_model(tmp_path, monkeypatch):
    instance, _ = make_plugin(tmp_path, config())
    module = sys.modules[type(instance).__module__]
    def forbidden(*args, **kwargs):
        raise AssertionError("disabled retrieval should not create provider")
    monkeypatch.setattr(module, "create_decision_knowledge", forbidden)
    await instance.on_load()
    try:
        assert instance._decision_knowledge is None
        assert instance._retrieval_warmups == {}
    finally:
        await instance.on_unload()


@pytest.mark.asyncio
async def test_load_and_open_do_not_wait_for_embedding_warmup(tmp_path, monkeypatch):
    instance, _ = make_plugin(tmp_path, config(enabled=True))
    module = sys.modules[type(instance).__module__]
    service = Service()
    captured = {}
    def factory(cfg, **kwargs):
        captured.update(kwargs)
        return service
    monkeypatch.setattr(module, "create_decision_knowledge", factory)
    monkeypatch.setattr(module, "BrainBridge", Bridge)
    monkeypatch.setattr(instance, "_warmup_brain", AsyncMock())
    await asyncio.wait_for(instance.on_load(), timeout=2)
    await asyncio.wait_for(service.entered.wait(), timeout=1)
    warmup = instance._retrieval_warmups[service]
    assert not warmup.done()
    assert captured["lesson_store"] is instance._lessons
    try:
        await asyncio.wait_for(instance._start_room_brain("probe"), timeout=1)
        bridge = instance._brains["probe"][0]
        assert bridge.settings["lesson_provider"] is not None
        assert bridge.settings["knowledge_retriever"] is not None
        assert not warmup.done()
        instance._stop_room_brain("probe")
    finally:
        await asyncio.wait_for(instance.on_unload(), timeout=2)
        await asyncio.sleep(0)
    assert service.closed == 1
    assert warmup.cancelled()
    assert not instance._retrieval_warmups


@pytest.mark.asyncio
async def test_hot_update_during_preview_keeps_old_service_and_card_db(tmp_path, monkeypatch):
    settings = config(enabled=True)
    settings["llm"]["deck_preview_enabled"] = True
    instance, _ = make_plugin(tmp_path, settings)
    module = sys.modules[type(instance).__module__]
    old, fresh = Service(), Service()
    old_db, fresh_db = object(), object()
    instance._card_db = old_db
    instance._decision_knowledge = old
    instance._knowledge_settings = instance.config.knowledge_retrieval.model_dump()
    preview_started, preview_release = asyncio.Event(), asyncio.Event()
    async def preview(*args, **kwargs):
        preview_started.set()
        await preview_release.wait()
        return SimpleNamespace(fingerprint="synthetic-deck-fingerprint")
    monkeypatch.setattr(instance, "_preview_room_deck", preview)
    monkeypatch.setattr(instance, "_brain_switches_for", lambda deck: (True, True))
    monkeypatch.setattr(instance, "_brain_idle_for", lambda deck: True)
    monkeypatch.setattr(instance, "_replay_context_provider", lambda stream: None)
    monkeypatch.setattr(module, "BrainBridge", Bridge)
    monkeypatch.setattr(module, "create_decision_knowledge", lambda *args, **kwargs: fresh)
    deck = SimpleNamespace(display_name="合成卡组", ydk_path=tmp_path / "synthetic.ydk")
    opening = asyncio.create_task(instance._start_room_brain("probe", deck))
    await asyncio.wait_for(preview_started.wait(), timeout=1)
    try:
        settings["knowledge_retrieval"]["timeout_ms"] = 300
        instance.set_plugin_config(settings)
        instance._card_db = fresh_db
        instance._restart_decision_knowledge()
        assert instance._decision_knowledge is fresh
        assert old.closed == 0
        preview_release.set()
        await asyncio.wait_for(opening, timeout=1)
        bridge = instance._brains["probe"][0]
        await bridge.settings["knowledge_retriever"]({"kind": "select_card"})
        assert old.calls[-1][1] == {"deck": "合成卡组", "fingerprint": "synthetic-deck-fingerprint", "card_db": old_db}
        assert bridge.settings["card_db"] is old_db
        assert fresh.calls == []
        instance._stop_room_brain("probe")
        assert old.closed == 1
        assert fresh.closed == 0
    finally:
        if not opening.done():
            opening.cancel()
        instance._stop_room_brain("probe")
        instance._shutdown_decision_knowledge()
        await asyncio.sleep(0)


@pytest.mark.asyncio
async def test_unchanged_config_does_not_reload_and_disable_waits_for_duel(tmp_path, monkeypatch):
    instance, _ = make_plugin(tmp_path, config(enabled=True))
    module = sys.modules[type(instance).__module__]
    service = Service()
    count = []
    def factory(*args, **kwargs):
        count.append(1)
        return service
    monkeypatch.setattr(module, "create_decision_knowledge", factory)
    instance._restart_decision_knowledge()
    instance._brain_knowledge_services["opening"] = service
    instance._restart_decision_knowledge()
    assert len(count) == 1
    instance.set_plugin_config(config(enabled=False))
    instance._restart_decision_knowledge()
    assert instance._decision_knowledge is None
    assert service.closed == 0
    # Opening cancellation must release the captured service even before a
    # BrainBridge entry exists.
    instance._stop_room_brain("opening")
    assert service.closed == 1
    instance._shutdown_decision_knowledge()
    await asyncio.sleep(0)


@pytest.mark.asyncio
async def test_initialization_failure_does_not_log_provider_payload(tmp_path, monkeypatch):
    instance, context = make_plugin(tmp_path, config(enabled=True))
    module = sys.modules[type(instance).__module__]
    def fail(*args, **kwargs):
        raise RuntimeError("synthetic-secret-provider-payload")
    monkeypatch.setattr(module, "create_decision_knowledge", fail)
    messages = []
    instance._logger = SimpleNamespace(warning=lambda message, *args: messages.append(message % args))
    instance._restart_decision_knowledge()
    assert instance._decision_knowledge is None
    assert messages == ["【规则与教训检索】模式 unavailable"]


@pytest.mark.asyncio
async def test_default_host_provider_reuses_sdk_task_without_copying_credentials(tmp_path, monkeypatch):
    from test_decision_knowledge import question
    instance, context = make_plugin(tmp_path, config(enabled=True, timeout_ms=1500))
    calls = []
    async def embed(**kwargs):
        calls.append(kwargs)
        item = {"model_name": "configured-host-embedding", "embedding": [1., 0.]}
        if "text" in kwargs:
            return {"success": True, **item}
        return {"success": True, "results": [dict(item) for _ in kwargs["texts"]]}
    context.llm.embed = embed
    # Use the real factory and SDK-shaped callback; a local model must not load.
    def forbidden(**kwargs):
        raise AssertionError("host embedding must not construct a local model")
    actual_module = sys.modules[sys.modules[type(instance).__module__].create_decision_knowledge.__module__]
    monkeypatch.setattr(actual_module, "FastEmbedProvider", forbidden)
    instance._restart_decision_knowledge()
    service = instance._decision_knowledge
    assert service is not None and service.retriever.cache_path is None
    assert calls == []  # Creating the service itself never contacts a model.
    try:
        await instance._retrieval_warmups[service]
        result = await service.context(question())
        assert result.audit["mode"] == "hybrid"
        assert result.rule_ids
        assert all(call["task_name"] == "embedding" for call in calls)
        assert all("api_key" not in call and "base_url" not in call for call in calls)
        assert not list(tmp_path.rglob("retrieval-vectors.db"))
    finally:
        instance._shutdown_decision_knowledge()
    assert (await service.context(question())).audit["mode"] == "closed"


@pytest.mark.asyncio
async def test_missing_host_embed_keeps_legacy_retrieval_without_local_fallback(tmp_path):
    instance, _ = make_plugin(tmp_path, config(enabled=True))
    instance._restart_decision_knowledge()
    assert instance._decision_knowledge is None
    assert not instance._retrieval_warmups


def test_independent_api_factory_is_lazy_and_does_not_require_host_or_fastembed(tmp_path, monkeypatch):
    from duel import decision_knowledge
    instance, _ = make_plugin(tmp_path, config(enabled=True, provider="api",
        api_base_url="https://embedding.example/v1", api_key="test-key", api_model="embedding-test"))
    def forbidden(**kwargs):
        raise AssertionError("API embedding must not construct a local model")
    monkeypatch.setattr(decision_knowledge, "FastEmbedProvider", forbidden)
    service = decision_knowledge.create_decision_knowledge(instance.config.knowledge_retrieval,
        plugin_root=Path(__file__).resolve().parents[1], data_dir=tmp_path)
    try:
        assert service.retriever.provider.identity.startswith("embedding-api:")
        assert service.retriever.cache_path == tmp_path / "retrieval-vectors.db"
        assert not service.retriever.cache_path.exists()
    finally:
        service.close()
