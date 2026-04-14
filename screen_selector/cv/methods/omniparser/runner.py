"""
Runner для метода OmniParser.

Выполняет детекцию UI элементов и преобразует результаты
в формат, совместимый с CV Panel.
"""

import logging
from typing import Dict, List, Tuple, Optional, Any

import numpy as np

logger = logging.getLogger(__name__)


def run_omniparser_method(
    roi_img: np.ndarray,
    params: Dict[str, Any],
    panel=None,
) -> Tuple[List[np.ndarray], Optional[np.ndarray], Dict[str, Any]]:
    """
    Выполнить метод OmniParser на изображении.
    
    Args:
        roi_img: Входное изображение (BGR numpy array)
        params: Параметры метода:
            - confidence: float (0.1-0.9)
            - enable_captioning: bool
            - interactable_only: bool
        panel: Ссылка на CVPanel (опционально)
        
    Returns:
        Tuple:
            - contours: Список контуров (прямоугольники для каждого элемента)
            - mask: Маска всех элементов (опционально)
            - extra_data: Дополнительные данные (labels, confidences и т.д.)
    """
    from vision.cv_algorithms.omniparser import (
        run_omniparser,
        elements_to_contours,
        UIElement,
    )
    
    # Извлекаем параметры
    confidence = params.get("confidence", 0.3)
    enable_captioning = params.get("enable_captioning", True)
    interactable_only = params.get("interactable_only", False)
    
    try:
        # Выполняем детекцию
        elements: List[UIElement] = run_omniparser(
            roi_img=roi_img,
            confidence=confidence,
            enable_captioning=enable_captioning,
            interactable_only=interactable_only,
        )
        
        if not elements:
            logger.info("OmniParser: элементы не найдены")
            return [], None, {"elements": [], "count": 0}
        
        # Преобразуем в контуры для overlay
        contours = elements_to_contours(elements, roi_img.shape)
        
        # Создаём маску
        mask = _create_elements_mask(elements, roi_img.shape)
        
        # Собираем extra_data (конвертируем в нативные Python типы для JSON)
        extra_data = {
            "elements": [e.to_dict() for e in elements],
            "count": len(elements),
            "labels": [e.label for e in elements],
            "confidences": [float(e.confidence) for e in elements],
            "bboxes": [tuple(int(x) for x in e.bbox) for e in elements],
        }
        
        logger.info(f"OmniParser: найдено {len(elements)} элементов")
        return contours, mask, extra_data
        
    except RuntimeError as e:
        # Модели не загружены
        logger.error(f"OmniParser error: {e}")
        return [], None, {"error": str(e), "count": 0}
        
    except Exception as e:
        logger.exception("OmniParser unexpected error")
        return [], None, {"error": str(e), "count": 0}


def _create_elements_mask(
    elements: List,
    image_shape: Tuple[int, int, int],
) -> np.ndarray:
    """
    Создать бинарную маску для всех UI элементов.
    
    Args:
        elements: Список UIElement
        image_shape: Размеры изображения (height, width, channels)
        
    Returns:
        Бинарная маска (255 для элементов, 0 для фона)
    """
    import cv2
    
    height, width = image_shape[:2]
    mask = np.zeros((height, width), dtype=np.uint8)
    
    for elem in elements:
        x1, y1, x2, y2 = elem.bbox
        # Ограничиваем координаты
        x1, y1 = max(0, x1), max(0, y1)
        x2, y2 = min(width, x2), min(height, y2)
        # Заполняем прямоугольник
        mask[y1:y2, x1:x2] = 255
    
    return mask


def get_element_at_point(
    elements_data: Dict[str, Any],
    point: Tuple[int, int],
) -> Optional[Dict[str, Any]]:
    """
    Найти элемент в указанной точке.
    
    Args:
        elements_data: extra_data из run_omniparser_method
        point: Координаты точки (x, y)
        
    Returns:
        Словарь с информацией об элементе или None
    """
    if "elements" not in elements_data:
        return None
    
    x, y = point
    
    for elem in elements_data["elements"]:
        bbox = elem["bbox"]
        x1, y1, x2, y2 = bbox
        if x1 <= x <= x2 and y1 <= y <= y2:
            return elem
    
    return None


def format_element_info(element: Dict[str, Any]) -> str:
    """
    Форматировать информацию об элементе для отображения.
    
    Args:
        element: Словарь с информацией об элементе
        
    Returns:
        Строка с информацией
    """
    lines = []
    
    label = element.get("label", "Unknown")
    lines.append(f"Label: {label}")
    
    confidence = element.get("confidence", 0)
    lines.append(f"Confidence: {confidence:.1%}")
    
    class_name = element.get("class", "unknown")
    lines.append(f"Class: {class_name}")
    
    if element.get("interactable"):
        lines.append("✓ Interactable")
    
    bbox = element.get("bbox", (0, 0, 0, 0))
    x1, y1, x2, y2 = bbox
    lines.append(f"Position: ({x1}, {y1}) - ({x2}, {y2})")
    lines.append(f"Size: {x2-x1}×{y2-y1} px")
    
    return "\n".join(lines)
