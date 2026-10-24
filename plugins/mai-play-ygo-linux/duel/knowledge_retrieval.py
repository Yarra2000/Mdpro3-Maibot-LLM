"""Bounded hybrid retrieval; applicability checks belong to the caller.

No model, network client or optional dependency is loaded by importing this module.
Vectors contain no authority: even a highly similar document may be inapplicable.
"""
from __future__ import annotations

from collections import Counter, OrderedDict
from contextlib import nullcontext
from dataclasses import dataclass, field
import hashlib
from importlib.metadata import PackageNotFoundError, version
import itertools
import json
import math
from pathlib import Path
import re
import sqlite3
import threading
import time
from typing import Any, Iterable, Protocol, Sequence
import unicodedata


@dataclass(frozen=True)
class RetrievalDocument:
    id: str
    text: str
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class RetrievalHit:
    document: RetrievalDocument
    score: float
    lexical_score: float
    semantic_score: float | None


class EmbeddingProvider(Protocol):
    @property
    def identity(self) -> str: ...

    def embed_documents(self, texts: Sequence[str]) -> Iterable[Sequence[float]]: ...

    def embed_query(self, query: str) -> Sequence[float]: ...


class FastEmbedProvider:
    """CPU-only BGE embedding. Provision model files separately, never in a duel.

    The BAAI model card recommends a query-only instruction for short-query
    retrieval. FastEmbed's BGE query_embed currently delegates to plain embed,
    so this adapter adds the instruction explicitly and uses plain passage text.
    https://huggingface.co/BAAI/bge-small-zh-v1.5
    """

    MODEL = "BAAI/bge-small-zh-v1.5"
    QUERY_PREFIX = "为这个句子生成表示以用于检索相关文章："
    dimension = 512

    def __init__(self, model_name: str = MODEL, cache_dir: str | Path | None = None,
                 threads: int = 2, local_files_only: bool = True,
                 model_revision: str = "registry") -> None:
        if model_name != self.MODEL:
            raise ValueError("unsupported_embedding_model")
        if local_files_only is not True:
            raise ValueError("runtime_model_download_disabled")
        self.model_name = model_name
        self.cache_dir = str(cache_dir) if cache_dir is not None else None
        self.threads = min(2, max(1, int(threads)))
        self.model_revision = model_revision
        self._model = None
        self._identity = ""
        self.artifact_digest = ""
        self.artifact_manifest: tuple[dict[str, Any], ...] = ()
        self._lock = threading.RLock()

    @property
    def identity(self) -> str:
        # Identity must be resolved before the first query/cache lookup. A manual
        # revision label alone cannot detect replacement weights or tokenizers.
        self.prepare()
        return self._identity

    def _resolved_artifacts(self, model) -> tuple[Path, list[str]]:
        inner = getattr(model, "model", model)
        description = getattr(inner, "model_description", None)
        model_file = getattr(description, "model_file", "model_optimized.onnx")
        extra = getattr(description, "additional_files", None) or []
        if not isinstance(extra, (list, tuple)) or len(extra) > 16:
            raise ValueError("invalid_model_artifact_list")
        required = [model_file, "tokenizer.json", "tokenizer_config.json", *extra]
        for name in required:
            if (not isinstance(name, str) or not name or Path(name).is_absolute()
                    or Path(name).drive or ".." in Path(name).parts):
                raise ValueError("invalid_model_artifact_path")
        directory = getattr(inner, "_model_dir", None)
        if directory is None:
            directory = getattr(model, "_model_dir", None)
        if directory is None:
            # Compatibility fallback is deliberately narrow: never hash a whole
            # shared cache or guess among multiple revisions of this model.
            if self.cache_dir is None:
                raise ValueError("unresolved_model_artifacts")
            cache = Path(self.cache_dir)
            candidates = []
            repositories = list(itertools.islice(cache.iterdir(), 257))
            if len(repositories) > 256:
                raise ValueError("model_cache_scan_limit")
            for repo in repositories:
                if repo.name.casefold() != "models--qdrant--bge-small-zh-v1.5" or not repo.is_dir():
                    continue
                snapshots = repo / "snapshots"
                if not snapshots.is_dir():
                    continue
                revisions = list(itertools.islice(snapshots.iterdir(), 257))
                if len(revisions) > 256:
                    raise ValueError("model_cache_scan_limit")
                for snapshot in revisions:
                    if snapshot.is_dir() and all((snapshot / name).is_file() for name in required):
                        candidates.append(snapshot)
            if len(candidates) != 1:
                raise ValueError("ambiguous_or_missing_model_snapshot")
            directory = candidates[0]
        directory = Path(directory).resolve(strict=True)
        if not directory.is_dir() or not all((directory / name).is_file() for name in required):
            raise ValueError("missing_model_artifact")
        optional = ["config.json", "special_tokens_map.json", "preprocessor_config.json"]
        return directory, sorted(set(required + [name for name in optional if (directory / name).is_file()]))

    def _fingerprint_artifacts(self, model) -> tuple[str, tuple[dict[str, Any], ...]]:
        directory, names = self._resolved_artifacts(model)
        manifest, total = [], 0
        for name in names:
            path = directory / name
            before = path.stat()
            total += before.st_size
            if before.st_size <= 0 or total > 512 * 1024 * 1024:
                raise ValueError("invalid_model_artifact_size")
            digest = hashlib.sha256()
            read_bytes = 0
            with path.open("rb") as handle:
                for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                    read_bytes += len(chunk)
                    if read_bytes > before.st_size:
                        raise ValueError("model_artifacts_changed_during_prepare")
                    digest.update(chunk)
            after = path.stat()
            if (before.st_size, before.st_mtime_ns, before.st_ino) != (after.st_size, after.st_mtime_ns, after.st_ino):
                raise ValueError("model_artifacts_changed_during_prepare")
            manifest.append({"file": name, "size": before.st_size, "sha256": digest.hexdigest()})
        encoded = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest(), tuple(manifest)

    def prepare(self) -> None:
        with self._lock:
            if self._model is None:
                from fastembed import TextEmbedding
                model = TextEmbedding(
                    model_name=self.model_name, cache_dir=self.cache_dir,
                    threads=self.threads, providers=["CPUExecutionProvider"],
                    local_files_only=True,
                )
                digest, manifest = self._fingerprint_artifacts(model)
                try:
                    package_version = version("fastembed")
                except PackageNotFoundError:
                    package_version = "not-installed"
                self._identity = (f"fastembed:{package_version}:{self.model_name}:{self.model_revision}"
                                  f":sha256={digest}:zh-query-v1")
                self.artifact_digest, self.artifact_manifest = digest, manifest
                self._model = model

    def embed_documents(self, texts: Sequence[str]) -> list[Sequence[float]]:
        with self._lock:
            self.prepare()
            return list(self._model.passage_embed(texts, batch_size=16, parallel=None))

    def embed_query(self, query: str) -> Sequence[float]:
        with self._lock:
            self.prepare()
            # Plain embed avoids any library-specific automatic query prefix.
            values = list(self._model.embed([self.QUERY_PREFIX + query], batch_size=1, parallel=None))
            if len(values) != 1:
                raise ValueError("invalid_query_embedding_count")
            return values[0]


