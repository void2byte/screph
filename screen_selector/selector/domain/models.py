"""Data models for the selector domain."""

import uuid
import math
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple


from screen_selector.selector.domain.selection_subject import SelectionSubjectKind
from screen_selector.selector.domain.element_geometry import (
    normalize_element_geometry_data,
)
from screen_selector.selector.domain.geometry import (
    GeometryBounds,
    GeometryKind,
    GeometryV1,
)


class ElementType(Enum):
    """Structural kind of an element; its purpose is written in the description."""
    GENERIC = "generic"
    IMAGE = "image"
    CONTAINER = "container"
    SELECTION_AREA = "selection_area"

    @classmethod
    def from_string(cls, value: str) -> "ElementType":
        return cls(value)


class EdgeType(Enum):
    HIERARCHY = "hierarchy"
    ASSOCIATION = "association"
    DATASET_MODEL = "dataset_model"

    @classmethod
    def from_string(cls, value: str) -> "EdgeType":
        return cls(value)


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
    assets: List[Dict[str, Any]] = field(default_factory=list)
    write_report: Dict[str, Any] = field(default_factory=dict)
    annotation_target_id: str = ""
    annotation_state: str = ""
    annotation_origin: str = ""
    annotation_needs_review: bool = False
    annotation_request_action: str = ""
    annotation_request_target_kind: str = ""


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
    ocr_text: str
    ocr_confidence: float
    parent_id: Optional[str]
    children_ids: List[str]
    image_series: List[ImageAnnotationEntry]
    type_namespace: str
    type_catalog_id: str
    type_id: str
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
        description_llm_prompt: str = "",
        ocr_text: str = "",
        ocr_confidence: float = 0.0,
        parent_id: Optional[str] = None,
        children_ids: Optional[List[str]] = None,
        image_series: Optional[List[ImageAnnotationEntry]] = None,
        type_namespace: str = "",
        type_catalog_id: str = "",
        type_id: str = "",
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
        self.description_human = description_human
        self.description_llm_prompt = description_llm_prompt
        self.ocr_text = ocr_text
        self.ocr_confidence = float(ocr_confidence or 0.0)
        self.parent_id = parent_id
        self.children_ids = list(children_ids or [])
        self.image_series = list(image_series or [])
        self.properties = dict(properties or {})
        self.type_namespace = str(
            type_namespace or self.properties.get("type_namespace") or ""
        ).strip()
        self.type_catalog_id = str(
            type_catalog_id or self.properties.get("type_catalog_id") or ""
        ).strip()
        self.type_id = str(type_id or self.properties.get("type_id") or "").strip()
        self.image = image
        self._geometry_type = "rect"
        self._geometry_data = None
        self._geometry_closed = None

    @property
    def label(self) -> str:
        return self.name

    @label.setter
    def label(self, value: str) -> None:
        self.name = value

    @property
    def width(self) -> int:
        return self.x2 - self.x1

    @property
    def height(self) -> int:
        return self.y2 - self.y1



    @property
    def center(self) -> Tuple[int, int]:
        return (self.x1 + self.width // 2, self.y1 + self.height // 2)

    def contains_point(self, x: int, y: int) -> bool:
        return self.geometry_v1.contains_point((float(x), float(y)))

    @property
    def geometry_type(self) -> str:
        return self._geometry_type

    @geometry_type.setter
    def geometry_type(self, value: object) -> None:
        normalized = str(value or "rect").strip().lower()
        aliases = {
            "rectangle": "rect",
            "circle": "ellipse",
            "lasso": "polygon",
            "polyline": "path",
        }
        normalized = aliases.get(normalized, normalized)
        if normalized not in {"rect", "ellipse", "polygon", "path"}:
            raise ValueError(f"Unsupported element geometry type: {normalized!r}.")
        self._geometry_type = normalized
        self._geometry_closed = None
        if normalized in {"rect", "ellipse"}:
            self._geometry_data = None

    @property
    def geometry_data(self):
        return self._geometry_data

    @geometry_data.setter
    def geometry_data(self, value: object) -> None:
        normalized = normalize_element_geometry_data(self.geometry_type, value)
        self._geometry_data = normalized
        self._geometry_closed = None
        if self.geometry_type not in {"polygon", "path"} or not normalized:
            return
        xs = [float(point[0]) for point in normalized]
        ys = [float(point[1]) for point in normalized]
        self.x1 = int(math.floor(min(xs)))
        self.y1 = int(math.floor(min(ys)))
        self.x2 = int(math.ceil(max(xs)))
        self.y2 = int(math.ceil(max(ys)))

    @geometry_data.deleter
    def geometry_data(self) -> None:
        self._geometry_data = None
        self._geometry_closed = None

    @property
    def geometry_v1(self) -> GeometryV1:
        source_size_payload = self.properties.get("geometry_source_size_px")
        source_size = None
        if isinstance(source_size_payload, dict):
            width = int(source_size_payload.get("w", 0) or 0)
            height = int(source_size_payload.get("h", 0) or 0)
            if width > 0 and height > 0:
                source_size = width, height
        context = dict(
            coordinate_space=str(
                self.properties.get("geometry_coordinate_space")
                or "screenshot_raw_px"
            ),
            source_size=source_size,
            source_revision=str(
                self.properties.get("geometry_source_revision") or ""
            ),
            geometry_revision=self.geometry_revision,
        )
        if self.geometry_type == "rect":
            return GeometryV1.rect(
                GeometryBounds(
                    float(self.x1),
                    float(self.y1),
                    float(self.x2),
                    float(self.y2),
                ),
                **context,
            )
        if self.geometry_type == "ellipse":
            return GeometryV1.ellipse(
                GeometryBounds(
                    float(self.x1),
                    float(self.y1),
                    float(self.x2),
                    float(self.y2),
                ),
                **context,
            )
        if self.geometry_type == "polygon":
            return GeometryV1(
                GeometryKind.POLYGON,
                points=tuple(self.geometry_data or ()),
                closed=True,
                **context,
            )
        return GeometryV1(
            GeometryKind.POLYLINE,
            points=tuple(self.geometry_data or ()),
            closed=bool(self._geometry_closed),
            **context,
        )

    @geometry_v1.setter
    def geometry_v1(self, value: GeometryV1) -> None:
        if not isinstance(value, GeometryV1):
            raise TypeError("ScreenElement.geometry_v1 requires GeometryV1.")
        bounds = value.bounds
        self.x1 = int(math.floor(bounds.left))
        self.y1 = int(math.floor(bounds.top))
        self.x2 = int(math.ceil(bounds.right))
        self.y2 = int(math.ceil(bounds.bottom))
        self._geometry_type = {
            GeometryKind.RECT: "rect",
            GeometryKind.ELLIPSE: "ellipse",
            GeometryKind.POLYGON: "polygon",
            GeometryKind.POLYLINE: "path",
        }[value.kind]
        self._geometry_data = list(value.points) if value.points else None
        self._geometry_closed = (
            value.closed if value.kind == GeometryKind.POLYLINE else None
        )
        self.geometry_revision = value.geometry_revision
        if value.coordinate_space != "screenshot_raw_px":
            self.properties["geometry_coordinate_space"] = value.coordinate_space
        else:
            self.properties.pop("geometry_coordinate_space", None)
        if value.source_size is not None:
            self.properties["geometry_source_size_px"] = {
                "w": value.source_size[0],
                "h": value.source_size[1],
            }
        else:
            self.properties.pop("geometry_source_size_px", None)
        if value.source_revision:
            self.properties["geometry_source_revision"] = value.source_revision
        else:
            self.properties.pop("geometry_source_revision", None)

    @property
    def geometry_revision(self) -> int:
        try:
            revision = int(self.properties.get("geometry_revision", 0))
        except (TypeError, ValueError) as exc:
            raise ValueError("geometry_revision must be an integer") from exc
        if revision < 0:
            raise ValueError("geometry_revision must be non-negative")
        return revision

    @geometry_revision.setter
    def geometry_revision(self, value: int) -> None:
        normalized = int(value)
        if normalized < 0:
            raise ValueError("geometry_revision must be non-negative")
        self.properties["geometry_revision"] = normalized


class EdgeEndpointKind(str, Enum):
    ELEMENT = "element"
    FEATURE = "feature"
    DATASET_MODEL = "dataset_model"


@dataclass(frozen=True)
class EdgeEndpoint:
    kind: EdgeEndpointKind | SelectionSubjectKind | str
    id: str

    def __post_init__(self) -> None:
        raw_kind = str(getattr(self.kind, "value", self.kind) or "").strip()
        kind = EdgeEndpointKind(raw_kind)
        endpoint_id = str(self.id or "").strip()
        if kind not in {
            SelectionSubjectKind.ELEMENT,
            SelectionSubjectKind.FEATURE,
        } and kind != "dataset_model":
            raise ValueError(f"Unsupported edge endpoint kind: {getattr(kind, 'value', kind)!r}.")
        if not endpoint_id:
            raise ValueError("Edge endpoint id must not be empty.")
        object.__setattr__(self, "kind", kind)
        object.__setattr__(self, "id", endpoint_id)

    @classmethod
    def element(cls, endpoint_id: object) -> "EdgeEndpoint":
        return cls(SelectionSubjectKind.ELEMENT, str(endpoint_id or ""))

    @classmethod
    def feature(cls, endpoint_id: object) -> "EdgeEndpoint":
        return cls(SelectionSubjectKind.FEATURE, str(endpoint_id or ""))

    @classmethod
    def dataset_model(cls, dataset_id: object) -> "EdgeEndpoint":
        return cls("dataset_model", str(dataset_id or ""))

    @property
    def ref(self) -> tuple[str, str]:
        return str(getattr(self.kind, "value", self.kind)), self.id


@dataclass
class Edge:
    source: EdgeEndpoint
    target: EdgeEndpoint
    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    edge_type: EdgeType = EdgeType.ASSOCIATION
    description: str = ""
    properties: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.source, EdgeEndpoint):
            raise TypeError("Edge.source must be EdgeEndpoint.")
        if not isinstance(self.target, EdgeEndpoint):
            raise TypeError("Edge.target must be EdgeEndpoint.")
        self.id = str(self.id or "").strip()
        if not self.id:
            raise ValueError("Edge id must not be empty.")
        if self.source == self.target:
            raise ValueError("Edge endpoints must be different.")
        if self.edge_type == EdgeType.HIERARCHY and not self.is_element_pair:
            raise ValueError("Hierarchy edge requires element endpoints.")

    @property
    def is_element_pair(self) -> bool:
        return (
            self.source.kind == SelectionSubjectKind.ELEMENT
            and self.target.kind == SelectionSubjectKind.ELEMENT
        )
