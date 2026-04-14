"""
Модуль OmniParser для детекции и описания UI элементов.

OmniParser V2 от Microsoft — инструмент для парсинга UI скриншотов
в структурированные элементы с текстовыми описаниями.

Компоненты:
- models_registry: Реестр моделей OmniParser
- model_manager: Управление загрузкой и хранением моделей
- download_worker: Асинхронная загрузка моделей с HuggingFace
"""

from .models_registry import (
    OmniParserModel,
    OMNIPARSER_MODELS,
    get_model_info,
    get_icon_detect_models,
    get_icon_caption_models,
    get_recommended_models,
)

from .model_manager import (
    OmniParserModelManager,
    OMNIPARSER_MODELS_DIR,
)

from .download_worker import OmniParserDownloadWorker, OmniParserBatchDownloader

# Алиас для совместимости с omniparser_models_tab.py
MODELS_REGISTRY = OMNIPARSER_MODELS
ModelDownloadWorker = OmniParserBatchDownloader  # Алиас для batch загрузки

__all__ = [
    "OmniParserModel",
    "OMNIPARSER_MODELS",
    "MODELS_REGISTRY",
    "get_model_info",
    "get_icon_detect_models",
    "get_icon_caption_models",
    "get_recommended_models",
    "OmniParserModelManager",
    "OMNIPARSER_MODELS_DIR",
    "OmniParserDownloadWorker",
    "OmniParserBatchDownloader",
    "ModelDownloadWorker",
]
