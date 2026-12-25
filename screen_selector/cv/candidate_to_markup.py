from __future__ import annotations

import copy
import hashlib
import json
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from screen_selector.selector.domain.features import (
    FeatureGeometry,
    FeatureKind,
    ImagePrimitiveFeature,
)
from screen_selector.selector.domain.geometry import GeometryV1
from screen_selector.selector.domain.models import ElementType, ScreenElement
from screen_selector.selector.domain.markup_groups import MarkupGroup, MarkupGroupMember
from screen_selector.selector.persistence import serializers as selector_serializers

from .markup_types import resolve_markup_type_ref


CANDIDATE_TO_MARKUP_APPLY_PREVIEW_SCHEMA = "cv-candidate-to-markup-apply-preview.v2"
CANONICAL_MARKUP_REF_SCHEMA = "screph-canonical-markup-ref.v1"
CANONICAL_MARKUP_APPLY_CONTRACT_SCHEMA = "screph-canonical-markup-apply-plan.v2"
_SUPPORTED_EXISTING_TARGET_REF_KINDS = {"element_id"}
UNSUPPORTED_CANONICAL_TARGET_BLOCKER = "unsupported_canonical_target_kind"

CanonicalMarkupTarget = ScreenElement | ImagePrimitiveFeature | MarkupGroup


class CandidateToMarkupApplyPreviewError(ValueError):
    def __init__(
        self,
        message: str,
        *,
        blocker: str = "apply_preview_invalid",
        unsupported_canonical_target_kind: str = "",
    ) -> None:
        super().__init__(message)
        self.blocker = str(blocker or "apply_preview_invalid").strip()
        self.unsupported_canonical_target_kind = str(
            unsupported_canonical_target_kind or ""
        ).strip()


class CandidateToMarkupRollbackError(RuntimeError):
    """A canonical apply failed and Selector rollback did not complete."""

    def __init__(self, rollback: Mapping[str, Any]) -> None:
        self.rollback = dict(rollback)
        errors = [
            str(item).strip()
            for item in rollback.get("errors", ())
            if str(item).strip()
        ]
        remaining = [
            str(item).strip()
            for item in rollback.get("remaining_locations", ())
            if str(item).strip()
        ]
        details = "; ".join(errors + remaining) or "unknown rollback failure"
        super().__init__(
            "Canonical markup apply rollback failed; Selector state may require "
            f"recovery: {details}."
        )


@dataclass(frozen=True)
class CandidateToMarkupConfig:
    cv_mode: str
    schema_version: str
    source_property: str
    element_id_prefix: str
    default_name_prefix: str
    allowed_geometry_spaces: tuple[str, ...]
    required_match_fields: tuple[str, ...] = ("markup_candidate_id",)
    optional_match_fields: tuple[str, ...] = (
        "type_catalog_id",
        "type_id",
        "type_namespace",
    )
    ref_property_keys: tuple[str, ...] = ()
    review_property_keys: tuple[str, ...] = ("artifact_ref",)
    label_property_keys: tuple[str, ...] = ("label", "class_label")
    include_type_properties: bool = False
    include_cv_mode_in_patch: bool = True
    include_type_catalog_in_patch: bool = False
    include_evidence_id_in_name: bool = True
    allow_point_geometry: bool = False
    set_polygon_geometry_type: bool = False
    min_polygon_points: int = 2
    region_feature_type_ids: tuple[str, ...] = ()
    group_type_ids: tuple[str, ...] = ()
    error_prefix: str = "Candidate-to-markup apply"

    def __post_init__(self) -> None:
        cv_mode = str(self.cv_mode or "").strip()
        schema_version = str(self.schema_version or "").strip()
        source_property = str(self.source_property or "").strip()
        element_id_prefix = str(self.element_id_prefix or "").strip()
        default_name_prefix = str(self.default_name_prefix or "").strip()
        if not cv_mode:
            raise ValueError("Candidate-to-markup config cv_mode is required.")
        if not schema_version:
            raise ValueError("Candidate-to-markup config schema_version is required.")
        if not source_property:
            raise ValueError("Candidate-to-markup config source_property is required.")
        if not element_id_prefix:
            raise ValueError("Candidate-to-markup config element_id_prefix is required.")
        if not default_name_prefix:
            raise ValueError("Candidate-to-markup config default_name_prefix is required.")
        spaces = tuple(
            str(item or "").strip()
            for item in self.allowed_geometry_spaces
            if str(item or "").strip()
        )
        if not spaces:
            raise ValueError(
                "Candidate-to-markup config allowed_geometry_spaces is required."
            )
        object.__setattr__(self, "cv_mode", cv_mode)
        object.__setattr__(self, "schema_version", schema_version)
        object.__setattr__(self, "source_property", source_property)
        object.__setattr__(self, "element_id_prefix", element_id_prefix)
        object.__setattr__(self, "default_name_prefix", default_name_prefix)
        object.__setattr__(self, "allowed_geometry_spaces", spaces)
        object.__setattr__(
            self,
            "region_feature_type_ids",
            tuple(
                str(item or "").strip()
                for item in self.region_feature_type_ids
                if str(item or "").strip()
            ),
        )
        object.__setattr__(
            self,
            "group_type_ids",
            tuple(
                str(item or "").strip()
                for item in self.group_type_ids
                if str(item or "").strip()
            ),
        )
        object.__setattr__(
            self,
            "error_prefix",
            str(self.error_prefix or "Candidate-to-markup apply").strip(),
        )


@dataclass(frozen=True)
class CandidateToMarkupPatch:
    target: CanonicalMarkupTarget
    source_ref: Any
    review_decision: Any
    config: CandidateToMarkupConfig
    operation: str = "create"
    expected_target_revision: str = ""

    def __post_init__(self) -> None:
        operation = str(self.operation or "").strip().lower()
        expected_revision = str(self.expected_target_revision or "").strip()
        if operation not in {"create", "update"}:
            raise ValueError(f"Unsupported canonical markup operation: {operation!r}.")
        if operation == "create" and expected_revision:
            raise ValueError("Create operation must not carry expected_target_revision.")
        if operation == "update" and not expected_revision:
            raise ValueError("Update operation requires expected_target_revision.")
        object.__setattr__(self, "operation", operation)
        object.__setattr__(self, "expected_target_revision", expected_revision)

    @property
    def target_kind(self) -> str:
        if isinstance(self.target, ImagePrimitiveFeature):
            return "feature"
        if isinstance(self.target, MarkupGroup):
            return "group"
        return "element"

    @property
    def target_ref(self) -> str:
        return str(self.target.id or "").strip()

    @property
    def element(self) -> ScreenElement:
        if not isinstance(self.target, ScreenElement):
            raise TypeError("Candidate-to-markup target is not a ScreenElement.")
        return self.target

    @property
    def feature(self) -> ImagePrimitiveFeature:
        if not isinstance(self.target, ImagePrimitiveFeature):
            raise TypeError("Candidate-to-markup target is not an ImagePrimitiveFeature.")
        return self.target

    @property
    def group(self) -> MarkupGroup:
        if not isinstance(self.target, MarkupGroup):
            raise TypeError("Candidate-to-markup target is not a MarkupGroup.")
        return self.target

    def to_project_patch(self) -> dict[str, Any]:
        target_payload = _canonical_target_to_dict(self.target)
        payload: dict[str, Any] = {
            "schema_version": self.config.schema_version,
            "apply_contract_schema_version": CANONICAL_MARKUP_APPLY_CONTRACT_SCHEMA,
            "target_kind": self.target_kind,
            "target_ref": self.target_ref,
            "operation": self.operation,
            "markup_candidate_id": _required_text(
                self.source_ref,
                "markup_candidate_id",
                error_prefix=self.config.error_prefix,
            ),
            "decision_id": _required_text(
                self.review_decision,
                "decision_id",
                error_prefix=self.config.error_prefix,
            ),
            "operations": [
                {
                    "operation": self.operation,
                    "target_kind": self.target_kind,
                    "target_ref": self.target_ref,
                    "payload": target_payload,
                }
            ],
        }
        if self.expected_target_revision:
            payload["expected_target_revision"] = self.expected_target_revision
            payload["operations"][0]["expected_target_revision"] = (
                self.expected_target_revision
            )
        payload[f"{self.target_kind}_id"] = self.target_ref
        if self.config.include_cv_mode_in_patch:
            payload["cv_mode"] = self.config.cv_mode
        if self.config.include_type_catalog_in_patch:
            payload["type_catalog_id"] = _required_text(
                self.source_ref,
                "type_catalog_id",
                error_prefix=self.config.error_prefix,
            )
        return payload


