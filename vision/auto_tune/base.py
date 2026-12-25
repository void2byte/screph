"""
Base classes and interfaces for parameter auto-tuning.

Contains:
- ImageAnalysis: Image analysis result
- HeuristicResult: Result of a heuristic
- BaseHeuristic: Abstract class for heuristics
- AutoTuner: Main class for parameter tuning
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Dict, Any, Optional, List, Tuple, Callable
import numpy as np
import cv2
import logging

from .config import AutoTuneConfig, normalize_auto_tune_mode_config, get_config, TuningMode
from screph_process.messages import translate

logger = logging.getLogger(__name__)

ProgressCallback = Optional[Callable[[str], None]]
CancelRequested = Optional[Callable[[], bool]]


def _emit_progress(progress_callback: ProgressCallback, message: str) -> None:
    if progress_callback is None:
        return
    try:
        progress_callback(str(message or "").strip())
    except Exception:
        logger.debug("Auto-tune progress callback failed", exc_info=True)


def _raise_if_cancelled(cancel_requested: CancelRequested) -> None:
    if cancel_requested is None:
        return
    try:
        cancelled = bool(cancel_requested())
    except Exception:
        cancelled = False
    if cancelled:
        from llm.core.errors import LLMCancelledError

        raise LLMCancelledError("VLM auto-tune request cancelled")


@dataclass
class ImageAnalysis:
    """Image analysis result."""

    # Dimensions
    width: int = 0
    height: int = 0

    # Histogram
    histogram: Optional[np.ndarray] = None
    histogram_mean: float = 0.0
    histogram_std: float = 0.0
    histogram_median: float = 0.0

    # Color analysis
    dominant_colors: List[Tuple[int, int, int]] = field(default_factory=list)  # HSV
    color_variance: float = 0.0
    saturation_mean: float = 0.0
    brightness_mean: float = 0.0

    # Edge analysis
    edge_density: float = 0.0  # Ratio of edge pixels to the total number
    edge_strength_mean: float = 0.0

    # Texture analysis
    texture_uniformity: float = 0.0
    texture_contrast: float = 0.0

    # General characteristics
    is_high_contrast: bool = False
    is_low_light: bool = False
    is_colorful: bool = False
    is_noisy: bool = False

    def to_dict(self) -> Dict[str, Any]:
        """Serialization for passing to the LLM."""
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
    """Result of a heuristic."""

    # Recommended parameters
    params: Dict[str, Any] = field(default_factory=dict)

    # Confidence level (0.0 - 1.0)
    confidence: float = 0.5

    # Explanation (for the user and the LLM)
    explanation: str = ""

    # Alternative options
    alternatives: List[Dict[str, Any]] = field(default_factory=list)

    # Warnings
    warnings: List[str] = field(default_factory=list)

    def merge_with(
        self, other: "HeuristicResult", weight: float = 0.5
    ) -> "HeuristicResult":
        """Merge with another result."""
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
    """Result of an algorithm recommendation from the LLM."""

    # Recommended algorithm
    algorithm: str

    # Confidence level (0.0 - 1.0)
    confidence: float

    # Explanation of the choice (in Russian)
    reasoning: str

    # Alternative algorithms with their confidence
    alternatives: List[Dict[str, Any]] = field(default_factory=list)

    # Warnings related to the LLM operation
    warnings: List[str] = field(default_factory=list)


@dataclass
class PipelineStepSuggestion:
    """One step of a VLM draft of a linear pipeline."""

    type: str
    params: Dict[str, Any] = field(default_factory=dict)
    enabled: bool = True
    explanation: str = ""


@dataclass
class PipelineSuggestion:
    """Result of a VLM recommendation of the step chain of a linear pipeline."""

    steps: List[PipelineStepSuggestion] = field(default_factory=list)
    confidence: float = 0.0
    goal_summary: str = ""
    explanation: str = ""
    warnings: List[str] = field(default_factory=list)
    alternatives: List[Dict[str, Any]] = field(default_factory=list)
    raw_response: Dict[str, Any] = field(default_factory=dict)


class BaseHeuristic(ABC):
    """Base class for heuristics."""

    # Name of the algorithm the heuristic is for
    algorithm: str = ""

    # Heuristic description
    description: str = ""

    @abstractmethod
    def analyze(self, image: np.ndarray, analysis: ImageAnalysis) -> HeuristicResult:
        """
        Analyzes the image and returns recommended parameters.

        Args:
            image: Image in BGR format
            analysis: Preliminary image analysis

        Returns:
            HeuristicResult with recommended parameters
        """
        pass

    def validate_params(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """Validation and correction of parameters."""
        return params


class ImageAnalyzer:
    """Image analyzer."""

    def __init__(
        self,
        config: Optional[AutoTuneConfig] = None,
        *,
        settings_manager=None,
    ):
        self.settings_manager = settings_manager
        self.config = config or get_config(settings_manager)

    def analyze(self, image: np.ndarray) -> ImageAnalysis:
        """Full image analysis."""
        result = ImageAnalysis()

        # Dimensions
        h, w = image.shape[:2]
        result.width = w
        result.height = h

        # Resize to speed up the analysis
        max_size = self.config.max_analysis_size
        if max(h, w) > max_size:
            scale = max_size / max(h, w)
            image = cv2.resize(image, None, fx=scale, fy=scale)

        # Conversion to different color spaces
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)

        # Histogram analysis
        if self.config.analyze_histogram:
            result.histogram = cv2.calcHist(
                [gray], [0], None, [256], [0, 256]
            ).flatten()
            result.histogram_mean = float(np.mean(gray))
            result.histogram_std = float(np.std(gray))
            result.histogram_median = float(np.median(gray))

            # Characteristics based on the histogram
            result.is_high_contrast = result.histogram_std > 60
            result.is_low_light = result.histogram_mean < 70

        # Color analysis
        if self.config.analyze_colors:
            result.saturation_mean = float(np.mean(hsv[:, :, 1]))
            result.brightness_mean = float(np.mean(hsv[:, :, 2]))
            result.is_colorful = result.saturation_mean > 80

            # Dominant colors via K-means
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

        # Edge analysis
        if self.config.analyze_edges:
            edges = cv2.Canny(gray, 50, 150)
            total_pixels = edges.size
            edge_pixels = np.count_nonzero(edges)
            result.edge_density = edge_pixels / total_pixels

            # Edge strength via Sobel
            sobelx = cv2.Sobel(gray, cv2.CV_64F, 1, 0, ksize=3)
            sobely = cv2.Sobel(gray, cv2.CV_64F, 0, 1, ksize=3)
            magnitude = np.sqrt(sobelx**2 + sobely**2)
            result.edge_strength_mean = float(np.mean(magnitude))

        # Noise analysis (Laplacian variance)
        laplacian = cv2.Laplacian(gray, cv2.CV_64F)
        noise_var = laplacian.var()
        result.is_noisy = noise_var > 500

        return result


class AutoTuner:
    """Main class for parameter auto-tuning."""

    def __init__(
        self,
        config: Optional[AutoTuneConfig] = None,
        *,
        settings_manager=None,
        provider=None,
    ):
        self.settings_manager = settings_manager
        self._bound_provider = provider
        self.config = normalize_auto_tune_mode_config(config or get_config(settings_manager))
        self.analyzer = ImageAnalyzer(self.config, settings_manager=settings_manager)
        self._heuristics: Dict[str, BaseHeuristic] = {}
        self._load_heuristics()

    def _load_heuristics(self):
        """Loads all available heuristics."""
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
        from screen_selector.cv.methods.core.param_normalization import (
            normalize_external_cv_params,
        )

        return normalize_external_cv_params(algorithm, raw)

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
                translate(
                    "VisionMessages",
                    "Уверенность эвристики ниже порога ({confidence:.2f} < {threshold:.2f})",
                ).format(confidence=confidence, threshold=threshold)
            )

        return HeuristicResult(
            params=params,
            confidence=confidence,
            explanation=result.explanation,
            alternatives=list(result.alternatives or ()),
            warnings=warnings,
        )

    def _resolve_llm_request_image(
        self,
        image: np.ndarray,
        request_image: Optional[np.ndarray] = None,
    ) -> np.ndarray:
        if isinstance(request_image, np.ndarray) and request_image.size:
            return request_image
        return image

    def get_supported_algorithms(self) -> List[str]:
        """Returns the list of algorithms that support auto-tuning."""
        return [
            algo
            for algo in self._heuristics.keys()
            if self.config.is_heuristic_enabled(algo)
        ]

    def is_supported(self, algorithm: str) -> bool:
        """Checks whether auto-tuning is supported for the algorithm."""
        return algorithm in self._heuristics and self.config.is_heuristic_enabled(
            algorithm
        )

    def get_all_algorithms(self) -> List[str]:
        """Returns the list of all available algorithms."""
        return list(self._heuristics.keys())

    def suggest_algorithm_with_params(
        self,
        image: np.ndarray,
        user_goal: Optional[str] = None,
        request_image: Optional[np.ndarray] = None,
        progress_callback: ProgressCallback = None,
        cancel_requested: CancelRequested = None,
    ) -> Tuple["AlgorithmSuggestion", HeuristicResult]:
        """
        Combined request: algorithm selection AND parameter tuning in one LLM call.

        This is an optimized version that makes one request instead of two
        (suggest_algorithm + suggest_params), which reduces latency and API cost.

        Args:
            image: Image in BGR format (numpy array)
            user_goal: Optional text description of the user's goal

        Returns:
            Tuple[AlgorithmSuggestion, HeuristicResult]:
                - AlgorithmSuggestion with the recommended algorithm
                - HeuristicResult with parameters for this algorithm
        """
        _raise_if_cancelled(cancel_requested)
        _emit_progress(progress_callback, translate(
            "VisionMessages",
            "Анализируем изображение перед VLM-запросом.",
        ))
        analysis = self.analyzer.analyze(image)
        _emit_progress(
            progress_callback,
            translate(
                "VisionMessages",
                "Анализ готов: {width}x{height}, edge_density={edge_density:.4f}.",
            ).format(
                width=analysis.width,
                height=analysis.height,
                edge_density=analysis.edge_density,
            ),
        )

        if self.config.mode == TuningMode.HEURISTIC:
            _emit_progress(
                progress_callback,
                translate(
                    "VisionMessages",
                    "Выбран эвристический режим: VLM-запрос не выполняется.",
                ),
            )
            algo_suggestion = self._suggest_algorithm_heuristic(analysis)
            algo_suggestion.warnings.append(
                translate("VisionMessages", "Эвристический auto-tune реализован частично.")
            )
            params_result = self.suggest_params(
                image,
                algo_suggestion.algorithm,
                request_image=request_image,
                progress_callback=progress_callback,
                cancel_requested=cancel_requested,
            )
            return algo_suggestion, params_result

        if not self.config.llm.enabled:
            from llm.core.adapters.cv import LLMProviderError

            raise LLMProviderError(translate(
                "VisionMessages",
                "VLM auto-tune включён, но LLM отключён в конфигурации",
            ))

        # Get the provider
        _emit_progress(progress_callback, translate(
            "VisionMessages",
            "Проверяем доступность CV-профиля LLM.",
        ))
        try:
            provider = self._get_llm_provider()
            if provider is None or not provider.is_available():
                from llm.core.adapters.cv import LLMProviderError

                raise LLMProviderError(translate(
                    "VisionMessages",
                    "Профиль LLM для роли CV недоступен",
                ))
        except Exception as e:
            logger.error(f"Failed to get LLM provider: {e}")
            raise

        # Run a combined LLM request
        last_error = None
        llm_request_image = self._resolve_llm_request_image(image, request_image)
        attempts_total = self.config.llm.retry_count + 1
        for attempt in range(attempts_total):
            try:
                _raise_if_cancelled(cancel_requested)
                _emit_progress(
                    progress_callback,
                    translate(
                        "VisionMessages",
                        "Отправляем VLM-запрос выбора метода и параметров "
                        "({value}/{attempts_total}).",
                    ).format(value=attempt + 1, attempts_total=attempts_total),
                )
                algo_suggestion, params_result = (
                    provider.suggest_algorithm_with_params_sync(
                        llm_request_image,
                        analysis,
                        self.get_all_algorithms(),
                        user_goal,
                        progress_callback=progress_callback,
                        cancel_requested=cancel_requested,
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
                _emit_progress(
                    progress_callback,
                    translate(
                        "VisionMessages",
                        "VLM выбрал {algorithm} с уверенностью {confidence:.2f}.",
                    ).format(
                        algorithm=algo_suggestion.algorithm,
                        confidence=algo_suggestion.confidence,
                    ),
                )
                return algo_suggestion, params_result
            except Exception as e:
                from llm.core.errors import LLMCancelledError
                if isinstance(e, LLMCancelledError):
                    raise
                last_error = e
                _emit_progress(
                    progress_callback,
                    translate(
                        "VisionMessages",
                        "VLM-запрос выбора метода и параметров завершился ошибкой: {e}",
                    ).format(e=e),
                )
                logger.warning(
                    f"LLM combined request attempt {attempt + 1} failed: {e}"
                )
                if attempt < self.config.llm.retry_count:
                    continue

        logger.error(f"All LLM combined attempts failed: {last_error}")

        from llm.core.adapters.cv import LLMProviderError

        raise LLMProviderError(f"LLM combined request failed: {last_error}")

    def suggest_pipeline(
        self,
        image: np.ndarray,
        *,
        catalog: Dict[str, Any],
        current_spec: Optional[Dict[str, Any]] = None,
        runtime_summary: Optional[Dict[str, Any]] = None,
        user_goal: Optional[str] = None,
        request_image: Optional[np.ndarray] = None,
        progress_callback: ProgressCallback = None,
        cancel_requested: CancelRequested = None,
    ) -> "PipelineSuggestion":
        """
        Recommends a complete linear CV pipeline through an LLM/VLM.

        Unlike suggest_algorithm_with_params(), this method returns
        a sequence of pipeline step_type + params. Validation against the
        active registry is performed higher up, in screen_selector.cv.pipeline.
        """
        _raise_if_cancelled(cancel_requested)
        _emit_progress(progress_callback, translate(
            "VisionMessages",
            "Анализируем изображение для VLM-сборки пайплайна.",
        ))
        analysis = self.analyzer.analyze(image)
        _emit_progress(
            progress_callback,
            translate(
                "VisionMessages",
                "Анализ готов: {width}x{height}, edge_density={edge_density:.4f}.",
            ).format(
                width=analysis.width,
                height=analysis.height,
                edge_density=analysis.edge_density,
            ),
        )

        if self.config.mode == TuningMode.HEURISTIC:
            from llm.core.adapters.cv import LLMProviderError

            raise LLMProviderError(
                translate(
                    "VisionMessages",
                    "Сборка линейного пайплайна доступна только в VLM auto-tune режиме",
                )
            )

        if not self.config.llm.enabled:
            from llm.core.adapters.cv import LLMProviderError

            raise LLMProviderError(translate(
                "VisionMessages",
                "VLM auto-tune включён, но LLM отключён в конфигурации",
            ))

        _emit_progress(progress_callback, translate(
            "VisionMessages",
            "Проверяем доступность CV-профиля LLM.",
        ))
        try:
            provider = self._get_llm_provider()
            if provider is None or not provider.is_available():
                from llm.core.adapters.cv import LLMProviderError

                raise LLMProviderError(translate(
                    "VisionMessages",
                    "Профиль LLM для роли CV недоступен",
                ))
        except Exception as e:
            logger.error(f"Failed to get LLM provider for pipeline suggestion: {e}")
            raise

        last_error = None
        llm_request_image = self._resolve_llm_request_image(image, request_image)
        attempts_total = self.config.llm.retry_count + 1
        for attempt in range(attempts_total):
            try:
                _raise_if_cancelled(cancel_requested)
                _emit_progress(
                    progress_callback,
                    translate(
                        "VisionMessages",
                        "Отправляем VLM-запрос черновика пайплайна "
                        "({value}/{attempts_total}).",
                    ).format(value=attempt + 1, attempts_total=attempts_total),
                )
                result = provider.suggest_pipeline_sync(
                    llm_request_image,
                    analysis,
                    catalog,
                    current_spec=current_spec,
                    runtime_summary=runtime_summary,
                    user_goal=user_goal,
                    progress_callback=progress_callback,
                    cancel_requested=cancel_requested,
                )
                logger.info(
                    "LLM pipeline suggestion: steps=%s confidence=%.2f",
                    len(getattr(result, "steps", []) or []),
                    float(getattr(result, "confidence", 0.0) or 0.0),
                )
                _emit_progress(
                    progress_callback,
                    translate(
                        "VisionMessages",
                        "VLM вернул черновик пайплайна: шагов={}, confidence={:.2f}.",
                    ).format(
                        len(getattr(result, "steps", []) or []),
                        float(getattr(result, "confidence", 0.0) or 0.0),
                    ),
                )
                return result
            except Exception as e:
                from llm.core.errors import LLMCancelledError
                if isinstance(e, LLMCancelledError):
                    raise
                last_error = e
                _emit_progress(
                    progress_callback,
                    translate(
                        "VisionMessages",
                        "VLM-запрос черновика пайплайна завершился ошибкой: {e}",
                    ).format(e=e),
                )
                logger.warning(
                    f"LLM pipeline request attempt {attempt + 1} failed: {e}"
                )
                if attempt < self.config.llm.retry_count:
                    continue

        logger.error(f"All LLM pipeline attempts failed: {last_error}")

        from llm.core.adapters.cv import LLMProviderError

        raise LLMProviderError(f"LLM pipeline request failed: {last_error}")

    def suggest_algorithm(
        self,
        image: np.ndarray,
        user_goal: Optional[str] = None,
        request_image: Optional[np.ndarray] = None,
        progress_callback: ProgressCallback = None,
        cancel_requested: CancelRequested = None,
    ) -> "AlgorithmSuggestion":
        """
        Recommends the optimal CV algorithm based on image analysis.

        Args:
            image: Image in BGR format (numpy array)
            user_goal: Optional text description of the user's goal

        Returns:
            AlgorithmSuggestion with the recommended algorithm and an explanation
        """
        _raise_if_cancelled(cancel_requested)
        _emit_progress(progress_callback, translate(
            "VisionMessages",
            "Анализируем изображение для выбора метода.",
        ))
        analysis = self.analyzer.analyze(image)

        if self.config.mode == TuningMode.HEURISTIC:
            result = self._suggest_algorithm_heuristic(analysis)
            result.warnings.append(translate(
                "VisionMessages",
                "Эвристический auto-tune реализован частично.",
            ))
            return result

        return self._suggest_algorithm_llm(
            image,
            analysis,
            user_goal,
            request_image=request_image,
            progress_callback=progress_callback,
            cancel_requested=cancel_requested,
        )

    def _suggest_algorithm_heuristic(
        self, analysis: ImageAnalysis
    ) -> "AlgorithmSuggestion":
        """
        Heuristic algorithm selection based on image characteristics.

        Args:
            analysis: Image analysis result

        Returns:
            AlgorithmSuggestion with a recommendation
        """
        # Simple heuristic rules
        suggestions = []

        # High edge density -> Edges or Contours
        if analysis.edge_density > 0.05:
            suggestions.append(
                ("Edges", 0.8, translate(
                    "VisionMessages",
                    "Изображение содержит много краёв и границ",
                ))
            )
            suggestions.append(
                ("Contours", 0.7, translate(
                    "VisionMessages",
                    "Подойдёт для выделения замкнутых контуров",
                ))
            )

        # Color image -> Color or Color-KMeans
        if analysis.is_colorful and analysis.saturation_mean > 100:
            suggestions.append(
                ("Color", 0.75, translate(
                    "VisionMessages",
                    "Изображение цветное, можно фильтровать по цвету",
                ))
            )
            suggestions.append(
                ("Color-KMeans", 0.65, translate(
                    "VisionMessages",
                    "Цветовая кластеризация для сегментации",
                ))
            )

        # High contrast -> Edges, Connected-Components
        if analysis.is_high_contrast:
            suggestions.append(
                ("Edges", 0.7, translate(
                    "VisionMessages",
                    "Высокий контраст хорош для детекции краёв",
                ))
            )
            suggestions.append(
                ("Connected-Components", 0.6, translate(
                    "VisionMessages",
                    "Чёткие границы для связных компонент",
                ))
            )

        # Low contrast -> GrabCut, Watershed
        if not analysis.is_high_contrast and analysis.histogram_std < 40:
            suggestions.append(
                ("Seg-GrabCut", 0.65, translate(
                    "VisionMessages",
                    "GrabCut лучше справится с низким контрастом",
                ))
            )
            suggestions.append(("Seg-Watershed", 0.55, translate(
                "VisionMessages",
                "Водораздел для сегментации",
            )))

        # Noisy image -> requires preprocessing
        if analysis.is_noisy:
            # Reduce confidence for all
            suggestions = [
                (a, c * 0.8, r + translate("VisionMessages", " (изображение шумное)")) for a, c, r in suggestions
            ]

        # If nothing fits -> basic option
        if not suggestions:
            suggestions.append(("Contours", 0.5, translate(
                "VisionMessages",
                "Универсальный метод для начала",
            )))
            suggestions.append(("Edges", 0.45, translate(
                "VisionMessages",
                "Альтернатива для анализа структуры",
            )))

        # Sort by confidence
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
        progress_callback: ProgressCallback = None,
        cancel_requested: CancelRequested = None,
    ) -> "AlgorithmSuggestion":
        """
        Algorithm selection with the help of an LLM.

        Args:
            image: Image in BGR format
            analysis: Image analysis result
            user_goal: User's goal (optional)

        Returns:
            AlgorithmSuggestion with the LLM recommendation
        """
        if not self.config.llm.enabled:
            from llm.core.adapters.cv import LLMProviderError

            raise LLMProviderError(
                translate("VisionMessages", "LLM отключён в настройках (роль=cv)")
            )

        _emit_progress(progress_callback, translate(
            "VisionMessages",
            "Проверяем доступность CV-профиля LLM.",
        ))
        try:
            provider = self._get_llm_provider()
            if provider is None or not provider.is_available():
                from llm.core.adapters.cv import LLMProviderError

                raise LLMProviderError(translate(
                    "VisionMessages",
                    "Профиль LLM для роли CV недоступен",
                ))
        except Exception as e:
            logger.error(f"Failed to get LLM provider: {e}")
            raise

        # Run the LLM request
        last_error = None
        llm_request_image = self._resolve_llm_request_image(image, request_image)
        attempts_total = self.config.llm.retry_count + 1
        for attempt in range(attempts_total):
            try:
                _raise_if_cancelled(cancel_requested)
                _emit_progress(
                    progress_callback,
                    translate(
                        "VisionMessages",
                        "Отправляем VLM-запрос выбора метода ({value}/{attempts_total}).",
                    ).format(value=attempt + 1, attempts_total=attempts_total),
                )
                result = provider.suggest_algorithm_sync(
                    llm_request_image,
                    analysis,
                    self.get_all_algorithms(),
                    user_goal,
                    progress_callback=progress_callback,
                    cancel_requested=cancel_requested,
                )
                logger.info(
                    f"LLM algorithm suggestion: {result.algorithm} (confidence={result.confidence:.2f})"
                )
                _emit_progress(
                    progress_callback,
                    translate(
                        "VisionMessages",
                        "VLM выбрал метод {algorithm} с уверенностью {confidence:.2f}.",
                    ).format(algorithm=result.algorithm, confidence=result.confidence),
                )
                return result
            except Exception as e:
                from llm.core.errors import LLMCancelledError
                if isinstance(e, LLMCancelledError):
                    raise
                last_error = e
                _emit_progress(
                    progress_callback,
                    translate(
                        "VisionMessages",
                        "VLM-запрос выбора метода завершился ошибкой: {e}",
                    ).format(e=e),
                )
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
        user_goal: Optional[str] = None,
        progress_callback: ProgressCallback = None,
        cancel_requested: CancelRequested = None,
    ) -> HeuristicResult:
        """
        Suggests parameters for an algorithm based on image analysis.

        Args:
            image: Image in BGR format (numpy array)
            algorithm: Algorithm name
            current_params: Current parameters (optional)
            user_goal: Additional user goal for the LLM path

        Returns:
            HeuristicResult with recommended parameters
        """
        if not self.is_supported(algorithm):
            if self.config.mode == TuningMode.HEURISTIC:
                return HeuristicResult(
                    params=current_params or {},
                    confidence=0.0,
                    explanation=translate(
                        "VisionMessages",
                        "Эвристический auto-tune не поддерживает метод {algorithm}",
                    ).format(algorithm=algorithm),
                    warnings=[
                        translate("VisionMessages", "Эвристический auto-tune реализован частично."),
                        translate(
                            "VisionMessages",
                            "Метод {algorithm} не имеет эвристики",
                        ).format(algorithm=algorithm),
                    ],
                )

            from llm.core.adapters.cv import LLMProviderError

            raise LLMProviderError(
                translate(
                    "VisionMessages",
                    "VLM auto-tune не поддерживает метод {algorithm}",
                ).format(algorithm=algorithm)
            )

        _raise_if_cancelled(cancel_requested)
        _emit_progress(
            progress_callback,
            translate(
                "VisionMessages",
                "Анализируем изображение для подбора параметров {algorithm}.",
            ).format(algorithm=algorithm),
        )
        analysis = self.analyzer.analyze(image)

        if self.config.mode == TuningMode.HEURISTIC:
            heuristic = self._heuristics[algorithm]
            try:
                result = heuristic.analyze(image, analysis)
                logger.info(
                    f"Heuristic auto-tune for {algorithm}: confidence={result.confidence:.2f}"
                )
            except Exception as e:
                logger.exception("Heuristic auto-tune error for %s", algorithm)
                result = HeuristicResult(
                    params=current_params or {},
                    confidence=0.0,
                    explanation=translate("VisionMessages", "Ошибка эвристики: {e}").format(e=e),
                    warnings=[str(e)],
                )
            result = self._normalize_result_params(algorithm, result)
            result = self._apply_heuristic_settings(algorithm, result)
            result.warnings.insert(0, translate(
                "VisionMessages",
                "Эвристический auto-tune реализован частично.",
            ))
            return result

        return self._apply_llm_correction(
            image,
            algorithm,
            analysis,
            None,
            request_image=request_image,
            user_goal=user_goal,
            progress_callback=progress_callback,
            cancel_requested=cancel_requested,
        )

    def _apply_llm_correction(
        self,
        image: np.ndarray,
        algorithm: str,
        analysis: ImageAnalysis,
        heuristic_result: Optional[HeuristicResult],
        request_image: Optional[np.ndarray] = None,
        user_goal: Optional[str] = None,
        progress_callback: ProgressCallback = None,
        cancel_requested: CancelRequested = None,
    ) -> HeuristicResult:
        """
        Requests parameters from a VLM without a local heuristic fallback.

        Args:
            image: Image in BGR format
            algorithm: Algorithm name
            analysis: Image analysis result
            heuristic_result: Reserved for a future combined mode

        Returns:
            HeuristicResult with parameters from the LLM
        """
        if not self.config.llm.enabled:
            from llm.core.adapters.cv import LLMProviderError

            raise LLMProviderError(
                translate("VisionMessages", "LLM отключён для подбора параметров (роль=cv)")
            )

        llm_request_image = self._resolve_llm_request_image(image, request_image)

        # Get the provider
        _emit_progress(progress_callback, translate(
            "VisionMessages",
            "Проверяем доступность CV-профиля LLM.",
        ))
        try:
            provider = self._get_llm_provider()
            if provider is None or not provider.is_available():
                from llm.core.adapters.cv import LLMProviderError

                raise LLMProviderError(translate(
                    "VisionMessages",
                    "Профиль LLM для роли CV недоступен при подборе параметров",
                ))
        except Exception as e:
            logger.error(f"Failed to get LLM provider: {e}")
            raise

        # Run the request with retry
        last_error = None
        attempts_total = self.config.llm.retry_count + 1
        for attempt in range(attempts_total):
            try:
                _raise_if_cancelled(cancel_requested)
                _emit_progress(
                    progress_callback,
                    translate(
                        "VisionMessages",
                        "Отправляем VLM-запрос параметров {algorithm} "
                        "({value}/{attempts_total}).",
                    ).format(algorithm=algorithm, value=attempt + 1, attempts_total=attempts_total),
                )
                result = provider.suggest_params_sync(
                    llm_request_image,
                    algorithm,
                    analysis,
                    None,
                    user_goal,
                    progress_callback=progress_callback,
                    cancel_requested=cancel_requested,
                )
                result = self._normalize_result_params(algorithm, result)

                logger.info(
                    "LLM params success: feature=cv, "
                    f"algorithm={algorithm}, "
                    f"confidence={result.confidence:.2f}, "
                    f"attempt={attempt + 1}"
                )
                _emit_progress(
                    progress_callback,
                    translate(
                        "VisionMessages",
                        "VLM подобрал параметры {algorithm}; confidence={confidence:.2f}.",
                    ).format(algorithm=algorithm, confidence=result.confidence),
                )
                return result

            except Exception as e:
                from llm.core.errors import LLMCancelledError
                if isinstance(e, LLMCancelledError):
                    raise
                last_error = e
                _emit_progress(
                    progress_callback,
                    translate(
                        "VisionMessages",
                        "VLM-запрос параметров {algorithm} завершился ошибкой: {e}",
                    ).format(algorithm=algorithm, e=e),
                )
                logger.warning(
                    "LLM params attempt failed: feature=cv, "
                    f"algorithm={algorithm}, "
                    f"attempt={attempt + 1}, error={e}"
                )
                if attempt < self.config.llm.retry_count:
                    continue

        logger.error(
            f"LLM params failed after {self.config.llm.retry_count + 1} attempts: "
            "feature=cv, "
            f"algorithm={algorithm}, "
            f"error={last_error}"
        )

        from llm.core.adapters.cv import LLMProviderError

        raise LLMProviderError(
            f"LLM failed after {self.config.llm.retry_count + 1} attempts: {last_error}"
        )

    def _get_llm_provider(self):
        """
        Returns an LLM client based on the profile configuration.

        Returns:
            CVLiteLLMClient instance or None
        """
        if self._bound_provider is not None:
            return self._bound_provider
        # Create a cache key based on the configuration
        config_key = (
            "cv",
            bool(getattr(self.config.llm, "use_global_generation_params", False)),
            self.config.llm.temperature,
            self.config.llm.max_tokens,
        )

        # Check whether the config has changed
        if hasattr(self, "_llm_provider") and hasattr(self, "_llm_config_key"):
            if self._llm_config_key == config_key and self._llm_provider is not None:
                return self._llm_provider

        from llm.core.adapters.cv import create_cv_client

        self._llm_provider = create_cv_client(
            self.config.llm,
            settings_manager=getattr(self, "settings_manager", None),
        )

        # Save the key to check for changes
        self._llm_config_key = config_key
        logger.debug("Created new LiteLLM CV client")

        return self._llm_provider

    def reset_llm_provider(self):
        """
        Resets the LLM provider cache.

        Call this method after changing the LLM settings
        to apply the new configuration.
        """
        if hasattr(self, "_llm_provider"):
            self._llm_provider = None
        if hasattr(self, "_llm_config_key"):
            del self._llm_config_key
        logger.debug("LLM provider cache reset")
