"""Qt-free binary-mask correction and explicit Geometry V1 vectorization."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
import hashlib
import json
from types import MappingProxyType
from typing import Any, Callable, Iterable, Mapping
import uuid

import cv2
import numpy as np

from screen_selector.selector.domain.geometry import GeometryKind, GeometryV1


REGION_CORRECTION_ARTIFACT_SCHEMA = "cv-region-correction-artifact.v1"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _plain(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_plain(item) for item in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    raise TypeError(f"Region correction metadata is not JSON-safe: {type(value).__name__}.")


def _frozen_mapping(value: Mapping[str, Any] | None) -> Mapping[str, Any]:
    return MappingProxyType(_plain(value or {}))


def _canonical_json(value: Any) -> bytes:
    return json.dumps(
        _plain(value),
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


class RegionCorrectionIssueCode(StrEnum):
    INVALID_MASK = "region_correction_invalid_mask"
    DIMENSION_BUDGET_EXCEEDED = "region_correction_dimension_budget_exceeded"
    DECODED_BYTE_BUDGET_EXCEEDED = "region_correction_decoded_byte_budget_exceeded"
    HISTORY_BUDGET_EXCEEDED = "region_correction_history_budget_exceeded"
    STROKE_BUDGET_EXCEEDED = "region_correction_stroke_budget_exceeded"
    STALE_SESSION = "region_correction_stale_session"
    CANCELLED = "region_correction_cancelled"
    EMPTY_MASK = "region_correction_empty_mask"
    HOLES_REQUIRE_DECISION = "region_correction_holes_require_decision"
    POINT_BUDGET_EXCEEDED = "region_vectorization_point_budget_exceeded"


class RegionCorrectionError(RuntimeError):
    def __init__(self, code: RegionCorrectionIssueCode | str, message: str) -> None:
        self.code = RegionCorrectionIssueCode(code)
        super().__init__(str(message or self.code.value))


class RegionCorrectionOperation(StrEnum):
    ADD = "add"
    SUBTRACT = "subtract"
    REMOVE_ISLANDS = "remove_islands"
    FILL_HOLES = "fill_holes"
    MIN_COMPONENT = "min_component"
    SIMPLIFY = "simplify"


@dataclass(frozen=True, slots=True)
class RegionCorrectionBudget:
    max_width: int = 8192
    max_height: int = 8192
    max_decoded_bytes: int = 64 * 1024 * 1024
    max_history_bytes: int = 32 * 1024 * 1024
    max_strokes: int = 512
    max_vector_points: int = 8192

    def __post_init__(self) -> None:
        if min(
            self.max_width,
            self.max_height,
            self.max_decoded_bytes,
            self.max_history_bytes,
            self.max_strokes,
            self.max_vector_points,
        ) <= 0:
            raise ValueError("Region correction budgets must be positive.")


@dataclass(frozen=True, slots=True)
class RegionCorrectionArtifactV1:
    base_candidate_digest: str
    corrected_artifact_ref: str
    corrected_sha256: str
    width: int
    height: int
    source_token: Mapping[str, Any]
    operation_summary: tuple[Mapping[str, Any], ...]
    created_at: str = field(default_factory=_utc_now)
    schema_version: str = REGION_CORRECTION_ARTIFACT_SCHEMA

    def __post_init__(self) -> None:
        if self.schema_version != REGION_CORRECTION_ARTIFACT_SCHEMA:
            raise ValueError("Unsupported region correction artifact schema.")
        for name, value in (
            ("base_candidate_digest", self.base_candidate_digest),
            ("corrected_artifact_ref", self.corrected_artifact_ref),
            ("corrected_sha256", self.corrected_sha256),
            ("created_at", self.created_at),
        ):
            if not str(value or "").strip():
                raise ValueError(f"Region correction {name} is required.")
        if len(self.base_candidate_digest) != 64 or len(self.corrected_sha256) != 64:
            raise ValueError("Region correction digests must be SHA-256 values.")
        if int(self.width) <= 0 or int(self.height) <= 0:
            raise ValueError("Region correction dimensions must be positive.")
        token = _frozen_mapping(self.source_token)
        if not token:
            raise ValueError("Region correction source_token is required.")
        summary = tuple(_frozen_mapping(item) for item in self.operation_summary)
        object.__setattr__(self, "base_candidate_digest", self.base_candidate_digest.strip())
        object.__setattr__(self, "corrected_artifact_ref", self.corrected_artifact_ref.strip())
        object.__setattr__(self, "corrected_sha256", self.corrected_sha256.strip())
        object.__setattr__(self, "width", int(self.width))
        object.__setattr__(self, "height", int(self.height))
        object.__setattr__(self, "source_token", token)
        object.__setattr__(self, "operation_summary", summary)
        object.__setattr__(self, "created_at", self.created_at.strip())

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "RegionCorrectionArtifactV1":
        expected = {
            "schema_version",
            "base_candidate_digest",
            "corrected_artifact_ref",
            "corrected_sha256",
            "width",
            "height",
            "source_token",
            "operation_summary",
            "created_at",
        }
        if not isinstance(payload, Mapping) or set(payload) != expected:
            raise ValueError("Region correction artifact payload keys are invalid.")
        source_token = payload["source_token"]
        summary = payload["operation_summary"]
        if not isinstance(source_token, Mapping) or not isinstance(summary, (list, tuple)):
            raise TypeError("Region correction token/summary payloads have invalid types.")
        if any(not isinstance(item, Mapping) for item in summary):
            raise TypeError("Region correction operation summary rows must be objects.")
        return cls(
            schema_version=str(payload["schema_version"]),
            base_candidate_digest=str(payload["base_candidate_digest"]),
            corrected_artifact_ref=str(payload["corrected_artifact_ref"]),
            corrected_sha256=str(payload["corrected_sha256"]),
            width=int(payload["width"]),
            height=int(payload["height"]),
            source_token=dict(source_token),
            operation_summary=tuple(dict(item) for item in summary),
            created_at=str(payload["created_at"]),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "base_candidate_digest": self.base_candidate_digest,
            "corrected_artifact_ref": self.corrected_artifact_ref,
            "corrected_sha256": self.corrected_sha256,
            "width": self.width,
            "height": self.height,
            "source_token": _plain(self.source_token),
            "operation_summary": [_plain(item) for item in self.operation_summary],
            "created_at": self.created_at,
        }


@dataclass(frozen=True, slots=True)
class _SparseMaskDelta:
    operation: RegionCorrectionOperation
    x: int
    y: int
    width: int
    height: int
    before_bits: bytes
    after_bits: bytes
    changed_pixels: int
    metadata: Mapping[str, Any]

    @property
    def byte_size(self) -> int:
        return len(self.before_bits) + len(self.after_bits) + len(_canonical_json(self.metadata)) + 64

    def _decode(self, payload: bytes) -> np.ndarray:
        count = self.width * self.height
        bits = np.unpackbits(np.frombuffer(payload, dtype=np.uint8), count=count)
        return (bits.reshape(self.height, self.width) * 255).astype(np.uint8)

    def apply_before(self, target: np.ndarray) -> None:
        target[self.y : self.y + self.height, self.x : self.x + self.width] = self._decode(
            self.before_bits
        )

    def apply_after(self, target: np.ndarray) -> None:
        target[self.y : self.y + self.height, self.x : self.x + self.width] = self._decode(
            self.after_bits
        )


def _binary_mask(value: Any) -> np.ndarray:
    array = np.asarray(value)
    if array.ndim == 3 and array.shape[2] == 1:
        array = array[:, :, 0]
    if array.ndim != 2 or array.size <= 0:
        raise RegionCorrectionError(
            RegionCorrectionIssueCode.INVALID_MASK,
            "Region correction requires a non-empty 2D binary mask.",
        )
    return np.ascontiguousarray(np.where(array > 0, 255, 0).astype(np.uint8))


def encode_binary_mask_png(mask: Any) -> bytes:
    normalized = _binary_mask(mask)
    ok, encoded = cv2.imencode(".png", normalized)
    if not ok:
        raise RegionCorrectionError(
            RegionCorrectionIssueCode.INVALID_MASK,
            "Failed to encode the corrected binary mask.",
        )
    return bytes(encoded)


def decode_binary_mask_png(payload: bytes) -> np.ndarray:
    if not isinstance(payload, (bytes, bytearray)) or not payload:
        raise RegionCorrectionError(
            RegionCorrectionIssueCode.INVALID_MASK,
            "Corrected mask artifact is empty.",
        )
    decoded = cv2.imdecode(np.frombuffer(payload, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
    return _binary_mask(decoded)


class RegionCorrectionSession:
    """Transient binary correction with bounded sparse local undo/redo."""

    def __init__(
        self,
        base_mask: Any,
        *,
        base_candidate_digest: str,
        source_token: Mapping[str, Any],
        pane_id: str,
        mode_revision: str,
        budget: RegionCorrectionBudget | None = None,
    ) -> None:
        self.budget = budget or RegionCorrectionBudget()
        mask = _binary_mask(base_mask)
        height, width = mask.shape
        if width > self.budget.max_width or height > self.budget.max_height:
            raise RegionCorrectionError(
                RegionCorrectionIssueCode.DIMENSION_BUDGET_EXCEEDED,
                "Region correction mask dimensions exceed the configured budget.",
            )
        if mask.nbytes > self.budget.max_decoded_bytes:
            raise RegionCorrectionError(
                RegionCorrectionIssueCode.DECODED_BYTE_BUDGET_EXCEEDED,
                "Region correction decoded mask exceeds the configured byte budget.",
            )
        digest = str(base_candidate_digest or "").strip()
        if len(digest) != 64:
            raise ValueError("Region correction base_candidate_digest must be SHA-256.")
        token = _plain(source_token)
        if not token:
            raise ValueError("Region correction source_token is required.")
        self.base_candidate_digest = digest
        self.source_token = MappingProxyType(token)
        self.pane_id = str(pane_id or "").strip()
        self.mode_revision = str(mode_revision or "").strip()
        if not self.pane_id or not self.mode_revision:
            raise ValueError("Region correction pane_id and mode_revision are required.")
        self.session_id = uuid.uuid4().hex
        self._base = mask.copy()
        self._mask = mask.copy()
        self._undo: list[_SparseMaskDelta] = []
        self._redo: list[_SparseMaskDelta] = []
        self._history_bytes = 0
        self._cancelled = False

    @property
    def history_bytes(self) -> int:
        return self._history_bytes

    @property
    def stroke_count(self) -> int:
        return len(self._undo)

    @property
    def can_undo(self) -> bool:
        return bool(self._undo) and not self._cancelled

    @property
    def can_redo(self) -> bool:
        return bool(self._redo) and not self._cancelled

    def snapshot(self) -> np.ndarray:
        self._require_open()
        value = self._mask.copy()
        value.setflags(write=False)
        return value

    def ensure_current(
        self,
        *,
        pane_id: str,
        mode_revision: str,
        source_token: Mapping[str, Any],
    ) -> None:
        self._require_open()
        if (
            str(pane_id or "") != self.pane_id
            or str(mode_revision or "") != self.mode_revision
            or _canonical_json(source_token) != _canonical_json(self.source_token)
        ):
            raise RegionCorrectionError(
                RegionCorrectionIssueCode.STALE_SESSION,
                "Region correction became stale after pane, mode, or source change.",
            )

    def apply_binary(
        self,
        stroke_mask: Any,
        operation: RegionCorrectionOperation | str,
        *,
        metadata: Mapping[str, Any] | None = None,
    ) -> bool:
        self._require_open()
        stroke = _binary_mask(stroke_mask)
        if stroke.shape != self._mask.shape:
            raise RegionCorrectionError(
                RegionCorrectionIssueCode.INVALID_MASK,
                "Correction stroke dimensions must match the candidate mask.",
            )
        op = RegionCorrectionOperation(operation)
        if op is RegionCorrectionOperation.ADD:
            updated = cv2.bitwise_or(self._mask, stroke)
        elif op is RegionCorrectionOperation.SUBTRACT:
            updated = cv2.bitwise_and(self._mask, cv2.bitwise_not(stroke))
        else:
            raise ValueError("apply_binary accepts only add or subtract.")
        return self._commit(updated, op, metadata or {})

    def apply_brush(
        self,
        points: Iterable[tuple[float, float]],
        *,
        radius: int,
        operation: RegionCorrectionOperation | str,
    ) -> bool:
        self._require_open()
        radius_value = int(radius)
        if radius_value <= 0:
            raise ValueError("Correction brush radius must be positive.")
        stroke = np.zeros_like(self._mask)
        normalized = tuple((int(round(x)), int(round(y))) for x, y in points)
        if not normalized:
            return False
        for point in normalized:
            cv2.circle(stroke, point, radius_value, 255, thickness=-1)
        return self.apply_binary(
            stroke,
            operation,
            metadata={"radius": radius_value, "point_count": len(normalized)},
        )

    def remove_islands(self, *, max_pixels: int) -> bool:
        self._require_open()
        threshold = int(max_pixels)
        if threshold < 0:
            raise ValueError("Island size threshold must be non-negative.")
        count, labels, stats, _centroids = cv2.connectedComponentsWithStats(
            (self._mask > 0).astype(np.uint8), connectivity=8
        )
        updated = self._mask.copy()
        removed = 0
        for label in range(1, count):
            area = int(stats[label, cv2.CC_STAT_AREA])
            if area <= threshold:
                updated[labels == label] = 0
                removed += 1
        return self._commit(
            updated,
            RegionCorrectionOperation.REMOVE_ISLANDS,
            {"max_pixels": threshold, "removed_components": removed},
        )

    def enforce_min_component(self, *, min_pixels: int) -> bool:
        self._require_open()
        threshold = int(min_pixels)
        if threshold <= 0:
            raise ValueError("Minimum component size must be positive.")
        count, labels, stats, _centroids = cv2.connectedComponentsWithStats(
            (self._mask > 0).astype(np.uint8), connectivity=8
        )
        updated = np.zeros_like(self._mask)
        kept = 0
        for label in range(1, count):
            area = int(stats[label, cv2.CC_STAT_AREA])
            if area >= threshold:
                updated[labels == label] = 255
                kept += 1
        return self._commit(
            updated,
            RegionCorrectionOperation.MIN_COMPONENT,
            {"min_pixels": threshold, "kept_components": kept},
        )

    def fill_holes(self) -> bool:
        self._require_open()
        contours, hierarchy = cv2.findContours(
            self._mask.copy(), cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE
        )
        updated = self._mask.copy()
        filled = 0
        if hierarchy is not None:
            for index, row in enumerate(hierarchy[0]):
                if int(row[3]) >= 0:
                    cv2.drawContours(updated, contours, index, 255, thickness=-1)
                    filled += 1
        return self._commit(
            updated,
            RegionCorrectionOperation.FILL_HOLES,
            {"filled_holes": filled},
        )

    def simplify(self, *, epsilon: float) -> bool:
        self._require_open()
        epsilon_value = float(epsilon)
        if epsilon_value < 0.0:
            raise ValueError("Simplification epsilon must be non-negative.")
        contours, hierarchy = cv2.findContours(
            self._mask.copy(), cv2.RETR_CCOMP, cv2.CHAIN_APPROX_NONE
        )
        updated = np.zeros_like(self._mask)
        retained = 0
        if hierarchy is not None:
            for index, contour in enumerate(contours):
                approx = cv2.approxPolyDP(contour, epsilon_value, True)
                if len(approx) < 3:
                    continue
                color = 255 if int(hierarchy[0][index][3]) < 0 else 0
                cv2.drawContours(updated, [approx], -1, color, thickness=-1)
                retained += 1
        return self._commit(
            updated,
            RegionCorrectionOperation.SIMPLIFY,
            {"epsilon": epsilon_value, "retained_rings": retained},
        )

    def undo(self) -> bool:
        self._require_open()
        if not self._undo:
            return False
        delta = self._undo.pop()
        delta.apply_before(self._mask)
        self._redo.append(delta)
        return True

    def redo(self) -> bool:
        self._require_open()
        if not self._redo:
            return False
        delta = self._redo.pop()
        delta.apply_after(self._mask)
        self._undo.append(delta)
        return True

    def cancel(self) -> np.ndarray:
        self._require_open()
        self._cancelled = True
        value = self._base.copy()
        value.setflags(write=False)
        return value

    def build_artifact(
        self,
        *,
        corrected_artifact_ref: str,
    ) -> tuple[RegionCorrectionArtifactV1, bytes]:
        self._require_open()
        encoded = encode_binary_mask_png(self._mask)
        digest = hashlib.sha256(encoded).hexdigest()
        summary = tuple(
            {
                "operation": delta.operation.value,
                "changed_pixels": delta.changed_pixels,
                **_plain(delta.metadata),
            }
            for delta in self._undo
        )
        height, width = self._mask.shape
        return (
            RegionCorrectionArtifactV1(
                base_candidate_digest=self.base_candidate_digest,
                corrected_artifact_ref=corrected_artifact_ref,
                corrected_sha256=digest,
                width=width,
                height=height,
                source_token=self.source_token,
                operation_summary=summary,
            ),
            encoded,
        )

    def _require_open(self) -> None:
        if self._cancelled:
            raise RegionCorrectionError(
                RegionCorrectionIssueCode.CANCELLED,
                "Region correction session has been cancelled.",
            )

    def _commit(
        self,
        updated: np.ndarray,
        operation: RegionCorrectionOperation,
        metadata: Mapping[str, Any],
    ) -> bool:
        changed = self._mask != updated
        ys, xs = np.nonzero(changed)
        if not len(xs):
            return False
        if len(self._undo) >= self.budget.max_strokes:
            raise RegionCorrectionError(
                RegionCorrectionIssueCode.STROKE_BUDGET_EXCEEDED,
                "Region correction stroke budget is exhausted.",
            )
        x1, x2 = int(xs.min()), int(xs.max()) + 1
        y1, y2 = int(ys.min()), int(ys.max()) + 1
        before = (self._mask[y1:y2, x1:x2] > 0).reshape(-1)
        after = (updated[y1:y2, x1:x2] > 0).reshape(-1)
        delta = _SparseMaskDelta(
            operation=operation,
            x=x1,
            y=y1,
            width=x2 - x1,
            height=y2 - y1,
            before_bits=np.packbits(before).tobytes(),
            after_bits=np.packbits(after).tobytes(),
            changed_pixels=int(np.count_nonzero(changed)),
            metadata=_frozen_mapping(metadata),
        )
        redo_bytes = sum(item.byte_size for item in self._redo)
        projected = self._history_bytes - redo_bytes + delta.byte_size
        if projected > self.budget.max_history_bytes:
            raise RegionCorrectionError(
                RegionCorrectionIssueCode.HISTORY_BUDGET_EXCEEDED,
                "Region correction local-history byte budget is exhausted.",
            )
        self._history_bytes = projected
        self._redo.clear()
        self._mask = np.ascontiguousarray(updated)
        self._undo.append(delta)
        return True


@dataclass(frozen=True, slots=True)
class RegionVectorCandidate:
    candidate_id: str
    group_id: str
    geometry: GeometryV1
    pixel_area: int


@dataclass(frozen=True, slots=True)
class RegionVectorizationPlan:
    group_id: str
    candidates: tuple[RegionVectorCandidate, ...]
    source_mask_sha256: str
    source_foreground_pixels: int
    simplify_epsilon: float

    def preview(self) -> dict[str, Any]:
        return {
            "schema_version": "cv-region-vectorization-preview.v1",
            "before": {
                "mask_sha256": self.source_mask_sha256,
                "representation": "binary_mask_evidence",
                "foreground_pixels": self.source_foreground_pixels,
            },
            "after": {
                "representation": "geometry_v1_candidates",
                "group_id": self.group_id,
                "candidate_count": len(self.candidates),
                "component_pixel_area": [
                    candidate.pixel_area for candidate in self.candidates
                ],
                "contour_point_count": [
                    len(candidate.geometry.points) for candidate in self.candidates
                ],
                "geometries": [
                    candidate.geometry.to_payload()
                    for candidate in self.candidates
                ],
            },
            "simplify_epsilon": self.simplify_epsilon,
        }

    def to_mode_candidates(
        self,
        *,
        type_id: str = "REGION",
    ) -> tuple[dict[str, Any], ...]:
        """Project independent components as separate refs, never a container."""

        normalized_type = str(type_id or "").strip()
        if not normalized_type:
            raise ValueError("Region vector candidates require a markup type_id.")
        return tuple(
            {
                "candidate_id": candidate.candidate_id,
                "evidence_kind": "region",
                "evidence_id": candidate.candidate_id,
                "type_id": normalized_type,
                "geometry": candidate.geometry.to_payload(),
                "properties": {
                    "candidate_group_id": candidate.group_id,
                    "correction_mask_sha256": self.source_mask_sha256,
                    "pixel_area": candidate.pixel_area,
                },
            }
            for candidate in self.candidates
        )


def vectorize_binary_region(
    mask: Any,
    *,
    origin: tuple[float, float] = (0.0, 0.0),
    source_size: tuple[int, int] | None = None,
    source_revision: str = "",
    group_id: str = "",
    simplify_epsilon: float = 1.0,
    max_points: int = 8192,
    checkpoint: Callable[[], None] | None = None,
) -> RegionVectorizationPlan:
    """Vectorize disconnected components; holes are an explicit blocker."""

    normalized = _binary_mask(mask)
    if not np.any(normalized):
        raise RegionCorrectionError(
            RegionCorrectionIssueCode.EMPTY_MASK,
            "A corrected region cannot be vectorized from an empty mask.",
        )
    contours, hierarchy = cv2.findContours(
        normalized.copy(), cv2.RETR_CCOMP, cv2.CHAIN_APPROX_NONE
    )
    if hierarchy is None:
        raise RegionCorrectionError(
            RegionCorrectionIssueCode.EMPTY_MASK,
            "A corrected region contains no vectorizable component.",
        )
    if any(int(row[3]) >= 0 for row in hierarchy[0]):
        raise RegionCorrectionError(
            RegionCorrectionIssueCode.HOLES_REQUIRE_DECISION,
            "Corrected mask contains holes; fill them or keep the mask as evidence.",
        )
    epsilon = float(simplify_epsilon)
    if epsilon < 0.0:
        raise ValueError("Vector simplification epsilon must be non-negative.")
    point_budget = int(max_points)
    if point_budget <= 0:
        raise ValueError("Vector point budget must be positive.")
    mask_digest = hashlib.sha256(encode_binary_mask_png(normalized)).hexdigest()
    resolved_group = str(group_id or f"region_{mask_digest[:16]}")
    offset_x, offset_y = float(origin[0]), float(origin[1])
    candidates: list[RegionVectorCandidate] = []
    used_points = 0
    outer_indices = [
        index for index, row in enumerate(hierarchy[0]) if int(row[3]) < 0
    ]
    outer_indices.sort(
        key=lambda index: (
            cv2.boundingRect(contours[index])[1],
            cv2.boundingRect(contours[index])[0],
            -cv2.contourArea(contours[index]),
        )
    )
    for component_index, contour_index in enumerate(outer_indices, start=1):
        if checkpoint is not None:
            checkpoint()
        contour = contours[contour_index]
        approx = cv2.approxPolyDP(contour, epsilon, True)
        if len(approx) < 3:
            continue
        used_points += len(approx)
        if used_points > point_budget:
            raise RegionCorrectionError(
                RegionCorrectionIssueCode.POINT_BUDGET_EXCEEDED,
                "Corrected region exceeds the vector point budget.",
            )
        points = tuple(
            (float(point[0][0]) + offset_x, float(point[0][1]) + offset_y)
            for point in approx
        )
        geometry = GeometryV1(
            GeometryKind.POLYGON,
            points=points,
            coordinate_space="screenshot_raw_px",
            source_size=source_size,
            source_revision=str(source_revision or ""),
        )
        candidates.append(
            RegionVectorCandidate(
                candidate_id=f"{resolved_group}:{component_index}",
                group_id=resolved_group,
                geometry=geometry,
                pixel_area=int(round(cv2.contourArea(contour))),
            )
        )
    if not candidates:
        raise RegionCorrectionError(
            RegionCorrectionIssueCode.EMPTY_MASK,
            "Corrected region contains no polygon with at least three points.",
        )
    return RegionVectorizationPlan(
        group_id=resolved_group,
        candidates=tuple(candidates),
        source_mask_sha256=mask_digest,
        source_foreground_pixels=int(np.count_nonzero(normalized)),
        simplify_epsilon=epsilon,
    )


__all__ = [
    "REGION_CORRECTION_ARTIFACT_SCHEMA",
    "RegionCorrectionArtifactV1",
    "RegionCorrectionBudget",
    "RegionCorrectionError",
    "RegionCorrectionIssueCode",
    "RegionCorrectionOperation",
    "RegionCorrectionSession",
    "RegionVectorCandidate",
    "RegionVectorizationPlan",
    "decode_binary_mask_png",
    "encode_binary_mask_png",
    "vectorize_binary_region",
]