@dataclass(frozen=True)
class CandidateToMarkupApplyPlan:
    patch: dict[str, Any]
    operation: str
    target_kind: str
    target: CanonicalMarkupTarget
    preview: dict[str, Any]
    previous_target: CanonicalMarkupTarget | None = None
    expected_target_revision: str = ""
    actual_target_revision: str = ""

    @property
    def target_ref(self) -> str:
        return str(self.target.id or "").strip()

    @property
    def element(self) -> ScreenElement:
        if not isinstance(self.target, ScreenElement):
            raise TypeError("Canonical apply target is not an element.")
        return self.target

    @property
    def feature(self) -> ImagePrimitiveFeature:
        if not isinstance(self.target, ImagePrimitiveFeature):
            raise TypeError("Canonical apply target is not a feature.")
        return self.target

    @property
    def group(self) -> MarkupGroup:
        if not isinstance(self.target, MarkupGroup):
            raise TypeError("Canonical apply target is not a group.")
        return self.target


def canonical_markup_apply_transaction(canvas: object):
    transaction = getattr(canvas, "canonical_markup_apply_transaction", None)
    if not callable(transaction):
        raise RuntimeError(
            "CanvasController.canonical_markup_apply_transaction is required."
        )
    return transaction()


def rollback_candidate_to_markup_apply(
    apply_plan: CandidateToMarkupApplyPlan,
    *,
    canvas: object,
) -> dict[str, Any]:
    target_kind = apply_plan.target_kind
    target_ref = apply_plan.target_ref
    errors: list[str] = []
    if apply_plan.operation == "update":
        restore = getattr(canvas, f"update_{target_kind}", None)
        if apply_plan.previous_target is None or not callable(restore):
            return {
                "attempted": False,
                "success": False,
                "remaining_locations": ["previous_target_or_update_api_unavailable"],
                "errors": ["previous target or update API is unavailable"],
            }
        try:
            if target_kind == "feature":
                restore(apply_plan.previous_target, touch=False)
            else:
                restore(apply_plan.previous_target)
        except Exception as exc:
            errors.append(str(exc))
        return {
            "attempted": True,
            "success": not errors,
            "remaining_locations": [],
            "errors": errors,
        }
    if apply_plan.operation != "create":
        return {
            "attempted": False,
            "success": False,
            "remaining_locations": [f"unsupported_operation:{apply_plan.operation}"],
            "errors": [f"unsupported operation: {apply_plan.operation}"],
        }
    remove = getattr(canvas, f"remove_{target_kind}", None)
    if not callable(remove):
        return {
            "attempted": False,
            "success": False,
            "remaining_locations": [f"canvas.remove_{target_kind}_missing"],
            "errors": [f"CanvasController.remove_{target_kind} is unavailable"],
        }
    try:
        remove(target_ref)
    except Exception as exc:
        errors.append(str(exc))
    return {
        "attempted": True,
        "success": not errors,
        "remaining_locations": [],
        "errors": errors,
    }


def raise_for_candidate_to_markup_rollback_failure(
    rollback: Mapping[str, Any],
    *,
    original_error: BaseException,
) -> None:
    """Fail explicitly when best-effort rollback did not restore Selector state."""
    if bool(rollback.get("success")):
        return
    raise CandidateToMarkupRollbackError(rollback) from original_error


def build_candidate_to_markup_patch(
    ref: Any,
    decision: Any,
    *,
    config: CandidateToMarkupConfig,
    target_ref: str = "",
    name: str = "",
    operation: str = "create",
    expected_target_revision: str = "",
    group_members: tuple[MarkupGroupMember, ...] = (),
    group_kind: str = "collection",
) -> CandidateToMarkupPatch:
    type_id = _required_text(ref, "type_id", error_prefix=config.error_prefix)
    if type_id in set(config.group_type_ids):
        target = build_candidate_to_markup_group(
            ref,
            decision,
            config=config,
            members=group_members,
            group_id=target_ref,
            group_kind=group_kind,
            name=name,
        )
    elif type_id in set(config.region_feature_type_ids):
        target = build_candidate_to_markup_region_feature(
            ref,
            decision,
            config=config,
            feature_id=target_ref,
            name=name,
        )
    else:
        target = build_candidate_to_markup_element(
            ref,
            decision,
            config=config,
            element_id=target_ref,
            name=name,
        )
    return CandidateToMarkupPatch(
        target=target,
        source_ref=ref,
        review_decision=decision,
        config=config,
        operation=operation,
        expected_target_revision=expected_target_revision,
    )


def build_candidate_to_markup_group(
    ref: Any,
    decision: Any,
    *,
    config: CandidateToMarkupConfig,
    members: tuple[MarkupGroupMember, ...],
    group_id: str = "",
    group_kind: str = "collection",
    name: str = "",
) -> MarkupGroup:
    _validate_candidate_decision(ref, decision, config=config)
    _ensure_supported_canonical_target(
        ref,
        decision,
        target_kind="group",
        error_prefix=config.error_prefix,
    )
    if not members:
        raise ValueError(f"{config.error_prefix} group requires canonical members.")
    type_ref = resolve_markup_type_ref(
        catalog_id=_required_text(
            ref,
            "type_catalog_id",
            error_prefix=config.error_prefix,
        ),
        type_value=_required_text(
            ref,
            "type_id",
            error_prefix=config.error_prefix,
        ),
    )
    resolved_id = str(
        group_id
        or _text_attr(decision, "track_group_id")
        or _review_target_ref(decision, allowed_kinds={"track_group_id"})
        or ""
    ).strip()
    if not resolved_id:
        candidate_id = _required_text(
            ref,
            "markup_candidate_id",
            error_prefix=config.error_prefix,
        )
        resolved_id = f"{config.element_id_prefix}_{_safe_token(candidate_id)}"
    properties = _element_properties(ref, decision, config=config, geometry={})
    return MarkupGroup(
        id=resolved_id,
        name=name or _default_element_name(ref, config=config),
        group_kind=group_kind,
        members=members,
        description_human=_text_attr(decision, "notes"),
        type_namespace=_required_text(
            ref,
            "type_namespace",
            error_prefix=config.error_prefix,
        ),
        type_catalog_id=type_ref.type_catalog_id,
        type_id=type_ref.type_id,
        properties=properties,
    )


def build_candidate_to_markup_element(
    ref: Any,
    decision: Any,
    *,
    config: CandidateToMarkupConfig,
    element_id: str = "",
    name: str = "",
) -> ScreenElement:
    _validate_candidate_decision(ref, decision, config=config)
    _ensure_supported_canonical_target(
        ref,
        decision,
        target_kind="element",
        error_prefix=config.error_prefix,
    )
    geometry = dict(_dict_attr(decision, "edited_geometry") or _dict_attr(ref, "geometry"))
    x1, y1, x2, y2 = _geometry_bounds(
        geometry,
        allowed_spaces=config.allowed_geometry_spaces,
        allow_point_geometry=config.allow_point_geometry,
        min_polygon_points=config.min_polygon_points,
        error_prefix=config.error_prefix,
    )
    type_ref = resolve_markup_type_ref(
        catalog_id=_required_text(ref, "type_catalog_id", error_prefix=config.error_prefix),
        type_value=_required_text(ref, "type_id", error_prefix=config.error_prefix),
    )
    resolved_id = str(
        element_id or _text_attr(decision, "element_id") or ""
    ).strip()
    if not resolved_id:
        candidate_id = _required_text(
            ref,
            "markup_candidate_id",
            error_prefix=config.error_prefix,
        )
        resolved_id = (
            f"{config.element_id_prefix}_{_safe_token(candidate_id)}"
        )
    properties = _element_properties(ref, decision, config=config, geometry=geometry)
    properties["geometry_coordinate_space"] = str(
        geometry.get("space") or "screenshot_raw_px"
    )
    element = ScreenElement(
        x1=x1,
        y1=y1,
        x2=x2,
        y2=y2,
        id=resolved_id,
        name=name or _default_element_name(ref, config=config),
        element_type=ElementType.from_string(type_ref.legacy_element_type),
        description_human=_text_attr(decision, "notes"),
        type_namespace=_required_text(
            ref,
            "type_namespace",
            error_prefix=config.error_prefix,
        ),
        type_catalog_id=type_ref.type_catalog_id,
        type_id=type_ref.type_id,
        properties=properties,
    )
    points = _geometry_points(geometry)
    if config.set_polygon_geometry_type and len(points) >= 3:
        setattr(element, "geometry_type", "polygon")
        setattr(element, "geometry_data", points)
    return element


