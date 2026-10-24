"""Provider stubs test plumbing, not the quality of a real embedding model."""
import json
import math
from pathlib import Path
import sqlite3
import sys
from types import SimpleNamespace

import pytest

from duel.knowledge_retrieval import FastEmbedProvider, HybridRetriever, RetrievalDocument


class Provider:
    identity = "test-model:v1"

    def __init__(self, vectors=None, query=(1, 0)):
        self.vectors = vectors or {}
        self.query = query
        self.document_calls = []
        self.query_calls = []

    def embed_documents(self, texts):
        self.document_calls.append(list(texts))
        return [self.vectors.get(text, (1, 0)) for text in texts]

    def embed_query(self, query):
        self.query_calls.append(query)
        return self.query


def ids(hits):
    return [hit.document.id for hit in hits]


def test_lexical_chinese_bigrams_and_exact_card_ids():
    docs = [RetrievalDocument("other", "攻击力和守备力"),
            RetrievalDocument("cost", "作为代价送墓不属于被效果送墓。卡号 41373230"),
            RetrievalDocument("effect", "被效果送墓会触发这个效果。")]
    retriever = HybridRetriever()
    hits = retriever.rank("作为代价送墓 41373230", docs)
    assert ids(hits)[0] == "cost"
    assert all(hit.semantic_score is None for hit in hits)
    assert retriever.status["mode"] == "lexical"
    assert retriever.rank("unrelatedword", docs) == []


def test_semantic_recalls_a_paraphrase_without_lexical_overlap():
    docs = [RetrievalDocument("a", "保留战斗伤害"), RetrievalDocument("b", "墓地诱发效果")]
    provider = Provider({"保留战斗伤害": (1, 0), "墓地诱发效果": (-1, 0)})
    retriever = HybridRetriever(provider)
    assert HybridRetriever().rank("lethal", docs) == []
    hits = retriever.rank("lethal", docs)
    assert ids(hits) == ["a"]
    assert hits[0].lexical_score == 0 and hits[0].semantic_score == 1
    assert retriever.status["mode"] == "hybrid"


def test_rrf_combines_both_rankings_with_stable_ties():
    docs = [RetrievalDocument("b", "fusion resources"), RetrievalDocument("a", "fusion resources")]
    hits = HybridRetriever(Provider()).rank("fusion", docs)
    assert ids(hits) == ["a", "b"]
    assert hits[0].score == pytest.approx(2 / 61)
    assert ids(HybridRetriever(Provider()).rank("fusion", list(reversed(docs)))) == ["a", "b"]


def test_persistent_cache_uses_model_and_text_not_doc_id_or_metadata(tmp_path):
    path = tmp_path / "vectors.sqlite"
    doc = RetrievalDocument("one", "公共裁定", {"scope": "group-a"})
    first = Provider()
    retriever = HybridRetriever(first, path)
    retriever.rank("query", [doc])
    retriever.rank("query", [doc])
    assert len(first.document_calls) == 1 and len(first.query_calls) == 1
    assert retriever.status["cache_hits"] == 1 and retriever.status["query_cache_hit"]
    second = Provider()
    HybridRetriever(second, path).rank("query", [RetrievalDocument("renamed", doc.text)])
    assert not second.document_calls
    third = Provider()
    third.identity = "test-model:v2"
    HybridRetriever(third, path).rank("query", [doc])
    assert third.document_calls == [[doc.text]]
    fourth = Provider()
    HybridRetriever(fourth, path).rank("query", [RetrievalDocument("one", "修订后的公共裁定")])
    assert fourth.document_calls == [["修订后的公共裁定"]]
    raw = path.read_bytes()
    assert "公共裁定".encode() not in raw and b"group-a" not in raw


def test_filtering_before_rank_cannot_resurrect_cached_other_scope(tmp_path):
    provider = Provider()
    retriever = HybridRetriever(provider, tmp_path / "cache.sqlite")
    own = RetrievalDocument("own", "当前群复盘", {"scope": "own"})
    other = RetrievalDocument("other", "其他群复盘", {"scope": "other"})
    retriever.prepare([own, other])
    hits = retriever.rank("复盘", [own])
    assert ids(hits) == ["own"]
    assert hits[0].document.metadata["scope"] == "own"


def test_deleted_document_is_never_returned_from_old_cache(tmp_path):
    retriever = HybridRetriever(Provider(), tmp_path / "cache.sqlite")
    retriever.prepare([RetrievalDocument("deleted", "融合")])
    assert retriever.rank("融合", []) == []


