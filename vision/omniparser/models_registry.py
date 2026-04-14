"""
Реестр моделей OmniParser.

Содержит информацию о доступных моделях OmniParser V2,
их характеристиках, размерах и ссылках для загрузки.
"""

import logging
from dataclasses import dataclass
from enum import Enum
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)


class ModelComponent(Enum):
    """Тип компонента OmniParser."""
    
    ICON_DETECT = "icon_detect"
    ICON_CAPTION = "icon_caption"


class ModelLicense(Enum):
    """Лицензия модели."""
    
    AGPL = "AGPL-3.0"  # icon_detect (YOLO-based)
    MIT = "MIT"  # icon_caption (Florence)


@dataclass(frozen=True)
class OmniParserArtifact:
    """Соответствие удаленного артефакта и канонического локального файла."""

    remote_path: str
    local_path: str


@dataclass
class OmniParserModel:
    """Информация о модели OmniParser."""
    
    name: str
    component: ModelComponent
    version: str
    size_mb: float
    ram_mb: int
    description: str
    license: ModelLicense
    huggingface_repo: str
    artifacts: List[OmniParserArtifact]
    local_folder_name: str
    needs_preprocessor_config: bool = False
    
    @property
    def display_name(self) -> str:
        """Отображаемое имя модели."""
        return f"{self.name} ({self.version})"
    
    @property
    def folder_name(self) -> str:
        """Имя папки для хранения модели."""
        return self.local_folder_name

    @property
    def huggingface_files(self) -> List[str]:
        """Совместимость со старым API списка удаленных файлов."""
        return [artifact.remote_path for artifact in self.artifacts]

    @property
    def required_local_files(self) -> List[str]:
        """Канонические локальные пути, которые должны лежать в folder_name."""
        return [artifact.local_path for artifact in self.artifacts]


# Реестр моделей OmniParser V2
OMNIPARSER_MODELS: Dict[str, OmniParserModel] = {
    "icon_detect_v2": OmniParserModel(
        name="Icon Detect",
        component=ModelComponent.ICON_DETECT,
        version="v2.0",
        size_mb=50.0,  # Приблизительный размер
        ram_mb=500,
        description="YOLO-based детектор UI элементов (кнопки, иконки, поля ввода)",
        license=ModelLicense.AGPL,
        huggingface_repo="microsoft/OmniParser-v2.0",
        artifacts=[
            OmniParserArtifact("icon_detect/train_args.yaml", "train_args.yaml"),
            OmniParserArtifact("icon_detect/model.pt", "model.pt"),
            OmniParserArtifact("icon_detect/model.yaml", "model.yaml"),
        ],
        local_folder_name="icon_detect",
    ),
    "icon_caption_v2": OmniParserModel(
        name="Icon Caption (Florence)",
        component=ModelComponent.ICON_CAPTION,
        version="v2.0",
        size_mb=500.0,  # Florence model ~500MB
        ram_mb=2000,
        description="Florence модель для генерации текстовых описаний UI элементов",
        license=ModelLicense.MIT,
        huggingface_repo="microsoft/OmniParser-v2.0",
        artifacts=[
            OmniParserArtifact("icon_caption/config.json", "config.json"),
            OmniParserArtifact(
                "icon_caption/generation_config.json",
                "generation_config.json",
            ),
            OmniParserArtifact("icon_caption/model.safetensors", "model.safetensors"),
        ],
        local_folder_name="icon_caption",
        needs_preprocessor_config=True,
    ),
}

# Альтернативные модели (V1.5 для legacy поддержки)
OMNIPARSER_MODELS_LEGACY: Dict[str, OmniParserModel] = {
    "icon_detect_v1.5": OmniParserModel(
        name="Icon Detect",
        component=ModelComponent.ICON_DETECT,
        version="v1.5",
        size_mb=45.0,
        ram_mb=400,
        description="YOLO детектор UI элементов (версия 1.5)",
        license=ModelLicense.AGPL,
        huggingface_repo="microsoft/OmniParser",
        artifacts=[
            OmniParserArtifact("icon_detect_v1_5/train_args.yaml", "train_args.yaml"),
            OmniParserArtifact("icon_detect_v1_5/model_v1_5.pt", "model.pt"),
            OmniParserArtifact("icon_detect_v1_5/model.yaml", "model.yaml"),
        ],
        local_folder_name="icon_detect_v1_5",
    ),
    "icon_caption_blip2": OmniParserModel(
        name="Icon Caption (BLIP2)",
        component=ModelComponent.ICON_CAPTION,
        version="v1.5",
        size_mb=7143.0,
        ram_mb=6000,
        description="BLIP2 модель для описания UI элементов (legacy)",
        license=ModelLicense.MIT,
        huggingface_repo="microsoft/OmniParser",
        artifacts=[
            OmniParserArtifact("icon_caption_blip2/config.json", "config.json"),
            OmniParserArtifact(
                "icon_caption_blip2/generation_config.json",
                "generation_config.json",
            ),
            OmniParserArtifact(
                "icon_caption_blip2/pytorch_model-00001-of-00002.bin",
                "pytorch_model-00001-of-00002.bin",
            ),
            OmniParserArtifact(
                "icon_caption_blip2/pytorch_model-00002-of-00002.bin",
                "pytorch_model-00002-of-00002.bin",
            ),
            OmniParserArtifact(
                "icon_caption_blip2/pytorch_model.bin.index.json",
                "pytorch_model.bin.index.json",
            ),
        ],
        local_folder_name="icon_caption_blip2",
    ),
}


def get_model_info(model_key: str) -> Optional[OmniParserModel]:
    """
    Получить информацию о модели по ключу.
    
    Args:
        model_key: Ключ модели (например 'icon_detect_v2')
        
    Returns:
        OmniParserModel или None если модель не найдена
    """
    if model_key in OMNIPARSER_MODELS:
        return OMNIPARSER_MODELS[model_key]
    if model_key in OMNIPARSER_MODELS_LEGACY:
        return OMNIPARSER_MODELS_LEGACY[model_key]
    return None


def get_icon_detect_models() -> List[str]:
    """Получить список доступных моделей icon_detect."""
    result = []
    for key, model in OMNIPARSER_MODELS.items():
        if model.component == ModelComponent.ICON_DETECT:
            result.append(key)
    for key, model in OMNIPARSER_MODELS_LEGACY.items():
        if model.component == ModelComponent.ICON_DETECT:
            result.append(key)
    return result


def get_icon_caption_models() -> List[str]:
    """Получить список доступных моделей icon_caption."""
    result = []
    for key, model in OMNIPARSER_MODELS.items():
        if model.component == ModelComponent.ICON_CAPTION:
            result.append(key)
    for key, model in OMNIPARSER_MODELS_LEGACY.items():
        if model.component == ModelComponent.ICON_CAPTION:
            result.append(key)
    return result


def get_all_models() -> Dict[str, OmniParserModel]:
    """Получить все доступные модели (V2 + legacy)."""
    return {**OMNIPARSER_MODELS, **OMNIPARSER_MODELS_LEGACY}


def get_recommended_models() -> Dict[str, str]:
    """
    Получить рекомендуемые модели для использования.
    
    Returns:
        Dict с ключами 'icon_detect' и 'icon_caption'
    """
    return {
        "icon_detect": "icon_detect_v2",
        "icon_caption": "icon_caption_v2",
    }
