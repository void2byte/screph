from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, Optional, Tuple

import numpy as np
from PySide6.QtGui import QImage

from .contracts import (
    CVPayloadEnvelope,
    CVPayloadIssue,
    CVPayloadState,
    CVPayloadStatus,
    CVSpatialBehavior,
)
from .spatial import (
    CVSpatialUpdate,
    FRAME_SOURCE_IDENTITY_DATA_KEY,
    SPATIAL_STATE_DATA_KEY,
    ensure_spatial_state,
    image_shape,
    write_spatial_state,
)
from .presentation_policy import CVPresentationSupport
from .operation_discovery import CVOperationDiscovery
from ...programmable.values import CVValuePayload


class CVExecutionMode(str, Enum):
    UI = "ui"
    PIPELINE = "pipeline"
    POINT_PROMPT = "point_prompt"


class CVResultStatus(str, Enum):
    OK = "ok"
    OK_EMPTY = "ok_empty"
    PREVIEW_ONLY = "preview_only"
    USER_CONFIG_ERROR = "user_config_error"
    RUNTIME_ERROR = "runtime_error"
    DEVELOPER_BUG = "developer_bug"


class CVDataKind(str, Enum):
    IMAGE = "image"
    MASK = "mask"
    CONTOURS = "contours"
    DETECTIONS = "detections"
    ELEMENTS = "elements"
    VALUES = "values"
    TEXT = "text"
    PREVIEW = "preview"
    METRICS = "metrics"
    ARTIFACTS = "artifacts"
    POINT_PROMPT = "point_prompt"
    TRANSFORM_2D = "transform_2d"


class CVNodeFamily(str, Enum):
    GENERAL = "general"
    IMAGE_TO_MASK = "image_to_mask"
    IMAGE_TO_CONTOURS = "image_to_contours"
    IMAGE_TO_DETECTIONS = "image_to_detections"
    IMAGE_TO_ELEMENTS = "image_to_elements"
    IMAGE_TO_TEXT = "image_to_text"
    IMAGE_TO_IMAGE = "image_to_image"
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
    multi_input: bool = False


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
    discovery: CVOperationDiscovery = field(default_factory=CVOperationDiscovery)
    family: CVNodeFamily | str = CVNodeFamily.GENERAL
    inputs: Tuple[CVInputPort, ...] = ()
    outputs: Tuple[CVOutputPort, ...] = ()
    supports_ui: bool = True
    supports_pipeline: bool = True
    supports_point_prompt: bool = False
    pipeline_only: bool = False
    terminal_in_pipeline: bool = False
    changes_geometry: bool = False
    supports_headless: bool = False
    replace_derived_payloads: bool = False
    presentation_support: CVPresentationSupport | str = CVPresentationSupport.NONE
    presentation_requirements: Tuple[str, ...] = ()
    settings_dependency_keys: Tuple[str, ...] = ()
    resource_requirements: Tuple[str, ...] = ()
    seed_requirement: str = ""
    spatial_behavior: CVSpatialBehavior = field(
        default_factory=CVSpatialBehavior
    )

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
    x: float
    y: float
    label: int = 1
    space: str = "base_roi"
    id: str = ""

    def as_tuple(self) -> tuple[int, int]:
        return int(round(float(self.x))), int(round(float(self.y)))

    def as_clamped_tuple(self, width: int, height: int) -> tuple[int, int]:
        max_x = max(int(width) - 1, 0)
        max_y = max(int(height) - 1, 0)
        x = max(0, min(int(round(float(self.x))), max_x))
        y = max(0, min(int(round(float(self.y))), max_y))
        return x, y

    def as_float_tuple(self) -> tuple[float, float]:
        return float(self.x), float(self.y)

    def to_data(self) -> Dict[str, Any]:
        return {
            "x": float(self.x),
            "y": float(self.y),
            "label": int(self.label),
            "space": str(self.space or "base_roi"),
            "id": str(self.id or ""),
        }


@dataclass
class CVExecutionContext:
    mode: CVExecutionMode = CVExecutionMode.UI
    panel: Any = None
    force_save: bool = False
    step_id: str = ""
    step_type: str = ""
    connected_inputs: Any = None
    checkpoint: Any = None
    allow_custom_execution: bool = False
    allow_python_code_preview: bool = False
    python_executable: str | None = None