@pytest.mark.parametrize("bad", [[], [0, 0], [math.nan, 1], [math.inf, 1], [1], [True, 1], ["1", "0"], "secret"])
def test_invalid_query_vector_falls_back_without_exposing_text(bad):
    provider = Provider(query=bad)
    provider.dimension = 2
    docs = [RetrievalDocument("rule", "融合召唤素材规则")]
    retriever = HybridRetriever(provider)
    assert retriever.rank("融合", docs) == HybridRetriever().rank("融合", docs)
    assert retriever.status["mode"] == "lexical"
    assert retriever.status["fallback_reason"].startswith("embedding_unavailable:")
    assert "secret" not in json.dumps(retriever.status)


@pytest.mark.parametrize("bad", [[0, 0], [1, 2, 3], [1, math.nan], []])
def test_invalid_document_vector_discards_entire_semantic_batch(bad, tmp_path):
    provider = Provider({"融合素材": (1, 0), "融合规则": bad})
    docs = [RetrievalDocument("a", "融合素材"), RetrievalDocument("b", "融合规则")]
    retriever = HybridRetriever(provider, tmp_path / "cache.sqlite")
    assert retriever.rank("融合", docs) == HybridRetriever().rank("融合", docs)
    assert retriever.status["mode"] == "lexical"
    with sqlite3.connect(str(tmp_path / "cache.sqlite")) as connection:
        assert connection.execute("SELECT count(*) FROM retrieval_vectors").fetchone()[0] == 0


def test_mismatched_batch_count_and_provider_exception_fall_back():
    docs = [RetrievalDocument("a", "融合素材")]
    for method in (lambda texts: [], lambda texts: [(1, 0), (1, 0)]):
        provider = Provider()
        provider.embed_documents = method
        retriever = HybridRetriever(provider)
        assert ids(retriever.rank("融合", docs)) == ["a"]
        assert retriever.status["mode"] == "lexical"
    provider = Provider()
    def failing(query):
        raise RuntimeError("DO NOT LOG THIS private query or credential")
    provider.embed_query = failing
    retriever = HybridRetriever(provider)
    retriever.rank("融合", docs)
    assert retriever.status["fallback_reason"] == "embedding_unavailable:RuntimeError"
    assert "private" not in json.dumps(retriever.status)


def test_corrupt_cache_file_does_not_block_ranking(tmp_path):
    path = tmp_path / "cache.sqlite"
    path.write_text("broken", encoding="utf-8")
    retriever = HybridRetriever(Provider(), path)
    assert ids(retriever.rank("融合", [RetrievalDocument("a", "融合素材")])) == ["a"]
    assert retriever.status["mode"] == "hybrid"
    assert retriever.status["cache_error"] == "cache_unavailable"
    # A damaged user file is not deleted or silently rewritten.
    assert path.read_text() == "broken"


def test_oversized_cached_vector_is_not_deserialized(tmp_path):
    path = tmp_path / "cache.sqlite"
    docs = [RetrievalDocument("a", "融合素材")]
    HybridRetriever(Provider(), path).rank("融合", docs)
    with sqlite3.connect(str(path)) as connection:
        connection.execute("UPDATE retrieval_vectors SET vector=?", (" " * 100 + "[1,0]",))
    provider = Provider()
    retriever = HybridRetriever(provider, path)
    retriever.MAX_VECTOR_JSON_CHARS = 64
    retriever.rank("融合", docs)
    assert provider.document_calls == [["融合素材"]]
    assert retriever.status["cache_error"] == "invalid_cache_entry"


@pytest.mark.parametrize("stored", ['[0,0]', '[1,2,3]', '[NaN,1]', '{broken'])
def test_corrupt_cached_vector_is_rebuilt(stored, tmp_path):
    path = tmp_path / "cache.sqlite"
    docs = [RetrievalDocument("a", "融合素材")]
    HybridRetriever(Provider(), path).rank("融合", docs)
    with sqlite3.connect(str(path)) as connection:
        connection.execute("UPDATE retrieval_vectors SET vector=?", (stored,))
    provider = Provider()
    retriever = HybridRetriever(provider, path)
    retriever.rank("融合", docs)
    assert provider.document_calls == [["融合素材"]]
    assert retriever.status["cache_error"] == "invalid_cache_entry"
    assert retriever.status["mode"] == "hybrid"


