"""A prepared training algorithm over real CV masks; this is not AI generation."""
from __future__ import annotations
import cv2
import numpy as np


def locate(template: np.ndarray, search: np.ndarray, offset, threshold: float = 0.88) -> list[dict]:
    template, search = np.asarray(template), np.asarray(search)
    if (template.ndim != 2 or search.ndim != 2 or template.dtype != np.uint8
            or search.dtype != np.uint8 or min(template.shape) < 2
            or any(a > b for a, b in zip(template.shape, search.shape))):
        raise ValueError('Поиск требует совместимых двухмерных uint8-масок')
    if not np.count_nonzero(template) or float(template.std()) < 1.0:
        raise ValueError('Эталон не содержит достаточных границ')
    if len(offset) != 2 or not np.all(np.isfinite(offset)) or not 0 < threshold <= 1:
        raise ValueError('Некорректные offset или порог')
    scores = cv2.matchTemplate(search, template, cv2.TM_CCOEFF_NORMED)
    if not np.all(np.isfinite(scores)):
        raise ValueError('Корреляция вернула нечисловой результат')
    _, maximum, _, point = cv2.minMaxLoc(scores)
    if maximum < threshold:
        return []
    return [{'bbox': [round(point[0] + offset[0]), round(point[1] + offset[1]),
                      int(template.shape[1]), int(template.shape[0])],
             'score': float(maximum)}]