def _extract_structured_value(payload: Dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in payload and payload.get(key) is not None:
            return payload.get(key)
    return None


_STATUS_SEVERITY = {
    CVResultStatus.OK: 0,
    CVResultStatus.OK_EMPTY: 0,
    CVResultStatus.PREVIEW_ONLY: 0,
    CVResultStatus.USER_CONFIG_ERROR: 10,
    CVResultStatus.RUNTIME_ERROR: 20,
    CVResultStatus.DEVELOPER_BUG: 30,
}


def coerce_result_status(
    value: Any,
    *,
    default: CVResultStatus = CVResultStatus.OK,
) -> CVResultStatus:
    if isinstance(value, CVResultStatus):
        return value
    text = str(value or "").strip().lower()
    if not text:
        return default
    for status in CVResultStatus:
        if text == status.value or text == status.name.lower():
            return status
    return default


def is_problem_status(value: Any) -> bool:
    status = coerce_result_status(value)
    return _STATUS_SEVERITY.get(status, 0) >= _STATUS_SEVERITY[CVResultStatus.USER_CONFIG_ERROR]


def merge_result_status(*values: Any) -> CVResultStatus:
    best = CVResultStatus.OK
    best_score = _STATUS_SEVERITY[best]
    has_problem = False
    for value in values:
        status = coerce_result_status(value)
        score = _STATUS_SEVERITY.get(status, 0)
        if score >= _STATUS_SEVERITY[CVResultStatus.USER_CONFIG_ERROR]:
            if not has_problem or score > best_score:
                best = status
                best_score = score
            has_problem = True
        elif not has_problem:
            best = status
            best_score = score
    return best


def _has_primary_payload(
    *,
    image: Any = None,
    mask: Any = None,
    contours: Any = None,
    detections: Any = None,
    elements: Any = None,
    text: Any = None,
) -> bool:
    # Cheap answers first: a frame-sized mask is scanned only when nothing else decides.
    return (
        image is not None
        or text not in (None, "")
        or _has_nonempty_payload(detections)
        or _has_nonempty_payload(elements)
        or _has_nonempty_payload(contours)
        or _has_nonempty_payload(mask)
    )


def _has_nonempty_payload(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, np.ndarray):
        if value.size <= 0:
            return False
        try:
            return bool(np.any(value))
        except Exception:
            return True
    if isinstance(value, dict):
        for key in ("count", "objects", "total"):
            if key in value:
                try:
                    return float(value.get(key) or 0) > 0
                except Exception:
                    return bool(value.get(key))
        for key in ("items", "detections", "elements", "contours"):
            if key in value:
                return _has_nonempty_payload(value.get(key))
        return bool(value)
    try:
        return bool(value)
    except Exception:
        return True


def _has_empty_payload_marker(
    *,
    mask: Any = None,
    contours: Any = None,
    detections: Any = None,
    elements: Any = None,
) -> bool:
    return any(
        value is not None and not _has_nonempty_payload(value)
        for value in (detections, elements, contours, mask)
    )


def _infer_status_from_payload(
    *,
    image: Any = None,
    mask: Any = None,
    contours: Any = None,
    detections: Any = None,
    elements: Any = None,
    values: CVValuePayload | None = None,
    text: Any = None,
    preview_qimg: Any = None,
    metrics: Optional[Dict[str, Any]] = None,
) -> CVResultStatus:
    metrics_map = dict(metrics or {})
    if str(metrics_map.get("error") or "").strip():
        return CVResultStatus.RUNTIME_ERROR
    if values is not None:
        return CVResultStatus.OK
    if _has_primary_payload(
        image=image,
        mask=mask,
        contours=contours,
        detections=detections,
        elements=elements,
        text=text,
    ):
        return CVResultStatus.OK
    if _has_empty_payload_marker(
        mask=mask,
        contours=contours,
        detections=detections,
        elements=elements,
    ):
        return CVResultStatus.OK_EMPTY
    if preview_qimg is not None:
        return CVResultStatus.PREVIEW_ONLY
    return CVResultStatus.OK_EMPTY


@dataclass(frozen=True)
class CVIssue:
    message: str
    status: CVResultStatus | str = CVResultStatus.RUNTIME_ERROR
    code: str = ""
    source: str = ""
    details: Dict[str, Any] = field(default_factory=dict)

    def normalized_status(self) -> CVResultStatus:
        return coerce_result_status(self.status, default=CVResultStatus.RUNTIME_ERROR)

    def to_data(self) -> Dict[str, Any]:
        return {
            "status": self.normalized_status().value,
            "code": str(self.code or ""),
            "message": str(self.message or ""),
            "source": str(self.source or ""),
            "details": dict(self.details or {}),
        }

    @classmethod
    def from_any(
        cls,
        value: Any,
        *,
        default_status: CVResultStatus = CVResultStatus.RUNTIME_ERROR,
    ) -> "CVIssue":
        if isinstance(value, cls):
            return value
        if isinstance(value, dict):
            return cls(
                message=str(value.get("message") or value.get("error") or ""),
                status=coerce_result_status(
                    value.get("status"),
                    default=default_status,
                ),
                code=str(value.get("code") or ""),
                source=str(value.get("source") or ""),
                details=dict(value.get("details", {}) or {}),
            )
        return cls(message=str(value or ""), status=default_status)


def normalize_issues(value: Any) -> Tuple[CVIssue, ...]:
    if value is None:
        return ()
    if isinstance(value, CVIssue):
        return (value,)
    if isinstance(value, dict):
        return (CVIssue.from_any(value),)
    if isinstance(value, (list, tuple)):
        issues = []
        for item in value:
            issue = CVIssue.from_any(item)
            if str(issue.message or "").strip():
                issues.append(issue)
        return tuple(issues)
    issue = CVIssue.from_any(value)
    if not str(issue.message or "").strip():
        return ()
    return (issue,)


@dataclass
class CVResult:
    """Unified method result with optional structured payloads."""

    image: Optional[np.ndarray] = None
    mask: Optional[np.ndarray] = None
    contours: Any = None
    detections: Any = None
    elements: Any = None
    values: CVValuePayload | None = None
    text: Any = None
    metrics: Dict[str, Any] = field(default_factory=dict)
    preview_qimg: Optional[QImage] = None
    data: Dict[str, Any] = field(default_factory=dict)
    artifacts: Dict[str, Any] = field(default_factory=dict)
    preserve_derived_payloads: bool = False
    replace_derived_payloads: bool = False
    stop_pipeline: bool = False
    stop_reason: str = ""
    spatial_update: Any = None
    status: CVResultStatus | str | None = None
    issues: Tuple[CVIssue, ...] = ()
    # Named outputs belong to the producing graph node. A CVFrame only has
    # one slot per kind and cannot carry two independent masks, images, etc.
    port_outputs: Dict[str, Any] | None = None

    @classmethod
    def from_any(cls, value: Any) -> "CVResult":
        if isinstance(value, cls):
            return value
        if value is None:
            return cls()
        raise TypeError(f"Unsupported CV result type: {type(value)!r}")

    @classmethod
    def failure(
        cls,
        message: str,
        *,
        status: CVResultStatus | str = CVResultStatus.RUNTIME_ERROR,
        code: str = "runtime_error",
        source: str = "",
        metrics: Optional[Dict[str, Any]] = None,
        details: Optional[Dict[str, Any]] = None,
        **payload: Any,
    ) -> "CVResult":
        metrics_map = dict(metrics or {})
        error_text = str(message or "").strip()
        if error_text:
            metrics_map.setdefault("error", error_text)
        issue = CVIssue(
            error_text,
            status=coerce_result_status(status, default=CVResultStatus.RUNTIME_ERROR),
            code=str(code or ""),
            source=str(source or ""),
            details=dict(details or {}),
        )
        return cls(
            metrics=metrics_map,
            status=issue.normalized_status(),
            issues=(issue,) if error_text else (),
            **payload,
        )

    @classmethod
    def empty(
        cls,
        *,
        metrics: Optional[Dict[str, Any]] = None,
        status: CVResultStatus | str = CVResultStatus.OK_EMPTY,
        **payload: Any,
    ) -> "CVResult":
        return cls(
            metrics=dict(metrics or {}),
            status=coerce_result_status(status, default=CVResultStatus.OK_EMPTY),
            **payload,
        )

    def normalized_status(self) -> CVResultStatus:
        if self.status is not None:
            return coerce_result_status(self.status)
        return _infer_status_from_payload(
            image=self.image,
            mask=self.mask,
            contours=self.contours,
            detections=self.detections,
            elements=self.elements,
            values=self.values,
            text=self.text,
            preview_qimg=self.preview_qimg,
            metrics=self.metrics,
        )

    def normalized_issues(self) -> Tuple[CVIssue, ...]:
        issues = normalize_issues(self.issues)
        if issues:
            return issues
        status = self.normalized_status()
        error_text = str(dict(self.metrics or {}).get("error") or "").strip()
        if is_problem_status(status) and error_text:
            return (CVIssue(error_text, status=status, code="method_error"),)
        return ()

    def issue_data(self) -> list[Dict[str, Any]]:
        return [issue.to_data() for issue in self.normalized_issues()]


@dataclass
class CVFrame:
    image: Optional[np.ndarray] = None
    base_image: Optional[np.ndarray] = None
    mask: Optional[np.ndarray] = None
    contours: Any = None
    detections: Any = None
    elements: Any = None
    values: CVValuePayload | None = None
    text: Any = None
    preview_qimg: Optional[QImage] = None
    metrics: Dict[str, Any] = field(default_factory=dict)
    data: Dict[str, Any] = field(default_factory=dict)
    artifacts: Dict[str, Any] = field(default_factory=dict)
    prompt: Dict[str, Any] = field(default_factory=dict)
    status: CVResultStatus | str | None = None
    issues: Tuple[CVIssue, ...] = ()

    @classmethod
    def from_roi_image(
        cls,
        roi_img: Optional[np.ndarray],
        *,
        source_identity: Dict[str, Any] | None = None,
    ) -> "CVFrame":
        data = write_spatial_state(
            {},
            ensure_spatial_state({}, base_image=roi_img, current_image=roi_img),
        )
        if source_identity:
            data[FRAME_SOURCE_IDENTITY_DATA_KEY] = dict(source_identity)
        return cls(image=roi_img, base_image=roi_img, data=data)

    @classmethod
    def from_pipeline_state(cls, state: Optional[Dict[str, Any]]) -> "CVFrame":
        raw = dict(state or {})
        data = dict(raw.get("data", {}) or {})
        if SPATIAL_STATE_DATA_KEY not in data:
            data = write_spatial_state(
                data,
                ensure_spatial_state(
                    data,
                    base_image=raw.get("base_img") if raw.get("base_img") is not None else raw.get("img"),
                    current_image=raw.get("img"),
                ),
            )
        return cls(
            image=raw.get("img"),
            base_image=raw.get("base_img") if raw.get("base_img") is not None else raw.get("img"),
            mask=raw.get("mask"),
            contours=raw.get("contours"),
            detections=raw.get("detections"),
            elements=raw.get("elements"),
            values=raw.get("values"),
            text=raw.get("text"),
            preview_qimg=raw.get("preview_qimg"),
            metrics=dict(raw.get("metrics", {}) or {}),
            data=data,
            artifacts=dict(raw.get("artifacts", {}) or {}),
            prompt=dict(raw.get("prompt", {}) or {}),
            status=raw.get("status"),
            issues=normalize_issues(raw.get("issues")),
        )

    def clone(self) -> "CVFrame":
        return CVFrame(
            image=self.image,
            base_image=self.base_image,
            mask=self.mask,
            contours=self.contours,
            detections=self.detections,
            elements=self.elements,
            values=self.values,
            text=self.text,
            preview_qimg=self.preview_qimg,
            metrics=dict(self.metrics or {}),
            data=dict(self.data or {}),
            artifacts=dict(self.artifacts or {}),
            prompt=dict(self.prompt or {}),
            status=self.status,
            issues=normalize_issues(self.issues),
        )

    @property
    def working_image(self) -> Optional[np.ndarray]:
        if self.image is not None:
            return self.image
        return self.base_image

    def with_working_image(self, image: Optional[np.ndarray]) -> "CVFrame":
        previous_image = self.working_image
        frame = self.clone()
        frame.image = image
        if frame.base_image is None:
            frame.base_image = image
        spatial_state = ensure_spatial_state(
            frame.data,
            base_image=frame.base_image,
            current_image=frame.working_image,
        )
        if frame.working_image is not previous_image:
            spatial_state = spatial_state.with_content_update(
                current_shape=image_shape(frame.working_image)
            )
        frame.data = write_spatial_state(frame.data, spatial_state)
        return frame

    def set_point_prompt(self, x: float, y: float, *, label: int = 1, space: str = "base_roi") -> None:
        self.prompt["point"] = CVPointPrompt(
            float(x),
            float(y),
            label=int(label),
            space=str(space or "base_roi"),
        )

    def get_point_prompt(self) -> Optional[CVPointPrompt]:
        point = self.prompt.get("point")
        if isinstance(point, CVPointPrompt):
            return point
        if isinstance(point, (tuple, list)) and len(point) >= 2:
            try:
                label = int(point[2]) if len(point) >= 3 else 1
                return CVPointPrompt(float(point[0]), float(point[1]), label=label)
            except Exception:
                return None
        if isinstance(point, dict):
            try:
                return CVPointPrompt(
                    float(point.get("x")),
                    float(point.get("y")),
                    label=int(point.get("label", 1) or 1),
                    space=str(point.get("space") or "base_roi"),
                    id=str(point.get("id") or ""),
                )
            except Exception:
                return None
        return None

    def resolve_point_prompt_for_current(self) -> tuple[CVPointPrompt, Dict[str, Any]]:
        point = self.get_point_prompt()
        if point is None:
            raise ValueError("Point prompt mode requires frame.prompt['point']")
        image = self.working_image
        if image is None:
            raise ValueError("Point prompt mode requires input image")

        spatial_state = ensure_spatial_state(
            self.data,
            base_image=self.base_image,
            current_image=image,
        )
        source_space = str(getattr(point, "space", "base_roi") or "base_roi").strip()
        prompt_xy = np.array([[float(point.x), float(point.y)]], dtype=np.float64)
        if source_space == "base_roi":
            base_xy = prompt_xy
            current_xy = spatial_state.map_points_base_to_current(base_xy)
        elif source_space == "current":
            current_xy = prompt_xy
            base_xy = spatial_state.map_points_current_to_base(current_xy)
        else:
            raise ValueError(f"Unsupported point prompt coordinate space: {source_space!r}")
        base_xy = np.asarray(base_xy, dtype=np.float64).reshape(1, 2)
        current_xy = np.asarray(current_xy, dtype=np.float64).reshape(1, 2)

        height, width = image.shape[:2]
        valid = bool(
            np.isfinite(current_xy).all()
            and 0.0 <= float(current_xy[0, 0]) < float(width)
            and 0.0 <= float(current_xy[0, 1]) < float(height)
        )
        resolved = CVPointPrompt(
            float(current_xy[0, 0]),
            float(current_xy[0, 1]),
            label=int(getattr(point, "label", 1) or 1),
            space="current",
            id=str(getattr(point, "id", "") or ""),
        )
        metadata = {
            "prompt_space_from": source_space,
            "prompt_space_to": "current",
            "prompt_base_xy": [float(base_xy[0, 0]), float(base_xy[0, 1])],
            "prompt_current_xy": [float(current_xy[0, 0]), float(current_xy[0, 1])],
            "prompt_valid": valid,
            "prompt_label": int(getattr(point, "label", 1) or 1),
            "prompt_spatial_generation": int(spatial_state.spatial_generation),
            "prompt_current_shape": tuple(int(item) for item in image_shape(image)),
        }
        return resolved, metadata

    def to_pipeline_state(self) -> Dict[str, Any]:
        return {
            "img": self.image,
            "base_img": self.base_image if self.base_image is not None else self.image,
            "mask": self.mask,
            "contours": self.contours,
            "detections": self.detections,
            "elements": self.elements,
            "values": self.values,
            "text": self.text,
            "preview_qimg": self.preview_qimg,
            "metrics": dict(self.metrics or {}),
            "data": dict(self.data or {}),
            "artifacts": dict(self.artifacts or {}),
            "prompt": self._prompt_to_data(),
            "status": self.normalized_status().value,
            "issues": [issue.to_data() for issue in self.normalized_issues()],
        }

    def _prompt_to_data(self) -> Dict[str, Any]:
        payload = dict(self.prompt or {})
        point = self.get_point_prompt()
        if point is not None:
            payload["point"] = point.to_data()
        return payload

    def to_cv_result(self) -> CVResult:
        return CVResult(
            image=self.image,
            mask=self.mask,
            contours=self.contours,
            detections=self.detections,
            elements=self.elements,
            values=self.values,
            text=self.text,
            metrics=dict(self.metrics or {}),
            preview_qimg=self.preview_qimg,
            data=dict(self.data or {}),
            artifacts=dict(self.artifacts or {}),
            status=self.normalized_status(),
            issues=self.normalized_issues(),
        )

    def normalized_status(self) -> CVResultStatus:
        inferred = _infer_status_from_payload(
            image=self.image,
            mask=self.mask,
            contours=self.contours,
            detections=self.detections,
            elements=self.elements,
            values=self.values,
            text=self.text,
            preview_qimg=self.preview_qimg,
            metrics=self.metrics,
        )
        if self.status is None:
            return inferred
        if self.status is not None:
            explicit = coerce_result_status(self.status)
            if is_problem_status(explicit):
                return explicit
            if explicit != CVResultStatus.OK:
                return explicit
        return inferred

    def normalized_issues(self) -> Tuple[CVIssue, ...]:
        issues = normalize_issues(self.issues)
        if issues:
            return issues
        status = self.normalized_status()
        error_text = str(dict(self.metrics or {}).get("error") or "").strip()
        if is_problem_status(status) and error_text:
            return (CVIssue(error_text, status=status, code="frame_error"),)
        return ()

    def add_issue(self, issue: Any) -> None:
        normalized = CVIssue.from_any(issue)
        if not str(normalized.message or "").strip():
            return
        existing = list(normalize_issues(self.issues))
        key = (
            normalized.normalized_status().value,
            str(normalized.code or ""),
            str(normalized.message or ""),
            str(normalized.source or ""),
        )
        existing_keys = {
            (
                item.normalized_status().value,
                str(item.code or ""),
                str(item.message or ""),
                str(item.source or ""),
            )
            for item in existing
        }
        if key not in existing_keys:
            existing.append(normalized)
        self.issues = tuple(existing)
        self.status = merge_result_status(self.status, normalized.normalized_status())

    def issue_data(self) -> list[Dict[str, Any]]:
        return [issue.to_data() for issue in self.normalized_issues()]

    def metrics_with_status(self) -> Dict[str, Any]:
        metrics = dict(self.metrics or {})
        metrics["cv_status"] = self.normalized_status().value
        issues = self.issue_data()
        if issues:
            metrics["cv_issues"] = issues
        return metrics

    def apply_result(self, value: Any, *, merge_metrics: bool = True) -> "CVFrame":
        result = CVResult.from_any(value)
        frame = self.clone()
        if not result.replace_derived_payloads:
            frame.data.pop("declared_result_kinds", None)
        if result.replace_derived_payloads:
            # Custom methods publish exactly their declared payloads. Retain
            # spatial/source provenance, but never leak prior derived results.
            for kind in ("mask", "contours", "detections", "elements", "values", "text", "preview_qimg"):
                setattr(frame, kind, None)
        result_status = result.normalized_status()
        result_issues = result.normalized_issues()
        frame.status = merge_result_status(frame.status, result_status)
        if result_issues:
            frame.issues = (*frame.normalized_issues(), *result_issues)
        spatial_update = CVSpatialUpdate.from_any(getattr(result, "spatial_update", None))
        if spatial_update is None:
            spatial_update = CVSpatialUpdate.from_any(
                dict(getattr(result, "data", {}) or {}).get("spatial_update")
            )
        if result.image is not None:
            previous_shape = image_shape(self.working_image)
            result_shape = image_shape(result.image)
            if (
                spatial_update is None
                and len(previous_shape) >= 2
                and len(result_shape) >= 2
                and tuple(result_shape[:2]) != tuple(previous_shape[:2])
            ):
                raise ValueError(
                    "CV method changed image geometry without returning spatial_update."
                )
            frame.image = result.image
            spatial_state = ensure_spatial_state(
                frame.data,
                base_image=frame.base_image,
                current_image=self.working_image,
            )
            if spatial_update is not None:
                spatial_state = spatial_state.apply_update(spatial_update)
            else:
                spatial_state = spatial_state.with_content_update(
                    current_shape=image_shape(result.image)
                )
            frame.data = write_spatial_state(frame.data, spatial_state)
            if not bool(getattr(result, "preserve_derived_payloads", False)):
                if result.mask is None:
                    frame.mask = None
                if result.contours is None:
                    frame.contours = None
                if result.detections is None:
                    frame.detections = None
                if result.elements is None:
                    frame.elements = None
                if result.values is None:
                    frame.values = None
                if result.text is None:
                    frame.text = None
        elif spatial_update is not None:
            spatial_state = ensure_spatial_state(
                frame.data,
                base_image=frame.base_image,
                current_image=frame.working_image,
            ).apply_update(spatial_update)
            frame.data = write_spatial_state(frame.data, spatial_state)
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
        if result.values is not None:
            frame.values = result.values
        if result.text is not None:
            frame.text = result.text
        if result.preview_qimg is not None:
            frame.preview_qimg = result.preview_qimg
        if merge_metrics and result.metrics:
            frame.metrics.update(dict(result.metrics or {}))
        if result.data:
            extra = dict(result.data or {})
            extra.pop(SPATIAL_STATE_DATA_KEY, None)
            extra.pop("spatial_update", None)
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
