#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""
Модуль распознавания элементов пользовательского интерфейса.
Предоставляет классы для обнаружения и распознавания элементов UI на экране.
"""

import logging
from pathlib import Path

# Настройка логирования
logger = logging.getLogger(__name__)

# Импорт основных компонентов
try:
    from .yolo_detector import YOLODetector
    from .ui_detector import UIElementDetector
except ImportError as e:
    logger.warning(f"Не удалось импортировать некоторые компоненты: {e}")

# Определение публичного API
__all__ = ["YOLODetector", "UIElementDetector"]

# Путь к директории моделей
MODELS_DIR = Path(__file__).parent / "models"
MODELS_DIR.mkdir(exist_ok=True, parents=True)
