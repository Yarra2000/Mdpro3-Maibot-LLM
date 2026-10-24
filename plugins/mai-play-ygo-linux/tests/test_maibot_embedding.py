"""Host embedding tests use SDK-shaped fakes; no endpoint or paid API calls."""
import asyncio
import json
import math
from pathlib import Path
import time

import pytest

from duel.knowledge_retrieval import HybridRetriever, RetrievalDocument
from duel.maibot_embedding import MaiBotEmbeddingError, MaiBotEmbeddingProvider


class Embed:
    def __init__(self):
        self.calls = []
        self.model = "host-private-model-alias"
        self.vector = [1.0, 0.0]
        self.result = None

    async def __call__(self, **kwargs):
        self.calls.append(kwargs)
        if self.result is not None:
            return self.result
        item = {"model_name": self.model, "embedding": self.vector}
        if "text" in kwargs:
            return {"success": True, **item}
        return {"success": True, "results": [dict(item) for _ in kwargs["texts"]]}


def make(embed=None, **kwargs):
    return MaiBotEmbeddingProvider(embed=embed or Embed(), loop=asyncio.get_running_loop(), **kwargs)


@pytest.mark.asyncio
async def test_construction_no_host_calls_and_per_service_cache_namespace():
    embed = Embed()
    first, second = make(embed), make(embed)
    assert embed.calls == []
    assert first.identity.startswith("embedding-maibot:sha256=")
    assert len(first.identity) < 100
    assert "host-private" not in first.identity
    assert first.identity != second.identity
    assert first.dimension is None


@pytest.mark.asyncio
async def test_sdk_single_batch_contract_and_bounded_sequential_batches():
    embed = Embed()
    provider = make(embed)
    assert await asyncio.to_thread(provider.embed_query, "当前局面") == [1.0, 0.0]
    assert await asyncio.to_thread(provider.embed_documents, ["规则"] * 35) == [[1.0, 0.0]] * 35
    assert embed.calls[0]["text"] == "当前局面"
    assert all(call["task_name"] == "embedding" for call in embed.calls)
    assert all(1 <= call["timeout_ms"] <= 2000 for call in embed.calls)
    assert [len(call["texts"]) for call in embed.calls[1:]] == [16, 16, 3]
    assert all(call["max_concurrent"] == 1 for call in embed.calls[1:])
    assert provider.dimension == 2


@pytest.mark.asyncio
async def test_real_sdk_passes_rpc_deadline_and_existing_host_task():
    LLMCapability = pytest.importorskip("maibot_sdk.capabilities.llm").LLMCapability
    calls = []

    class Context:
        async def call_capability(self, capability, timeout_ms=None, **kwargs):
            calls.append((capability, timeout_ms, kwargs))
            return {"success": True, "embedding": [1, 2], "model_name": "configured-embedding"}

    provider = make(LLMCapability(Context()).embed)
    assert await asyncio.to_thread(provider.embed_query, "规则") == [1.0, 2.0]
    assert calls[0][0] == "llm.embed"
    assert 0 < calls[0][1] <= 2000
    assert calls[0][2]["task_name"] == "embedding"
    assert not any(key in calls[0][2] for key in ("api_key", "base_url"))


@pytest.mark.asyncio
async def test_wrong_thread_fails_immediately_instead_of_deadlocking():
    embed = Embed()
    provider = make(embed)
    with pytest.raises(MaiBotEmbeddingError, match="requires_worker"):
        provider.embed_query("局面")
    assert not embed.calls


def test_stopped_loop_never_schedules_work():
    loop = asyncio.new_event_loop()
    embed = Embed()
    try:
        provider = MaiBotEmbeddingProvider(embed=embed, loop=loop)
        with pytest.raises(MaiBotEmbeddingError, match="unavailable"):
            provider.embed_query("局面")
    finally:
        loop.close()
    with pytest.raises(MaiBotEmbeddingError, match="unavailable"):
        provider.embed_query("局面")
    assert not embed.calls


