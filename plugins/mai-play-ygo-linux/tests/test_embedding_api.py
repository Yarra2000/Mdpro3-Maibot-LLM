"""API contract/security tests use a local fake server, never a paid endpoint."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import threading
import time

import pytest

from duel.embedding_api import EmbeddingAPIError, OpenAICompatibleEmbeddingProvider
from duel.knowledge_retrieval import HybridRetriever, RetrievalDocument


@pytest.fixture
def api_server():
    requests = []
    state = {"status": 200, "result": None, "extra_headers": {}, "delay": 0, "drip": False}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers["Content-Length"])
            payload = json.loads(self.rfile.read(length))
            requests.append({"path": self.path, "headers": dict(self.headers), "payload": payload})
            time.sleep(state["delay"])
            result = state["result"]
            if result is None:
                result = {"data": [{"index": index, "embedding": [float(index + 1), 1.0]}
                                   for index in reversed(range(len(payload["input"])))]}
            raw = result if isinstance(result, bytes) else json.dumps(result).encode()
            try:
                self.send_response(state["status"])
                self.send_header("Content-Type", "application/json")
                self.send_header("Connection", "close")
                for key, value in state["extra_headers"].items():
                    self.send_header(key, value)
                self.end_headers()
                if state["drip"]:
                    for byte in raw:
                        self.wfile.write(bytes([byte]))
                        self.wfile.flush()
                        time.sleep(0.01)
                else:
                    self.wfile.write(raw)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    worker.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", requests, state
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=1)


def provider(url="https://example.test/v1", **kwargs):
    return OpenAICompatibleEmbeddingProvider(url, "test-only-secret", "embed-model", **kwargs)


def test_constructor_and_identity_do_not_connect(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("network during construction")
    monkeypatch.setattr("http.client.HTTPSConnection", forbidden)
    item = provider()
    assert item.identity.startswith("embedding-api:sha256=")
    assert len(item.identity) < 100
    assert all(word not in item.identity for word in ("example", "secret", "embed-model"))


def test_identity_canonical_url_key_rotation_and_model_cache_separation():
    first = provider("https://EXAMPLE.test:443/v1/")
    second = OpenAICompatibleEmbeddingProvider("https://example.test/v1/embeddings", "other-key", "embed-model")
    assert first.identity == second.identity
    assert first.identity != provider("https://other.test/v1").identity
    assert first.identity != provider(dimensions=2).identity
    assert first.identity != provider(model_revision="new-version").identity
    assert first.identity != OpenAICompatibleEmbeddingProvider("https://example.test/v1", "key", "other-model").identity


@pytest.mark.parametrize("base", ["", "ftp://example.test/v1", "http://example.test/v1",
    "https://user:secret@example.test", "https://example.test?key=secret",
    "https://example.test/#secret", "https://example.test:99999", "https://example.test:0",
    "https://example.test/\nsecret", "https://example.test/has space", "https://example.test\\secret",
    "https://exa mple.test/v1", "https://example.test/中文", "http://169.254.169.254/v1"])
def test_invalid_or_insecure_endpoint_rejected(base):
    with pytest.raises(ValueError, match="^invalid_embedding_api_url$"):
        provider(base)


@pytest.mark.parametrize("base", ["http://localhost/v1", "http://127.0.0.1:2000/v1", "http://[::1]/v1"])
def test_http_loopback_allowed(base):
    assert provider(base).identity


@pytest.mark.parametrize("kw", [{"api_key": None}, {"api_key": "secret\r\nHeader: bad"},
    {"model": ""}, {"model": "bad\nmodel"}, {"model_revision": ""}, {"dimensions": True},
    {"dimensions": 0}, {"dimensions": 8193}, {"dimensions": 2.5}, {"timeout_seconds": 0},
    {"timeout_seconds": math.nan}, {"timeout_seconds": math.inf}, {"timeout_seconds": True}])
def test_invalid_configuration_rejected(kw):
    settings = {"base_url": "https://example.test/v1", "api_key": "secret", "model": "embed"}
    settings.update(kw)
    with pytest.raises(ValueError):
        OpenAICompatibleEmbeddingProvider(**settings)


def test_post_contract_reorders_vectors_and_optional_dimensions(api_server):
    url, requests, _ = api_server
    item = provider(url + "/custom/v1", dimensions=2)
    assert item.embed_documents(["规则", "复盘"]) == [[1.0, 1.0], [2.0, 1.0]]
    request = requests[0]
    assert request["path"] == "/custom/v1/embeddings"
    assert request["headers"]["Authorization"] == "Bearer test-only-secret"
    assert request["payload"] == {"model": "embed-model", "input": ["规则", "复盘"],
                                   "encoding_format": "float", "dimensions": 2}
    assert item.embed_query("当前局面") == [1.0, 1.0]
    assert requests[-1]["payload"]["input"] == ["当前局面"]


@pytest.mark.parametrize("key", ["", "   "])
def test_unauthenticated_endpoint_omits_authorization(api_server, key):
    url, requests, _ = api_server
    item = OpenAICompatibleEmbeddingProvider(url + "/v1", key, "embed-model")
    assert item.embed_query("规则") == [1.0, 1.0]
    assert "Authorization" not in requests[0]["headers"]
    assert item.identity == provider(url + "/v1").identity


def test_full_endpoint_batch_size_and_inferred_dimension(api_server):
    url, requests, _ = api_server
    item = provider(url + "/v1/embeddings/")
    assert item.dimension is None
    assert len(item.embed_documents([f"rule-{i}" for i in range(33)])) == 33
    assert [len(request["payload"]["input"]) for request in requests] == [16, 16, 1]
    assert {request["path"] for request in requests} == {"/v1/embeddings"}
    assert all("dimensions" not in request["payload"] for request in requests)
    assert item.dimension == 2


def test_no_redirect_retry_or_remote_error_leak(api_server):
    url, requests, state = api_server
    for status in (302, 401, 429, 500):
        state.update(status=status, result={"error": "test-only-secret PRIVATE TEXT"},
                     extra_headers={"Location": url + "/credential-sink"})
        with pytest.raises(EmbeddingAPIError) as failure:
            provider(url).embed_query("private query")
        assert str(failure.value) == f"embedding_api_http_{status}"
        assert failure.value.__cause__ is None
    assert len(requests) == 4
    assert all(request["path"] == "/embeddings" for request in requests)


@pytest.mark.parametrize("result", [None, {}, {"data": []}, {"data": [None]},
    {"data": [{"embedding": [1, 2]}]}, {"data": [{"index": True, "embedding": [1, 2]}]},
    {"data": [{"index": -1, "embedding": [1, 2]}]}, {"data": [{"index": 1, "embedding": [1, 2]}]},
    {"data": [{"index": "0", "embedding": [1, 2]}]}])
def test_invalid_response_structure(result):
    with pytest.raises(EmbeddingAPIError):
        provider()._validate_response(result, 1)


@pytest.mark.parametrize("vector", [[], [0, 0], [math.nan, 1], [math.inf, 1], [True, 1],
    ["1", 1], [None, 1], "base64-not-floats", [1] * 8193, [10 ** 1000, 0]])
def test_invalid_vectors_rejected(vector):
    with pytest.raises(EmbeddingAPIError):
        provider()._validate_response({"data": [{"index": 0, "embedding": vector}]}, 1)


def test_no_partial_batch_dimension_and_duplicate_indices():
    item = provider()
    with pytest.raises(EmbeddingAPIError, match="dimension_mismatch"):
        item._validate_response({"data": [{"index": 0, "embedding": [1, 1]},
                                          {"index": 1, "embedding": [1, 1, 1]}]}, 2)
    assert item.dimension is None
    with pytest.raises(EmbeddingAPIError, match="invalid_index"):
        item._validate_response({"data": [{"index": 0, "embedding": [1, 1]},
                                          {"index": 0, "embedding": [1, 1]}]}, 2)
    item._validate_response({"data": [{"index": 0, "embedding": [1, 1]}]}, 1)
    with pytest.raises(EmbeddingAPIError, match="dimension_mismatch"):
        item._validate_response({"data": [{"index": 0, "embedding": [1, 1, 1]}]}, 1)


def test_response_size_and_malformed_json_bounded(api_server):
    url, requests, state = api_server
    item = provider(url)
    item.MAX_RESPONSE_BYTES = 128
    for result, headers in ((b"x" * 200, {}), (b"short", {"Content-Length": "200"}),
                             (b'{"secret": invalid}', {})):
        state.update(result=result, extra_headers=headers)
        with pytest.raises(EmbeddingAPIError) as failure:
            item.embed_query("query")
        assert "secret" not in str(failure.value)
    assert len(requests) == 3


def test_stalled_server_timeout_and_slow_body_deadline(api_server):
    url, _, state = api_server
    for settings in ({"delay": 0.3, "drip": False}, {"delay": 0, "drip": True}):
        state.update(settings)
        started = time.monotonic()
        with pytest.raises(EmbeddingAPIError):
            provider(url, timeout_seconds=0.06).embed_query("query")
        assert time.monotonic() - started < 0.25


def test_all_batches_share_one_deadline(monkeypatch):
    item = provider(timeout_seconds=2)
    clock = [100.0]
    calls = []
    monkeypatch.setattr("duel.embedding_api.time.monotonic", lambda: clock[0])
    def request(texts, deadline):
        calls.append((len(texts), deadline))
        clock[0] += 1.1
        return [[1, 0] for _ in texts]
    monkeypatch.setattr(item, "_request_batch", request)
    with pytest.raises(EmbeddingAPIError, match="timeout"):
        item.embed_documents([f"rule-{i}" for i in range(40)])
    assert calls == [(16, 102.0), (16, 102.0)]


@pytest.mark.parametrize("texts", ["text", [""], ["a" * 8001], [None], ["rule"] * 513])
def test_invalid_inputs_rejected_before_network(texts):
    with pytest.raises(ValueError, match="invalid_embedding_api_input"):
        provider().embed_documents(texts)


def test_empty_documents_do_not_connect():
    assert provider().embed_documents([]) == []


def test_retriever_cache_avoids_repeated_api_and_preserves_fallback(api_server, tmp_path):
    url, requests, state = api_server
    docs = [RetrievalDocument("rule", "融合召唤素材规则")]
    first = HybridRetriever(provider(url), tmp_path / "cache.sqlite")
    first.rank("融合", docs)
    assert first.status["mode"] == "hybrid" and len(requests) == 2
    first.rank("融合", docs)
    assert len(requests) == 2
    second = HybridRetriever(provider(url), tmp_path / "cache.sqlite")
    second.rank("融合", docs)
    assert second.status["cache_hits"] == 1 and len(requests) == 3
    state.update(status=401, result={"error": "test-only-secret"})
    result = second.rank("素材", docs)
    assert result == HybridRetriever().rank("素材", docs)
    assert second.status["fallback_reason"] == "embedding_unavailable:EmbeddingAPIError"
    assert "secret" not in json.dumps(second.status)