def test_bounded_inputs_caches_and_duplicate_ids(tmp_path):
    provider = Provider()
    retriever = HybridRetriever(provider, tmp_path / "cache.sqlite")
    retriever.MAX_DOCUMENTS = 3
    retriever.MAX_TEXT_CHARS = 12
    retriever.MAX_QUERY_CHARS = 8
    retriever.MAX_CACHE_ENTRIES = 2
    retriever.MAX_QUERY_CACHE_ENTRIES = 2
    docs = [RetrievalDocument("a", "fusion " * 10), RetrievalDocument("b", "battle " * 10),
            RetrievalDocument("c", "damage " * 10), RetrievalDocument("excluded", "secret")]
    retriever.rank("query" * 10, iter(docs), limit=10000)
    assert all(len(text) <= 12 for batch in provider.document_calls for text in batch)
    assert provider.query_calls == ["queryque"]
    assert retriever.status["corpus_truncated"]
    assert retriever.status["query_truncated"]
    assert retriever.status["text_truncated_count"] == 3
    assert len(retriever._memory) == 2
    with sqlite3.connect(str(tmp_path / "cache.sqlite")) as connection:
        assert connection.execute("SELECT count(*) FROM retrieval_vectors").fetchone()[0] == 2
    for query in ("a", "b", "c"):
        retriever.rank(query, docs[:1])
    assert len(retriever._queries) == 2
    assert len(retriever.rank("fusion", [docs[0], docs[0]])) == 1


def test_prepare_warms_documents_and_never_embeds_a_query(tmp_path):
    provider = Provider()
    retriever = HybridRetriever(provider, tmp_path / "cache.sqlite")
    docs = [RetrievalDocument("a", "融合素材")]
    status = retriever.prepare(docs)
    assert status["mode"] == "hybrid" and not provider.query_calls
    retriever.rank("融合", docs)
    assert len(provider.document_calls) == 1 and retriever.status["cache_hits"] == 1


def test_fastembed_wrapper_local_cpu_and_query_prefix_only(monkeypatch, tmp_path):
    write_model_artifacts(tmp_path)
    captured = {}
    class TextEmbedding:
        def __init__(self, **kwargs):
            captured["kwargs"] = kwargs
            self.model = SimpleNamespace(_model_dir=tmp_path,
                model_description=SimpleNamespace(model_file="model_optimized.onnx", additional_files=[]))
        def passage_embed(self, texts, **kwargs):
            captured["documents"] = list(texts)
            return [(1, 0)] * len(texts)
        def embed(self, texts, **kwargs):
            captured["queries"] = list(texts)
            return [(0, 1)]
    monkeypatch.setitem(sys.modules, "fastembed", SimpleNamespace(TextEmbedding=TextEmbedding))
    provider = FastEmbedProvider(cache_dir=tmp_path, threads=99)
    assert not captured  # Lazy import/loading.
    assert provider.embed_documents(["原始文档"]) == [(1, 0)]
    assert provider.embed_query("查询") == (0, 1)
    assert captured["documents"] == ["原始文档"]
    assert captured["queries"] == [FastEmbedProvider.QUERY_PREFIX + "查询"]
    assert captured["kwargs"]["local_files_only"] is True
    assert captured["kwargs"]["providers"] == ["CPUExecutionProvider"]
    assert captured["kwargs"]["threads"] == 2
    with pytest.raises(ValueError, match="download_disabled"):
        FastEmbedProvider(local_files_only=False)
    with pytest.raises(ValueError, match="unsupported_embedding_model"):
        FastEmbedProvider(model_name="unknown")


def write_model_artifacts(directory, weights=b"synthetic-weights-A", tokenizer=b'{"vocab":"A"}'):
    directory.mkdir(parents=True, exist_ok=True)
    for name, content in {"model_optimized.onnx": weights, "tokenizer.json": tokenizer,
                          "tokenizer_config.json": b'{"model_max_length":512}',
                          "config.json": b'{"hidden_size":512}', "special_tokens_map.json": b'{}'}.items():
        (directory / name).write_bytes(content)


