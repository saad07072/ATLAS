from __future__ import annotations

from collections import OrderedDict
import threading
import time
from typing import Generic, TypeVar

T = TypeVar("T")


class TTLCache(Generic[T]):
    """Thread-safe bounded in-memory cache with per-entry TTL expiration."""

    def __init__(self, ttl_seconds: float, max_size: int = 256) -> None:
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds must be positive.")
        if max_size <= 0:
            raise ValueError("max_size must be positive.")
        self._ttl_seconds = float(ttl_seconds)
        self._max_size = int(max_size)
        self._lock = threading.RLock()
        self._entries: OrderedDict[str, tuple[float, T]] = OrderedDict()
        self._hits = 0
        self._misses = 0

    def get(self, key: str, *, now: float | None = None) -> T | None:
        current = time.monotonic() if now is None else now
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                self._misses += 1
                return None
            expires_at, value = entry
            if current >= expires_at:
                del self._entries[key]
                self._misses += 1
                return None
            self._entries.move_to_end(key)
            self._hits += 1
            return value

    def set(self, key: str, value: T, *, now: float | None = None) -> None:
        current = time.monotonic() if now is None else now
        expires_at = current + self._ttl_seconds
        with self._lock:
            if key in self._entries:
                self._entries.move_to_end(key)
            self._entries[key] = (expires_at, value)
            while len(self._entries) > self._max_size:
                self._entries.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self._hits = 0
            self._misses = 0

    def stats(self) -> dict[str, int]:
        with self._lock:
            return {
                "size": len(self._entries),
                "hits": self._hits,
                "misses": self._misses,
            }
