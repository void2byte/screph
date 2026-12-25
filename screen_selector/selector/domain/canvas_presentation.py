"""Qt-free contracts for canvas image presentations.

A presentation describes *how* one canonical document image is shown.  The
descriptor is safe to persist; runtime frames deliberately keep pixel payloads
outside the descriptor and project state.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
import hashlib
import json
from types import MappingProxyType
from typing import Any, Mapping


class CanvasPresentationKind(StrEnum):
    SOURCE = "source"
    DISPLAY_TRANSFORM = "display_transform"
    RASTER_ARTIFACT = "raster_artifact"
    MASK_OVERLAY = "mask_overlay"
    PAIR_COMPOSITE = "pair_composite"
    PROCESSED_RASTER = "processed_raster"
    FROZEN_INSPECTION = "frozen_inspection"


class CanvasPresentationDisplayMode(StrEnum):
    """Pane-local ways to visualize a presentation material."""

    RESULT = "result"
    GRAYSCALE = "grayscale"
    INVERTED = "inverted"
    FALSE_COLOR = "false_color"


class CanvasPresentationStatus(StrEnum):
    LOADING = "loading"
    READY = "ready"
    STALE = "stale"
    INVALID = "invalid"
    ERROR = "error"
    UNAVAILABLE = "unavailable"


class CanvasPresentationSampleability(StrEnum):
    NOT_SAMPLEABLE = "not_sampleable"
    EXACT_IMAGE = "exact_image"
    MAPPED_IMAGE = "mapped_image"


class CanvasOverlayScope(StrEnum):
    CANONICAL = "canonical"
    PRESENTATION = "presentation"
    ARTIFACT = "artifact"


class CanvasOverlayId(StrEnum):
    CV = "cv"
    ACTION_CV = "action_cv"
    TEMPORAL_CV = "temporal_cv"
    COMPONENT_EVIDENCE = "component_evidence"
    AGENT_PREVIEW = "agent_preview"
    ACTIVE_SEGMENT_LINE = "active_segment_line"
    # Draft result of a source-image edit; never a canonical source.
    IMAGE_EDIT_PREVIEW = "image_edit_preview"


class CanvasOverlayHitTestPolicy(StrEnum):
    NONE = "none"
    OVERLAY_ITEMS = "overlay_items"


def _freeze_json(value: Any) -> Any:
    if isinstance(value, Mapping):
        return MappingProxyType({str(k): _freeze_json(v) for k, v in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_freeze_json(item) for item in value)
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    raise TypeError(f"Presentation descriptors must be JSON-safe, got {type(value).__name__}")


def _thaw_json(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(k): _thaw_json(v) for k, v in value.items()}
    if isinstance(value, tuple):
        return [_thaw_json(item) for item in value]
    return value


@dataclass(frozen=True, slots=True)
class CanvasPresentationIssue:
    code: str
    message: str
    severity: str = "error"

    def __post_init__(self) -> None:
        if not str(self.code).strip():
            raise ValueError("issue code must be non-empty")

    def to_dict(self) -> dict[str, str]:
        return {"code": self.code, "message": self.message, "severity": self.severity}


@dataclass(frozen=True, slots=True)
class CanvasPresentationSpec:
    presentation_id: str
    kind: CanvasPresentationKind | str
    label: str
    canonical_source_ref: str = ""
    source_revision: int = 0
    context_revision: int = 0
    subject_ref: str = ""
    run_ref: str = ""
    step_ref: str = ""
    frame_ref: str = ""
    artifact_ref: str = ""
    content_revision: int = 0
    source_space: str = "canvas_image"
    presentation_space: str = "canvas_image"
    mapping_ref: str = "identity"
    frame_transform_summary: Mapping[str, Any] = field(default_factory=dict)
    display_options: Mapping[str, Any] = field(default_factory=dict)
    status: CanvasPresentationStatus | str = CanvasPresentationStatus.READY
    issues: tuple[CanvasPresentationIssue, ...] = ()
    provenance: Mapping[str, Any] = field(default_factory=dict)
    processing: Mapping[str, Any] = field(default_factory=dict)
    upstream_presentation_ids: tuple[str, ...] = ()
    schema_version: int = 1

    def __post_init__(self) -> None:
        presentation_id = str(self.presentation_id or "").strip()
        if not presentation_id:
            raise ValueError("presentation_id must be non-empty")
        object.__setattr__(self, "presentation_id", presentation_id)
        object.__setattr__(self, "kind", CanvasPresentationKind(self.kind))
        object.__setattr__(self, "status", CanvasPresentationStatus(self.status))
        object.__setattr__(self, "label", str(self.label or presentation_id).strip())
        for name in ("source_revision", "context_revision", "content_revision", "schema_version"):
            value = int(getattr(self, name))
            if value < 0:
                raise ValueError(f"{name} must be non-negative")
            object.__setattr__(self, name, value)
        object.__setattr__(self, "frame_transform_summary", _freeze_json(self.frame_transform_summary))
        object.__setattr__(self, "display_options", _freeze_json(self.display_options))
        object.__setattr__(self, "provenance", _freeze_json(self.provenance))
        object.__setattr__(self, "processing", _freeze_json(self.processing))
        upstream = tuple(str(item or "").strip() for item in self.upstream_presentation_ids)
        if any(not item for item in upstream) or len(set(upstream)) != len(upstream):
            raise ValueError("upstream presentation ids must be unique and non-empty")
        if self.presentation_id in upstream:
            raise ValueError("presentation cannot depend on itself")
        object.__setattr__(self, "upstream_presentation_ids", upstream)
        object.__setattr__(self, "issues", tuple(self.issues))

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "presentation_id": self.presentation_id,
            "kind": self.kind.value,
            "label": self.label,
            "canonical_source_ref": self.canonical_source_ref,
            "source_revision": self.source_revision,
            "context_revision": self.context_revision,
            "subject_ref": self.subject_ref,
            "run_ref": self.run_ref,
            "step_ref": self.step_ref,
            "frame_ref": self.frame_ref,
            "artifact_ref": self.artifact_ref,
            "content_revision": self.content_revision,
            "source_space": self.source_space,
            "presentation_space": self.presentation_space,
            "mapping_ref": self.mapping_ref,
            "frame_transform_summary": _thaw_json(self.frame_transform_summary),
            "display_options": _thaw_json(self.display_options),
            "status": self.status.value,
            "issues": [issue.to_dict() for issue in self.issues],
            "provenance": _thaw_json(self.provenance),
            "processing": _thaw_json(self.processing),
            "upstream_presentation_ids": list(self.upstream_presentation_ids),
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "CanvasPresentationSpec":
        data = dict(payload)
        data["issues"] = tuple(CanvasPresentationIssue(**item) for item in data.get("issues", ()))
        return cls(**data)

    @property
    def descriptor_hash(self) -> str:
        encoded = json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()


@dataclass(frozen=True, slots=True)
class CanvasArtifactMaterial:
    payload: Any
    material_kind: str
    pixel_format: str
    geometry: tuple[int, int]
    space: str
    material_revision: int = 0
    artifact_revision: int = 0
    source_revision: int = 0
    context_revision: int = 0
    provenance: Mapping[str, Any] = field(default_factory=dict)
    execution_recipe: Mapping[str, Any] = field(default_factory=dict)
    execution_recipe_hash: str = ""
    applied_pipeline_revision: int = 0

    def __post_init__(self) -> None:
        plain_recipe = _thaw_json(_freeze_json(self.execution_recipe))
        supplied_hash = str(plain_recipe.get("recipe_hash", "") or "") if plain_recipe else ""
        if plain_recipe and (
            not self.execution_recipe_hash
            or supplied_hash != self.execution_recipe_hash
        ):
            raise ValueError(
                "material execution recipe must match execution_recipe_hash"
            )
        if plain_recipe:
            canonical = dict(plain_recipe)
            canonical.pop("recipe_hash", None)
            computed = hashlib.sha256(
                json.dumps(
                    canonical,
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode("utf-8")
            ).hexdigest()
            if computed != supplied_hash:
                raise ValueError("material execution recipe content/hash mismatch")
        recipe = _freeze_json(plain_recipe)
        if int(self.applied_pipeline_revision) < 0:
            raise ValueError("applied_pipeline_revision must be non-negative")
        object.__setattr__(self, "execution_recipe", recipe)
        object.__setattr__(self, "provenance", _freeze_json(self.provenance))


@dataclass(frozen=True, slots=True)
class CanvasPresentationFrame:
    presentation_id: str
    kind: CanvasPresentationKind
    source_revision: int
    context_revision: int
    content_revision: int
    material_payload: Any = None
    material_kind: str = ""
    pixel_format: str = ""
    geometry: tuple[int, int] = (0, 0)
    material_space: str = "canvas_image"
    material_revision: int = 0
    display_payload: Any = None
    material_display_payload: Any = None
    display_layers: tuple[Any, ...] = ()
    sampleability: CanvasPresentationSampleability = CanvasPresentationSampleability.NOT_SAMPLEABLE
    canvas_interaction_eligible: bool = False
    status: CanvasPresentationStatus = CanvasPresentationStatus.READY
    issues: tuple[CanvasPresentationIssue, ...] = ()
    provenance: Mapping[str, Any] = field(default_factory=dict)
    execution_recipe: Mapping[str, Any] = field(default_factory=dict)
    execution_recipe_hash: str = ""
    applied_pipeline_revision: int = 0


@dataclass(frozen=True, slots=True)
class CanvasPresentationResolveRequest:
    presentation_id: str
    source_revision: int
    context_revision: int
    content_revision: int
    descriptor_hash: str
    request_revision: int = 0


@dataclass(frozen=True, slots=True)
class CanvasOverlayDescriptor:
    name: CanvasOverlayId | str
    scope: CanvasOverlayScope | str
    source_revision: int
    context_revision: int
    presentation_id: str = ""
    artifact_ref: str = ""
    material_revision: int = 0
    artifact_revision: int = 0

    def __post_init__(self) -> None:
        name = (
            self.name.value
            if isinstance(self.name, CanvasOverlayId)
            else str(self.name or "").strip()
        )
        if not name:
            raise ValueError("overlay name must be non-empty")
        scope = CanvasOverlayScope(self.scope)
        if min(
            int(self.source_revision),
            int(self.context_revision),
            int(self.material_revision),
            int(self.artifact_revision),
        ) < 0:
            raise ValueError("overlay revisions must be non-negative")
        if scope is CanvasOverlayScope.PRESENTATION and not str(
            self.presentation_id or ""
        ).strip():
            raise ValueError("presentation overlay requires presentation_id")
        if scope is CanvasOverlayScope.ARTIFACT and not str(
            self.artifact_ref or ""
        ).strip():
            raise ValueError("artifact overlay requires artifact_ref")
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "scope", scope)


@dataclass(frozen=True, slots=True)
class CanvasOverlayEnvelope:
    """Typed, revision-bound overlay payload retained outside render snapshots."""

    descriptor: CanvasOverlayDescriptor
    payload: Any
    payload_schema_version: int = 1
    z_order: int = 0
    hit_test_policy: CanvasOverlayHitTestPolicy | str = (
        CanvasOverlayHitTestPolicy.NONE
    )
    overlay_revision: int = 0

    def __post_init__(self) -> None:
        if not isinstance(self.descriptor, CanvasOverlayDescriptor):
            raise TypeError("overlay descriptor is required")
        object.__setattr__(
            self,
            "hit_test_policy",
            CanvasOverlayHitTestPolicy(self.hit_test_policy),
        )
        payload_schema_version = int(self.payload_schema_version)
        overlay_revision = int(self.overlay_revision)
        if payload_schema_version <= 0:
            raise ValueError("payload_schema_version must be positive")
        if overlay_revision < 0:
            raise ValueError("overlay_revision must be non-negative")
        object.__setattr__(self, "payload_schema_version", payload_schema_version)
        object.__setattr__(self, "overlay_revision", overlay_revision)


@dataclass(frozen=True, slots=True)
class CanvasPresentationPaneStatus:
    status: CanvasPresentationStatus
    stale: bool = False
    canvas_read_only: bool = False
    unmapped: bool = False
    badges: tuple[str, ...] = ()
    issues: tuple[CanvasPresentationIssue, ...] = ()