def build_candidate_to_markup_region_feature(
    ref: Any,
    decision: Any,
    *,
    config: CandidateToMarkupConfig,
    feature_id: str = "",
    name: str = "",
) -> ImagePrimitiveFeature:
    _validate_candidate_decision(ref, decision, config=config)
    _ensure_supported_canonical_target(
        ref,
        decision,
        target_kind="feature",
        error_prefix=config.error_prefix,
    )
    geometry = dict(_dict_attr(decision, "edited_geometry") or _dict_attr(ref, "geometry"))
    geometry_v1 = GeometryV1.from_payload(geometry)
    if geometry_v1.coordinate_space not in set(config.allowed_geometry_spaces):
        allowed = " or ".join(config.allowed_geometry_spaces)
        raise ValueError(
            f"{config.error_prefix} requires image-space geometry "
            f"({allowed}), got {geometry_v1.coordinate_space!r}."
        )
    type_ref = resolve_markup_type_ref(
        catalog_id=_required_text(ref, "type_catalog_id", error_prefix=config.error_prefix),
        type_value=_required_text(ref, "type_id", error_prefix=config.error_prefix),
    )
    resolved_id = str(
        feature_id
        or _text_attr(decision, "feature_id")
        or _text_attr(decision, "region_id")
        or _review_target_ref(decision, allowed_kinds={"feature_id", "region_id"})
        or ""
    ).strip()
    if not resolved_id:
        candidate_id = _required_text(
            ref,
            "markup_candidate_id",
            error_prefix=config.error_prefix,
        )
        resolved_id = f"{config.element_id_prefix}_{_safe_token(candidate_id)}"
    properties = _element_properties(ref, decision, config=config, geometry=geometry)
    properties.update(
        {
            "type_namespace": _required_text(
                ref,
                "type_namespace",
                error_prefix=config.error_prefix,
            ),
            "type_catalog_id": type_ref.type_catalog_id,
            "type_id": type_ref.type_id,
        }
    )
    feature_geometry = FeatureGeometry.from_geometry_v1(geometry_v1)
    return ImagePrimitiveFeature(
        kind=FeatureKind.REGION,
        id=resolved_id,
        name=name or _default_element_name(ref, config=config),
        description_human=_text_attr(decision, "notes"),
        geometry=feature_geometry,
        source={
            "kind": config.source_property,
            "artifact_ref": _text_attr(ref, "source_artifact_ref"),
        },
        properties=properties,
    )


def preview_candidate_to_markup_apply(
    patch: Mapping[str, Any],
    *,
    canvas: object | None = None,
    operation_label: str = "Candidate-to-markup",
) -> dict[str, Any]:
    preview, _, _ = _resolve_candidate_to_markup_apply(
        patch,
        canvas=canvas,
        operation_label=operation_label,
    )
    return preview


def require_single_canonical_markup_operation(
    patch: Mapping[str, Any],
    *,
    operation_label: str = "Candidate-to-markup",
    expected_target_kind: str = "",
) -> dict[str, Any]:
    contract_schema = str(patch.get("apply_contract_schema_version") or "").strip()
    if contract_schema != CANONICAL_MARKUP_APPLY_CONTRACT_SCHEMA:
        raise ValueError(
            f"{operation_label} unsupported apply contract schema: "
            f"{contract_schema!r}; expected "
            f"{CANONICAL_MARKUP_APPLY_CONTRACT_SCHEMA!r}."
        )
    if (
        patch.get("gui_elements")
        or patch.get("image_features")
        or patch.get("markup_groups")
    ):
        raise ValueError(
            f"{operation_label} v2 patch must not mix operations with project sections."
        )
    operations = list(patch.get("operations") or [])
    if len(operations) != 1 or not isinstance(operations[0], Mapping):
        raise ValueError(
            f"{operation_label} v2 patch must contain exactly one object operation."
        )
    operation = dict(operations[0])
    target_kind = str(operation.get("target_kind") or "").strip()
    required_kind = str(expected_target_kind or "").strip()
    if required_kind and target_kind != required_kind:
        raise ValueError(
            f"{operation_label} operation target_kind must be {required_kind!r}, "
            f"got {target_kind!r}."
        )
    if not isinstance(operation.get("payload"), Mapping):
        raise ValueError(f"{operation_label} operation payload must be an object.")
    return operation


def _resolve_candidate_to_markup_apply(
    patch: Mapping[str, Any],
    *,
    canvas: object | None,
    operation_label: str,
) -> tuple[
    dict[str, Any],
    CanonicalMarkupTarget,
    CanonicalMarkupTarget | None,
]:
    patch_payload = dict(patch)
    operation, expected_revision, target_kind, proposed_target = _enriched_target_from_patch(
        patch_payload,
        operation_label=operation_label,
    )
    target = proposed_target
    previous_target = None
    duplicates: list[str] = []
    actual_revision = ""
    changed_fields: list[str] = []
    blockers: list[str] = []
    if operation == "create":
        duplicates = _candidate_to_markup_duplicate_locations(
            canvas,
            target_kind=target_kind,
            target_ref=target.id,
        )
        if duplicates:
            blockers.append(f"{target_kind}_id_duplicate")
    else:
        previous_target = _candidate_to_markup_existing_target(
            canvas,
            target_kind=target_kind,
            target_ref=target.id,
        )
        if previous_target is None:
            blockers.append(f"{target_kind}_target_missing")
        else:
            actual_revision = canonical_markup_target_revision(previous_target)
            if actual_revision != expected_revision:
                blockers.append("target_revision_mismatch")
            try:
                target = _merge_candidate_target(previous_target, proposed_target)
            except ValueError as exc:
                blocker = str(getattr(exc, "blocker", "") or "target_merge_invalid")
                blockers.append(blocker)
            changed_fields = _canonical_target_changed_fields(previous_target, target)
    if isinstance(target, MarkupGroup):
        blockers.extend(_canonical_group_member_blockers(canvas, target))
    properties = dict(target.properties or {})
    markup_ref = dict(properties.get("markup_ref") or {})
    evidence_refs = _evidence_refs_from_properties(properties)
    type_namespace, type_catalog_id, type_id = _canonical_target_type(target)
    diff = {
        "create_elements": [],
        "create_features": [],
        "create_groups": [],
        "update_elements": [],
        "update_features": [],
        "update_groups": [],
        "delete_elements": [],
        "delete_features": [],
        "delete_groups": [],
    }
    if operation == "create":
        diff[f"create_{target_kind}s"] = [_canonical_target_to_dict(target)]
    elif previous_target is not None:
        diff[f"update_{target_kind}s"] = [_canonical_target_to_dict(target)]
        diff[f"before_{target_kind}s"] = [
            _canonical_target_to_dict(previous_target)
        ]
    preview = {
        "schema_version": CANDIDATE_TO_MARKUP_APPLY_PREVIEW_SCHEMA,
        "state": "blocked" if blockers else "ready",
        "operation": str(operation_label or "Candidate-to-markup"),
        "apply_operation": operation,
        "blockers": blockers,
        "duplicate_locations": duplicates,
        "target_kind": target_kind,
        "target_ref": proposed_target.id,
        f"{target_kind}_id": proposed_target.id,
        "expected_target_revision": expected_revision,
        "actual_target_revision": actual_revision,
        "changed_fields": changed_fields,
        "markup_candidate_id": str(patch_payload.get("markup_candidate_id") or ""),
        "decision_id": str(patch_payload.get("decision_id") or ""),
        "cv_mode": str(patch_payload.get("cv_mode") or properties.get("cv_mode") or ""),
        "type_namespace": type_namespace,
        "type_catalog_id": type_catalog_id,
        "type_id": type_id,
        "markup_ref": markup_ref,
        "evidence_refs": evidence_refs,
        "diff": diff,
    }
    return preview, target, copy.deepcopy(previous_target)


def prepare_candidate_to_markup_apply(
    patch: Mapping[str, Any],
    *,
    canvas: object | None = None,
    operation_label: str = "Candidate-to-markup",
) -> CandidateToMarkupApplyPlan:
    patch_payload = dict(patch)
    preview, target, previous_target = _resolve_candidate_to_markup_apply(
        patch_payload,
        canvas=canvas,
        operation_label=operation_label,
    )
    target_kind = str(preview.get("target_kind") or "").strip()
    operation = str(preview.get("apply_operation") or "").strip()
    if preview["blockers"]:
        duplicate_blocker = f"{target_kind}_id_duplicate"
        if duplicate_blocker in preview["blockers"]:
            raise ValueError(
                f"{operation_label} {target_kind} id already exists: {target.id}"
            )
        blockers = ", ".join(str(item) for item in preview["blockers"])
        raise ValueError(f"{operation_label} is blocked: {blockers}")
    return CandidateToMarkupApplyPlan(
        patch=patch_payload,
        operation=operation,
        target_kind=target_kind,
        target=target,
        preview=preview,
        previous_target=previous_target,
        expected_target_revision=str(
            preview.get("expected_target_revision") or ""
        ),
        actual_target_revision=str(preview.get("actual_target_revision") or ""),
    )


