from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from screen_selector.selector.domain.features import ImagePrimitiveFeature
from screen_selector.selector.domain.models import ScreenElement

from .candidate_to_markup import (
    CandidateToMarkupConfig,
    build_candidate_to_markup_patch,
)
from .region_correction import RegionCorrectionArtifactV1

from .review_targets import enrich_metadata_with_review_target
from .markup_types import (
    REMOVED_GUI_TYPE_IDS,
    require_markup_type_catalog,
    resolve_markup_type_ref,
    validate_markup_type_ref,
)


MODE_MARKUP_REF_SCHEMA = "cv-mode-markup-ref.v1"
MODE_MARKUP_REFS_SCHEMA = "cv-mode-markup-refs.v1"
MODE_MARKUP_REVIEW_DECISION_SCHEMA = "cv-mode-markup-review-decision.v2"
MODE_MARKUP_PROMOTION_SCHEMA = "cv-mode-markup-promotion.v1"
MODE_MARKUP_REVIEW_DECISIONS = {"accepted", "rejected", "needs_rework"}
_SUPPORTED_CATALOGS = {"general_image", "gui_automation"}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass(frozen=True)
class ModeMarkupRef:
    markup_candidate_id: str
    source_id: str
    type_id: str
    type_catalog_id: str
    evidence_kind: str = "manual_candidate"
    evidence_id: str = ""
    type_namespace: str = ""
    element_id: str = ""
    region_id: str = ""
    feature_id: str = ""
    source_artifact_ref: str = ""
    geometry: dict[str, Any] = field(default_factory=dict)
    properties: dict[str, Any] = field(default_factory=dict)
    schema_version: str = MODE_MARKUP_REF_SCHEMA

    def __post_init__(self) -> None:
        candidate_id = str(self.markup_candidate_id or "").strip()
        source_id = str(self.source_id or "").strip()
        catalog_id = str(self.type_catalog_id or "").strip()
        if not candidate_id:
            raise ValueError("Mode markup ref markup_candidate_id is required.")
        if not source_id:
            raise ValueError("Mode markup ref source_id is required.")
        if catalog_id not in _SUPPORTED_CATALOGS:
            allowed = ", ".join(sorted(_SUPPORTED_CATALOGS))
            raise ValueError(
                f"Mode markup ref catalog must be one of: {allowed}."
            )
        normalized = validate_markup_type_ref(
            catalog_id=catalog_id,
            type_id=self.type_id,
        )
        object.__setattr__(self, "markup_candidate_id", candidate_id)
        object.__setattr__(self, "source_id", source_id)
        object.__setattr__(self, "type_namespace", normalized["type_namespace"])
        object.__setattr__(self, "type_catalog_id", normalized["type_catalog_id"])
        object.__setattr__(self, "type_id", normalized["type_id"])
        object.__setattr__(self, "evidence_kind", str(self.evidence_kind or "").strip())
        object.__setattr__(
            self,
            "evidence_id",
            str(self.evidence_id or candidate_id).strip(),
        )
        object.__setattr__(self, "element_id", str(self.element_id or "").strip())
        object.__setattr__(self, "region_id", str(self.region_id or "").strip())
        object.__setattr__(self, "feature_id", str(self.feature_id or "").strip())
        object.__setattr__(
            self,
            "source_artifact_ref",
            str(self.source_artifact_ref or "").strip(),
        )
        object.__setattr__(self, "geometry", dict(self.geometry or {}))
        object.__setattr__(self, "properties", dict(self.properties or {}))

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "ModeMarkupRef":
        if not isinstance(payload, dict):
            raise ValueError("Mode markup ref payload must be an object.")
        schema_version = str(payload.get("schema_version") or MODE_MARKUP_REF_SCHEMA)
        if schema_version != MODE_MARKUP_REF_SCHEMA:
            raise ValueError("Mode markup ref has an unsupported schema_version.")
        return cls(
            markup_candidate_id=str(payload.get("markup_candidate_id") or ""),
            source_id=str(payload.get("source_id") or ""),
            evidence_kind=str(payload.get("evidence_kind") or "manual_candidate"),
            evidence_id=str(payload.get("evidence_id") or ""),
            type_namespace=str(payload.get("type_namespace") or ""),
            type_catalog_id=str(payload.get("type_catalog_id") or ""),
            type_id=str(payload.get("type_id") or ""),
            element_id=str(payload.get("element_id") or ""),
            region_id=str(payload.get("region_id") or ""),
            feature_id=str(payload.get("feature_id") or ""),
            source_artifact_ref=str(payload.get("source_artifact_ref") or ""),
            geometry=dict(payload.get("geometry", {}) or {}),
            properties=dict(payload.get("properties", {}) or {}),
            schema_version=schema_version,
        )

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "schema_version": self.schema_version,
            "markup_candidate_id": self.markup_candidate_id,
            "source_id": self.source_id,
            "evidence_kind": self.evidence_kind,
            "evidence_id": self.evidence_id,
            "type_namespace": self.type_namespace,
            "type_catalog_id": self.type_catalog_id,
            "type_id": self.type_id,
        }
        for key, value in (
            ("element_id", self.element_id),
            ("region_id", self.region_id),
            ("feature_id", self.feature_id),
            ("source_artifact_ref", self.source_artifact_ref),
        ):
            if value:
                payload[key] = value
        if self.geometry:
            payload["geometry"] = dict(self.geometry)
        if self.properties:
            payload["properties"] = dict(self.properties)
        return payload


