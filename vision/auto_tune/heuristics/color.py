"""
Эвристика для алгоритма Color (HSV mask).

Автоподбор диапазонов HSV на основе:
- Доминантных цветов изображения
- Центральной области (предполагаемый объект интереса)
- Насыщенности и яркости
"""

import numpy as np
import cv2
from ..base import BaseHeuristic, HeuristicResult, ImageAnalysis


class ColorHeuristic(BaseHeuristic):
    """Эвристика для HSV color mask."""

    algorithm = "Color"
    description = "Автоподбор HSV диапазонов на основе доминантных цветов"

    def analyze(self, image: np.ndarray, analysis: ImageAnalysis) -> HeuristicResult:
        """Анализирует изображение и подбирает HSV диапазоны."""

        # Конвертируем в HSV
        hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
        h, w = image.shape[:2]

        # Метод 1: Анализ центральной области (25% по центру)
        center_margin = 0.25
        y1, y2 = int(h * center_margin), int(h * (1 - center_margin))
        x1, x2 = int(w * center_margin), int(w * (1 - center_margin))
        center_region = hsv[y1:y2, x1:x2]

        if center_region.size > 0:
            center_h = np.mean(center_region[:, :, 0])
            center_s = np.mean(center_region[:, :, 1])
            center_v = np.mean(center_region[:, :, 2])
        else:
            center_h = np.mean(hsv[:, :, 0])
            center_s = np.mean(hsv[:, :, 1])
            center_v = np.mean(hsv[:, :, 2])

        # Метод 2: Использовать доминантный цвет из анализа
        if analysis.dominant_colors:
            dominant = analysis.dominant_colors[0]
            dom_h, dom_s, dom_v = dominant
        else:
            dom_h, dom_s, dom_v = int(center_h), int(center_s), int(center_v)

        # Определяем ширину диапазона на основе цветового разнообразия
        if analysis.is_colorful:
            # Много цветов - узкий диапазон для точности
            h_margin = 15
            s_margin = 40
            v_margin = 40
            confidence = 0.75
            explanation = "Цветное изображение: узкие диапазоны HSV"
        else:
            # Мало цветов - более широкий диапазон
            h_margin = 25
            s_margin = 60
            v_margin = 60
            confidence = 0.7
            explanation = "Малоцветное изображение: широкие диапазоны"

        # Корректировка для тёмных изображений
        if analysis.is_low_light:
            v_margin = max(v_margin, 80)
            confidence *= 0.9
            explanation += "; низкая освещённость"

        # Вычисляем диапазоны
        # Hue в OpenCV [0-179], с учётом цикличности
        h_min = int(max(0, dom_h - h_margin))
        h_max = int(min(179, dom_h + h_margin))

        # Saturation и Value [0-255]
        s_min = int(max(0, dom_s - s_margin))
        s_max = int(min(255, dom_s + s_margin))
        v_min = int(max(0, dom_v - v_margin))
        v_max = int(min(255, dom_v + v_margin))

        # Для низконасыщенных (серых) объектов
        if dom_s < 50:
            s_min = 0
            s_max = 100
            h_min = 0
            h_max = 179  # Hue не важен для серого
            explanation = "Низкая насыщенность: широкий диапазон Hue"
            confidence = 0.65

        params = {
            "h_min": h_min,
            "h_max": h_max,
            "s_min": s_min,
            "s_max": s_max,
            "v_min": v_min,
            "v_max": v_max,
        }

        # Альтернативные варианты на основе других доминантных цветов
        alternatives = []
        for color in analysis.dominant_colors[1:3]:
            alt_h, alt_s, alt_v = color
            alternatives.append(
                {
                    "h_min": max(0, alt_h - h_margin),
                    "h_max": min(179, alt_h + h_margin),
                    "s_min": max(0, alt_s - s_margin),
                    "s_max": min(255, alt_s + s_margin),
                    "v_min": max(0, alt_v - v_margin),
                    "v_max": min(255, alt_v + v_margin),
                }
            )

        return HeuristicResult(
            params=params,
            confidence=confidence,
            explanation=explanation,
            alternatives=alternatives,
        )
