"""A bounded, synchronous adapter for OpenAI-compatible embedding APIs.

The retrieval worker owns scheduling. Construction and identity lookup never
perform I/O; only embedding calls send text. No SDK or local model is needed.
"""
from __future__ import annotations

import hashlib
import http.client
import ipaddress
import json
import math
import socket
import threading
import time
from typing import Sequence
from urllib.parse import urlsplit, urlunsplit


class EmbeddingAPIError(RuntimeError):
    """An intentionally sanitized failure; never contains remote response text."""


def _endpoint(value: str) -> tuple[str, str, str, int | None, str]:
    if (not isinstance(value, str) or not value.strip() or len(value) > 2048
            or any(ord(char) < 32 or ord(char) == 127 for char in value)):
        raise ValueError("invalid_embedding_api_url")
    try:
        parsed = urlsplit(value.strip())
        host, port = parsed.hostname, parsed.port
        if (parsed.scheme not in {"http", "https"} or not host
                or parsed.username is not None or parsed.password is not None
                or parsed.query or parsed.fragment or any(char.isspace() for char in host)
                or "\\" in value):
            raise ValueError
        host = host.encode("idna").decode("ascii").lower()
        if port is not None and not 1 <= port <= 65535:
            raise ValueError
        if parsed.scheme == "http":
            try:
                loopback = ipaddress.ip_address(host).is_loopback
            except ValueError:
                loopback = host == "localhost"
            if not loopback:
                raise ValueError
        path = parsed.path.rstrip("/")
        if not path.endswith("/embeddings"):
            path += "/embeddings"
        # http.client requires a valid ASCII request target; user-supplied paths
        # may use percent escapes, but must not inject whitespace into HTTP.
        if any(char.isspace() for char in path):
            raise ValueError
        path.encode("ascii")
        display_host = f"[{host}]" if ":" in host else host
        if port is not None and port != (443 if parsed.scheme == "https" else 80):
            display_host += f":{port}"
        canonical = urlunsplit((parsed.scheme, display_host, path, "", ""))
        return canonical, parsed.scheme, host, port, path
    except (ValueError, UnicodeError):
        raise ValueError("invalid_embedding_api_url") from None