@dataclass(frozen=True)
class ModeMarkupRefPackage:
    source_id: str
    type_catalog_id: str
    refs: tuple[ModeMarkupRef, ...]
    schema_version: str = MODE_MARKUP_REFS_SCHEMA

    def __post_init__(self) -> None:
        catalog = require_markup_type_catalog(self.type_catalog_id)
        if catalog.catalog_id not in _SUPPORTED_CATALOGS:
            allowed = ", ".join(sorted(_SUPPORTED_CATALOGS))
            raise ValueError(
                f"Mode markup refs package catalog must be one of: {allowed}."
            )
        source_id = str(self.source_id or "").strip()
        if not source_id:
            raise ValueError("Mode markup refs package source_id is required.")
        for ref in self.refs:
            if ref.source_id != source_id:
                raise ValueError("Mode markup ref source_id must match package.")
            if ref.type_catalog_id != catalog.catalog_id:
                raise ValueError("Mode markup ref catalog must match package.")
        object.__setattr__(self, "source_id", source_id)
        object.__setattr__(self, "type_catalog_id", catalog.catalog_id)

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "ModeMarkupRefPackage":
        if not isinstance(payload, dict):
            raise ValueError("Mode markup refs package must be an object.")
        schema_version = str(payload.get("schema_version") or "")
        if schema_version != MODE_MARKUP_REFS_SCHEMA:
            raise ValueError(
                "Mode markup refs package has an unsupported schema_version."
            )
        return cls(
            source_id=str(payload.get("source_id") or ""),
            type_catalog_id=str(payload.get("type_catalog_id") or ""),
            refs=tuple(
                ModeMarkupRef.from_dict(dict(item))
                for item in list(payload.get("refs") or [])
                if isinstance(item, dict)
            ),
            schema_version=schema_version,
        )

    @property
    def type_namespace(self) -> str:
        return require_markup_type_catalog(self.type_catalog_id).type_namespace

    def to_dict(self) -> dict[str, Any]:
        counts: dict[str, int] = {}
        for ref in self.refs:
            counts[ref.evidence_kind] = counts.get(ref.evidence_kind, 0) + 1
        return {
            "schema_version": self.schema_version,
            "source_id": self.source_id,
            "type_namespace": self.type_namespace,
            "type_catalog_id": self.type_catalog_id,
            "summary": {
                "candidate_count": len(self.refs),
                "by_evidence_kind": counts,
            },
            "refs": [ref.to_dict() for ref in self.refs],
        }