@pytest.mark.asyncio
@pytest.mark.parametrize("kwargs", [
    {"task_name": ""}, {"task_name": "secret\n"}, {"model_revision": ""},
    {"timeout_seconds": True}, {"timeout_seconds": 0}, {"timeout_seconds": -1},
    {"timeout_seconds": math.inf}, {"timeout_seconds": math.nan}, {"timeout_seconds": 61},
])
async def test_invalid_settings_rejected_without_host_calls(kwargs):
    embed = Embed()
    with pytest.raises(ValueError):
        make(embed, **kwargs)
    assert not embed.calls


@pytest.mark.asyncio
@pytest.mark.parametrize("texts", ["text", [""], [" "], [None], ["a" * 8001], ["a"] * 513])
async def test_invalid_input_rejected_without_host_calls(texts):
    embed = Embed()
    provider = make(embed)
    with pytest.raises(ValueError, match="invalid_maibot_embedding_input"):
        await asyncio.to_thread(provider.embed_documents, texts)
    assert not embed.calls


@pytest.mark.asyncio
async def test_empty_documents_do_not_contact_host():
    embed = Embed()
    assert await asyncio.to_thread(make(embed).embed_documents, []) == []
    assert not embed.calls


@pytest.mark.asyncio
@pytest.mark.parametrize("result", [
    {}, {"success": False, "error": "API key secret"}, {"success": 1},
    {"success": True, "results": []},
    {"success": True, "results": [{"embedding": [1, 0]}]},
    {"success": True, "results": [{"embedding": [1, 0], "model_name": ""}]},
    {"success": True, "results": [{"embedding": [1, 0], "model_name": "secret\n"}]},
])
async def test_invalid_response_rejected_with_sanitized_error(result):
    embed = Embed()
    embed.result = result
    provider = make(embed)
    with pytest.raises(MaiBotEmbeddingError) as caught:
        await asyncio.to_thread(provider.embed_documents, ["规则"])
    assert "secret" not in str(caught.value)
    assert provider.dimension is None


@pytest.mark.asyncio
@pytest.mark.parametrize("vector", [[], [0, 0], [True, 1], ["1", 2], [math.inf, 1],
                                     [math.nan, 1], [10 ** 1000, 1], [1] * 8193])
async def test_invalid_vectors_rejected(vector):
    embed = Embed()
    embed.vector = vector
    provider = make(embed)
    with pytest.raises(MaiBotEmbeddingError, match="invalid_vector"):
        await asyncio.to_thread(provider.embed_query, "局面")
    assert provider.dimension is None


@pytest.mark.asyncio
async def test_host_error_text_is_never_exposed():
    async def fail(**kwargs):
        raise RuntimeError("https://host.example secret-key private-input")
    provider = make(fail)
    with pytest.raises(MaiBotEmbeddingError) as caught:
        await asyncio.to_thread(provider.embed_query, "局面")
    assert str(caught.value) == "maibot_embedding_unavailable"
    assert caught.value.__suppress_context__


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["model", "dimension"])
async def test_model_or_dimension_change_invalidates_even_previously_cached_queries(change):
    embed = Embed()
    provider = make(embed)
    retriever = HybridRetriever(provider)
    docs = [RetrievalDocument("rule", "墓地规则")]
    await asyncio.to_thread(retriever.rank, "墓地", docs)
    assert retriever.status["mode"] == "hybrid"
    if change == "model":
        embed.model = "different-model-same-dimension"
    else:
        embed.vector = [1, 0, 0]
    await asyncio.to_thread(retriever.rank, "新墓地", docs)
    assert retriever.status["mode"] == "lexical"
    count = len(embed.calls)
    await asyncio.to_thread(retriever.rank, "墓地", docs)
    assert retriever.status["mode"] == "lexical"
    assert len(embed.calls) == count
    with pytest.raises(MaiBotEmbeddingError, match="model_changed|dimension_changed"):
        _ = provider.identity


