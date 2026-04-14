"""
Хьюристика для детекции текста на изображениях.

Определяет когда изображение содержит текст и OCR будет эффективен.
"""

import logging
import numpy as np
import cv2

from ..base import BaseHeuristic, HeuristicResult, ImageAnalysis

logger = logging.getLogger(__name__)


class TextDetectionHeuristic(BaseHeuristic):
    """
    Хьюристика для предложения OCR режима.

    Определяет текст по:
    - Высокой локальной контрастности (текст vs фон)
    - Горизонтальным/вертикальным линейным структурам
    - Характерным соотношениям сторон (текстовые блоки)
    """

    algorithm = "Text / OCR"
    description = "Эвристика наличия текста для OCR"

    def analyze(self, image: np.ndarray, analysis: ImageAnalysis) -> HeuristicResult:
        """
        Анализирует изображение на наличие текстовых паттернов.

        Args:
            image: Изображение в формате BGR
            analysis: Результаты анализа изображения

        Returns:
            HeuristicResult с рекомендацией использовать OCR
        """
        try:
            gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)

            # Критерии для текста
            text_indicators = {
                "high_contrast": max(
                    self._check_high_contrast(gray),
                    1.0 if analysis.is_high_contrast else 0.0,
                ),
                "edge_density": max(
                    self._check_edge_density(gray), float(analysis.edge_density)
                ),
                "text_like_regions": self._check_text_regions(gray),
            }

            # Вычисляем итоговую уверенность
            confidence = self._calculate_confidence(text_indicators)

            return HeuristicResult(
                params={"language": "auto"} if confidence > 0.4 else {},
                confidence=float(confidence),
                explanation=(
                    f"Text indicators: {text_indicators}"
                    if confidence > 0.4
                    else "No strong text indicators found"
                ),
            )

        except Exception as e:
            logger.error(f"Error in TextDetectionHeuristic: {e}")
            return HeuristicResult(
                params={},
                confidence=0.0,
                explanation=f"Ошибка эвристики: {e}",
                warnings=[str(e)],
            )

    def _check_high_contrast(self, gray: np.ndarray) -> float:
        """Проверяет высокую локальную контрастность (характерно для текста)."""
        try:
            # Локальная стандартная девиация
            kernel_size = 15
            kernel = np.ones((kernel_size, kernel_size), np.float32) / (kernel_size**2)

            mean = cv2.filter2D(gray.astype(np.float32), -1, kernel)
            sqr_mean = cv2.filter2D((gray.astype(np.float32) ** 2), -1, kernel)
            std_dev = np.sqrt(np.maximum(sqr_mean - mean**2, 0))

            # Текст обычно имеет районы с очень высокой локальной дисперсией
            high_variance_ratio = float(np.mean(std_dev > 40))

            return min(high_variance_ratio * 5, 1.0)  # Нормализуем к [0, 1]

        except Exception:
            return 0.0

    def _check_edge_density(self, gray: np.ndarray) -> float:
        """Проверяет плотность границ (текст создает много мелких границ)."""
        try:
            edges = cv2.Canny(gray, 50, 150)
            edge_ratio = float(np.sum(edges > 0) / gray.size)

            # Текст обычно имеет 5-20% пикселей как границы
            if 0.05 < edge_ratio < 0.20:
                return 0.8
            elif 0.02 < edge_ratio < 0.30:
                return 0.5
            else:
                return 0.2

        except Exception:
            return 0.0

    def _check_text_regions(self, gray: np.ndarray) -> float:
        """Проверяет наличие регионов с формой текстовых блоков."""
        try:
            # Адаптивная бинаризация (хорошо работает для текста)
            thresh = cv2.adaptiveThreshold(
                gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 11, 2
            )

            # Находим связные компоненты
            contours, _ = cv2.findContours(
                thresh, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
            )

            if not contours:
                return 0.0

            text_like_count = 0
            total_count = len(contours)

            for contour in contours:
                x, y, w, h = cv2.boundingRect(contour)

                # Фильтр очень маленьких или очень больших регионов
                if w < 3 or h < 3 or w > gray.shape[1] * 0.8 or h > gray.shape[0] * 0.8:
                    continue

                aspect_ratio = w / h if h > 0 else 0

                # Текстовые символы обычно имеют aspect ratio от 0.2 до 5.0
                if 0.2 < aspect_ratio < 5.0:
                    text_like_count += 1

            if total_count == 0:
                return 0.0

            text_ratio = text_like_count / total_count
            return min(text_ratio * 1.5, 1.0)

        except Exception:
            return 0.0

    def _calculate_confidence(self, indicators: dict) -> float:
        """Вычисляет итоговую уверенность на основе индикаторов."""
        # Взвешенная сумма
        weights = {
            "high_contrast": 0.3,
            "edge_density": 0.3,
            "text_like_regions": 0.4,
        }

        confidence = sum(indicators.get(k, 0) * weights[k] for k in weights)
        return min(max(confidence, 0.0), 1.0)