def apply_candidate_to_markup_batch(
    patches: Iterable[Mapping[str, Any]],
    *,
    canvas: object,
    operation_label: str = "Candidate-to-markup batch",
    after_apply: Callable[[tuple[CandidateToMarkupApplyPlan, ...]], None] | None = None,
) -> tuple[CandidateToMarkupApplyPlan, ...]:
    """Apply selected independent candidates as one canonical ProjectUndo."""

    patch_rows = tuple(dict(patch) for patch in patches)
    if not patch_rows:
        raise ValueError(f"{operation_label} requires at least one selected patch.")
    plans = tuple(
        prepare_candidate_to_markup_apply(
            patch,
            canvas=canvas,
            operation_label=operation_label,
        )
        for patch in patch_rows
    )
    identities = tuple((plan.target_kind, plan.target_ref) for plan in plans)
    if len(set(identities)) != len(identities):
        raise ValueError(f"{operation_label} contains duplicate canonical targets.")
    applied: list[CandidateToMarkupApplyPlan] = []
    with canonical_markup_apply_transaction(canvas):
        try:
            for plan in plans:
                if plan.operation == "create":
                    mutation_names = (
                        ("create_element", "add_element")
                        if plan.target_kind == "element"
                        else (f"add_{plan.target_kind}",)
                    )
                else:
                    mutation_names = (f"update_{plan.target_kind}",)
                mutation = next(
                    (
                        getattr(canvas, name, None)
                        for name in mutation_names
                        if callable(getattr(canvas, name, None))
                    ),
                    None,
                )
                if not callable(mutation):
                    raise RuntimeError(
                        f"{operation_label} requires one of: "
                        f"{', '.join(mutation_names)}."
                    )
                mutation(plan.target)
                applied.append(plan)
            if after_apply is not None:
                after_apply(plans)
        except Exception as exc:
            rollback_failures = []
            for plan in reversed(applied):
                rollback = rollback_candidate_to_markup_apply(plan, canvas=canvas)
                if not bool(rollback.get("success")):
                    rollback_failures.append(rollback)
            if rollback_failures:
                raise CandidateToMarkupRollbackError(
                    {
                        "attempted": True,
                        "success": False,
                        "remaining_locations": [
                            location
                            for row in rollback_failures
                            for location in row.get("remaining_locations", ())
                        ],
                        "errors": [
                            error
                            for row in rollback_failures
                            for error in row.get("errors", ())
                        ],
                    }
                ) from exc
            raise
    return plans


def mark_canvas_cv_result_applied(panel: object, patch: Mapping[str, Any]) -> bool:
    """Mark a Canvas CV receipt applied only after its transaction committed.

    Promotion patches that do not carry the exact ROI result identity are not
    Canvas-result applies and intentionally leave the lifecycle untouched.
    """

    main_window = getattr(panel, "mw", None)
    controller = getattr(main_window, "deferred_cv_binding", None)
    marker = getattr(controller, "mark_result_applied_if_current", None)
    if not callable(marker):
        return False
    element_id = str(
        patch.get("cv_lifecycle_element_id")
        or patch.get("source_element_id")
        or patch.get("element_id")
        or ""
    )
    run_id = str(patch.get("cv_run_id") or patch.get("run_id") or "")
    artifact_ref = str(
        patch.get("cv_artifact_ref")
        or patch.get("artifact_ref")
        or patch.get("source_artifact_ref")
        or ""
    )
    if not element_id or not run_id or not artifact_ref:
        return False
    return bool(marker(element_id, run_id=run_id, artifact_ref=artifact_ref))


def summarize_candidate_to_markup_apply_preview(
    patch: Mapping[str, Any],
    *,
    canvas: object | None = None,
    operation_label: str = "Candidate-to-markup",
) -> dict[str, Any]:
    patch_payload = dict(patch)
    if not patch_payload:
        return {
            "available": False,
            "state": "missing",
            "blockers": ["patch_missing"],
            "operation": str(operation_label or "Candidate-to-markup"),
        }
    embedded_preview = patch_payload.get("apply_preview")
    if isinstance(embedded_preview, Mapping):
        summary = _summarize_apply_preview_payload(embedded_preview)
        summary["source"] = "embedded"
        return summary
    if patch_payload.get("applied") and not patch_payload.get("operations"):
        return {
            "available": False,
            "state": "applied",
            "blockers": [],
            "operation": str(operation_label or "Candidate-to-markup"),
            "target_kind": str(patch_payload.get("target_kind") or ""),
            "target_ref": str(patch_payload.get("target_ref") or ""),
            "markup_candidate_id": str(patch_payload.get("markup_candidate_id") or ""),
            "decision_id": str(patch_payload.get("decision_id") or ""),
        }
    try:
        preview = preview_candidate_to_markup_apply(
            patch_payload,
            canvas=canvas,
            operation_label=operation_label,
        )
    except Exception as exc:
        target_kind = str(patch_payload.get("target_kind") or "").strip()
        target_ref = str(
            patch_payload.get("target_ref")
            or patch_payload.get("element_id")
            or patch_payload.get("feature_id")
            or patch_payload.get("group_id")
            or ""
        ).strip()
        if not target_kind and patch_payload.get("element_id"):
            target_kind = "element"
        elif not target_kind and patch_payload.get("feature_id"):
            target_kind = "feature"
        elif not target_kind and patch_payload.get("group_id"):
            target_kind = "group"
        summary = {
            "available": True,
            "state": "invalid",
            "operation": str(operation_label or "Candidate-to-markup"),
            "blockers": [_apply_preview_exception_blocker(exc)],
            "target_kind": target_kind,
            "target_ref": target_ref,
            "element_id": target_ref if target_kind == "element" else "",
            "feature_id": target_ref if target_kind == "feature" else "",
            "group_id": target_ref if target_kind == "group" else "",
            "markup_candidate_id": str(patch_payload.get("markup_candidate_id") or ""),
            "decision_id": str(patch_payload.get("decision_id") or ""),
            "error": str(exc),
        }
        unsupported_target_kind = _apply_preview_exception_unsupported_target_kind(exc)
        if unsupported_target_kind:
            summary["unsupported_canonical_target_kind"] = unsupported_target_kind
        return summary
    return _summarize_apply_preview_payload(preview)


def _summarize_apply_preview_payload(preview: Mapping[str, Any]) -> dict[str, Any]:
    diff = dict(preview.get("diff") or {})
    evidence_refs = list(preview.get("evidence_refs") or [])
    return {
        "available": True,
        "schema_version": str(preview.get("schema_version") or ""),
        "state": str(preview.get("state") or ""),
        "operation": str(preview.get("operation") or ""),
        "apply_operation": str(preview.get("apply_operation") or ""),
        "blockers": list(preview.get("blockers") or []),
        "duplicate_locations": list(preview.get("duplicate_locations") or []),
        "target_kind": str(preview.get("target_kind") or ""),
        "target_ref": str(preview.get("target_ref") or ""),
        "element_id": str(preview.get("element_id") or ""),
        "feature_id": str(preview.get("feature_id") or ""),
        "group_id": str(preview.get("group_id") or ""),
        "markup_candidate_id": str(preview.get("markup_candidate_id") or ""),
        "decision_id": str(preview.get("decision_id") or ""),
        "expected_target_revision": str(
            preview.get("expected_target_revision") or ""
        ),
        "actual_target_revision": str(
            preview.get("actual_target_revision") or ""
        ),
        "changed_fields": [
            str(item) for item in list(preview.get("changed_fields") or [])
        ],
        "cv_mode": str(preview.get("cv_mode") or ""),
        "type_namespace": str(preview.get("type_namespace") or ""),
        "type_catalog_id": str(preview.get("type_catalog_id") or ""),
        "type_id": str(preview.get("type_id") or ""),
        "markup_ref": dict(preview.get("markup_ref") or {}),
        "evidence_refs": evidence_refs,
        "evidence_ref_count": len(evidence_refs),
        "unsupported_canonical_target_kind": str(
            preview.get("unsupported_canonical_target_kind") or ""
        ),
        "diff": diff,
        "create_elements": len(list(diff.get("create_elements") or [])),
        "create_features": len(list(diff.get("create_features") or [])),
        "create_groups": len(list(diff.get("create_groups") or [])),
        "update_elements": len(list(diff.get("update_elements") or [])),
        "update_features": len(list(diff.get("update_features") or [])),
        "update_groups": len(list(diff.get("update_groups") or [])),
        "delete_elements": len(list(diff.get("delete_elements") or [])),
        "delete_features": len(list(diff.get("delete_features") or [])),
        "delete_groups": len(list(diff.get("delete_groups") or [])),
    }


