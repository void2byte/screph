"""Task-neutral classes and imported image identities for editable datasets."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
import re

from project_core import ArtifactRecord


_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$")
_COLOR_PATTERN = re.compile(r"^#[0-9a-fA-F]{6}$")
CLASSIFICATION_TASK_REF = "classification.single_label.v1"
MAX_DATASET_DESCRIPTION_LENGTH = 4000
MAX_IMAGE_PIXELS = 100_000_000


def require_stable_id(value: object, field_name: str) -> str:
    if type(value) is not str or _ID_PATTERN.fullmatch(value) is None:
        raise ValueError(f"{field_name} must be a stable identifier")
    return value


def require_display_name(value: object, field_name: str) -> str:
    if type(value) is not str:
        raise TypeError(f"{field_name} must be a string")
    name = value.strip()
    if not name or len(name) > 160:
        raise ValueError(f"{field_name} must contain 1..160 characters")
    return name


def normalize_dataset_description(value: object) -> str:
    description = str(value or "").strip()
    if len(description) > MAX_DATASET_DESCRIPTION_LENGTH:
        raise ValueError(
            f"dataset description exceeds {MAX_DATASET_DESCRIPTION_LENGTH} characters"
        )
    return description


class MediaSourceKind(StrEnum):
    FILE = "file"
    FOLDER = "folder"
    CAPTURE = "capture"
    TIMELINE = "timeline"
    SELECTOR = "selector"
    IMPORT = "import"


@dataclass(frozen=True, slots=True)
class ImageClassDefinition:
    class_id: str
    name: str
    color: str

    def __post_init__(self) -> None:
        require_stable_id(self.class_id, "class_id")
        object.__setattr__(
            self,
            "name",
            require_display_name(self.name, "class name"),
        )
        if type(self.color) is not str or _COLOR_PATTERN.fullmatch(self.color) is None:
            raise ValueError("class color must use #RRGGBB syntax")
        object.__setattr__(self, "color", self.color.lower())


@dataclass(frozen=True, slots=True)
class ImageClass:
    class_id: str
    name: str
    color: str
    ordinal: int


@dataclass(frozen=True, slots=True)
class ImageSampleImport:
    sample_id: str
    artifact: ArtifactRecord
    width: int
    height: int
    original_name: str
    source_kind: MediaSourceKind
    source_ref: str
    initial_class_id: str | None = None

    def __post_init__(self) -> None:
        require_stable_id(self.sample_id, "sample_id")
        if not isinstance(self.artifact, ArtifactRecord):
            raise TypeError("artifact must be an ArtifactRecord")
        if isinstance(self.width, bool) or not isinstance(self.width, int) or self.width < 1:
            raise ValueError("width must be a positive integer")
        if isinstance(self.height, bool) or not isinstance(self.height, int) or self.height < 1:
            raise ValueError("height must be a positive integer")
        object.__setattr__(
            self,
            "original_name",
            require_display_name(self.original_name, "original_name"),
        )
        object.__setattr__(self, "source_kind", MediaSourceKind(self.source_kind))
        if type(self.source_ref) is not str or not self.source_ref.strip():
            raise ValueError("source_ref is required for provenance")
        if self.initial_class_id is not None:
            require_stable_id(self.initial_class_id, "initial_class_id")


__all__ = [
    "CLASSIFICATION_TASK_REF",
    "ImageClass",
    "ImageClassDefinition",
    "ImageSampleImport",
    "MediaSourceKind",
    "MAX_DATASET_DESCRIPTION_LENGTH",
    "normalize_dataset_description",
    "require_display_name",
    "require_stable_id",
]
