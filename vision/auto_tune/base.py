"""
Базовые классы и интерфейсы для автоподбора параметров.

Содержит:
- ImageAnalysis: Результат анализа изображения
- HeuristicResult: Результат работы эвристики
- BaseHeuristic: Абстрактный класс для эвристик
- AutoTuner: Главный класс для подбора параметров
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Dict, Any, Optional, List, Tuple
import numpy as np
import cv2
import logging

from .config import AutoTuneConfig, get_config, TuningMode

logger = logging.getLogger(__name__)


@dataclass
class ImageAnalysis:
    """Результат анализа изображения."""

    # Размеры
    width: int = 0
    height: int = 0

    # Гистограмма
    histogram: Optional[np.ndarray] = None
    histogram_mean: float = 0.0
    histogram_std: float = 0.0
    histogram_median: float = 0.0

    # Цветовой анализ
    dominant_colors: List[Tuple[int, int, int]] = field(default_factory=list)  # HSV
    color_variance: float = 0.0
    saturation_mean: float = 0.0
    brightness_mean: float = 0.0

    # Анализ краёв
    edge_density: float = 0.0  # Отношение пикселей краёв к общему числу
    edge_strength_mean: float = 0.0

    # Текстурный анализ
    texture_uniformity: float = 0.0
    texture_contrast: float = 0.0

    # Общие характеристики
    is_high_contrast: bool = False
    is_low_light: bool = False
    is_colorful: bool = False
    is_noisy: bool = False

    def to_dict(self) -> Dict[str, Any]:
        """Сериализация для передачи в LLM."""
        return {
            "dimensions": {"width": int(self.width), "height": int(self.height)},
            "histogram": {
                "mean": round(float(self.histogram_mean), 2),
                "std": round(float(self.histogram_std), 2),
                "median": round(float(self.histogram_median), 2),
            },
            "colors": {
                "dominant": [list(map(int, c)) for c in self.dominant_colors[:3]],
                "variance": round(float(self.color_variance), 2),
                "saturation_mean": round(float(self.saturation_mean), 2),
                "brightness_mean": round(float(self.brightness_mean), 2),
            },
            "edges": {
                "density": round(float(self.edge_density), 4),
                "strength_mean": round(float(self.edge_strength_mean), 2),
            },
            "characteristics": {
                "high_contrast": bool(self.is_high_contrast),
                "low_light": bool(self.is_low_light),
                "colorful": bool(self.is_colorful),
                "noisy": bool(self.is_noisy),
            },
        }


@dataclass
class HeuristicResult:
    """Результат работы эвристики."""

    # Рекомендуемые параметры
    params: Dict[str, Any] = field(default_factory=dict)

    # Уровень уверенности (0.0 - 1.0)
    confidence: float = 0.5

    # Объяснение (для пользователя и LLM)
    explanation: str = ""

    # Альтернативные варианты
    alternatives: List[Dict[str, Any]] = field(default_factory=list)

    # Предупреждения
    warnings: List[str] = field(default_factory=list)

    def merge_with(
        self, other: "HeuristicResult", weight: float = 0.5
    ) -> "HeuristicResult":
        """Объединить с другим результатом."""
        merged_params = {}
        for key in set(self.params.keys()) | set(other.params.keys()):
            v1 = self.params.get(key)
            v2 = other.params.get(key)
            if v1 is not None and v2 is not None:
                if isinstance(v1, (int, float)) and isinstance(v2, (int, float)):
                    merged_params[key] = v1 * (1 - weight) + v2 * weight
                    if isinstance(v1, int) and isinstance(v2, int):
                        merged_params[key] = int(round(merged_params[key]))
                else:
                    merged_params[key] = v2 if weight > 0.5 else v1
            else:
                merged_params[key] = v1 if v1 is not None else v2

        return HeuristicResult(
            params=merged_params,
            confidence=(self.confidence + other.confidence * weight) / (1 + weight),
            explanation=f"{self.explanation}; {other.explanation}",
            warnings=self.warnings + other.warnings,
        )


@dataclass
class AlgorithmSuggestion:
    """Результат рекомендации алгоритма от LLM."""

    # Рекомендованный алгоритм
    algorithm: str

    # Уровень уверенности (0.0 - 1.0)
    confidence: float

    # Объяснение выбора (на русском)
    reasoning: str

    # Альтернативные алгоритмы с их уверенностью
    alternatives: List[Dict[str, Any]] = field(default_factory=list)

    # Предупреждения, связанные с работой LLM
    warnings: List[str] = field(default_factory=list)


class BaseHeuristic(ABC):
    """Базовый класс для эвристик."""

    # Имя алгоритма для которого эвристика
    algorithm: str = ""

    # Описание эвристики
    description: str = ""

    @abstractmethod
    def analyze(self, image: np.ndarray, analysis: ImageAnalysis) -> HeuristicResult:
        """
        Анализирует изображение и возвращает рекомендуемые параметры.

        Args:
            image: Изображение в формате BGR
            analysis: Предварительный анализ изображения

        Returns:
            HeuristicResult с рекомендуемыми параметрами
        """
        pass

    def validate_params(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """Валидация и корректировка параметров."""
        return params


class ImageAnalyzer:
    """Анализатор изображений."""

    def __init__(self, config: Optional[AutoTuneConfig] = None):
        self.config = config or get_config()

    def analyze(self, image: np.ndarray) -> ImageAnalysis:
        """Полный анализ изображения."""
        result = ImageAnalysis()

        # Размеры
        h, w = image.shape[:2]
        result.width = w
        result.height = h

        # Ресайз для ускорения анализа
        max_size = self.config.max_analysis_size
        if max(h, w) > max_size:
            scale = max_size / max(h, w)
            image = cv2.resize(image, None, fx=scale, fy=scale)

        # Конвертация в разные цветовые пространства
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)

        # Анализ гистограммы
        if self.config.analyze_histogram:
            result.histogram = cv2.calcHist(
                [gray], [0], None, [256], [0, 256]
            ).flatten()
            result.histogram_mean = float(np.mean(gray))
            result.histogram_std = float(np.std(gray))
            result.histogram_median = float(np.median(gray))

            # Характеристики на основе гистограммы
            result.is_high_contrast = result.histogram_std > 60
            result.is_low_light = result.histogram_mean < 70

        # Анализ цветов
        if self.config.analyze_colors:
            result.saturation_mean = float(np.mean(hsv[:, :, 1]))
            result.brightness_mean = float(np.mean(hsv[:, :, 2]))
            result.is_colorful = result.saturation_mean > 80

            # Доминантные цвета через K-means
            pixels = hsv.reshape(-1, 3).astype(np.float32)
            n_colors = min(5, len(pixels) // 100 + 1)
            if n_colors > 1:
                criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 10, 1.0)
                _, labels, centers = cv2.kmeans(
                    pixels, n_colors, None, criteria, 3, cv2.KMEANS_PP_CENTERS
                )
                counts = np.bincount(labels.flatten())
                sorted_indices = np.argsort(-counts)
                result.dominant_colors = [
                    tuple(map(int, centers[i])) for i in sorted_indices[:5]
                ]
                result.color_variance = float(np.var(pixels, axis=0).sum())

        # Анализ краёв
        if self.config.analyze_edges:
            edges = cv2.Canny(gray, 50, 150)
            total_pixels = edges.size
            edge_pixels = np.count_nonzero(edges)
            result.edge_density = edge_pixels / total_pixels

            # Сила краёв через Sobel
            sobelx = cv2.Sobel(gray, cv2.CV_64F, 1, 0, ksize=3)
            sobely = cv2.Sobel(gray, cv2.CV_64F, 0, 1, ksize=3)
            magnitude = np.sqrt(sobelx**2 + sobely**2)
            result.edge_strength_mean = float(np.mean(magnitude))

        # Анализ шума (Laplacian variance)
        laplacian = cv2.Laplacian(gray, cv2.CV_64F)
        noise_var = laplacian.var()
        result.is_noisy = noise_var > 500

        return result


class AutoTuner:
    """Главный класс для автоподбора параметров."""

    def __init__(self, config: Optional[AutoTuneConfig] = None):
        self.config = config or get_config()
        self.analyzer = ImageAnalyzer(self.config)
        self._heuristics: Dict[str, BaseHeuristic] = {}
        self._load_heuristics()

    def _load_heuristics(self):
        """Загружает все доступные эвристики."""
        from .heuristics import get_all_heuristics

        for heuristic in get_all_heuristics():
            self._heuristics[heuristic.algorithm] = heuristic

    def _normalize_params_for_algorithm(
        self,
        algorithm: str,
        params: Optional[Dict[str, Any]],
    ) -> Dict[str, Any]:
        raw = dict(params or {})
        if not raw:
            return {}
        try:
            from screen_selector.cv.methods.core.param_normalization import (
                normalize_external_params_for_mode,
            )

            normalized = normalize_external_params_for_mode(algorithm, raw)
            return normalized or {}
        except Exception as exc:
            logger.debug(
                "AutoTune param normalization skipped for %s: %s",
                algorithm,
                exc,
            )
            return raw

    def _normalize_result_params(
        self,
        algorithm: str,
        result: HeuristicResult,
    ) -> HeuristicResult:
        return HeuristicResult(
            params=self._normalize_params_for_algorithm(algorithm, result.params),
            confidence=max(0.0, min(1.0, float(result.confidence))),
            explanation=result.explanation,
            alternatives=list(result.alternatives or ()),
            warnings=list(result.warnings or ()),
        )

    def _apply_heuristic_settings(
        self,
        algorithm: str,
        result: HeuristicResult,
    ) -> HeuristicResult:
        settings = self.config.get_heuristic_settings(algorithm)
        params = dict(result.params or {})

        overrides = self._normalize_params_for_algorithm(
            algorithm,
            settings.custom_params,
        )
        if overrides:
            params.update(overrides)

        confidence = max(0.0, min(1.0, float(result.confidence)))
        try:
            confidence *= max(0.0, float(settings.weight))
        except Exception:
            pass
        confidence = max(0.0, min(1.0, confidence))

        warnings = list(result.warnings or ())
        try:
            threshold = float(settings.confidence_threshold)
        except Exception:
            threshold = 0.0
        if threshold > 0.0 and confidence < threshold:
            warnings.append(
                f"Уверенность эвристики ниже порога ({confidence:.2f} < {threshold:.2f})"
            )

        return HeuristicResult(
            params=params,
            confidence=confidence,
            explanation=result.explanation,
            alternatives=list(result.alternatives or ()),
            warnings=warnings,
        )

    def _build_llm_cache_context(
        self,
        algorithm: str,
        heuristic_result: Optional[HeuristicResult] = None,
    ) -> Dict[str, Any]:
        context: Dict[str, Any] = {
            "provider": str(self.config.llm.provider or ""),
            "model": str(self.config.llm.model or ""),
            "base_url": str(self.config.llm.base_url or ""),
            "mode": str(getattr(self.config.mode, "value", self.config.mode) or ""),
            "algorithm": str(algorithm or ""),
            "temperature": round(float(self.config.llm.temperature or 0.0), 4),
            "custom_prompt": str(self.config.llm.custom_prompt or ""),
        }
        try:
            from llm.core.prompts import get_system_prompt

            context["system_prompt"] = get_system_prompt()
        except Exception:
            pass
        if heuristic_result is not None:
            context["heuristic_params"] = dict(heuristic_result.params or {})
            context["heuristic_confidence"] = round(
                float(heuristic_result.confidence or 0.0),
                6,
            )
        return context

    def _resolve_llm_request_image(
        self,
        image: np.ndarray,
        request_image: Optional[np.ndarray] = None,
    ) -> np.ndarray:
        if isinstance(request_image, np.ndarray) and request_image.size:
            return request_image
        return image

    def get_supported_algorithms(self) -> List[str]:
        """Возвращает список алгоритмов с поддержкой автоподбора."""
        return [
            algo
            for algo in self._heuristics.keys()
            if self.config.is_heuristic_enabled(algo)
        ]

    def is_supported(self, algorithm: str) -> bool:
        """Проверяет, поддерживается ли автоподбор для алгоритма."""
        return algorithm in self._heuristics and self.config.is_heuristic_enabled(
            algorithm
        )

    def get_all_algorithms(self) -> List[str]:
        """Возвращает список всех доступных алгоритмов."""
        return list(self._heuristics.keys())

    def suggest_algorithm_with_params(
        self,
        image: np.ndarray,
        user_goal: Optional[str] = None,
        request_image: Optional[np.ndarray] = None,
    ) -> Tuple["AlgorithmSuggestion", HeuristicResult]:
        """
        Объединённый запрос: выбор алгоритма И подбор параметров в одном LLM-вызове.

        Это оптимизированная версия, которая делает один запрос вместо двух
        (suggest_algorithm + suggest_params), что снижает latency и стоимость API.

        Args:
            image: Изображение в формате BGR (numpy array)
            user_goal: Опциональное текстовое описание цели пользователя

        Returns:
            Tuple[AlgorithmSuggestion, HeuristicResult]:
                - AlgorithmSuggestion с рекомендованным алгоритмом
                - HeuristicResult с параметрами для этого алгоритма
        """
        # Анализ изображения
        analysis = self.analyzer.analyze(image)

        # Для эвристического режима используем старый подход (два шага)
        if self.config.mode == TuningMode.HEURISTIC:
            algo_suggestion = self._suggest_algorithm_heuristic(analysis)
            # Для эвристик подбираем параметры отдельно
            params_result = self.suggest_params(
                image,
                algo_suggestion.algorithm,
                request_image=request_image,
            )
            return algo_suggestion, params_result

        # Для LLM режимов — объединённый запрос
        if not self.config.llm.enabled:
            from llm.core.adapters.cv import LLMProviderError

            raise LLMProviderError("LLM включен в режиме auto-tune, но отключен в конфигурации")

        # Получаем провайдер
        try:
            provider = self._get_llm_provider()
            if provider is None or not provider.is_available():
                from llm.core.adapters.cv import LLMProviderError

                raise LLMProviderError(
                    f"Провайдер LLM недоступен: provider={self.config.llm.provider}, "
                    f"model={self.config.llm.model}"
                )
        except Exception as e:
            logger.error(f"Failed to get LLM provider: {e}")
            raise

        # Выполняем объединённый запрос к LLM
        last_error = None
        llm_request_image = self._resolve_llm_request_image(image, request_image)
        for attempt in range(self.config.llm.retry_count + 1):
            try:
                algo_suggestion, params_result = (
                    provider.suggest_algorithm_with_params_sync(
                        llm_request_image,
                        analysis,
                        self.get_all_algorithms(),
                        user_goal,
                    )
                )
                params_result = self._normalize_result_params(
                    algo_suggestion.algorithm,
                    params_result,
                )
                logger.info(
                    f"LLM combined suggestion: algorithm={algo_suggestion.algorithm}, "
                    f"confidence={algo_suggestion.confidence:.2f}"
                )
                return algo_suggestion, params_result
            except Exception as e:
                last_error = e
                logger.warning(
                    f"LLM combined request attempt {attempt + 1} failed: {e}"
                )
                if attempt < self.config.llm.retry_count:
                    continue

        logger.error(f"All LLM combined attempts failed: {last_error}")

        from llm.core.adapters.cv import LLMProviderError

        raise LLMProviderError(f"LLM combined request failed: {last_error}")

    def suggest_algorithm(
        self,
        image: np.ndarray,
        user_goal: Optional[str] = None,
        request_image: Optional[np.ndarray] = None,
    ) -> "AlgorithmSuggestion":
        """
        Рекомендует оптимальный CV-алгоритм на основе анализа изображения.

        Args:
            image: Изображение в формате BGR (numpy array)
            user_goal: Опциональное текстовое описание цели пользователя

        Returns:
            AlgorithmSuggestion с рекомендованным алгоритмом и объяснением
        """
        # Анализ изображения
        analysis = self.analyzer.analyze(image)

        # Выбор метода в зависимости от режима
        if self.config.mode == TuningMode.HEURISTIC:
            return self._suggest_algorithm_heuristic(analysis)
        else:
            return self._suggest_algorithm_llm(
                image,
                analysis,
                user_goal,
                request_image=request_image,
            )

    def _suggest_algorithm_heuristic(
        self, analysis: ImageAnalysis
    ) -> "AlgorithmSuggestion":
        """
        Эвристический выбор алгоритма на основе характеристик изображения.

        Args:
            analysis: Результат анализа изображения

        Returns:
            AlgorithmSuggestion с рекомендацией
        """
        # Простые эвристические правила
        suggestions = []

        # Высокая плотность краёв -> Edges или Contours
        if analysis.edge_density > 0.05:
            suggestions.append(
                ("Edges", 0.8, "Изображение содержит много краёв и границ")
            )
            suggestions.append(
                ("Contours", 0.7, "Подойдёт для выделения замкнутых контуров")
            )

        # Цветное изображение -> Color или Color-KMeans
        if analysis.is_colorful and analysis.saturation_mean > 100:
            suggestions.append(
                ("Color", 0.75, "Изображение цветное, можно фильтровать по цвету")
            )
            suggestions.append(
                ("Color-KMeans", 0.65, "Цветовая кластеризация для сегментации")
            )

        # Высокий контраст -> Edges, Connected-Components
        if analysis.is_high_contrast:
            suggestions.append(
                ("Edges", 0.7, "Высокий контраст хорош для детекции краёв")
            )
            suggestions.append(
                ("Connected-Components", 0.6, "Чёткие границы для связных компонент")
            )

        # Низкий контраст -> GrabCut, Watershed
        if not analysis.is_high_contrast and analysis.histogram_std < 40:
            suggestions.append(
                ("Seg-GrabCut", 0.65, "GrabCut лучше справится с низким контрастом")
            )
            suggestions.append(("Seg-Watershed", 0.55, "Водораздел для сегментации"))

        # Шумное изображение -> требует предобработки
        if analysis.is_noisy:
            # Уменьшаем уверенность для всех
            suggestions = [
                (a, c * 0.8, r + " (изображение шумное)") for a, c, r in suggestions
            ]

        # Если ничего не подошло -> базовый вариант
        if not suggestions:
            suggestions.append(("Contours", 0.5, "Универсальный метод для начала"))
            suggestions.append(("Edges", 0.45, "Альтернатива для анализа структуры"))

        # Сортируем по уверенности
        suggestions.sort(key=lambda x: -x[1])

        best = suggestions[0]
        alternatives = [
            {"algorithm": a, "confidence": c, "reasoning": r}
            for a, c, r in suggestions[1:4]
        ]

        return AlgorithmSuggestion(
            algorithm=best[0],
            confidence=best[1],
            reasoning=best[2],
            alternatives=alternatives,
        )

    def _suggest_algorithm_llm(
        self,
        image: np.ndarray,
        analysis: ImageAnalysis,
        user_goal: Optional[str] = None,
        request_image: Optional[np.ndarray] = None,
    ) -> "AlgorithmSuggestion":
        """
        Выбор алгоритма с помощью LLM.

        Args:
            image: Изображение в формате BGR
            analysis: Результат анализа изображения
            user_goal: Цель пользователя (опционально)

        Returns:
            AlgorithmSuggestion с рекомендацией от LLM
        """
        if not self.config.llm.enabled:
            from llm.core.adapters.cv import LLMProviderError

            raise LLMProviderError(
                f"LLM отключён в настройках "
                f"(провайдер={self.config.llm.provider}, модель={self.config.llm.model})"
            )

        # Получаем провайдер
        try:
            provider = self._get_llm_provider()
            if provider is None or not provider.is_available():
                from llm.core.adapters.cv import LLMProviderError

                raise LLMProviderError(
                    f"Провайдер LLM недоступен "
                    f"(провайдер={self.config.llm.provider}, модель={self.config.llm.model})"
                )
        except Exception as e:
            logger.error(f"Failed to get LLM provider: {e}")
            raise

        # Выполняем запрос к LLM
        last_error = None
        llm_request_image = self._resolve_llm_request_image(image, request_image)
        for attempt in range(self.config.llm.retry_count + 1):
            try:
                result = provider.suggest_algorithm_sync(
                    llm_request_image,
                    analysis,
                    self.get_all_algorithms(),
                    user_goal,
                )
                logger.info(
                    f"LLM algorithm suggestion: {result.algorithm} (confidence={result.confidence:.2f})"
                )
                return result
            except Exception as e:
                last_error = e
                logger.warning(
                    f"LLM algorithm selection attempt {attempt + 1} failed: {e}"
                )
                if attempt < self.config.llm.retry_count:
                    continue

        logger.error(f"All LLM attempts for algorithm selection failed: {last_error}")

        from llm.core.adapters.cv import LLMProviderError

        raise LLMProviderError(f"LLM algorithm selection failed: {last_error}")

    def suggest_params(
        self,
        image: np.ndarray,
        algorithm: str,
        current_params: Optional[Dict[str, Any]] = None,
        request_image: Optional[np.ndarray] = None,
    ) -> HeuristicResult:
        """
        Предлагает параметры для алгоритма на основе анализа изображения.

        Args:
            image: Изображение в формате BGR (numpy array)
            algorithm: Название алгоритма
            current_params: Текущие параметры (опционально)

        Returns:
            HeuristicResult с рекомендуемыми параметрами
        """
        if not self.is_supported(algorithm):
            return HeuristicResult(
                params=current_params or {},
                confidence=0.0,
                explanation=f"Автоподбор не поддерживается для {algorithm}",
                warnings=[f"Алгоритм {algorithm} не имеет эвристик"],
            )

        # Анализ изображения
        analysis = self.analyzer.analyze(image)

        # Получаем эвристику
        heuristic = self._heuristics[algorithm]

        # Запускаем эвристику
        try:
            result = heuristic.analyze(image, analysis)
            logger.info(f"AutoTune for {algorithm}: confidence={result.confidence:.2f}")
        except Exception as e:
            logger.error(f"AutoTune error for {algorithm}: {e}")
            result = HeuristicResult(
                params=current_params or {},
                confidence=0.0,
                explanation=f"Ошибка эвристики: {e}",
                warnings=[str(e)],
            )
        result = self._normalize_result_params(algorithm, result)
        result = self._apply_heuristic_settings(algorithm, result)

        # Будущее: здесь можно добавить LLM корректировку
        if self.config.mode in (TuningMode.LLM_ASSISTED, TuningMode.LLM_ONLY):
            result = self._apply_llm_correction(
                image,
                algorithm,
                analysis,
                result,
                request_image=request_image,
            )

        return result

    def _apply_llm_correction(
        self,
        image: np.ndarray,
        algorithm: str,
        analysis: ImageAnalysis,
        heuristic_result: HeuristicResult,
        request_image: Optional[np.ndarray] = None,
    ) -> HeuristicResult:
        """
        Корректирует результат эвристики с помощью LLM.

        Args:
            image: Изображение в формате BGR
            algorithm: Название алгоритма
            analysis: Результат анализа изображения
            heuristic_result: Результат эвристики для улучшения

        Returns:
            HeuristicResult с параметрами от LLM
        """
        if not self.config.llm.enabled:
            from llm.core.adapters.cv import LLMProviderError

            raise LLMProviderError(
                f"LLM отключён для подбора параметров "
                f"(provider={self.config.llm.provider}, model={self.config.llm.model})"
            )

        # Проверяем кэш
        if self.config.llm.cache_results:
            from llm.core.adapters.cv import get_cache

            cache = get_cache()
            cache_context = self._build_llm_cache_context(algorithm, heuristic_result)
            llm_request_image = self._resolve_llm_request_image(image, request_image)
            cached = cache.get(llm_request_image, algorithm, cache_context)
            if cached is not None:
                logger.info(f"LLM cache hit for {algorithm}")
                return self._normalize_result_params(algorithm, cached)
        else:
            cache_context = None
            llm_request_image = self._resolve_llm_request_image(image, request_image)

        # Получаем провайдер
        try:
            provider = self._get_llm_provider()
            if provider is None or not provider.is_available():
                from llm.core.adapters.cv import LLMProviderError

                raise LLMProviderError(
                    f"Провайдер LLM недоступен при подборе параметров "
                    f"(провайдер={self.config.llm.provider}, модель={self.config.llm.model})"
                )
        except Exception as e:
            logger.error(f"Failed to get LLM provider: {e}")
            raise

        # Определяем нужно ли передавать эвристику
        heuristic_for_llm = (
            heuristic_result if self.config.mode == TuningMode.LLM_ASSISTED else None
        )

        # Выполняем запрос с retry
        last_error = None
        for attempt in range(self.config.llm.retry_count + 1):
            try:
                result = provider.suggest_params_sync(
                    llm_request_image,
                    algorithm,
                    analysis,
                    heuristic_for_llm,
                )
                result = self._normalize_result_params(algorithm, result)

                # Сохраняем в кэш
                if self.config.llm.cache_results:
                    cache.put(llm_request_image, algorithm, result, cache_context)

                logger.info(
                    f"LLM params success: provider={self.config.llm.provider}, "
                    f"model={self.config.llm.model}, "
                    f"algorithm={algorithm}, "
                    f"confidence={result.confidence:.2f}, "
                    f"attempt={attempt + 1}"
                )
                return result

            except Exception as e:
                last_error = e
                logger.warning(
                    f"LLM params attempt failed: provider={self.config.llm.provider}, "
                    f"model={self.config.llm.model}, "
                    f"algorithm={algorithm}, "
                    f"attempt={attempt + 1}, error={e}"
                )
                if attempt < self.config.llm.retry_count:
                    continue

        logger.error(
            f"LLM params failed after {self.config.llm.retry_count + 1} attempts: "
            f"provider={self.config.llm.provider}, "
            f"model={self.config.llm.model}, "
            f"algorithm={algorithm}, "
            f"error={last_error}"
        )

        from llm.core.adapters.cv import LLMProviderError

        raise LLMProviderError(
            f"LLM failed after {self.config.llm.retry_count + 1} attempts: {last_error}"
        )

    def _get_llm_provider(self):
        """
        Возвращает LLM провайдер на основе конфигурации.

        Returns:
            Экземпляр BaseLLMProvider или None
        """
        # Создаём ключ кэша на основе конфигурации
        config_key = (
            self.config.llm.provider,
            self.config.llm.model,
            self.config.llm.base_url,
            self.config.llm.temperature,
        )

        # Проверяем, не изменился ли конфиг
        if hasattr(self, "_llm_provider") and hasattr(self, "_llm_config_key"):
            if self._llm_config_key == config_key and self._llm_provider is not None:
                return self._llm_provider

        from llm.core.adapters.cv import create_cv_provider

        provider_name = self.config.llm.provider.lower()
        self._llm_provider = create_cv_provider(self.config.llm)

        # Сохраняем ключ для проверки изменений
        self._llm_config_key = config_key
        logger.debug(f"Created new LLM provider: {provider_name}")

        return self._llm_provider

    def reset_llm_provider(self):
        """
        Сбрасывает кэш LLM провайдера.

        Вызывайте этот метод после изменения настроек LLM,
        чтобы применить новую конфигурацию.
        """
        if hasattr(self, "_llm_provider"):
            self._llm_provider = None
        if hasattr(self, "_llm_config_key"):
            del self._llm_config_key
        logger.debug("LLM provider cache reset")
