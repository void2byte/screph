"""
Кэширование результатов LLM запросов.

LRU-кэш для экономии API вызовов при повторных запросах
к одному и тому же изображению/алгоритму.
"""

import hashlib
import json
import logging
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any, Mapping, Optional

import numpy as np

from vision.auto_tune.base import HeuristicResult

logger = logging.getLogger(__name__)


@dataclass
class CacheEntry:
    """Запись в кэше."""

    result: HeuristicResult
    timestamp: float
    algorithm: str
    image_hash: str
    context_hash: str


class LLMResultCache:
    """
    LRU-кэш для результатов LLM запросов.

    Кэширует результаты на основе хэша изображения и алгоритма.
    """

    def __init__(self, max_size: int = 100, ttl_seconds: float = 3600.0):
        """
        Инициализация кэша.

        Args:
            max_size: Максимальное количество записей
            ttl_seconds: Время жизни записи в секундах (по умолчанию 1 час)
        """
        self._cache: OrderedDict[str, CacheEntry] = OrderedDict()
        self._max_size = max_size
        self._ttl_seconds = ttl_seconds
        self._hits = 0
        self._misses = 0

    def _compute_image_hash(self, image: np.ndarray) -> str:
        """
        Вычисляет хэш изображения.

        Используется быстрый хэш для производительности.
        """
        # Уменьшаем изображение для быстрого хэширования
        import cv2

        small = cv2.resize(image, (64, 64), interpolation=cv2.INTER_AREA)
        return hashlib.md5(small.tobytes(), usedforsecurity=False).hexdigest()

    def _freeze_context(self, context: Mapping[str, Any] | None) -> str:
        if not context:
            return ""
        try:
            payload = json.dumps(
                context,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
                default=str,
            )
        except Exception:
            payload = repr(sorted(context.items()))
        return hashlib.sha1(
            payload.encode("utf-8"),
            usedforsecurity=False,
        ).hexdigest()

    def get_cache_key(
        self,
        image: np.ndarray,
        algorithm: str,
        context: Mapping[str, Any] | None = None,
    ) -> str:
        """
        Генерирует ключ кэша.

        Args:
            image: Изображение
            algorithm: Название алгоритма

        Returns:
            Строка-ключ для кэша
        """
        image_hash = self._compute_image_hash(image)
        context_hash = self._freeze_context(context)
        if context_hash:
            return f"{algorithm}_{image_hash}_{context_hash}"
        return f"{algorithm}_{image_hash}"

    def get(
        self,
        image: np.ndarray,
        algorithm: str,
        context: Mapping[str, Any] | None = None,
    ) -> Optional[HeuristicResult]:
        """
        Получает результат из кэша.

        Args:
            image: Изображение
            algorithm: Название алгоритма

        Returns:
            HeuristicResult если найден и не истёк, иначе None
        """
        key = self.get_cache_key(image, algorithm, context)

        if key not in self._cache:
            self._misses += 1
            return None

        entry = self._cache[key]

        # Проверяем TTL
        if time.time() - entry.timestamp > self._ttl_seconds:
            del self._cache[key]
            self._misses += 1
            logger.debug(f"Cache entry expired: {key}")
            return None

        # Перемещаем в конец (LRU)
        self._cache.move_to_end(key)
        self._hits += 1

        logger.debug(f"Cache hit: {key}")
        return entry.result

    def put(
        self,
        image: np.ndarray,
        algorithm: str,
        result: HeuristicResult,
        context: Mapping[str, Any] | None = None,
    ):
        """
        Сохраняет результат в кэш.

        Args:
            image: Изображение
            algorithm: Название алгоритма
            result: Результат для сохранения
        """
        key = self.get_cache_key(image, algorithm, context)
        image_hash = self._compute_image_hash(image)
        context_hash = self._freeze_context(context)

        entry = CacheEntry(
            result=result,
            timestamp=time.time(),
            algorithm=algorithm,
            image_hash=image_hash,
            context_hash=context_hash,
        )

        # Если ключ уже есть - удаляем старую запись
        if key in self._cache:
            del self._cache[key]

        self._cache[key] = entry

        # Удаляем старые записи если превышен лимит
        while len(self._cache) > self._max_size:
            oldest_key = next(iter(self._cache))
            del self._cache[oldest_key]
            logger.debug(f"Evicted cache entry: {oldest_key}")

        logger.debug(f"Cached result: {key}")

    def clear(self):
        """Очищает весь кэш."""
        self._cache.clear()
        self._hits = 0
        self._misses = 0
        logger.info("Cache cleared")

    def get_stats(self) -> dict:
        """
        Возвращает статистику кэша.

        Returns:
            Словарь со статистикой
        """
        total = self._hits + self._misses
        hit_rate = self._hits / total if total > 0 else 0.0

        return {
            "size": len(self._cache),
            "max_size": self._max_size,
            "hits": self._hits,
            "misses": self._misses,
            "hit_rate": hit_rate,
            "ttl_seconds": self._ttl_seconds,
        }

    def invalidate(self, algorithm: str = None):
        """
        Инвалидирует записи кэша.

        Args:
            algorithm: Если указан, удаляет только записи для этого алгоритма
        """
        if algorithm is None:
            self.clear()
            return

        keys_to_delete = [
            key for key, entry in self._cache.items() if entry.algorithm == algorithm
        ]

        for key in keys_to_delete:
            del self._cache[key]

        logger.info(f"Invalidated {len(keys_to_delete)} entries for {algorithm}")


# Глобальный экземпляр кэша
_global_cache: Optional[LLMResultCache] = None


def get_cache(max_size: int = 100, ttl_seconds: float = 3600.0) -> LLMResultCache:
    """Возвращает глобальный экземпляр кэша."""
    global _global_cache
    if _global_cache is None:
        _global_cache = LLMResultCache(max_size, ttl_seconds)
    return _global_cache
