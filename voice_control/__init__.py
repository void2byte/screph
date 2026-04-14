"""
Модуль управления голосом (Voice Control).
Предоставляет функциональность для работы с микрофоном, записи аудио и распознаванием.
Экспортирует основные сущности верхнего уровня для удобства импорта.
"""

import os
import sys

# Добавляем корневую директорию проекта в путь поиска модулей
current_dir = os.path.dirname(os.path.abspath(__file__))
project_root = os.path.dirname(current_dir)
if project_root not in sys.path:
    sys.path.insert(0, project_root)

# Экспорт контроллера и связанных типов из core
from .core import (
    VoiceController,
    VoiceControllerConfig,
    VoiceControllerMode,
    VoiceControllerState,
    VoiceSession,
    VoiceControllerEventType,
    create_voice_controller,
)

__version__ = "1.0.0"
__author__ = "Screph Team"

__all__ = [
    "VoiceController",
    "VoiceControllerConfig",
    "VoiceControllerMode",
    "VoiceControllerState",
    "VoiceSession",
    "VoiceControllerEventType",
    "create_voice_controller",
]