@dataclass(frozen=True)
class ModeMarkupReviewDecision:
    decision_id: str
    source_id: str
    decision: str
    markup_candidate_id: str
    type_catalog_id: str
    type_id: str = ""
    artifact_ref: str = ""
    element_id: str = ""
    edited_geometry: dict[str, Any] | None = None
    region_correction: RegionCorrectionArtifactV1 | None = None
    notes: str = ""
    reviewer: str = ""
    created_at: str = field(default_factory=_utc_now)
    metadata: dict[str, Any] = field(default_factory=dict)
    schema_version: str = MODE_MARKUP_REVIEW_DECISION_SCHEMA

    def __post_init__(self) -> None:
        decision_id = str(self.decision_id or "").strip()
        source_id = str(self.source_id or "").strip()
        candidate_id = str(self.markup_candidate_id or "").strip()
        decision = str(self.decision or "").strip().lower()
        if not decision_id:
            raise ValueError("Mode markup review decision_id is required.")
        if not source_id:
            raise ValueError("Mode markup review source_id is required.")
        if not candidate_id:
            raise ValueError("Mode markup review markup_candidate_id is required.")
        if decision not in MODE_MARKUP_REVIEW_DECISIONS:
            allowed = ", ".join(sorted(MODE_MARKUP_REVIEW_DECISIONS))
            raise ValueError(f"Mode markup review decision must be one of: {allowed}.")
        catalog = require_markup_type_catalog(self.type_catalog_id)
        if catalog.catalog_id not in _SUPPORTED_CATALOGS:
            allowed = ", ".join(sorted(_SUPPORTED_CATALOGS))
            raise ValueError(
                f"Mode markup review catalog must be one of: {allowed}."
            )
        type_id = str(self.type_id or "").strip()
        if type_id:
            type_id = validate_markup_type_ref(
                catalog_id=catalog.catalog_id,
                type_id=type_id,
            )["type_id"]
        object.__setattr__(self, "decision_id", decision_id)
        object.__setattr__(self, "source_id", source_id)
        object.__setattr__(self, "markup_candidate_id", candidate_id)
        object.__setattr__(self, "decision", decision)
        object.__setattr__(self, "type_catalog_id", catalog.catalog_id)
        object.__setattr__(self, "type_id", type_id)
        object.__setattr__(self, "artifact_ref", str(self.artifact_ref or "").strip())
        correction = self.region_correction
        if correction is not None and not isinstance(
            correction, RegionCorrectionArtifactV1
        ):
            raise TypeError(
                "Mode markup region_correction must be RegionCorrectionArtifactV1."
            )
        object.__setattr__(self, "element_id", str(self.element_id or "").strip())
        object.__setattr__(self, "notes", str(self.notes or ""))
        object.__setattr__(self, "reviewer", str(self.reviewer or ""))
        object.__setattr__(self, "created_at", str(self.created_at or ""))
        object.__setattr__(
            self,
            "metadata",
            enrich_metadata_with_review_target(
                self.metadata,
                element_id=self.element_id,
                markup_candidate_id=candidate_id,
                artifact_ref=self.artifact_ref,
                source_ref=source_id,
            ),
        )

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "ModeMarkupReviewDecision":
        if not isinstance(payload, dict):
            raise ValueError("Mode markup review payload must be an object.")
        schema_version = str(payload.get("schema_version") or "")
        if schema_version != MODE_MARKUP_REVIEW_DECISION_SCHEMA:
            raise ValueError(
                "Mode markup review decision has an unsupported schema_version."
            )
        return cls(
            decision_id=str(payload.get("decision_id") or ""),
            source_id=str(payload.get("source_id") or ""),
            artifact_ref=str(payload.get("artifact_ref") or ""),
            markup_candidate_id=str(payload.get("markup_candidate_id") or ""),
            type_catalog_id=str(payload.get("type_catalog_id") or ""),
            type_id=str(payload.get("type_id") or ""),
            element_id=str(payload.get("element_id") or ""),
            decision=str(payload.get("decision") or ""),
            edited_geometry=(
                dict(payload.get("edited_geometry"))
                if isinstance(payload.get("edited_geometry"), dict)
                else None
            ),
            region_correction=(
                RegionCorrectionArtifactV1.from_dict(payload["region_correction"])
                if isinstance(payload.get("region_correction"), dict)
                else None
            ),
            notes=str(payload.get("notes") or ""),
            reviewer=str(payload.get("reviewer") or ""),
            created_at=str(payload.get("created_at") or ""),
            metadata=dict(payload.get("metadata", {}) or {}),
            schema_version=schema_version,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "decision_id": self.decision_id,
            "source_id": self.source_id,
            "artifact_ref": self.artifact_ref,
            "markup_candidate_id": self.markup_candidate_id,
            "type_catalog_id": self.type_catalog_id,
            "type_id": self.type_id,
            "element_id": self.element_id,
            "decision": self.decision,
            "edited_geometry": (
                dict(self.edited_geometry)
                if isinstance(self.edited_geometry, dict)
                else None
            ),
            "region_correction": (
                self.region_correction.to_dict()
                if self.region_correction is not None
                else None
            ),
            "notes": self.notes,
            "reviewer": self.reviewer,
            "created_at": self.created_at,
            "metadata": dict(self.metadata or {}),
        }


