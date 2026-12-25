"""Complete local artifact sets for the supported OmniParser V2 components."""

from dataclasses import dataclass
from enum import Enum
from screph_process.messages import QT_TRANSLATE_NOOP


class ModelComponent(Enum):
    ICON_DETECT = "icon_detect"
    ICON_CAPTION = "icon_caption"


class ModelLicense(Enum):
    AGPL = "AGPL-3.0"
    MIT = "MIT"


@dataclass(frozen=True)
class OmniParserArtifact:
    repo_id: str
    remote_path: str
    local_path: str


@dataclass(frozen=True)
class OmniParserModel:
    name: str
    component: ModelComponent
    version: str
    size_mb: float
    ram_mb: int
    description: str
    license: ModelLicense
    artifacts: tuple[OmniParserArtifact, ...]
    local_folder_name: str

    @property
    def display_name(self) -> str:
        return f"{self.name} ({self.version})"

    @property
    def folder_name(self) -> str:
        return self.local_folder_name

    @property
    def required_local_files(self) -> list[str]:
        return [artifact.local_path for artifact in self.artifacts]


_OMNIPARSER_REPO = "microsoft/OmniParser-v2.0"
_FLORENCE_REPO = "microsoft/Florence-2-base-ft"
FLORENCE_COMPANION_FILES = (
    "configuration_florence2.py",
    "modeling_florence2.py",
    "processing_florence2.py",
    "preprocessor_config.json",
    "tokenizer.json",
)

OMNIPARSER_MODELS = {
    "icon_detect_v2": OmniParserModel(
        name="Icon Detect",
        component=ModelComponent.ICON_DETECT,
        version="v2.0",
        size_mb=50.0,
        ram_mb=500,
        description=QT_TRANSLATE_NOOP(
            "VisionMessages",
            "YOLO-based детектор UI элементов (кнопки, иконки, поля ввода)",
        ),
        license=ModelLicense.AGPL,
        artifacts=tuple(
            OmniParserArtifact(_OMNIPARSER_REPO, f"icon_detect/{name}", name)
            for name in ("train_args.yaml", "model.pt", "model.yaml")
        ),
        local_folder_name="icon_detect",
    ),
    "icon_caption_v2": OmniParserModel(
        name="Icon Caption (Florence)",
        component=ModelComponent.ICON_CAPTION,
        version="v2.0",
        size_mb=500.0,
        ram_mb=2000,
        description=QT_TRANSLATE_NOOP(
            "VisionMessages",
            "Florence модель для генерации текстовых описаний UI элементов",
        ),
        license=ModelLicense.MIT,
        artifacts=(
            *(
                OmniParserArtifact(_OMNIPARSER_REPO, f"icon_caption/{name}", name)
                for name in ("config.json", "generation_config.json", "model.safetensors")
            ),
            *(
                OmniParserArtifact(_FLORENCE_REPO, name, name)
                for name in FLORENCE_COMPANION_FILES
            ),
        ),
        local_folder_name="icon_caption",
    ),
}


def get_model_info(model_key: str) -> OmniParserModel | None:
    return OMNIPARSER_MODELS.get(model_key)


def get_icon_detect_models() -> list[str]:
    return [key for key, model in OMNIPARSER_MODELS.items() if model.component is ModelComponent.ICON_DETECT]


def get_icon_caption_models() -> list[str]:
    return [key for key, model in OMNIPARSER_MODELS.items() if model.component is ModelComponent.ICON_CAPTION]


def get_all_models() -> dict[str, OmniParserModel]:
    return dict(OMNIPARSER_MODELS)


def get_recommended_models() -> dict[str, str]:
    return {"icon_detect": "icon_detect_v2", "icon_caption": "icon_caption_v2"}
