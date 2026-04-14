"""
OmniParser: Алгоритм детекции и описания UI элементов.

Использует модели OmniParser V2 от Microsoft для:
1. Детекции интерактивных UI элементов (кнопки, иконки, поля ввода)
2. Генерации текстовых описаний для каждого элемента

Документация: https://github.com/microsoft/OmniParser
"""

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Any

import numpy as np
from vision.model_artifacts import (
    assert_operator_managed_model_path,
    load_local_transformers_from_pretrained,
)

logger = logging.getLogger(__name__)

# Кэш для загруженных моделей (избегаем повторной загрузки)
_icon_detect_model = None
_icon_caption_model = None
_icon_caption_processor = None


@dataclass
class UIElement:
    """Детектированный UI элемент."""
    
    bbox: Tuple[int, int, int, int]  # (x1, y1, x2, y2)
    label: str  # Текстовое описание
    confidence: float  # Уверенность детекции (0-1)
    class_id: int  # ID класса
    class_name: str  # Имя класса (button, icon, input, etc.)
    interactable: bool  # Является ли элемент интерактивным
    
    def to_dict(self) -> Dict[str, Any]:
        """Преобразовать в словарь (JSON-совместимый)."""
        # Конвертируем numpy типы в нативные Python типы для JSON
        bbox = tuple(int(x) for x in self.bbox)
        return {
            "bbox": bbox,
            "label": self.label,
            "confidence": float(self.confidence),
            "class_id": int(self.class_id),
            "class_name": self.class_name,
            "interactable": bool(self.interactable),
        }
    
    @property
    def center(self) -> Tuple[int, int]:
        """Центр элемента."""
        x1, y1, x2, y2 = self.bbox
        return ((x1 + x2) // 2, (y1 + y2) // 2)
    
    @property
    def area(self) -> int:
        """Площадь элемента в пикселях."""
        x1, y1, x2, y2 = self.bbox
        return (x2 - x1) * (y2 - y1)


def _load_icon_detect_model(model_path: str):
    """
    Загрузить модель детекции icon_detect.
    
    Args:
        model_path: Путь к папке с моделью
        
    Returns:
        Загруженная YOLO модель
    """
    global _icon_detect_model
    
    if _icon_detect_model is not None:
        return _icon_detect_model
    
    try:
        from ultralytics import YOLO
        import os
        
        model_file = os.path.join(model_path, "model.pt")
        if not os.path.exists(model_file):
            raise FileNotFoundError(f"Модель не найдена: {model_file}")

        trusted_model_file = assert_operator_managed_model_path(
            model_file,
            allowed_roots=[Path(model_path)],
        )
        # icon_detect is loaded only from a local operator-managed checkpoint.
        _icon_detect_model = YOLO(str(trusted_model_file))
        logger.info(f"Модель icon_detect загружена: {model_file}")
        return _icon_detect_model
        
    except Exception as e:
        logger.error(f"Ошибка загрузки icon_detect: {e}")
        raise


def _load_icon_caption_model(model_path: str):
    """
    Загрузить модель captioning (Florence).
    
    Args:
        model_path: Путь к папке с моделью
        
    Returns:
        Tuple (model, processor)
    """
    global _icon_caption_model, _icon_caption_processor
    
    if _icon_caption_model is not None:
        return _icon_caption_model, _icon_caption_processor
    
    try:
        from transformers import AutoProcessor, AutoModelForCausalLM
        import torch
        
        # Определяем устройство
        device = "cuda" if torch.cuda.is_available() else "cpu"
        trusted_model_root = assert_operator_managed_model_path(
            model_path,
            allowed_roots=[Path(model_path)],
        )
        
        # Загружаем модель Florence
        _icon_caption_processor = load_local_transformers_from_pretrained(
            AutoProcessor,
            trusted_model_root,
            trust_remote_code=True,
        )
        _icon_caption_model = load_local_transformers_from_pretrained(
            AutoModelForCausalLM,
            trusted_model_root,
            trust_remote_code=True,
            torch_dtype=torch.float16 if device == "cuda" else torch.float32,
        ).to(device)
        
        logger.info(f"Модель icon_caption загружена на {device}")
        return _icon_caption_model, _icon_caption_processor
        
    except Exception as e:
        logger.error(f"Ошибка загрузки icon_caption: {e}")
        raise


def _generate_caption(
    image: np.ndarray,
    bbox: Tuple[int, int, int, int],
    model,
    processor,
) -> str:
    """
    Сгенерировать описание для UI элемента.
    
    Args:
        image: Исходное изображение
        bbox: Bounding box элемента (x1, y1, x2, y2)
        model: Модель captioning
        processor: Процессор модели
        
    Returns:
        Текстовое описание элемента
    """
    try:
        import torch
        from PIL import Image
        
        # Вырезаем регион элемента
        x1, y1, x2, y2 = bbox
        x1, y1 = max(0, x1), max(0, y1)
        x2, y2 = min(image.shape[1], x2), min(image.shape[0], y2)
        
        crop = image[y1:y2, x1:x2]
        if crop.size == 0:
            return "unknown element"
        
        # Конвертируем в PIL Image
        pil_image = Image.fromarray(crop)
        
        # Генерируем описание
        device = next(model.parameters()).device
        inputs = processor(images=pil_image, return_tensors="pt").to(device)
        
        with torch.no_grad():
            generated_ids = model.generate(
                **inputs,
                max_new_tokens=50,
                num_beams=3,
            )
        
        caption = processor.decode(generated_ids[0], skip_special_tokens=True)
        return caption.strip()
        
    except Exception as e:
        logger.warning(f"Ошибка генерации caption: {e}")
        return "UI element"


def run_omniparser(
    roi_img: np.ndarray,
    icon_detect_path: Optional[str] = None,
    icon_caption_path: Optional[str] = None,
    confidence: float = 0.3,
    enable_captioning: bool = True,
    interactable_only: bool = False,
    device: Optional[str] = None,
) -> List[UIElement]:
    """
    Выполнить OmniParser на изображении.
    
    Детектирует UI элементы и опционально генерирует их текстовые описания.
    
    Args:
        roi_img: Входное изображение (BGR или RGB numpy array)
        icon_detect_path: Путь к модели icon_detect (автоопределение если None)
        icon_caption_path: Путь к модели icon_caption (автоопределение если None)
        confidence: Минимальный порог уверенности (0-1)
        enable_captioning: Включить генерацию описаний
        interactable_only: Возвращать только интерактивные элементы
        device: Устройство для инференса ('cuda', 'cpu', None для авто)
        
    Returns:
        Список UIElement с детектированными элементами
    """
    from vision.omniparser import OmniParserModelManager, get_recommended_models
    
    # Автоопределение путей к моделям
    if icon_detect_path is None or icon_caption_path is None:
        manager = OmniParserModelManager()
        recommended = get_recommended_models()
        
        if icon_detect_path is None:
            icon_detect_path = manager.get_model_path(recommended["icon_detect"])
            
        if icon_caption_path is None and enable_captioning:
            icon_caption_path = manager.get_model_path(recommended["icon_caption"])
    
    # Проверяем наличие модели детекции
    if icon_detect_path is None:
        raise RuntimeError(
            "Модель icon_detect не найдена. "
            "Загрузите модели через OmniParser Settings."
        )
    
    # Загружаем модель детекции
    detect_model = _load_icon_detect_model(icon_detect_path)
    
    # Выполняем детекцию
    results = detect_model.predict(
        roi_img,
        conf=confidence,
        device=device,
        verbose=False,
    )
    
    elements: List[UIElement] = []
    
    if len(results) == 0 or results[0].boxes is None:
        return elements
    
    boxes = results[0].boxes
    
    # Загружаем модель captioning если нужно
    caption_model = None
    caption_processor = None
    logger.debug(
        f"Captioning: enable_captioning={enable_captioning}, "
        f"icon_caption_path={icon_caption_path}"
    )
    if enable_captioning and icon_caption_path is not None:
        try:
            caption_model, caption_processor = _load_icon_caption_model(icon_caption_path)
            logger.info(f"Captioning модель загружена успешно")
        except Exception as e:
            logger.warning(f"Captioning недоступен: {e}")
            enable_captioning = False
    elif enable_captioning and icon_caption_path is None:
        logger.warning("Captioning включен, но путь к модели icon_caption не найден")
        enable_captioning = False
    
    # Обрабатываем результаты
    for i in range(len(boxes)):
        box = boxes[i]
        
        # Получаем координаты bbox (конвертируем в Python int для JSON)
        bbox_np = box.xyxy[0].cpu().numpy().astype(int)
        x1, y1, x2, y2 = int(bbox_np[0]), int(bbox_np[1]), int(bbox_np[2]), int(bbox_np[3])
        conf = float(box.conf[0].cpu().numpy())
        class_id = int(box.cls[0].cpu().numpy())
        
        # Имя класса (если доступно)
        class_name = results[0].names.get(class_id, f"class_{class_id}")
        
        # Определяем интерактивность (эвристика)
        interactable = class_name.lower() in [
            "button", "icon", "input", "checkbox", "radio",
            "link", "dropdown", "slider", "toggle"
        ]
        
        if interactable_only and not interactable:
            continue
        
        # Генерируем описание
        label = class_name
        if enable_captioning and caption_model is not None:
            generated_label = _generate_caption(
                roi_img, 
                (x1, y1, x2, y2), 
                caption_model, 
                caption_processor
            )
            logger.debug(
                f"Caption для элемента {i}: class={class_name} -> label='{generated_label}'"
            )
            label = generated_label
        else:
            logger.debug(
                f"Caption пропущен для элемента {i}: "
                f"enable_captioning={enable_captioning}, caption_model={caption_model is not None}"
            )
        
        element = UIElement(
            bbox=(x1, y1, x2, y2),
            label=label,
            confidence=conf,
            class_id=class_id,
            class_name=class_name,
            interactable=interactable,
        )
        elements.append(element)
    
    # Сортируем по уверенности (по убыванию)
    elements.sort(key=lambda e: e.confidence, reverse=True)
    
    logger.info(f"OmniParser: найдено {len(elements)} UI элементов")
    return elements


def clear_omniparser_cache():
    """Очистить кэш моделей OmniParser для освобождения памяти."""
    global _icon_detect_model, _icon_caption_model, _icon_caption_processor
    
    _icon_detect_model = None
    _icon_caption_model = None
    _icon_caption_processor = None
    
    # Освобождаем CUDA память если доступна
    try:
        import torch
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except ImportError:
        pass
    
    logger.info("Кэш OmniParser очищен")


def elements_to_contours(
    elements: List[UIElement],
    image_shape: Tuple[int, int, int],
) -> List[np.ndarray]:
    """
    Преобразовать UIElement в контуры OpenCV для overlay.
    
    Args:
        elements: Список UIElement
        image_shape: Размеры изображения (height, width, channels)
        
    Returns:
        Список контуров (np.ndarray)
    """
    contours = []
    
    for elem in elements:
        x1, y1, x2, y2 = elem.bbox
        
        # Создаём прямоугольный контур
        contour = np.array([
            [[x1, y1]],
            [[x2, y1]],
            [[x2, y2]],
            [[x1, y2]],
        ], dtype=np.int32)
        
        contours.append(contour)
    
    return contours


def elements_to_bboxes(
    elements: List[UIElement],
) -> List[Dict[str, Any]]:
    """
    Преобразовать UIElement в формат bounding boxes.
    
    Args:
        elements: Список UIElement
        
    Returns:
        Список словарей с bbox и метаданными
    """
    return [
        {
            "bbox": elem.bbox,
            "label": elem.label,
            "confidence": elem.confidence,
            "class": elem.class_name,
            "interactable": elem.interactable,
        }
        for elem in elements
    ]