class OpenAICompatibleEmbeddingProvider:
    """POST float embeddings, with exact index and vector validation.

    ``timeout_seconds`` bounds one entire embed_documents call, including all
    its batches, or one query call. No redirects, implicit proxy discovery,
    retries, model downloads, or query prefixes are used. DNS resolution is
    controlled by the OS; the surrounding retrieval worker must remain bounded.
    """

    MAX_BATCH = 16
    MAX_TEXTS = 512
    MAX_TEXT_CHARS = 8000
    MAX_RESPONSE_BYTES = 8 * 1024 * 1024
    MAX_REQUEST_BYTES = 1024 * 1024

    def __init__(self, base_url: str, api_key: str, model: str,
                 timeout_seconds: float = 2.0, model_revision: str = "registry",
                 dimensions: int | None = None) -> None:
        canonical, self._scheme, self._host, self._port, self._path = _endpoint(base_url)
        if (not isinstance(api_key, str) or len(api_key) > 8192
                or any(ord(char) < 32 or ord(char) > 126 for char in api_key)):
            raise ValueError("invalid_embedding_api_key")
        if (not isinstance(model, str) or not model.strip() or len(model) > 256
                or any(ord(char) < 32 for char in model)):
            raise ValueError("invalid_embedding_api_model")
        if (not isinstance(model_revision, str) or not model_revision.strip()
                or len(model_revision) > 256):
            raise ValueError("invalid_embedding_api_revision")
        if (dimensions is not None and (isinstance(dimensions, bool)
                or not isinstance(dimensions, int) or not 1 <= dimensions <= 8192)):
            raise ValueError("invalid_embedding_api_dimensions")
        if isinstance(timeout_seconds, bool):
            raise ValueError("invalid_embedding_api_timeout")
        try:
            timeout = float(timeout_seconds)
            if not math.isfinite(timeout) or not 0 < timeout <= 60:
                raise ValueError
        except (TypeError, ValueError, OverflowError):
            raise ValueError("invalid_embedding_api_timeout") from None
        self._api_key = api_key.strip()
        self._model = model.strip()
        self._requested_dimensions = dimensions
        self.dimension = dimensions
        self.timeout_seconds = timeout
        self._lock = threading.RLock()
        fingerprint = json.dumps({
            "endpoint": canonical, "model": self._model, "dimensions": dimensions,
            "revision": model_revision.strip(), "encoding": "float", "input_policy": "plain-v1",
        }, sort_keys=True, separators=(",", ":")).encode("utf-8")
        # Logs/cache keys do not disclose URL, API key, model alias, or text.
        self._identity = "embedding-api:sha256=" + hashlib.sha256(fingerprint).hexdigest()

    @property
    def identity(self) -> str:
        return self._identity

    @staticmethod
    def _remaining(deadline: float) -> float:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise EmbeddingAPIError("embedding_api_timeout")
        return remaining

    @staticmethod
    def _abort(connection: http.client.HTTPConnection, sockets: list) -> None:
        # A wall-clock timer also stops a peer that drips headers/body forever
        # without triggering an individual socket read timeout.
        # getresponse may detach the socket into HTTPResponse for Connection:
        # close. Retain it so the deadline still aborts a slowly streamed body.
        sock = sockets[0] if sockets else connection.sock
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass

    def _request_batch(self, texts: Sequence[str], deadline: float) -> list[list[float]]:
        payload = {"model": self._model, "input": list(texts), "encoding_format": "float"}
        if self._requested_dimensions is not None:
            payload["dimensions"] = self._requested_dimensions
        encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if len(encoded) > self.MAX_REQUEST_BYTES:
            raise EmbeddingAPIError("embedding_api_request_too_large")
        connection_type = (http.client.HTTPSConnection if self._scheme == "https"
                           else http.client.HTTPConnection)
        connection = connection_type(self._host, port=self._port, timeout=self._remaining(deadline))
        sockets = []
        timer = threading.Timer(self._remaining(deadline), self._abort, args=(connection, sockets))
        timer.daemon = True
        response = None
        try:
            timer.start()
            connection.connect()
            sockets.append(connection.sock)
            connection.sock.settimeout(self._remaining(deadline))
            headers = {
                "Content-Type": "application/json", "Accept": "application/json",
                "Connection": "close",
            }
            if self._api_key:
                headers["Authorization"] = "Bearer " + self._api_key
            connection.request("POST", self._path, body=encoded, headers=headers)
            connection.sock.settimeout(self._remaining(deadline))
            response = connection.getresponse()
            # http.client never follows Location, preserving the key's origin.
            if not 200 <= response.status < 300:
                raise EmbeddingAPIError(f"embedding_api_http_{response.status}")
            length = response.getheader("Content-Length")
            if length is not None:
                try:
                    size = int(length)
                except (ValueError, TypeError):
                    raise EmbeddingAPIError("embedding_api_invalid_response") from None
                if size < 0 or size > self.MAX_RESPONSE_BYTES:
                    raise EmbeddingAPIError("embedding_api_response_too_large")
            chunks, total = [], 0
            while True:
                self._remaining(deadline)
                chunk = response.read1(min(65536, self.MAX_RESPONSE_BYTES - total + 1))
                if not chunk:
                    break
                chunks.append(chunk)
                total += len(chunk)
                if total > self.MAX_RESPONSE_BYTES:
                    raise EmbeddingAPIError("embedding_api_response_too_large")
            self._remaining(deadline)
            try:
                decoded = json.loads(b"".join(chunks).decode("utf-8"))
            except (ValueError, UnicodeError, RecursionError):
                raise EmbeddingAPIError("embedding_api_invalid_response") from None
            return self._validate_response(decoded, len(texts))
        except EmbeddingAPIError:
            raise
        except Exception:
            # Network libraries may include URLs or input in exceptions. Never
            # pass their text/chained traceback through to plugin diagnostics.
            code = "timeout" if time.monotonic() >= deadline else "unavailable"
            raise EmbeddingAPIError("embedding_api_" + code) from None
        finally:
            timer.cancel()
            if response is not None:
                response.close()
            connection.close()

    def _validate_response(self, result: object, count: int) -> list[list[float]]:
        data = result.get("data") if isinstance(result, dict) else None
        if not isinstance(data, list) or len(data) != count:
            raise EmbeddingAPIError("embedding_api_invalid_count")
        vectors: list[list[float] | None] = [None] * count
        expected_dimension = self.dimension
        for item in data:
            index = item.get("index") if isinstance(item, dict) else None
            if (isinstance(index, bool) or not isinstance(index, int)
                    or not 0 <= index < count or vectors[index] is not None):
                raise EmbeddingAPIError("embedding_api_invalid_index")
            values = item.get("embedding")
            if (not isinstance(values, list) or not 1 <= len(values) <= 8192
                    or any(isinstance(value, bool) or not isinstance(value, (int, float)) for value in values)):
                raise EmbeddingAPIError("embedding_api_invalid_vector")
            if expected_dimension is not None and len(values) != expected_dimension:
                raise EmbeddingAPIError("embedding_api_dimension_mismatch")
            try:
                vector = [float(value) for value in values]
                norm = math.hypot(*vector)
                if not all(math.isfinite(value) for value in vector) or not math.isfinite(norm) or norm <= 1e-15:
                    raise ValueError
            except (ValueError, OverflowError):
                raise EmbeddingAPIError("embedding_api_invalid_vector") from None
            expected_dimension = len(vector)
            vectors[index] = vector
        # Only remember a dimension after accepting the complete batch.
        self.dimension = expected_dimension
        return [vector for vector in vectors if vector is not None]

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        if (isinstance(texts, (str, bytes)) or not isinstance(texts, Sequence)
                or len(texts) > self.MAX_TEXTS):
            raise ValueError("invalid_embedding_api_input")
        if any(not isinstance(text, str) or not text.strip() or len(text) > self.MAX_TEXT_CHARS for text in texts):
            raise ValueError("invalid_embedding_api_input")
        if not texts:
            return []
        with self._lock:
            deadline = time.monotonic() + self.timeout_seconds
            result = []
            for start in range(0, len(texts), self.MAX_BATCH):
                self._remaining(deadline)
                result.extend(self._request_batch(texts[start:start + self.MAX_BATCH], deadline))
            self._remaining(deadline)
            return result

    def embed_query(self, query: str) -> list[float]:
        return self.embed_documents([query])[0]