@dataclass(frozen=True)
class ModeMarkupPromotion:
    target: ScreenElement | ImagePrimitiveFeature
    source_ref: ModeMarkupRef
    review_decision: ModeMarkupReviewDecision

    def to_project_patch(self) -> dict[str, Any]:
        config = CandidateToMarkupConfig(
            cv_mode=_cv_mode_for_catalog(self.source_ref.type_catalog_id),
            schema_version=MODE_MARKUP_PROMOTION_SCHEMA,
            source_property="mode_markup_promotion",
            element_id_prefix=self.source_ref.type_catalog_id,
            default_name_prefix="Mode markup",
            allowed_geometry_spaces=(
                "image_px",
                "frame_px",
                "roi_px",
                "screenshot_raw_px",
            ),
            include_type_catalog_in_patch=True,
            include_type_properties=True,
            region_feature_type_ids=_region_feature_type_ids(self.source_ref.type_catalog_id),
            set_polygon_geometry_type=True,
            error_prefix="Mode markup promotion",
        )
        return build_candidate_to_markup_patch(
            self.source_ref,
            self.review_decision,
            config=config,
            target_ref=str(getattr(self.target, "id", "") or ""),
            name=self.target.name,
        ).to_project_patch()

    @property
    def element(self) -> ScreenElement:
        if not isinstance(self.target, ScreenElement):
            raise TypeError("Mode markup promotion target is not a ScreenElement.")
        return self.target

    @property
    def feature(self) -> ImagePrimitiveFeature:
        if not isinstance(self.target, ImagePrimitiveFeature):
            raise TypeError("Mode markup promotion target is not an ImagePrimitiveFeature.")
        return self.target


def make_mode_markup_ref(
    *,
    source_id: str,
    catalog_id: str,
    type_value: str,
    markup_candidate_id: str = "",
    evidence_kind: str = "manual_candidate",
    evidence_id: str = "",
    source_artifact_ref: str = "",
    geometry: dict[str, Any] | None = None,
    properties: dict[str, Any] | None = None,
) -> ModeMarkupRef:
    type_ref = resolve_markup_type_ref(catalog_id=catalog_id, type_value=type_value)
    resolved_evidence_id = str(evidence_id or "").strip()
    candidate_id = str(markup_candidate_id or "").strip()
    if not candidate_id:
        candidate_id = (
            f"{type_ref.type_catalog_id}:{_safe_token(source_id)}:"
            f"{_safe_token(evidence_kind)}:{_safe_token(resolved_evidence_id or type_ref.type_id)}"
        )
    return ModeMarkupRef(
        markup_candidate_id=candidate_id,
        source_id=source_id,
        evidence_kind=evidence_kind,
        evidence_id=resolved_evidence_id or candidate_id,
        type_catalog_id=type_ref.type_catalog_id,
        type_namespace=type_ref.type_namespace,
        type_id=type_ref.type_id,
        source_artifact_ref=source_artifact_ref,
        geometry=dict(geometry or {}),
        properties=dict(properties or {}),
    )


def map_general_image_candidates_to_markup_refs(
    candidates: list[dict[str, Any]] | tuple[dict[str, Any], ...],
    *,
    source_id: str,
    artifact_ref: str = "",
) -> ModeMarkupRefPackage:
    return _map_mode_candidates_to_markup_refs(
        candidates,
        source_id=source_id,
        catalog_id="general_image",
        artifact_ref=artifact_ref,
        type_resolver=_general_image_type_for_candidate,
    )


def map_gui_automation_candidates_to_markup_refs(
    candidates: list[dict[str, Any]] | tuple[dict[str, Any], ...],
    *,
    source_id: str,
    artifact_ref: str = "",
) -> ModeMarkupRefPackage:
    return _map_mode_candidates_to_markup_refs(
        candidates,
        source_id=source_id,
        catalog_id="gui_automation",
        artifact_ref=artifact_ref,
        type_resolver=_gui_automation_type_for_candidate,
    )