@pytest.mark.asyncio
async def test_mixed_models_in_first_batch_never_publish_vectors():
    embed = Embed()
    embed.result = {"success": True, "results": [
        {"model_name": "a", "embedding": [1, 0]},
        {"model_name": "b", "embedding": [1, 0]},
    ]}
    provider = make(embed)
    with pytest.raises(MaiBotEmbeddingError, match="model_changed"):
        await asyncio.to_thread(provider.embed_documents, ["规则1", "规则2"])
    assert provider.dimension is None
    with pytest.raises(MaiBotEmbeddingError):
        _ = provider.identity


@pytest.mark.asyncio
async def test_timeout_cancels_sdk_but_permanently_blocks_new_host_requests():
    cancelled = asyncio.Event()
    async def slow(**kwargs):
        try:
            await asyncio.sleep(1)
        finally:
            cancelled.set()
    provider = make(slow, timeout_seconds=.05)
    started = time.monotonic()
    with pytest.raises(MaiBotEmbeddingError, match="timeout"):
        await asyncio.to_thread(provider.embed_query, "局面")
    assert time.monotonic() - started < .5
    await asyncio.wait_for(cancelled.wait(), .5)
    replacement = Embed()
    provider._embed = replacement
    await asyncio.sleep(0)
    with pytest.raises(MaiBotEmbeddingError, match="rpc_incomplete"):
        await asyncio.to_thread(provider.embed_query, "局面")
    with pytest.raises(MaiBotEmbeddingError, match="rpc_incomplete"):
        _ = provider.identity
    assert not replacement.calls


@pytest.mark.asyncio
async def test_noncooperative_cancellation_cannot_queue_more_sdk_requests():
    release = asyncio.Event()
    active, maximum, calls = 0, 0, 0
    async def resistant(**kwargs):
        nonlocal active, maximum, calls
        active += 1
        calls += 1
        maximum = max(maximum, active)
        try:
            while not release.is_set():
                try:
                    await release.wait()
                except asyncio.CancelledError:
                    continue
            return {"success": True, "embedding": [1, 0], "model_name": "a"}
        finally:
            active -= 1
    provider = make(resistant, timeout_seconds=.05)
    try:
        with pytest.raises(MaiBotEmbeddingError, match="timeout"):
            await asyncio.to_thread(provider.embed_query, "局面")
        with pytest.raises(MaiBotEmbeddingError, match="rpc_incomplete"):
            await asyncio.to_thread(provider.embed_query, "局面2")
        assert maximum == 1 and calls == 1
    finally:
        release.set()
        for _ in range(10):
            if not active:
                break
            await asyncio.sleep(.01)
    assert active == 0


@pytest.mark.asyncio
async def test_sdk_cancellation_cannot_be_retried_or_reuse_cached_vectors():
    embed = Embed()
    provider = make(embed)
    retriever = HybridRetriever(provider)
    docs = [RetrievalDocument("rule", "墓地规则")]
    await asyncio.to_thread(retriever.rank, "墓地", docs)
    calls = 0
    async def interrupted(**kwargs):
        nonlocal calls
        calls += 1
        raise asyncio.CancelledError
    provider._embed = interrupted
    await asyncio.to_thread(retriever.rank, "新墓地", docs)
    assert retriever.status["mode"] == "lexical"
    await asyncio.to_thread(retriever.rank, "墓地", docs)
    assert retriever.status["mode"] == "lexical"
    assert calls == 1
    with pytest.raises(MaiBotEmbeddingError, match="rpc_incomplete"):
        _ = provider.identity


@pytest.mark.asyncio
async def test_total_deadline_covers_all_batches():
    calls = 0
    async def slow_batch(**kwargs):
        nonlocal calls
        calls += 1
        await asyncio.sleep(.04)
        return {"success": True, "results": [
            {"model_name": "a", "embedding": [1, 0]} for _ in kwargs["texts"]]}
    provider = make(slow_batch, timeout_seconds=.06)
    with pytest.raises(MaiBotEmbeddingError, match="timeout"):
        await asyncio.to_thread(provider.embed_documents, ["规则"] * 40)
    assert calls == 2
    assert provider.dimension is None


