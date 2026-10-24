"""Reuse MaiBot's embedding task through its SDK, without copying API secrets.

The synchronous retrieval worker submits SDK coroutines to the plugin's own
event loop. Model routing and credentials remain entirely with the host.
"""
from __future__ import annotations

import asyncio
from concurrent.futures import CancelledError as FutureCancelledError, TimeoutError as FutureTimeoutError
from contextlib import contextmanager
import hashlib
import json
import math
import threading
import time
from typing import Callable, Sequence
import uuid


class MaiBotEmbeddingError(RuntimeError):
    """A safe error code; host exceptions and response text are never forwarded."""


class MaiBotEmbeddingProvider:
    """Bounded adapter for ``ctx.llm.embed(task_name='embedding', ...)``.

    A new service gets a fresh cache namespace: the host does not expose a safe
    configuration fingerprint over this capability. The returned model name and
    dimension are pinned for the service lifetime. A change invalidates the
    provider, including cache-only reads, until the service is recreated. An
    interrupted SDK RPC also invalidates it: local cancellation does not prove
    that the separate host process has stopped its upstream API requests.
    """

    MAX_BATCH = 16
    MAX_TEXTS = 512
    MAX_TEXT_CHARS = 8000

    def __init__(self, *, embed: Callable, loop: asyncio.AbstractEventLoop,
                 task_name: str = "embedding", timeout_seconds: float = 2.0,
                 model_revision: str = "registry") -> None:
        if not callable(embed) or not isinstance(loop, asyncio.AbstractEventLoop):
            raise ValueError("invalid_maibot_embedding_callback")
        for value in (task_name, model_revision):
            if (not isinstance(value, str) or not value.strip() or len(value) > 256
                    or any(ord(char) < 32 for char in value)):
                raise ValueError("invalid_maibot_embedding_config")
        if isinstance(timeout_seconds, bool):
            raise ValueError("invalid_maibot_embedding_timeout")
        try:
            timeout = float(timeout_seconds)
            if not math.isfinite(timeout) or not 0 < timeout <= 60:
                raise ValueError
        except (TypeError, ValueError, OverflowError):
            raise ValueError("invalid_maibot_embedding_timeout") from None
        self._embed, self._loop = embed, loop
        self._task_name = task_name.strip()
        self.timeout_seconds = timeout
        self.dimension: int | None = None
        self._model_name: str | None = None
        self._invalid_reason = ""
        self._closed = False
        self._lock = threading.RLock()
        self._state_lock = threading.Lock()
        self._pending_future = None
        self._scope = threading.local()
        self._request_finished = threading.Event()
        self._request_finished.set()
        fingerprint = json.dumps({"task": self._task_name, "revision": model_revision.strip(),
                                  "session": uuid.uuid4().hex, "policy": "host-plain-v1"},
                                 sort_keys=True, separators=(",", ":")).encode()
        self._identity = "embedding-maibot:sha256=" + hashlib.sha256(fingerprint).hexdigest()

    @property
    def identity(self) -> str:
        # This check must precede every cache lookup in HybridRetriever.
        if self._closed:
            raise MaiBotEmbeddingError("maibot_embedding_closed")
        if self._invalid_reason:
            raise MaiBotEmbeddingError(self._invalid_reason)
        return self._identity

    @contextmanager
    def warmup_scope(self, timeout_seconds: float = 30.0):
        """Give background document preparation one total budget, at most 30s.

        The budget belongs to the calling worker thread. It is never inherited
        by decision calls on other threads or reset between document batches.
        Entering this scope makes no request and does not reset a failed service.
        """
        if isinstance(timeout_seconds, bool):
            raise ValueError("invalid_maibot_embedding_warmup_timeout")
        try:
            timeout = float(timeout_seconds)
            if not math.isfinite(timeout) or not 0 < timeout <= 30:
                raise ValueError
        except (TypeError, ValueError, OverflowError):
            raise ValueError("invalid_maibot_embedding_warmup_timeout") from None
        previous = getattr(self._scope, "deadline", None)
        deadline = time.monotonic() + timeout
        self._scope.deadline = min(previous, deadline) if previous is not None else deadline
        try:
            self.identity
            yield
        finally:
            if previous is None:
                del self._scope.deadline
            else:
                self._scope.deadline = previous

    @staticmethod
    def _remaining(deadline: float) -> float:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise MaiBotEmbeddingError("maibot_embedding_timeout")
        return remaining

    async def _request_on_loop(self, texts: list[str], deadline: float, single: bool) -> object:
        task = None
        try:
            remaining = self._remaining(deadline)
            kwargs = {"task_name": self._task_name,
                      "timeout_ms": max(1, int(remaining * 1000))}
            if single:
                kwargs["text"] = texts[0]
            else:
                kwargs.update(texts=texts, max_concurrent=1)
            task = asyncio.ensure_future(self._embed(**kwargs))
            # Track the SDK operation itself: cancellation of this wrapper does
            # not prove that a cancellation-resistant SDK operation has exited.
            def finished(done):
                if not done.cancelled():
                    done.exception()
                self._request_finished.set()
            task.add_done_callback(finished)
            return await asyncio.wait_for(task, timeout=remaining)
        finally:
            if task is None:
                self._request_finished.set()
            elif not task.done():
                task.cancel()

    def _request(self, texts: list[str], deadline: float, single: bool) -> object:
        with self._state_lock:
            if self._closed:
                raise MaiBotEmbeddingError("maibot_embedding_closed")
            if not self._request_finished.is_set():
                # A cancelled SDK request may still be unwinding. Never queue more.
                raise MaiBotEmbeddingError("maibot_embedding_busy")
            self._request_finished.clear()
            coroutine = self._request_on_loop(texts, deadline, single)
            try:
                future = asyncio.run_coroutine_threadsafe(coroutine, self._loop)
                self._pending_future = future
            except Exception:
                coroutine.close()
                self._request_finished.set()
                raise MaiBotEmbeddingError("maibot_embedding_unavailable") from None
        try:
            return future.result(timeout=self._remaining(deadline))
        except (FutureTimeoutError, asyncio.TimeoutError):
            self._invalid_reason = "maibot_embedding_rpc_incomplete"
            future.cancel()
            raise MaiBotEmbeddingError("maibot_embedding_timeout") from None
        except FutureCancelledError:
            self._invalid_reason = "maibot_embedding_rpc_incomplete"
            future.cancel()
            raise MaiBotEmbeddingError("maibot_embedding_rpc_incomplete") from None
        except MaiBotEmbeddingError:
            self._invalid_reason = "maibot_embedding_rpc_incomplete"
            future.cancel()
            raise
        except Exception:
            # The SDK can report transport failures with implementation-specific
            # exception types. Without a host completion acknowledgment, do not
            # let repeated decisions submit another upstream embedding request.
            self._invalid_reason = "maibot_embedding_rpc_incomplete"
            future.cancel()
            raise MaiBotEmbeddingError("maibot_embedding_unavailable") from None
        finally:
            with self._state_lock:
                if self._pending_future is future:
                    self._pending_future = None

    def close(self) -> None:
        """Cancel pending RPC without blocking the plugin event loop."""
        with self._state_lock:
            self._closed = True
            future = self._pending_future
        if future is not None:
            future.cancel()

    def _validate(self, result: object, count: int, single: bool,
                  model_name: str | None, dimension: int | None
                  ) -> tuple[list[list[float]], str, int]:
        if not isinstance(result, dict) or result.get("success") is not True:
            raise MaiBotEmbeddingError("maibot_embedding_unavailable")
        items = [result] if single else result.get("results")
        if not isinstance(items, list) or len(items) != count:
            raise MaiBotEmbeddingError("maibot_embedding_invalid_count")
        vectors = []
        for item in items:
            name = item.get("model_name") if isinstance(item, dict) else None
            if (not isinstance(name, str) or not name.strip() or len(name) > 512
                    or any(ord(char) < 32 for char in name)):
                raise MaiBotEmbeddingError("maibot_embedding_invalid_model")
            if model_name is not None and name != model_name:
                self._invalid_reason = "maibot_embedding_model_changed"
                raise MaiBotEmbeddingError("maibot_embedding_model_changed")
            values = item.get("embedding")
            if (not isinstance(values, list) or not 1 <= len(values) <= 8192
                    or any(isinstance(value, bool) or not isinstance(value, (int, float))
                           for value in values)):
                raise MaiBotEmbeddingError("maibot_embedding_invalid_vector")
            if dimension is not None and len(values) != dimension:
                self._invalid_reason = "maibot_embedding_dimension_changed"
                raise MaiBotEmbeddingError("maibot_embedding_dimension_changed")
            try:
                vector = [float(value) for value in values]
                norm = math.hypot(*vector)
                if not all(math.isfinite(value) for value in vector) or not math.isfinite(norm) or norm <= 1e-15:
                    raise ValueError
            except (ValueError, OverflowError):
                raise MaiBotEmbeddingError("maibot_embedding_invalid_vector") from None
            model_name, dimension = name, len(vector)
            vectors.append(vector)
        return vectors, model_name, dimension

    def _encode(self, texts: Sequence[str], *, single: bool) -> list[list[float]]:
        if (isinstance(texts, (str, bytes)) or not isinstance(texts, Sequence)
                or len(texts) > self.MAX_TEXTS
                or any(not isinstance(text, str) or not text.strip()
                       or len(text) > self.MAX_TEXT_CHARS for text in texts)):
            raise ValueError("invalid_maibot_embedding_input")
        if not texts:
            return []
        # Blocking this loop would deadlock the very RPC we need to run.
        try:
            running_loop = asyncio.get_running_loop()
        except RuntimeError:
            running_loop = None
        if running_loop is self._loop:
            raise MaiBotEmbeddingError("maibot_embedding_requires_worker")
        if self._loop.is_closed() or not self._loop.is_running():
            raise MaiBotEmbeddingError("maibot_embedding_unavailable")
        deadline = getattr(self._scope, "deadline", None)
        if deadline is None:
            deadline = time.monotonic() + self.timeout_seconds
        if not self._lock.acquire(timeout=self._remaining(deadline)):
            raise MaiBotEmbeddingError("maibot_embedding_busy")
        try:
            self.identity
            model_name, dimension = self._model_name, self.dimension
            vectors = []
            for start in range(0, len(texts), self.MAX_BATCH):
                self._remaining(deadline)
                batch = list(texts[start:start + self.MAX_BATCH])
                result = self._request(batch, deadline, single)
                encoded, model_name, dimension = self._validate(result, len(batch), single,
                                                               model_name, dimension)
                vectors.extend(encoded)
            self._remaining(deadline)
            # Publish only after the complete call has passed model/vector checks.
            self._model_name, self.dimension = model_name, dimension
            return vectors
        finally:
            self._lock.release()

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return self._encode(texts, single=False)

    def embed_query(self, query: str) -> list[float]:
        return self._encode([query], single=True)[0]