def install_artifact_provider(monkeypatch, document_calls, *, expose_directory=True):
    class TextEmbedding:
        def __init__(self, **kwargs):
            self.directory = Path(kwargs["cache_dir"])
            if expose_directory:
                self.model = SimpleNamespace(_model_dir=self.directory,
                    model_description=SimpleNamespace(model_file="model_optimized.onnx", additional_files=[]))
        def passage_embed(self, texts, **kwargs):
            document_calls.append(list(texts))
            return [(1, 0)] * len(texts)
        def embed(self, texts, **kwargs):
            return [(1, 0)] * len(texts)
    monkeypatch.setitem(sys.modules, "fastembed", SimpleNamespace(TextEmbedding=TextEmbedding))


def test_actual_weight_and_tokenizer_content_invalidates_same_revision_cache(monkeypatch, tmp_path):
    model_dir = tmp_path / "snapshot"
    write_model_artifacts(model_dir)
    calls = []
    install_artifact_provider(monkeypatch, calls)
    cache = tmp_path / "vectors.sqlite"
    identities = []
    for replacement in (None, ("model_optimized.onnx", b"synthetic-weights-B"),
                        ("tokenizer.json", b'{"vocab":"B"}')):
        if replacement:
            (model_dir / replacement[0]).write_bytes(replacement[1])
        provider = FastEmbedProvider(cache_dir=model_dir)  # Same manual revision.
        provider.dimension = 2
        retriever = HybridRetriever(provider, cache)
        retriever.rank("query", [RetrievalDocument("rule", "document")])
        assert retriever.status["mode"] == "hybrid"
        assert retriever.status["cache_misses"] == 1
        identities.append(provider.identity)
    assert len(set(identities)) == 3 and len(calls) == 3
    assert all(":sha256=" in identity for identity in identities)


def test_identity_hashes_only_loaded_snapshot_and_only_once(monkeypatch, tmp_path):
    loaded = tmp_path / "loaded"
    unrelated = tmp_path / "other-model"
    write_model_artifacts(loaded)
    write_model_artifacts(unrelated, weights=b"unrelated")
    calls = []
    install_artifact_provider(monkeypatch, calls)
    provider = FastEmbedProvider(cache_dir=loaded)
    fingerprint = provider._fingerprint_artifacts
    fingerprints = []
    def count(model):
        fingerprints.append(1)
        return fingerprint(model)
    monkeypatch.setattr(provider, "_fingerprint_artifacts", count)
    original_identity = provider.identity  # Identity forces preparation first.
    provider.prepare()
    provider.embed_query("query")
    provider.embed_documents(["document"])
    assert provider.identity == original_identity and len(fingerprints) == 1
    assert {item["file"] for item in provider.artifact_manifest} == {
        "model_optimized.onnx", "tokenizer.json", "tokenizer_config.json", "config.json", "special_tokens_map.json"}
    (unrelated / "model_optimized.onnx").write_bytes(b"changed-unrelated")
    assert FastEmbedProvider(cache_dir=loaded).identity == original_identity
    # Equivalent artifacts in another directory share a safe content identity.
    copied = tmp_path / "equivalent"
    write_model_artifacts(copied)
    assert FastEmbedProvider(cache_dir=copied).identity == original_identity


def test_missing_model_artifact_falls_back_instead_of_using_unbound_vectors(monkeypatch, tmp_path):
    write_model_artifacts(tmp_path)
    (tmp_path / "tokenizer.json").unlink()
    install_artifact_provider(monkeypatch, [])
    retriever = HybridRetriever(FastEmbedProvider(cache_dir=tmp_path))
    assert retriever.prepare()["mode"] == "lexical"
    hits = retriever.rank("融合", [RetrievalDocument("rule", "融合素材规则")])
    assert ids(hits) == ["rule"] and retriever.status["mode"] == "lexical"
    assert retriever.status["fallback_reason"].startswith("embedding_unavailable:")


def test_directory_fallback_rejects_multiple_matching_snapshots(monkeypatch, tmp_path):
    snapshots = tmp_path / "models--Qdrant--bge-small-zh-v1.5" / "snapshots"
    write_model_artifacts(snapshots / "first")
    install_artifact_provider(monkeypatch, [], expose_directory=False)
    provider = FastEmbedProvider(cache_dir=tmp_path)
    assert ":sha256=" in provider.identity
    write_model_artifacts(snapshots / "second", weights=b"second-snapshot")
    ambiguous = FastEmbedProvider(cache_dir=tmp_path)
    with pytest.raises(ValueError, match="ambiguous_or_missing_model_snapshot"):
        ambiguous.prepare()
    assert ambiguous._model is None and not ambiguous.artifact_digest
