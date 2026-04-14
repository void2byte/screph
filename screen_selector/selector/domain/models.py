"""Data models for the selector domain."""

import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple

from PySide6.QtCore import QRect, QRectF


class ElementType(Enum):
    GENERIC = "generic"
    BUTTON = "button"
    TEXT_INPUT = "text_input"
    LABEL = "label"
    IMAGE = "image"
    CONTAINER = "container"
    CHECKBOX = "checkbox"
    SLIDER = "slider"
    DROPDOWN = "dropdown"
    LIST_ITEM = "list_item"
    ICON = "icon"

    @classmethod
    def from_string(cls, value: str) -> "ElementType":
        try:
            return cls(value)
        except ValueError:
            return cls.GENERIC


class EdgeType(Enum):
    GENERIC_RELATIONSHIP = "generic_relationship"
    FLOW = "flow"
    HIERARCHY = "hierarchy"
    ASSOCIATION = "association"

    @classmethod
    def from_string(cls, value: str) -> "EdgeType":
        try:
            return cls(value)
        except ValueError:
            return cls.GENERIC_RELATIONSHIP


@dataclass
class ImageAnnotationEntry:
    image_path: str
    annotation: str = ""
    region_id: str = ""
    timestamp: str = ""
    cv_metadata: Dict[str, Any] = field(default_factory=dict)
    cv_metadata_path: str = ""
    cv_run_id: str = ""
    artifact_ref: str = ""
    output_kind: str = ""


@dataclass
class PathLink:
    target_element_id: str
    relationship_type: str = ""
    annotation: str = ""


@dataclass(init=False)
class ScreenElement:
    x1: int
    y1: int
    x2: int
    y2: int
    id: str
    uuid_val: str
    display_id: Optional[str]
    name: str
    element_type: ElementType
    description_human: str
    description_llm_prompt: str
    voice_annotation_text: str
    ocr_text: str
    ocr_confidence: float
    parent_id: Optional[str]
    children_ids: List[str]
    image_series: List[ImageAnnotationEntry]
    path_links: List[PathLink]
    properties: Dict[str, Any]
    image: Any

    def __init__(
        self,
        x1: int,
        y1: int,
        x2: int,
        y2: int,
        id: str = "",
        uuid_val: Optional[str] = None,
        display_id: Optional[str] = None,
        name: str = "",
        label: str = "",
        element_type: ElementType | str = ElementType.GENERIC,
        description_human: str = "",
        main_annotation: str = "",
        description_llm_prompt: str = "",
        voice_annotation_text: str = "",
        ocr_text: str = "",
        ocr_confidence: float = 0.0,
        parent_id: Optional[str] = None,
        children_ids: Optional[List[str]] = None,
        image_series: Optional[List[ImageAnnotationEntry]] = None,
        path_links: Optional[List[PathLink]] = None,
        properties: Optional[Dict[str, Any]] = None,
        image: Any = None,
    ):
        self.x1 = int(x1)
        self.y1 = int(y1)
        self.x2 = int(x2)
        self.y2 = int(y2)
        if self.x2 < self.x1 or self.y2 < self.y1:
            raise ValueError(
                "ScreenElement expects bottom-right coordinates: "
                f"got ({self.x1}, {self.y1}, {self.x2}, {self.y2})"
            )
        self.id = str(id or "")
        self.uuid_val = str(uuid_val or uuid.uuid4())
        self.display_id = display_id
        self.name = name or label
        self.element_type = (
            element_type
            if isinstance(element_type, ElementType)
            else ElementType.from_string(str(element_type))
        )
        self.description_human = description_human or main_annotation
        self.description_llm_prompt = description_llm_prompt
        self.voice_annotation_text = voice_annotation_text
        self.ocr_text = ocr_text
        self.ocr_confidence = float(ocr_confidence or 0.0)
        self.parent_id = parent_id
        self.children_ids = list(children_ids or [])
        self.image_series = list(image_series or [])
        self.path_links = list(path_links or [])
        self.properties = dict(properties or {})
        self.image = image

    @property
    def label(self) -> str:
        return self.name

    @label.setter
    def label(self, value: str) -> None:
        self.name = value

    @property
    def main_annotation(self) -> str:
        return self.description_human

    @main_annotation.setter
    def main_annotation(self, value: str) -> None:
        self.description_human = value

    @property
    def width(self) -> int:
        return self.x2 - self.x1

    @property
    def height(self) -> int:
        return self.y2 - self.y1

    @property
    def rect(self) -> QRect:
        return QRect(self.x1, self.y1, self.width, self.height)

    @property
    def rect_qrectf(self) -> QRectF:
        return QRectF(float(self.x1), float(self.y1), float(self.width), float(self.height))

    @property
    def center(self) -> Tuple[int, int]:
        return (self.x1 + self.width // 2, self.y1 + self.height // 2)

    def contains_point(self, x: int, y: int) -> bool:
        return self.x1 <= x <= self.x2 and self.y1 <= y <= self.y2


@dataclass
class Edge:
    source_element_id: str
    target_element_id: str
    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    edge_type: EdgeType = EdgeType.GENERIC_RELATIONSHIP
    description: str = ""
    properties: Dict[str, Any] = field(default_factory=dict)