def _tokens(text: str) -> Counter[str]:
    text = unicodedata.normalize("NFKC", text).casefold()
    terms: list[str] = re.findall(r"[a-z0-9_]+", text)
    for run in re.findall(r"[\u3400-\u4dbf\u4e00-\u9fff]+", text):
        # Single characters preserve short terms; bigrams distinguish e.g. cost/effect.
        terms.extend(run)
        terms.extend(run[i:i + 2] for i in range(len(run) - 1))
    return Counter(terms)


def _lexical_scores(query: str, texts: Sequence[str]) -> list[float]:
    counts = [_tokens(text) for text in texts]
    q = _tokens(query)
    df = Counter(term for tokens in counts for term in tokens)
    idf = {term: math.log(1 + (len(texts) + 1) / (df.get(term, 0) + 1)) for term in q}
    qv = {term: (1 + math.log(count)) * idf[term] for term, count in q.items()}
    qnorm = math.sqrt(sum(value * value for value in qv.values()))
    result = []
    for tokens in counts:
        weights = {term: (1 + math.log(count)) * math.log(1 + (len(texts) + 1) / (df[term] + 1))
                   for term, count in tokens.items()}
        norm = math.sqrt(sum(value * value for value in weights.values()))
        dot = sum(qv[term] * weights.get(term, 0) for term in qv)
        result.append(dot / (norm * qnorm) if norm and qnorm else 0.0)
    return result