def _apply_preview_exception_blocker(exc: Exception) -> str:
    blocker = str(getattr(exc, "blocker", "") or "").strip()
    return blocker or "apply_preview_invalid"


def _apply_preview_exception_unsupported_target_kind(exc: Exception) -> str:
    return str(getattr(exc, "unsupported_canonical_target_kind", "") or "").strip()


def _validate_candidate_decision(
    ref: Any,
    decision: Any,
    *,
    config: CandidateToMarkupConfig,
) -> None:
    if _text_attr(decision, "decision").lower() != "accepted":
        raise ValueError(
            f"{config.error_prefix} requires an accepted review decision."
        )
    for field in config.required_match_fields:
        ref_value = _required_text(ref, field, error_prefix=config.error_prefix)
        decision_value = _required_text(
            decision,
            field,
            error_prefix=config.error_prefix,
        )
        if decision_value != ref_value:
            raise ValueError(
                f"{config.error_prefix} review {field} does not match markup ref."
            )
    for field in config.optional_match_fields:
        decision_value = _text_attr(decision, field)
        if not decision_value:
            continue
        ref_value = _required_text(ref, field, error_prefix=config.error_prefix)
        if decision_value != ref_value:
            raise ValueError(
                f"{config.error_prefix} review {field} does not match markup ref."
            )


def _enriched_target_from_patch(
    patch: Mapping[str, Any],
    *,
    operation_label: str,
) -> tuple[str, str, str, CanonicalMarkupTarget]:
    operation = require_single_canonical_markup_operation(
        patch,
        operation_label=operation_label,
    )
    operation_name = str(operation.get("operation") or "").strip().lower()
    if operation_name not in {"create", "update"}:
        raise ValueError(
            f"{operation_label} unsupported operation: {operation_name!r}."
        )
    patch_operation = str(patch.get("operation") or "").strip().lower()
    if patch_operation != operation_name:
        raise ValueError(
            f"{operation_label} patch operation does not match operation item."
        )
    expected_revision = str(
        operation.get("expected_target_revision") or ""
    ).strip()
    patch_expected_revision = str(
        patch.get("expected_target_revision") or ""
    ).strip()
    if patch_expected_revision != expected_revision:
        raise ValueError(
            f"{operation_label} expected_target_revision does not match "
            "operation item."
        )
    if operation_name == "create" and expected_revision:
        raise ValueError(
            f"{operation_label} create must not carry expected_target_revision."
        )
    if operation_name == "update" and not expected_revision:
        raise ValueError(
            f"{operation_label} update requires expected_target_revision."
        )
    target_kind = str(operation.get("target_kind") or "").strip()
    if target_kind not in {"element", "feature", "group"}:
        raise CandidateToMarkupApplyPreviewError(
            f"{operation_label} unsupported canonical target kind: {target_kind!r}.",
            blocker=UNSUPPORTED_CANONICAL_TARGET_BLOCKER,
            unsupported_canonical_target_kind=target_kind,
        )
    payload = operation.get("payload")
    if not isinstance(payload, Mapping):
        raise ValueError(f"{operation_label} operation payload must be an object.")
    if target_kind == "element":
        target = selector_serializers.screen_element_from_dict(dict(payload))
    elif target_kind == "feature":
        target = selector_serializers.image_primitive_feature_from_dict(
            dict(payload)
        )
    else:
        target = selector_serializers.markup_group_from_dict(dict(payload))
    target_ref = str(operation.get("target_ref") or "").strip()
    if not target_ref or target_ref != str(target.id or "").strip():
        raise ValueError(
            f"{operation_label} operation target_ref must match payload id."
        )
    if str(patch.get("target_kind") or "").strip() != target_kind:
        raise ValueError(
            f"{operation_label} patch target_kind does not match operation."
        )
    if str(patch.get("target_ref") or "").strip() != target_ref:
        raise ValueError(
            f"{operation_label} patch target_ref does not match operation."
        )
    _ensure_patch_target_matches(
        patch,
        dict(target.properties or {}),
        target_kind=target_kind,
        error_prefix=operation_label,
    )
    _enrich_target_with_canonical_refs(target, patch)
    return operation_name, expected_revision, target_kind, target


def _enrich_target_with_canonical_refs(
    target: CanonicalMarkupTarget,
    patch: Mapping[str, Any],
) -> None:
    if isinstance(target, ScreenElement):
        _enrich_element_with_canonical_refs(target, patch)
        return
    if isinstance(target, MarkupGroup):
        properties = dict(target.properties or {})
        candidate_id = str(
            patch.get("markup_candidate_id")
            or properties.get("markup_candidate_id")
            or ""
        ).strip()
        decision_id = str(
            patch.get("decision_id")
            or dict(properties.get("review") or {}).get("decision_id")
            or ""
        ).strip()
        markup_refs_ref = str(
            patch.get("markup_refs_ref")
            or properties.get("markup_refs_ref")
            or properties.get("mode_package_ref")
            or ""
        ).strip()
        if markup_refs_ref:
            properties["markup_refs_ref"] = markup_refs_ref
            properties["mode_package_ref"] = str(
                properties.get("mode_package_ref") or markup_refs_ref
            )
        properties["markup_ref"] = _canonical_group_markup_ref(target)
        if candidate_id:
            properties["markup_candidate_id"] = candidate_id
            properties["markup_candidate_ref"] = {
                "target_kind": "markup_candidate_ref",
                "target_ref": candidate_id,
            }
        evidence_refs = _merged_evidence_refs(
            properties,
            markup_refs_ref=markup_refs_ref,
            candidate_id=candidate_id,
            decision_id=decision_id,
        )
        if evidence_refs:
            properties["evidence_refs"] = evidence_refs
        target.properties = properties
        return
    properties = dict(target.properties or {})
    candidate_id = str(
        patch.get("markup_candidate_id") or properties.get("markup_candidate_id") or ""
    ).strip()
    decision_id = str(
        patch.get("decision_id")
        or dict(properties.get("review") or {}).get("decision_id")
        or ""
    ).strip()
    markup_refs_ref = str(
        patch.get("markup_refs_ref")
        or properties.get("markup_refs_ref")
        or properties.get("mode_package_ref")
        or ""
    ).strip()
    if markup_refs_ref:
        properties["markup_refs_ref"] = markup_refs_ref
        properties["mode_package_ref"] = str(
            properties.get("mode_package_ref") or markup_refs_ref
        )
    properties["markup_ref"] = _canonical_feature_markup_ref(target)
    if candidate_id:
        properties["markup_candidate_id"] = candidate_id
        properties["markup_candidate_ref"] = {
            "target_kind": "markup_candidate_ref",
            "target_ref": candidate_id,
        }
    evidence_refs = _merged_evidence_refs(
        properties,
        markup_refs_ref=markup_refs_ref,
        candidate_id=candidate_id,
        decision_id=decision_id,
    )
    if evidence_refs:
        properties["evidence_refs"] = evidence_refs
    target.properties = properties


def _enrich_element_with_canonical_refs(
    element: ScreenElement,
    patch: Mapping[str, Any],
) -> None:
    properties = dict(element.properties or {})
    candidate_id = str(
        patch.get("markup_candidate_id") or properties.get("markup_candidate_id") or ""
    ).strip()
    decision_id = str(
        patch.get("decision_id")
        or dict(properties.get("review") or {}).get("decision_id")
        or ""
    ).strip()
    markup_refs_ref = str(
        patch.get("markup_refs_ref")
        or properties.get("markup_refs_ref")
        or properties.get("mode_package_ref")
        or ""
    ).strip()
    if markup_refs_ref:
        properties["markup_refs_ref"] = markup_refs_ref
        properties["mode_package_ref"] = str(
            properties.get("mode_package_ref") or markup_refs_ref
        )
    properties["markup_ref"] = _canonical_markup_ref(element)
    if candidate_id:
        properties["markup_candidate_id"] = candidate_id
        properties["markup_candidate_ref"] = {
            "target_kind": "markup_candidate_ref",
            "target_ref": candidate_id,
        }
    evidence_refs = _merged_evidence_refs(
        properties,
        markup_refs_ref=markup_refs_ref,
        candidate_id=candidate_id,
        decision_id=decision_id,
    )
    if evidence_refs:
        properties["evidence_refs"] = evidence_refs
    element.properties = properties


