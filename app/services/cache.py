"""Thread-safe in-process TTL cache for public read endpoints."""

import copy
import threading
import time
from typing import Any


class TTLCache:
    """Bounded thread-safe in-memory TTL cache cleared on mutations."""

    def __init__(self, ttl_seconds: float = 15.0, max_entries: int = 64) -> None:
        self._ttl = ttl_seconds
        self._max_entries = max_entries
        self._lock = threading.Lock()
        self._store: dict[Any, tuple[float, Any]] = {}

    def get(self, key: Any) -> Any:
        """Return a deep copy of cached value if unexpired, else None."""
        now = time.monotonic()
        with self._lock:
            entry = self._store.get(key)
            if entry is None:
                return None
            expires_at, value = entry
            if now >= expires_at:
                del self._store[key]
                return None
            return copy.deepcopy(value)

    def set(self, key: Any, value: Any) -> None:
        """Store a deep copy of value with the configured TTL."""
        now = time.monotonic()
        with self._lock:
            if len(self._store) >= self._max_entries and key not in self._store:
                expired = [k for k, (exp, _) in self._store.items() if now >= exp]
                for k in expired:
                    del self._store[k]
                if len(self._store) >= self._max_entries:
                    oldest_key = next(iter(self._store))
                    del self._store[oldest_key]
            self._store[key] = (now + self._ttl, copy.deepcopy(value))

    def clear(self) -> None:
        """Clear all cached entries."""
        with self._lock:
            self._store.clear()
