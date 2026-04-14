from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, Optional, Tuple

import numpy as np
from PySide6.QtGui import QImage


class CVExecutionMode(str, Enum):
    UI = "ui"
    PIPELINE = "pipeline"
    POINT_PROMPT = "point_prompt"


class CVDataKind(str, Enum):
    IMAGE = "image"
    MASK = "mask"
    CONTOURS = "contours"
    DETECTIONS = "detections"
    ELEMENTS = "elements"
    TEXT = "text"
    PREVIEW = "preview"
    METRICS = "metrics"
    ARTIFACTS = "artifacts"
    POINT_PROMPT = "point_prompt"


class CVNodeFamily(str, Enum):
    GENERAL = "general"
    IMAGE_TO_MASK = "image_to_mask"
    IMAGE_TO_CONTOURS = "image_to_contours"
    IMAGE_TO_DETECTIONS = "image_to_detections"
    IMAGE_TO_ELEMENTS = "image_to_elements"
    IMAGE_TO_TEXT = "image_to_text"
    PROMPT_SEGMENTATION = "prompt_segmentation"
    MASK_TO_MASK = "mask_to_mask"
    MASK_TO_CONTOURS = "mask_to_contours"


@dataclass(frozen=True)
class CVInputPort:
    key: str
    kind: CVDataKind | str
    label: str = ""
    optional: bool = False
    description: str = ""


@dataclass(frozen=True)
class CVOutputPort:
    key: str
    kind: CVDataKind | str
    label: str = ""
    optional: bool = False
    description: str = ""


@dataclass(frozen=True)
class CVMethodDescriptor:
    name: str
    display_name: str
    step_type: str
    category: str = "general"
    family: CVNodeFamily | str = CVNodeFamily.GENERAL
    inputs: Tuple[CVInputPort, ...] = ()
    outputs: Tuple[CVOutputPort, ...] = ()
    supports_ui: bool = True
    supports_pipeline: bool = True
    supports_point_prompt: bool = False
    pipeline_only: bool = False
    terminal_in_pipeline: bool = False

    def input_kinds(self) -> Tuple[str, ...]:
        return tuple(str(getattr(port.kind, "value", port.kind)) for port in self.inputs)

    def output_kinds(self) -> Tuple[str, ...]:
        return tuple(str(getattr(port.kind, "value", port.kind)) for port in self.outputs)

    def accepts(self, kind: CVDataKind | str) -> bool:
        expected = str(getattr(kind, "value", kind))
        return any(str(getattr(port.kind, "value", port.kind)) == expected for port in self.inputs)

    def produces(self, kind: CVDataKind | str) -> bool:
        expected = str(getattr(kind, "value", kind))
        return any(str(getattr(port.kind, "value", port.kind)) == expected for port in self.outputs)


@dataclass(frozen=True)
class CVPointPrompt:
    x: int
    y: int

    def as_tuple(self) -> tuple[int, int]:
        return int(self.x), int(self.y)


@dataclass
class CVExecutionContext:
    mode: CVExecutionMode = CVExecutionMode.UI
    panel: Any = None
    force_save: bool = False
    step_id: str = ""
    step_type: str = ""