def _canonical_markup_ref(element: ScreenElement) -> dict[str, Any]:
    return {
        "schema_version": CANONICAL_MARKUP_REF_SCHEMA,
        "target_kind": "element",
        "target_ref": element.id,
        "element_id": element.id,
        "type_namespace": element.type_namespace,
        "type_catalog_id": element.type_catalog_id,
        "type_id": element.type_id,
    }


def _canonical_feature_markup_ref(feature: ImagePrimitiveFeature) -> dict[str, Any]:
    properties = dict(feature.properties or {})
    return {
        "schema_version": CANONICAL_MARKUP_REF_SCHEMA,
        "target_kind": "feature",
        "target_ref": feature.id,
        "feature_id": feature.id,
        "feature_kind": (
            feature.kind.value
            if isinstance(feature.kind, FeatureKind)
            else str(feature.kind or "")
        ),
        "type_namespace": str(properties.get("type_namespace") or ""),
        "type_catalog_id": str(properties.get("type_catalog_id") or ""),
        "type_id": str(properties.get("type_id") or ""),
    }


def _canonical_group_markup_ref(group: MarkupGroup) -> dict[str, Any]:
    return {
        "schema_version": CANONICAL_MARKUP_REF_SCHEMA,
        "target_kind": "group",
        "target_ref": group.id,
        "group_id": group.id,
        "group_kind": group.group_kind,
        "type_namespace": group.type_namespace,
        "type_catalog_id": group.type_catalog_id,
        "type_id": group.type_id,
    }


def _canonical_target_to_dict(
    target: CanonicalMarkupTarget,
) -> dict[str, Any]:
    if isinstance(target, ScreenElement):
        return selector_serializers.screen_element_to_dict(target)
    if isinstance(target, ImagePrimitiveFeature):
        return selector_serializers.image_primitive_feature_to_dict(target)
    if isinstance(target, MarkupGroup):
        return selector_serializers.markup_group_to_dict(target)
    raise TypeError(f"Unsupported canonical markup target: {type(target).__name__}.")


def canonical_markup_target_revision(
    target: CanonicalMarkupTarget,
) -> str:
    """Return a stable optimistic-concurrency revision for canonical markup."""
    payload = _canonical_target_to_dict(target)
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return f"sha256:{hashlib.sha256(encoded).hexdigest()}"


def _canonical_target_changed_fields(
    before: CanonicalMarkupTarget,
    after: CanonicalMarkupTarget,
) -> list[str]:
    before_payload = _canonical_target_to_dict(before)
    after_payload = _canonical_target_to_dict(after)
    return sorted(
        key
        for key in set(before_payload) | set(after_payload)
        if before_payload.get(key) != after_payload.get(key)
    )


def _merge_candidate_target(
    existing: CanonicalMarkupTarget,
    proposed: CanonicalMarkupTarget,
) -> CanonicalMarkupTarget:
    if type(existing) is not type(proposed):
        raise CandidateToMarkupApplyPreviewError(
            "Canonical update target type does not match the proposed target.",
            blocker="target_type_mismatch",
        )
    merged = copy.deepcopy(existing)
    if isinstance(merged, ScreenElement) and isinstance(proposed, ScreenElement):
        merged.x1 = proposed.x1
        merged.y1 = proposed.y1
        merged.x2 = proposed.x2
        merged.y2 = proposed.y2
        merged.name = proposed.name
        merged.element_type = proposed.element_type
        merged.description_human = proposed.description_human
        merged.type_namespace = proposed.type_namespace
        merged.type_catalog_id = proposed.type_catalog_id
        merged.type_id = proposed.type_id
        merged.properties = {
            **copy.deepcopy(existing.properties),
            **copy.deepcopy(proposed.properties),
        }
        proposed_geometry_type = str(
            getattr(proposed, "geometry_type", "rect") or "rect"
        )
        setattr(merged, "geometry_type", proposed_geometry_type)
        proposed_geometry_data = copy.deepcopy(
            getattr(proposed, "geometry_data", None)
        )
        if proposed_geometry_data is None:
            if hasattr(merged, "geometry_data"):
                delattr(merged, "geometry_data")
        else:
            setattr(merged, "geometry_data", proposed_geometry_data)
        return merged
    if isinstance(merged, ImagePrimitiveFeature) and isinstance(
        proposed, ImagePrimitiveFeature
    ):
        if merged.kind != proposed.kind:
            raise CandidateToMarkupApplyPreviewError(
                "Canonical update must not change feature kind.",
                blocker="feature_kind_mismatch",
            )
        merged.name = proposed.name
        merged.description_human = proposed.description_human
        merged.geometry = copy.deepcopy(proposed.geometry)
        merged.point = copy.deepcopy(proposed.point)
        merged.source = {
            **copy.deepcopy(existing.source),
            **copy.deepcopy(proposed.source),
        }
        merged.properties = {
            **copy.deepcopy(existing.properties),
            **copy.deepcopy(proposed.properties),
        }
        return merged
    if isinstance(merged, MarkupGroup) and isinstance(proposed, MarkupGroup):
        if merged.group_kind != proposed.group_kind:
            raise CandidateToMarkupApplyPreviewError(
                "Canonical update must not change group kind.",
                blocker="group_kind_mismatch",
            )
        merged.name = proposed.name
        merged.description_human = proposed.description_human
        merged.members = copy.deepcopy(proposed.members)
        merged.type_namespace = proposed.type_namespace
        merged.type_catalog_id = proposed.type_catalog_id
        merged.type_id = proposed.type_id
        merged.properties = {
            **copy.deepcopy(existing.properties),
            **copy.deepcopy(proposed.properties),
        }
        return merged
    raise CandidateToMarkupApplyPreviewError(
        "Unsupported canonical update target.",
        blocker="target_type_mismatch",
    )


def _canonical_target_type(
    target: CanonicalMarkupTarget,
) -> tuple[str, str, str]:
    if isinstance(target, ScreenElement):
        return target.type_namespace, target.type_catalog_id, target.type_id
    if isinstance(target, MarkupGroup):
        return target.type_namespace, target.type_catalog_id, target.type_id
    properties = dict(target.properties or {})
    return (
        str(properties.get("type_namespace") or ""),
        str(properties.get("type_catalog_id") or ""),
        str(properties.get("type_id") or ""),
    )


def _merged_evidence_refs(
    properties: Mapping[str, Any],
    *,
    markup_refs_ref: str,
    candidate_id: str,
    decision_id: str,
) -> list[dict[str, Any]]:
    refs = _evidence_refs_from_properties(properties)
    if markup_refs_ref:
        refs.append(
            {
                "kind": "markup_refs",
                "artifact_ref": markup_refs_ref,
                "markup_candidate_id": candidate_id,
                "decision_id": decision_id,
            }
        )
    source_artifact_ref = str(properties.get("source_artifact_ref") or "").strip()
    if source_artifact_ref:
        refs.append(
            {
                "kind": "source_artifact",
                "artifact_ref": source_artifact_ref,
                "markup_candidate_id": candidate_id,
            }
        )
    return _dedupe_ref_dicts(refs)


def _evidence_refs_from_properties(properties: Mapping[str, Any]) -> list[dict[str, Any]]:
    value = properties.get("evidence_refs")
    if isinstance(value, list):
        return [dict(item) for item in value if isinstance(item, Mapping)]
    if isinstance(value, Mapping):
        return [dict(value)]
    return []