def _region_feature_type_ids(type_catalog_id: str) -> tuple[str, ...]:
    """In GUI automation REGION is the plain element kind, never a region feature."""
    return () if type_catalog_id == "gui_automation" else ("REGION",)


def promote_mode_markup_ref_to_canonical_target(
    ref: ModeMarkupRef,
    decision: ModeMarkupReviewDecision,
    *,
    target_ref: str = "",
    name: str = "",
) -> ModeMarkupPromotion:
    if not isinstance(ref, ModeMarkupRef):
        raise TypeError("Mode markup promotion requires a ModeMarkupRef.")
    if not isinstance(decision, ModeMarkupReviewDecision):
        raise TypeError(
            "Mode markup promotion requires a ModeMarkupReviewDecision."
        )
    _validate_review_matches_ref(ref, decision)
    geometry = dict(decision.edited_geometry or ref.geometry or {})
    resolved_id = str(target_ref or decision.element_id or "").strip()
    if not resolved_id:
        resolved_id = f"{ref.type_catalog_id}_{_safe_token(ref.markup_candidate_id)}"
    config = CandidateToMarkupConfig(
        cv_mode=_cv_mode_for_catalog(ref.type_catalog_id),
        schema_version=MODE_MARKUP_PROMOTION_SCHEMA,
        source_property="mode_markup_promotion",
        element_id_prefix=ref.type_catalog_id,
        default_name_prefix="Mode markup",
        allowed_geometry_spaces=(
            "image_px",
            "frame_px",
            "roi_px",
            "screenshot_raw_px",
        ),
        include_type_catalog_in_patch=True,
        include_type_properties=True,
        region_feature_type_ids=_region_feature_type_ids(ref.type_catalog_id),
        set_polygon_geometry_type=True,
        error_prefix="Mode markup promotion",
    )
    target = build_candidate_to_markup_patch(
        ref,
        decision,
        config=config,
        target_ref=resolved_id,
        name=name,
    ).target
    return ModeMarkupPromotion(
        target=target,
        source_ref=ref,
        review_decision=decision,
    )


def _map_mode_candidates_to_markup_refs(
    candidates: list[dict[str, Any]] | tuple[dict[str, Any], ...],
    *,
    source_id: str,
    catalog_id: str,
    artifact_ref: str,
    type_resolver: Any,
) -> ModeMarkupRefPackage:
    normalized_source_id = str(source_id or "").strip()
    if not normalized_source_id:
        raise ValueError("Mode markup mapping source_id is required.")
    if not isinstance(candidates, (list, tuple)):
        raise TypeError("Mode markup mapping candidates must be a list or tuple.")
    refs: list[ModeMarkupRef] = []
    for index, candidate in enumerate(candidates):
        if not isinstance(candidate, dict):
            raise ValueError(
                f"Mode markup mapping candidate at index {index} must be an object."
            )
        type_value = type_resolver(candidate)
        evidence_kind = str(candidate.get("evidence_kind") or "").strip()
        if not evidence_kind:
            raise ValueError(
                f"Mode markup mapping candidate at index {index} requires evidence_kind."
            )
        evidence_id = str(
            candidate.get("evidence_id")
            or candidate.get("candidate_id")
            or candidate.get("id")
            or ""
        ).strip()
        if not evidence_id and not str(candidate.get("markup_candidate_id") or "").strip():
            raise ValueError(
                f"Mode markup mapping candidate at index {index} requires evidence_id "
                "or markup_candidate_id."
            )
        geometry = _candidate_geometry(candidate, index=index)
        refs.append(
            make_mode_markup_ref(
                source_id=normalized_source_id,
                catalog_id=catalog_id,
                type_value=type_value,
                markup_candidate_id=str(candidate.get("markup_candidate_id") or ""),
                evidence_kind=evidence_kind,
                evidence_id=evidence_id,
                source_artifact_ref=str(
                    candidate.get("source_artifact_ref") or artifact_ref or ""
                ),
                geometry=geometry,
                properties=dict(candidate.get("properties") or {}),
            )
        )
    return ModeMarkupRefPackage(
        source_id=normalized_source_id,
        type_catalog_id=catalog_id,
        refs=tuple(refs),
    )