@pytest.mark.asyncio
async def test_warmup_scope_supports_serial_documents_beyond_decision_budget():
    calls = []
    async def delayed(**kwargs):
        calls.append(kwargs)
        await asyncio.sleep(.04)
        return {"success": True, "results": [
            {"model_name": "a", "embedding": [1, 0]} for _ in kwargs["texts"]]}
    provider = make(delayed, timeout_seconds=.02)
    def prepare():
        with provider.warmup_scope(.3):
            return provider.embed_documents(["规则"] * 35)
    assert len(await asyncio.to_thread(prepare)) == 35
    assert len(calls) == 3
    assert calls[0]["timeout_ms"] > calls[1]["timeout_ms"] > calls[2]["timeout_ms"] > 20
    assert all(call["max_concurrent"] == 1 for call in calls)
    # After preparation, normal decisions still have their short budget.
    with pytest.raises(MaiBotEmbeddingError, match="timeout"):
        await asyncio.to_thread(provider.embed_documents, ["下一步"])


@pytest.mark.asyncio
async def test_warmup_scope_total_budget_cannot_restart_between_calls_or_nested_scopes():
    calls = []
    async def delayed(**kwargs):
        calls.append(kwargs)
        await asyncio.sleep(.06)
        return {"success": True, "embedding": [1, 0], "model_name": "a"}
    provider = make(delayed, timeout_seconds=.02)
    def prepare():
        with provider.warmup_scope(.10):
            provider.embed_query("第一段")
            with provider.warmup_scope(30):
                provider.embed_query("第二段")
    started = time.monotonic()
    with pytest.raises(MaiBotEmbeddingError, match="timeout"):
        await asyncio.to_thread(prepare)
    assert time.monotonic() - started < .5
    assert len(calls) == 2
    assert calls[0]["timeout_ms"] <= 100 and calls[1]["timeout_ms"] < 60
    with pytest.raises(MaiBotEmbeddingError, match="rpc_incomplete"):
        _ = provider.identity


@pytest.mark.asyncio
async def test_warmup_budget_is_local_to_its_worker_thread():
    async def delayed(**kwargs):
        await asyncio.sleep(.06)
        return {"success": True, "embedding": [1, 0], "model_name": "a"}
    provider = make(delayed, timeout_seconds=.02)
    # A scope opened on the event-loop thread cannot extend a worker decision.
    with provider.warmup_scope(.3):
        with pytest.raises(MaiBotEmbeddingError, match="timeout"):
            await asyncio.to_thread(provider.embed_query, "局面")


@pytest.mark.asyncio
@pytest.mark.parametrize("budget", [0, -1, 30.1, math.inf, math.nan, True, "bad"])
async def test_warmup_budget_rejects_unbounded_values(budget):
    embed = Embed()
    provider = make(embed)
    with pytest.raises(ValueError, match="warmup_timeout"):
        with provider.warmup_scope(budget):
            pass
    assert not embed.calls


@pytest.mark.asyncio
async def test_close_cancels_pending_rpc_without_blocking_the_event_loop():
    started, cancelled = asyncio.Event(), asyncio.Event()
    async def slow(**kwargs):
        started.set()
        try:
            await asyncio.sleep(30)
        finally:
            cancelled.set()
    provider = make(slow)
    worker = asyncio.create_task(asyncio.to_thread(provider.embed_query, "局面"))
    await asyncio.wait_for(started.wait(), .5)
    begin = time.monotonic()
    provider.close()
    provider.close()
    assert time.monotonic() - begin < .1
    with pytest.raises(MaiBotEmbeddingError):
        await asyncio.wait_for(worker, .5)
    await asyncio.wait_for(cancelled.wait(), .5)
    with pytest.raises(MaiBotEmbeddingError, match="closed"):
        _ = provider.identity
    with pytest.raises(MaiBotEmbeddingError, match="closed"):
        await asyncio.to_thread(provider.embed_query, "局面")


def test_manifest_declares_host_embedding_permission():
    manifest = json.loads((Path(__file__).resolve().parents[1] / "_manifest.json").read_text(encoding="utf8"))
    assert "llm.embed" in manifest["capabilities"]