def _vector(value: Any, dimension: int | None = None) -> tuple[float, ...]:
    if isinstance(value, (str, bytes, dict)):
        raise ValueError("invalid_vector")
    raw = list(itertools.islice(iter(value), 8193))
    if not raw or len(raw) > 8192 or any(isinstance(x, (bool, str, bytes)) for x in raw):
        raise ValueError("invalid_vector")
    vector = tuple(float(x) for x in raw)
    if dimension is not None and len(vector) != dimension:
        raise ValueError("embedding_dimension_mismatch")
    if not all(math.isfinite(x) for x in vector):
        raise ValueError("nonfinite_embedding")
    norm = math.hypot(*vector)
    if not math.isfinite(norm) or norm <= 1e-15:
        raise ValueError("zero_embedding")
    return tuple(x / norm for x in vector)


class HybridRetriever:
    """TF-IDF cosine + semantic cosine, fused by equal-weight RRF (k=60).

    Input documents must already be filtered for scope, evidence, phase, card and
    effect applicability. This class never loads missing documents from a cache.
    The cache stores vectors keyed by model identity and embedded content, not
    plaintext or metadata. Cache failure is recoverable; semantic failure returns
    exactly the lexical ranking. RRF scores are ranks, not confidence estimates.
    """

    MAX_DOCUMENTS = 512
    MAX_TEXT_CHARS = 4000
    MAX_QUERY_CHARS = 2000
    MAX_CACHE_ENTRIES = 4096
    MAX_QUERY_CACHE_ENTRIES = 128
    MAX_VECTOR_JSON_CHARS = 262144

    def __init__(self, provider: EmbeddingProvider | None = None,
                 cache_path: str | Path | None = None) -> None:
        self.provider = provider
        self.cache_path = Path(cache_path) if cache_path is not None else None
        self.status: dict[str, Any] = {}
        self._memory: OrderedDict[str, tuple[float, ...]] = OrderedDict()
        self._queries: OrderedDict[str, tuple[float, ...]] = OrderedDict()
        self._lock = threading.RLock()

    def _reset(self) -> None:
        self.status = {"mode": "lexical", "model": None, "cache_hits": 0,
                       "cache_misses": 0, "query_cache_hit": False,
                       "cache_error": None, "fallback_reason": None,
                       "document_count": 0, "corpus_truncated": False,
                       "text_truncated_count": 0, "query_truncated": False}

    def _documents(self, documents: Iterable[RetrievalDocument]) -> list[RetrievalDocument]:
        # Bound iteration itself, including malformed/duplicate entries.
        candidates = list(itertools.islice(documents, self.MAX_DOCUMENTS + 1))
        self.status["corpus_truncated"] = len(candidates) > self.MAX_DOCUMENTS
        result: list[RetrievalDocument] = []
        seen = set()
        for doc in candidates[:self.MAX_DOCUMENTS]:
            if (not isinstance(doc, RetrievalDocument) or not isinstance(doc.id, str)
                    or not doc.id or not isinstance(doc.text, str) or not doc.text.strip()
                    or doc.id in seen):
                continue
            seen.add(doc.id)
            result.append(doc)
        self.status["document_count"] = len(result)
        self.status["text_truncated_count"] = sum(len(d.text) > self.MAX_TEXT_CHARS for d in result)
        return result

    def _key(self, identity: str, role: str, text: str) -> str:
        return hashlib.sha256((identity + "\0" + role + "\0" + text).encode("utf-8")).hexdigest()

    def _connect(self) -> sqlite3.Connection | None:
        if self.cache_path is None:
            return None
        connection = None
        try:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            connection = sqlite3.connect(str(self.cache_path), timeout=0.1)
            connection.execute("CREATE TABLE IF NOT EXISTS retrieval_vectors "
                               "(key TEXT PRIMARY KEY, vector TEXT NOT NULL, touched REAL NOT NULL)")
            return connection
        except (OSError, sqlite3.Error):
            if connection is not None:
                connection.close()
            self.status["cache_error"] = "cache_unavailable"
            return None

    @staticmethod
    def _remember(cache: OrderedDict, key: str, value: tuple[float, ...], limit: int) -> None:
        cache[key] = value
        cache.move_to_end(key)
        while len(cache) > limit:
            cache.popitem(last=False)

    def _embeddings(self, texts: Sequence[str], identity: str,
                    dimension: int | None = None) -> list[tuple[float, ...]]:
        connection = self._connect()
        keys = [self._key(identity, "document", text) for text in texts]
        vectors: dict[str, tuple[float, ...]] = {}
        try:
            for key in dict.fromkeys(keys):
                cached = self._memory.get(key)
                if cached is None and connection is not None:
                    try:
                        row = connection.execute(
                            "SELECT substr(vector,1,?),length(vector) FROM retrieval_vectors WHERE key=?",
                            (self.MAX_VECTOR_JSON_CHARS, key),
                        ).fetchone()
                        if row and row[1] > self.MAX_VECTOR_JSON_CHARS:
                            self.status["cache_error"] = "invalid_cache_entry"
                        else:
                            cached = json.loads(row[0]) if row else None
                    except (sqlite3.Error, ValueError, TypeError):
                        self.status["cache_error"] = "invalid_cache_entry"
                if cached is not None:
                    try:
                        vectors[key] = _vector(cached, dimension)
                        if dimension is None:
                            dimension = len(vectors[key])
                        self.status["cache_hits"] += 1
                    except (TypeError, ValueError, OverflowError):
                        self.status["cache_error"] = "invalid_cache_entry"
                        self._memory.pop(key, None)
            missing = {key: text for key, text in zip(keys, texts) if key not in vectors}
            self.status["cache_misses"] = len(missing)
            if missing:
                encoded = list(itertools.islice(self.provider.embed_documents(list(missing.values())), len(missing) + 1))
                if len(encoded) != len(missing):
                    raise ValueError("embedding_count_mismatch")
                for key, value in zip(missing, encoded):
                    vectors[key] = _vector(value, dimension)
                    if dimension is None:
                        dimension = len(vectors[key])
            # Commit only after validating the complete batch.
            for key, vector in vectors.items():
                self._remember(self._memory, key, vector, self.MAX_CACHE_ENTRIES)
            if connection is not None:
                try:
                    now = time.time()
                    connection.executemany("INSERT OR REPLACE INTO retrieval_vectors VALUES (?,?,?)",
                                           [(key, json.dumps(vector), now) for key, vector in vectors.items()])
                    connection.execute("DELETE FROM retrieval_vectors WHERE key IN "
                                       "(SELECT key FROM retrieval_vectors ORDER BY touched DESC,key LIMIT -1 OFFSET ?)",
                                       (self.MAX_CACHE_ENTRIES,))
                    connection.commit()
                except sqlite3.Error:
                    self.status["cache_error"] = "cache_write_failed"
            return [vectors[key] for key in keys]
        finally:
            if connection is not None:
                connection.close()

    def _identity(self) -> str:
        identity = self.provider.identity
        if not isinstance(identity, str) or not identity or len(identity) > 512:
            raise ValueError("invalid_model_identity")
        self.status["model"] = identity
        return identity

    def prepare(self, documents: Iterable[RetrievalDocument] = ()) -> dict[str, Any]:
        """Warm the document cache; remote providers may make embedding API calls."""
        with self._lock:
            self._reset()
            docs = self._documents(documents)
            if self.provider is not None:
                try:
                    # Host SDK batches can involve several serial API requests.
                    # Warmup has its own bounded budget and never delays a duel;
                    # rank() retains the normal per-decision/provider timeout.
                    scope = getattr(self.provider, "warmup_scope", None)
                    with scope() if scope is not None else nullcontext():
                        prepare = getattr(self.provider, "prepare", None)
                        if prepare is not None:
                            prepare()
                        identity = self._identity()
                        self._embeddings([d.text[:self.MAX_TEXT_CHARS] for d in docs], identity,
                                         getattr(self.provider, "dimension", None))
                    self.status["mode"] = "hybrid"
                except Exception as exc:
                    # Never surface exception messages: some providers include input text.
                    self.status["fallback_reason"] = "embedding_unavailable:" + type(exc).__name__
            return dict(self.status)

    def rank(self, query: str, documents: Iterable[RetrievalDocument], limit: int = 3) -> list[RetrievalHit]:
        with self._lock:
            self._reset()
            docs = self._documents(documents)
            if not isinstance(query, str) or not query.strip() or not docs or limit <= 0:
                return []
            self.status["query_truncated"] = len(query) > self.MAX_QUERY_CHARS
            query = query[:self.MAX_QUERY_CHARS]
            texts = [doc.text[:self.MAX_TEXT_CHARS] for doc in docs]
            lexical = _lexical_scores(query, texts)
            semantic: list[float] | None = None
            if self.provider is not None:
                try:
                    identity = self._identity()
                    query_key = self._key(identity, "query", query)
                    qvector = self._queries.get(query_key)
                    if qvector is None:
                        qvector = _vector(self.provider.embed_query(query), getattr(self.provider, "dimension", None))
                        self._remember(self._queries, query_key, qvector, self.MAX_QUERY_CACHE_ENTRIES)
                    else:
                        self.status["query_cache_hit"] = True
                        self._queries.move_to_end(query_key)
                    vectors = self._embeddings(texts, identity, len(qvector))
                    semantic = [max(-1.0, min(1.0, sum(a * b for a, b in zip(qvector, vector))))
                                for vector in vectors]
                    self.status["mode"] = "hybrid"
                except Exception as exc:
                    self.status["fallback_reason"] = "embedding_unavailable:" + type(exc).__name__
            lexical_order = sorted((i for i in range(len(docs)) if lexical[i] > 0),
                                   key=lambda i: (-lexical[i], docs[i].id))
            if semantic is None:
                return [RetrievalHit(docs[i], lexical[i], lexical[i], None)
                        for i in lexical_order[:min(limit, self.MAX_DOCUMENTS)]]
            semantic_order = sorted((i for i in range(len(docs)) if semantic[i] > 0),
                                    key=lambda i: (-semantic[i], docs[i].id))
            fused: Counter[int] = Counter()
            for order in (lexical_order, semantic_order):
                for position, index in enumerate(order, 1):
                    fused[index] += 1.0 / (60 + position)
            order = sorted(fused, key=lambda i: (-fused[i], -semantic[i], -lexical[i], docs[i].id))
            return [RetrievalHit(docs[i], fused[i], lexical[i], semantic[i])
                    for i in order[:min(limit, self.MAX_DOCUMENTS)]]