def _candidate_geometry(candidate: dict[str, Any], *, index: int) -> dict[str, Any]:
    geometry = candidate.get("geometry")
    if isinstance(geometry, dict) and geometry:
        return dict(geometry)
    bbox = candidate.get("bbox")
    if isinstance(bbox, dict) and bbox:
        return {
            "type": "bbox",
            "space": str(candidate.get("space") or "image_px"),
            "bbox": dict(bbox),
        }
    polygon = candidate.get("polygon")
    if isinstance(polygon, list) and polygon:
        return {
            "type": "polygon",
            "space": str(candidate.get("space") or "image_px"),
            "points": list(polygon),
        }
    points = candidate.get("points")
    if isinstance(points, list) and points:
        return {
            "type": "points",
            "space": str(candidate.get("space") or "image_px"),
            "points": list(points),
        }
    raise ValueError(
        f"Mode markup mapping candidate at index {index} requires geometry, bbox, "
        "polygon or points."
    )


def _explicit_type_value(candidate: dict[str, Any]) -> str:
    return str(
        candidate.get("type_id")
        or candidate.get("type")
        or candidate.get("type_value")
        or ""
    ).strip()


def _general_image_type_for_candidate(candidate: dict[str, Any]) -> str:
    explicit = _explicit_type_value(candidate)
    if explicit:
        return explicit
    evidence_kind = str(candidate.get("evidence_kind") or "").strip().lower()
    mapping = {
        "object_detection": "OBJECT",
        "detection": "OBJECT",
        "object": "OBJECT",
        "object_part": "OBJECT_PART",
        "part": "OBJECT_PART",
        "segment": "MASK",
        "segmentation": "MASK",
        "mask": "MASK",
        "ocr": "TEXT",
        "ocr_text": "TEXT",
        "text": "TEXT",
        "symbol": "SYMBOL",
        "pattern": "PATTERN",
        "measurement": "MEASUREMENT_AREA",
        "measurement_area": "MEASUREMENT_AREA",
        "uncertain": "UNKNOWN_CANDIDATE",
        "unknown": "UNKNOWN_CANDIDATE",
        "region": "REGION",
    }
    type_id = mapping.get(evidence_kind)
    if not type_id:
        raise ValueError(
            "General image mapping candidate requires type_id/type or a known "
            f"evidence_kind; got {evidence_kind!r}."
        )
    return type_id


def _gui_automation_type_for_candidate(candidate: dict[str, Any]) -> str:
    """Structural kind only; a button, field or icon becomes a plain region."""
    explicit = _explicit_type_value(candidate)
    evidence_kind = str(candidate.get("evidence_kind") or "").strip().lower()
    structural = {
        "image": "IMAGE",
        "container": "CONTAINER",
        "window": "CONTAINER",
        "selection_area": "SELECTION_AREA",
    }
    if explicit:
        value = explicit.upper()
        return "REGION" if value in REMOVED_GUI_TYPE_IDS else value
    return structural.get(evidence_kind, "REGION")


def _validate_review_matches_ref(
    ref: ModeMarkupRef,
    decision: ModeMarkupReviewDecision,
) -> None:
    if decision.decision != "accepted":
        raise ValueError("Mode markup promotion requires an accepted review decision.")
    if decision.source_id != ref.source_id:
        raise ValueError("Mode markup promotion review source_id does not match ref.")
    if decision.markup_candidate_id != ref.markup_candidate_id:
        raise ValueError(
            "Mode markup promotion review markup_candidate_id does not match ref."
        )
    if decision.type_catalog_id != ref.type_catalog_id:
        raise ValueError(
            "Mode markup promotion review type_catalog_id does not match ref."
        )
    if decision.type_id and decision.type_id != ref.type_id:
        raise ValueError("Mode markup promotion review type_id does not match ref.")


def _default_element_name(ref: ModeMarkupRef) -> str:
    label = str(ref.properties.get("label") or ref.type_id or ref.evidence_kind)
    return f"{require_markup_type_catalog(ref.type_catalog_id).label} {label}".strip()


def _safe_token(value: object) -> str:
    text = str(value or "").strip()
    cleaned = "".join(
        char if char.isalnum() or char in {"-", "_"} else "_" for char in text
    )
    return cleaned.strip("_") or "unknown"


def _cv_mode_for_catalog(type_catalog_id: str) -> str:
    if type_catalog_id == "general_image":
        return "general"
    if type_catalog_id == "gui_automation":
        return "gui_automation"
    raise ValueError(f"Unsupported mode markup catalog: {type_catalog_id!r}.")