def _extract_structured_value(payload: Dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in payload and payload.get(key) is not None:
            return payload.get(key)
    return None


@dataclass
class MethodResult:
    """Legacy result kept for backward compatibility with existing UI code."""

    mask: Optional[np.ndarray]
    contours: Any
    metrics: Dict[str, Any]
    preview_qimg: Optional[QImage]


@dataclass
class CVResult:
    """Unified method result with optional structured payloads."""

    image: Optional[np.ndarray] = None
    mask: Optional[np.ndarray] = None
    contours: Any = None
    detections: Any = None
    elements: Any = None
    text: Any = None
    metrics: Dict[str, Any] = field(default_factory=dict)
    preview_qimg: Optional[QImage] = None
    data: Dict[str, Any] = field(default_factory=dict)
    artifacts: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_method_result(cls, result: MethodResult) -> "CVResult":
        metrics = dict(result.metrics or {})
        return cls(
            image=None,
            mask=result.mask,
            contours=result.contours,
            detections=_extract_structured_value(metrics, "detections"),
            elements=_extract_structured_value(metrics, "elements"),
            text=_extract_structured_value(metrics, "text", "ocr_text", "recognized_text"),
            metrics=metrics,
            preview_qimg=result.preview_qimg,
        )

    @classmethod
    def from_any(cls, value: Any) -> "CVResult":
        if isinstance(value, cls):
            return value
        if isinstance(value, MethodResult):
            return cls.from_method_result(value)
        if value is None:
            return cls()
        raise TypeError(f"Unsupported CV result type: {type(value)!r}")

    def to_method_result(self) -> MethodResult:
        return MethodResult(
            mask=self.mask,
            contours=self.contours,
            metrics=dict(self.metrics or {}),
            preview_qimg=self.preview_qimg,
        )


@dataclass
class CVFrame:
    image: Optional[np.ndarray] = None
    base_image: Optional[np.ndarray] = None
    mask: Optional[np.ndarray] = None
    contours: Any = None
    detections: Any = None
    elements: Any = None
    text: Any = None
    preview_qimg: Optional[QImage] = None
    metrics: Dict[str, Any] = field(default_factory=dict)
    data: Dict[str, Any] = field(default_factory=dict)
    artifacts: Dict[str, Any] = field(default_factory=dict)
    prompt: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_roi_image(cls, roi_img: Optional[np.ndarray]) -> "CVFrame":
        return cls(image=roi_img, base_image=roi_img)

    @classmethod
    def from_pipeline_state(cls, state: Optional[Dict[str, Any]]) -> "CVFrame":
        raw = dict(state or {})
        return cls(
            image=raw.get("img"),
            base_image=raw.get("base_img") if raw.get("base_img") is not None else raw.get("img"),
            mask=raw.get("mask"),
            contours=raw.get("contours"),
            detections=raw.get("detections"),
            elements=raw.get("elements"),
            text=raw.get("text"),
            preview_qimg=raw.get("preview_qimg"),
            metrics=dict(raw.get("metrics", {}) or {}),
            data=dict(raw.get("data", {}) or {}),
            artifacts=dict(raw.get("artifacts", {}) or {}),
            prompt=dict(raw.get("prompt", {}) or {}),
        )

    def clone(self) -> "CVFrame":
        return CVFrame(
            image=self.image,
            base_image=self.base_image,
            mask=self.mask,
            contours=self.contours,
            detections=self.detections,
            elements=self.elements,
            text=self.text,
            preview_qimg=self.preview_qimg,
            metrics=dict(self.metrics or {}),
            data=dict(self.data or {}),
            artifacts=dict(self.artifacts or {}),
            prompt=dict(self.prompt or {}),
        )

    @property
    def working_image(self) -> Optional[np.ndarray]:
        if self.image is not None:
            return self.image
        return self.base_image

    def with_working_image(self, image: Optional[np.ndarray]) -> "CVFrame":
        frame = self.clone()
        frame.image = image
        if frame.base_image is None:
            frame.base_image = image
        return frame

    def set_point_prompt(self, x: int, y: int) -> None:
        self.prompt["point"] = CVPointPrompt(int(x), int(y))

    def get_point_prompt(self) -> Optional[CVPointPrompt]:
        point = self.prompt.get("point")
        if isinstance(point, CVPointPrompt):
            return point
        if isinstance(point, (tuple, list)) and len(point) >= 2:
            return CVPointPrompt(int(point[0]), int(point[1]))
        if isinstance(point, dict):
            try:
                return CVPointPrompt(int(point.get("x")), int(point.get("y")))
            except Exception:
                return None
        return None

    def to_pipeline_state(self) -> Dict[str, Any]:
        return {
            "img": self.image,
            "base_img": self.base_image if self.base_image is not None else self.image,
            "mask": self.mask,
            "contours": self.contours,
            "detections": self.detections,
            "elements": self.elements,
            "text": self.text,
            "preview_qimg": self.preview_qimg,
            "metrics": dict(self.metrics or {}),
            "data": dict(self.data or {}),
            "artifacts": dict(self.artifacts or {}),
            "prompt": dict(self.prompt or {}),
        }

    def to_cv_result(self) -> CVResult:
        return CVResult(
            image=self.image,
            mask=self.mask,
            contours=self.contours,
            detections=self.detections,
            elements=self.elements,
            text=self.text,
            metrics=dict(self.metrics or {}),
            preview_qimg=self.preview_qimg,
            data=dict(self.data or {}),
            artifacts=dict(self.artifacts or {}),
        )

    def apply_result(self, value: Any, *, merge_metrics: bool = True) -> "CVFrame":
        result = CVResult.from_any(value)
        frame = self.clone()
        if result.image is not None:
            frame.image = result.image
        if result.mask is not None:
            frame.mask = result.mask
            # Contours are derived from the active mask. If a step replaces the
            # mask without returning refreshed contours, the old contours become stale.
            if result.contours is None:
                frame.contours = None
        if result.contours is not None:
            frame.contours = result.contours
        if result.detections is not None:
            frame.detections = result.detections
        if result.elements is not None:
            frame.elements = result.elements
        if result.text is not None:
            frame.text = result.text
        if result.preview_qimg is not None:
            frame.preview_qimg = result.preview_qimg
        if merge_metrics and result.metrics:
            frame.metrics.update(dict(result.metrics or {}))
        if result.data:
            extra = dict(result.data or {})
            frame.data.update(extra)
            if frame.detections is None:
                frame.detections = _extract_structured_value(extra, "detections")
            if frame.elements is None:
                frame.elements = _extract_structured_value(extra, "elements")
            if frame.text is None:
                frame.text = _extract_structured_value(extra, "text", "ocr_text", "recognized_text")
        if result.artifacts:
            frame.artifacts.update(dict(result.artifacts or {}))
        return frame
