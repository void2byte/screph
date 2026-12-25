"""Thread-safe LRU for exact image/request identities and detached VLM results."""

from __future__ import annotations

import hashlib
import json
import math
import time
from collections import OrderedDict
from copy import deepcopy
from dataclasses import dataclass
from threading import RLock
from typing import TYPE_CHECKING, Any, Mapping

import numpy as np

if TYPE_CHECKING:
    from vision.auto_tune.base import HeuristicResult


@dataclass(frozen=True, slots=True)
class CacheEntry:
    result: HeuristicResult
    timestamp: float
    algorithm: str


class LLMResultCache:
    def __init__(self, max_size: int = 100, ttl_seconds: float = 3600.0):
        if type(max_size) is not int or max_size < 0:
            raise ValueError("max_size must be a non-negative integer")
        ttl = float(ttl_seconds)
        if not math.isfinite(ttl) or ttl <= 0:
            raise ValueError("ttl_seconds must be finite and positive")
        self._cache: OrderedDict[str, CacheEntry] = OrderedDict()
        self._max_size = max_size
        self._ttl_seconds = ttl
        self._hits = 0
        self._misses = 0
        self._lock = RLock()

    @staticmethod
    def _compute_image_hash(image: np.ndarray) -> str:
        if not isinstance(image, np.ndarray) or not image.size or image.dtype.hasobject:
            raise ValueError("Cache image must be a nonempty numeric array")
        contiguous = np.ascontiguousarray(image)
        digest = hashlib.sha256()
        digest.update(json.dumps([image.shape, image.dtype.str]).encode("ascii"))
        digest.update(memoryview(contiguous).cast("B"))
        return digest.hexdigest()

    def get_cache_key(
        self, image: np.ndarray, algorithm: str,
        context: Mapping[str, Any] | None = None,
    ) -> str:
        encoded = json.dumps(
            [algorithm, self._compute_image_hash(image), dict(context or {})],
            ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False,
        ).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    def get(
        self, image: np.ndarray, algorithm: str,
        context: Mapping[str, Any] | None = None,
    ) -> HeuristicResult | None:
        key = self.get_cache_key(image, algorithm, context)
        with self._lock:
            entry = self._cache.get(key)
            if entry is None:
                self._misses += 1
                return None
            if time.monotonic() - entry.timestamp >= self._ttl_seconds:
                del self._cache[key]
                self._misses += 1
                return None
            result = deepcopy(entry.result)
            self._cache.move_to_end(key)
            self._hits += 1
            return result

    def put(
        self, image: np.ndarray, algorithm: str, result: HeuristicResult,
        context: Mapping[str, Any] | None = None,
    ) -> None:
        if not self._max_size:
            return
        key = self.get_cache_key(image, algorithm, context)
        snapshot = deepcopy(result)
        with self._lock:
            self._cache[key] = CacheEntry(snapshot, time.monotonic(), algorithm)
            self._cache.move_to_end(key)
            while len(self._cache) > self._max_size:
                self._cache.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._cache.clear()
            self._hits = self._misses = 0

    def get_stats(self) -> dict:
        with self._lock:
            total = self._hits + self._misses
            return {
                "size": len(self._cache), "max_size": self._max_size,
                "hits": self._hits, "misses": self._misses,
                "hit_rate": self._hits / total if total else 0.0,
                "ttl_seconds": self._ttl_seconds,
            }

    def invalidate(self, algorithm: str | None = None) -> None:
        if algorithm is None:
            self.clear()
            return
        with self._lock:
            for key in [key for key, entry in self._cache.items() if entry.algorithm == algorithm]:
                del self._cache[key]


_global_cache: LLMResultCache | None = None
_global_cache_lock = RLock()


def get_cache() -> LLMResultCache:
    """Return the one process-owned cache; configure isolated caches explicitly."""
    global _global_cache
    with _global_cache_lock:
        if _global_cache is None:
            _global_cache = LLMResultCache()
        return _global_cache