def _dedupe_ref_dicts(refs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in refs:
        normalized = {
            str(key): value
            for key, value in item.items()
            if value not in (None, "", [], {})
        }
        if not normalized:
            continue
        key = json.dumps(
            normalized,
            sort_keys=True,
            ensure_ascii=True,
            separators=(",", ":"),
            default=str,
        )
        if key in seen:
            continue
        seen.add(key)
        result.append(normalized)
    return result


def _candidate_to_markup_duplicate_locations(
    canvas: object | None,
    *,
    target_kind: str,
    target_ref: str,
) -> list[str]:
    if canvas is None:
        return []
    normalized = str(target_ref or "").strip()
    if not normalized:
        return []
    locations: list[str] = []
    if target_kind == "group":
        for label, attr in (
            ("canvas.markup_groups_map", "markup_groups_map"),
            ("canvas.markup_groups_cache", "markup_groups_cache"),
        ):
            mapping = getattr(canvas, attr, None)
            if isinstance(mapping, Mapping) and normalized in mapping:
                locations.append(label)
        return locations
    if target_kind == "feature":
        feature_controller = getattr(canvas, "feature_controller", None)
        for label, owner, attr in (
            ("canvas.features_map", canvas, "features_map"),
            ("canvas.features_cache", canvas, "features_cache"),
            ("feature_controller.features_cache", feature_controller, "features_cache"),
        ):
            mapping = getattr(owner, attr, None) if owner is not None else None
            if isinstance(mapping, Mapping) and normalized in mapping:
                locations.append(label)
        return locations
    graph_manager = getattr(canvas, "graph_manager", None)
    element_controller = getattr(canvas, "element_controller", None)
    for label, owner, attr in (
        ("canvas.elements_cache", canvas, "elements_cache"),
        ("canvas.elements_data", canvas, "elements_data"),
        ("element_controller.elements_cache", element_controller, "elements_cache"),
        ("graph_manager.elements", graph_manager, "elements"),
    ):
        mapping = getattr(owner, attr, None) if owner is not None else None
        if isinstance(mapping, Mapping) and normalized in mapping:
            locations.append(label)
    return locations


def _candidate_to_markup_existing_target(
    canvas: object | None,
    *,
    target_kind: str,
    target_ref: str,
) -> CanonicalMarkupTarget | None:
    if canvas is None:
        return None
    normalized = str(target_ref or "").strip()
    if not normalized:
        return None
    if target_kind == "group":
        owners = (
            (canvas, "markup_groups_map"),
            (canvas, "markup_groups_cache"),
        )
        expected_type = MarkupGroup
    elif target_kind == "feature":
        feature_controller = getattr(canvas, "feature_controller", None)
        owners = (
            (canvas, "features_map"),
            (canvas, "features_cache"),
            (feature_controller, "features_cache"),
        )
        expected_type = ImagePrimitiveFeature
    else:
        graph_manager = getattr(canvas, "graph_manager", None)
        element_controller = getattr(canvas, "element_controller", None)
        owners = (
            (canvas, "elements_cache"),
            (canvas, "elements_data"),
            (element_controller, "elements_cache"),
            (graph_manager, "elements"),
        )
        expected_type = ScreenElement
    found: list[CanonicalMarkupTarget] = []
    for owner, attr in owners:
        mapping = getattr(owner, attr, None) if owner is not None else None
        if not isinstance(mapping, Mapping) or normalized not in mapping:
            continue
        value = mapping[normalized]
        if not isinstance(value, expected_type):
            raise ValueError(
                f"Canonical {target_kind} map contains an invalid target "
                f"for {normalized!r}."
            )
        found.append(value)
    if not found:
        return None
    revisions = {canonical_markup_target_revision(item) for item in found}
    if len(revisions) != 1:
        raise ValueError(
            f"Canonical {target_kind} caches diverged for {normalized!r}."
        )
    return found[0]


def _canonical_group_member_blockers(
    canvas: object | None,
    group: MarkupGroup,
) -> list[str]:
    if canvas is None:
        return []
    elements = getattr(canvas, "elements_map", None)
    if not isinstance(elements, Mapping):
        elements = getattr(canvas, "elements_cache", None)
    features = getattr(canvas, "features_map", None)
    if not isinstance(features, Mapping):
        features = getattr(canvas, "features_cache", None)
    elements = elements if isinstance(elements, Mapping) else {}
    features = features if isinstance(features, Mapping) else {}
    blockers = []
    for member in group.members:
        owner = elements if member.target_kind.value == "element" else features
        if member.target_ref not in owner:
            blockers.append(
                f"group_member_missing:{member.target_kind.value}:{member.target_ref}"
            )
    return blockers


def _element_properties(
    ref: Any,
    decision: Any,
    *,
    config: CandidateToMarkupConfig,
    geometry: dict[str, Any],
) -> dict[str, Any]:
    properties: dict[str, Any] = {
        "source": config.source_property,
        "cv_mode": config.cv_mode,
        "markup_candidate_id": _required_text(
            ref,
            "markup_candidate_id",
            error_prefix=config.error_prefix,
        ),
        "evidence_kind": _text_attr(ref, "evidence_kind"),
        "evidence_id": _text_attr(ref, "evidence_id"),
        "source_artifact_ref": _text_attr(ref, "source_artifact_ref"),
        "geometry": geometry,
        "evidence_properties": dict(_dict_attr(ref, "properties")),
    }
    if config.include_type_properties:
        properties.update(
            {
                "type_namespace": _text_attr(ref, "type_namespace"),
                "type_catalog_id": _text_attr(ref, "type_catalog_id"),
                "type_id": _text_attr(ref, "type_id"),
            }
        )
    for key in config.ref_property_keys:
        value = _text_attr(ref, key)
        if value:
            properties[key] = value
    review_payload: dict[str, Any] = {
        "decision_id": _required_text(
            decision,
            "decision_id",
            error_prefix=config.error_prefix,
        ),
        "decision": _text_attr(decision, "decision"),
        "reviewer": _text_attr(decision, "reviewer"),
        "created_at": _text_attr(decision, "created_at"),
    }
    for key in config.review_property_keys:
        value = _text_attr(decision, key)
        if value:
            review_payload[key] = value
    review_target = _review_target(decision)
    if review_target:
        review_payload["review_target"] = review_target
    properties["review"] = review_payload
    return properties


def _geometry_bounds(
    geometry: dict[str, Any],
    *,
    allowed_spaces: tuple[str, ...],
    allow_point_geometry: bool,
    min_polygon_points: int,
    error_prefix: str,
) -> tuple[int, int, int, int]:
    space = str(geometry.get("space") or "").strip()
    if space and space not in set(allowed_spaces):
        allowed = " or ".join(allowed_spaces)
        raise ValueError(
            f"{error_prefix} requires image-space geometry ({allowed}), got {space!r}."
        )
    bbox = geometry.get("bbox")
    if isinstance(bbox, dict):
        return _bbox_bounds(bbox, error_prefix=error_prefix)
    points = _geometry_points(geometry)
    if points:
        if _is_polygon_geometry(geometry) and len(_parse_points(points)) < min_polygon_points:
            raise ValueError(
                f"{error_prefix} polygon requires at least {min_polygon_points} points."
            )
        return _points_bounds(points, error_prefix=error_prefix)
    if allow_point_geometry and geometry.get("type") == "point":
        x = float(geometry.get("x", 0.0) or 0.0)
        y = float(geometry.get("y", 0.0) or 0.0)
        return _bbox_bounds(
            {"x": x - 1.0, "y": y - 1.0, "width": 2.0, "height": 2.0},
            error_prefix=error_prefix,
        )
    if geometry.get("type") or geometry.get("coordinates"):
        raise ValueError(
            f"{error_prefix} requires image-space geometry "
            "(bbox, polygon or points)."
        )
    raise ValueError(f"{error_prefix} requires bbox, polygon or points geometry.")


def _bbox_bounds(bbox: dict[str, Any], *, error_prefix: str) -> tuple[int, int, int, int]:
    x = float(bbox.get("x", 0.0) or 0.0)
    y = float(bbox.get("y", 0.0) or 0.0)
    width = float(bbox.get("width", bbox.get("w", 0.0)) or 0.0)
    height = float(bbox.get("height", bbox.get("h", 0.0)) or 0.0)
    if width <= 0.0 or height <= 0.0:
        raise ValueError(f"{error_prefix} bbox width and height must be positive.")
    x1 = int(round(x))
    y1 = int(round(y))
    return x1, y1, int(round(x + width)), int(round(y + height))


def _geometry_points(geometry: dict[str, Any]) -> list[Any]:
    if isinstance(geometry.get("polygon"), list):
        return list(geometry["polygon"])
    if isinstance(geometry.get("points"), list):
        return list(geometry["points"])
    if geometry.get("type") == "polygon" and isinstance(geometry.get("points"), list):
        return list(geometry["points"])
    return []


def _is_polygon_geometry(geometry: dict[str, Any]) -> bool:
    return isinstance(geometry.get("polygon"), list) or geometry.get("type") == "polygon"


def _points_bounds(points: list[Any], *, error_prefix: str) -> tuple[int, int, int, int]:
    parsed = _parse_points(points)
    if len(parsed) < 2:
        raise ValueError(f"{error_prefix} points require at least two points.")
    xs = [point[0] for point in parsed]
    ys = [point[1] for point in parsed]
    x1 = int(round(min(xs)))
    y1 = int(round(min(ys)))
    x2 = int(round(max(xs)))
    y2 = int(round(max(ys)))
    if x2 <= x1 or y2 <= y1:
        raise ValueError(f"{error_prefix} point bounds must be positive.")
    return x1, y1, x2, y2


def _parse_points(points: list[Any]) -> list[tuple[float, float]]:
    parsed: list[tuple[float, float]] = []
    for point in points:
        if isinstance(point, dict):
            parsed.append(
                (
                    float(point.get("x", 0.0) or 0.0),
                    float(point.get("y", 0.0) or 0.0),
                )
            )
        elif isinstance(point, (list, tuple)) and len(point) >= 2:
            parsed.append((float(point[0] or 0.0), float(point[1] or 0.0)))
    return parsed


def _default_element_name(ref: Any, *, config: CandidateToMarkupConfig) -> str:
    properties = _dict_attr(ref, "properties")
    label = ""
    for key in config.label_property_keys:
        label = str(properties.get(key) or "").strip()
        if label:
            break
    if not label:
        label = _text_attr(ref, "type_id") or _text_attr(ref, "evidence_kind")
    parts = [config.default_name_prefix, label]
    if config.include_evidence_id_in_name:
        parts.append(_text_attr(ref, "evidence_id"))
    return " ".join(item for item in parts if item).strip()


def _review_target(decision: Any) -> dict[str, Any]:
    metadata = _dict_attr(decision, "metadata")
    review_target = metadata.get("review_target")
    if isinstance(review_target, dict):
        return dict(review_target)
    return {}


def _ensure_supported_canonical_target(
    ref: Any,
    decision: Any,
    *,
    target_kind: str,
    error_prefix: str,
) -> None:
    allowed_kinds = _allowed_review_target_kinds(target_kind)
    _raise_for_mismatched_direct_review_target(
        decision,
        allowed_kinds=allowed_kinds,
        error_prefix=error_prefix,
    )
    _raise_for_mismatched_review_target(
        _review_target(decision),
        allowed_kinds=allowed_kinds,
        error_prefix=error_prefix,
    )
    properties = _dict_attr(ref, "properties")
    _raise_for_mismatched_review_target(
        _mapping_value(properties.get("review_target")),
        allowed_kinds=allowed_kinds,
        error_prefix=error_prefix,
    )


def _ensure_patch_uses_supported_canonical_target(
    patch: Mapping[str, Any],
    properties: Mapping[str, Any],
    *,
    error_prefix: str,
) -> None:
    _raise_for_unsupported_direct_review_target(
        patch,
        error_prefix=error_prefix,
    )
    _raise_for_unsupported_review_target(
        _mapping_value(patch.get("review_target")),
        error_prefix=error_prefix,
    )
    metadata = _mapping_value(patch.get("metadata"))
    _raise_for_unsupported_review_target(
        _mapping_value(metadata.get("review_target")),
        error_prefix=error_prefix,
    )
    review = _mapping_value(properties.get("review"))
    _raise_for_unsupported_direct_review_target(
        review,
        error_prefix=error_prefix,
    )
    _raise_for_unsupported_review_target(
        _mapping_value(review.get("review_target")),
        error_prefix=error_prefix,
    )


def _ensure_patch_target_matches(
    patch: Mapping[str, Any],
    properties: Mapping[str, Any],
    *,
    target_kind: str,
    error_prefix: str,
) -> None:
    allowed_kinds = _allowed_review_target_kinds(target_kind)
    for owner in (patch, _mapping_value(patch.get("metadata"))):
        _raise_for_mismatched_direct_review_target(
            owner,
            allowed_kinds=allowed_kinds,
            error_prefix=error_prefix,
        )
        _raise_for_mismatched_review_target(
            _mapping_value(owner.get("review_target")),
            allowed_kinds=allowed_kinds,
            error_prefix=error_prefix,
        )
    review = _mapping_value(properties.get("review"))
    _raise_for_mismatched_direct_review_target(
        review,
        allowed_kinds=allowed_kinds,
        error_prefix=error_prefix,
    )
    _raise_for_mismatched_review_target(
        _mapping_value(review.get("review_target")),
        allowed_kinds=allowed_kinds,
        error_prefix=error_prefix,
    )


def _allowed_review_target_kinds(target_kind: str) -> set[str]:
    normalized = str(target_kind or "").strip()
    if normalized == "element":
        return {"element_id"}
    if normalized == "feature":
        return {"feature_id", "region_id"}
    if normalized == "group":
        return {"track_group_id"}
    raise ValueError(f"Unsupported canonical target kind: {normalized!r}.")


def _raise_for_unsupported_review_target(
    review_target: Mapping[str, Any],
    *,
    error_prefix: str,
) -> None:
    if not review_target:
        return
    target_kind = str(review_target.get("target_kind") or "").strip()
    markup_ref_kind = str(review_target.get("markup_ref_kind") or "").strip()
    if target_kind != "markup_ref" or not markup_ref_kind:
        return
    if markup_ref_kind in _SUPPORTED_EXISTING_TARGET_REF_KINDS:
        return
    raise CandidateToMarkupApplyPreviewError(
        f"{error_prefix} unsupported canonical target kind: "
        f"markup_ref_kind={markup_ref_kind}. "
        "Legacy project-section apply accepts only element_id; use the v2 "
        "operations contract for enabled feature/group targets.",
        blocker=UNSUPPORTED_CANONICAL_TARGET_BLOCKER,
        unsupported_canonical_target_kind=markup_ref_kind,
    )


def _raise_for_mismatched_review_target(
    review_target: Mapping[str, Any],
    *,
    allowed_kinds: set[str],
    error_prefix: str,
) -> None:
    if not review_target:
        return
    target_kind = str(review_target.get("target_kind") or "").strip()
    markup_ref_kind = str(review_target.get("markup_ref_kind") or "").strip()
    if target_kind != "markup_ref" or not markup_ref_kind:
        return
    if markup_ref_kind in allowed_kinds:
        return
    raise CandidateToMarkupApplyPreviewError(
        f"{error_prefix} canonical target kind mismatch: "
        f"markup_ref_kind={markup_ref_kind}; expected one of "
        f"{', '.join(sorted(allowed_kinds))}.",
        blocker=UNSUPPORTED_CANONICAL_TARGET_BLOCKER,
        unsupported_canonical_target_kind=markup_ref_kind,
    )


def _raise_for_mismatched_direct_review_target(
    decision: Any,
    *,
    allowed_kinds: set[str],
    error_prefix: str,
) -> None:
    for field in ("element_id", "region_id", "feature_id", "track_group_id"):
        value = _text_attr(decision, field)
        if not value or field in allowed_kinds:
            continue
        raise CandidateToMarkupApplyPreviewError(
            f"{error_prefix} canonical target kind mismatch: "
            f"markup_ref_kind={field}; expected one of "
            f"{', '.join(sorted(allowed_kinds))}.",
            blocker=UNSUPPORTED_CANONICAL_TARGET_BLOCKER,
            unsupported_canonical_target_kind=field,
        )


def _review_target_ref(decision: Any, *, allowed_kinds: set[str]) -> str:
    review_target = _review_target(decision)
    if str(review_target.get("target_kind") or "").strip() != "markup_ref":
        return ""
    if str(review_target.get("markup_ref_kind") or "").strip() not in allowed_kinds:
        return ""
    return str(review_target.get("target_ref") or "").strip()


def _raise_for_unsupported_direct_review_target(
    decision: Any,
    *,
    error_prefix: str,
) -> None:
    for field in ("region_id", "feature_id", "track_group_id"):
        value = _text_attr(decision, field)
        if not value:
            continue
        raise CandidateToMarkupApplyPreviewError(
            f"{error_prefix} unsupported canonical target kind: "
            f"markup_ref_kind={field}. "
            "Legacy project-section apply accepts only element_id; use the v2 "
            "operations contract for enabled feature/group targets.",
            blocker=UNSUPPORTED_CANONICAL_TARGET_BLOCKER,
            unsupported_canonical_target_kind=field,
        )


def _mapping_value(value: object) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _required_text(obj: Any, field: str, *, error_prefix: str) -> str:
    value = _text_attr(obj, field)
    if not value:
        raise ValueError(f"{error_prefix} requires {field}.")
    return value


def _text_attr(obj: Any, field: str) -> str:
    if isinstance(obj, dict):
        return str(obj.get(field) or "").strip()
    return str(getattr(obj, field, "") or "").strip()


def _dict_attr(obj: Any, field: str) -> dict[str, Any]:
    value = obj.get(field) if isinstance(obj, dict) else getattr(obj, field, None)
    if isinstance(value, dict):
        return dict(value)
    return {}


def _safe_token(value: object) -> str:
    text = str(value or "").strip()
    cleaned = "".join(
        char if char.isalnum() or char in {"-", "_"} else "_" for char in text
    )
    return cleaned.strip("_") or "unknown"
