"""Plan 40A projection from Plan 39 surfaces to metric contracts."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import hashlib
import json
from typing import Any

from screen_selector.cv.supported_surface import (
    CVSurfaceInventoryManifest,
    build_surface_inventory_manifest,
    collect_association_backend_registrations,
    collect_method_registrations,
    collect_temporal_provider_registrations,
)

from .registry import CVQualityMetricRegistry


CV_QUALITY_COVERAGE_SCHEMA_VERSION = 1
_MAX_COVERAGE_ENTRIES = 8192


class CVQualityCoverageStatus(str, Enum):
    AVAILABLE = "available"
    UNAVAILABLE = "unavailable"
    FAILED = "failed"


def _text(
    value: object,
    field_name: str,
    *,
    max_length: int = 1024,
) -> str:
    normalized = str(value or "").strip()
    if not normalized:
        raise ValueError(f"{field_name} is required.")
    if len(normalized) > max_length:
        raise ValueError(f"{field_name} exceeds its bounded contract.")
    return normalized


def _optional_text(
    value: object,
    field_name: str,
    *,
    max_length: int = 4096,
) -> str:
    normalized = str(value or "").strip()
    if len(normalized) > max_length:
        raise ValueError(f"{field_name} exceeds its bounded contract.")
    return normalized


def _refs(
    values: object,
    field_name: str,
    *,
    allow_empty: bool = True,
) -> tuple[str, ...]:
    if isinstance(values, (str, bytes)):
        raise TypeError(f"{field_name} must be a sequence.")
    normalized = tuple(
        dict.fromkeys(
            _text(item, f"{field_name} item", max_length=512)
            for item in tuple(values or ())
        )
    )
    if not allow_empty and not normalized:
        raise ValueError(f"{field_name} must not be empty.")
    if len(normalized) > 128:
        raise ValueError(f"{field_name} exceeds its bounded contract.")
    return normalized


def _canonical_ref(prefix: str, value: object) -> str:
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return f"{prefix}:sha256:{hashlib.sha256(encoded).hexdigest()}"


@dataclass(frozen=True, slots=True)
class CVQualityCapabilityMetricPolicy:
    capability_key: str
    metric_family_ref: str
    metric_refs: tuple[str, ...]
    primitive_success_ref: str
    workflow_success_ref: str
    policy_ref: str
    measurable: bool = True
    unavailable_reason: str = ""

    def __post_init__(self) -> None:
        for name in (
            "capability_key",
            "metric_family_ref",
            "primitive_success_ref",
            "workflow_success_ref",
            "policy_ref",
        ):
            object.__setattr__(
                self,
                name,
                _text(getattr(self, name), name),
            )
        if not isinstance(self.measurable, bool):
            raise TypeError("measurable must be a boolean.")
        metric_refs = _refs(self.metric_refs, "metric_refs")
        reason = _optional_text(
            self.unavailable_reason,
            "unavailable_reason",
        )
        if self.measurable:
            if not metric_refs:
                raise ValueError(
                    "measurable capability policy requires metric_refs."
                )
            if reason:
                raise ValueError(
                    "measurable capability policy cannot be unavailable."
                )
        else:
            if metric_refs:
                raise ValueError(
                    "unmeasurable capability policy cannot declare metrics."
                )
            if not reason:
                raise ValueError(
                    "unmeasurable capability policy requires a reason."
                )
        object.__setattr__(self, "metric_refs", metric_refs)
        object.__setattr__(self, "unavailable_reason", reason)


@dataclass(frozen=True, slots=True)
class CVQualityCoverageEntry:
    registration_ref: str
    capability_key: str
    component_kind: str
    component_id: str
    app_mode: str
    output_kind: str
    surface_status: str
    status: CVQualityCoverageStatus
    metric_family_ref: str = ""
    metric_refs: tuple[str, ...] = ()
    primitive_success_ref: str = ""
    workflow_success_ref: str = ""
    policy_ref: str = ""
    issue_codes: tuple[str, ...] = ()
    message: str = ""

    def __post_init__(self) -> None:
        for name in (
            "registration_ref",
            "component_kind",
            "component_id",
            "app_mode",
            "output_kind",
            "surface_status",
        ):
            object.__setattr__(
                self,
                name,
                _text(getattr(self, name), name),
            )
        status = (
            self.status
            if isinstance(self.status, CVQualityCoverageStatus)
            else CVQualityCoverageStatus(str(self.status))
        )
        capability_key = _optional_text(
            self.capability_key,
            "capability_key",
        )
        optional_refs = {}
        for name in (
            "metric_family_ref",
            "primitive_success_ref",
            "workflow_success_ref",
            "policy_ref",
        ):
            optional_refs[name] = _optional_text(
                getattr(self, name),
                name,
            )
        metric_refs = _refs(self.metric_refs, "metric_refs")
        issues = _refs(self.issue_codes, "issue_codes")
        message = _optional_text(self.message, "message")
        if status is CVQualityCoverageStatus.AVAILABLE:
            if (
                not capability_key
                or not metric_refs
                or not all(optional_refs.values())
                or issues
            ):
                raise ValueError(
                    "available coverage requires a complete metric policy."
                )
        elif not issues:
            raise ValueError(
                "unavailable/failed coverage requires issue codes."
            )
        object.__setattr__(self, "status", status)
        object.__setattr__(self, "capability_key", capability_key)
        for name, value in optional_refs.items():
            object.__setattr__(self, name, value)
        object.__setattr__(self, "metric_refs", metric_refs)
        object.__setattr__(self, "issue_codes", issues)
        object.__setattr__(self, "message", message)

    @property
    def coverage_ref(self) -> str:
        return _canonical_ref(
            "cv.quality.coverage",
            {
                "capability_key": self.capability_key,
                "policy_ref": self.policy_ref,
                "registration_ref": self.registration_ref,
                "status": self.status.value,
            },
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "coverage_ref": self.coverage_ref,
            "registration_ref": self.registration_ref,
            "capability_key": self.capability_key,
            "component_kind": self.component_kind,
            "component_id": self.component_id,
            "app_mode": self.app_mode,
            "output_kind": self.output_kind,
            "surface_status": self.surface_status,
            "status": self.status.value,
            "metric_family_ref": self.metric_family_ref,
            "metric_refs": list(self.metric_refs),
            "primitive_success_ref": self.primitive_success_ref,
            "workflow_success_ref": self.workflow_success_ref,
            "policy_ref": self.policy_ref,
            "issue_codes": list(self.issue_codes),
            "message": self.message,
        }


@dataclass(frozen=True, slots=True)
class CVQualityCoverageTable:
    surface_manifest_ref: str
    policy_revision: str
    entries: tuple[CVQualityCoverageEntry, ...]
    schema_version: int = CV_QUALITY_COVERAGE_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if (
            isinstance(self.schema_version, bool)
            or self.schema_version != CV_QUALITY_COVERAGE_SCHEMA_VERSION
        ):
            raise ValueError("unsupported quality coverage schema version.")
        object.__setattr__(
            self,
            "surface_manifest_ref",
            _text(self.surface_manifest_ref, "surface_manifest_ref"),
        )
        object.__setattr__(
            self,
            "policy_revision",
            _text(self.policy_revision, "policy_revision"),
        )
        entries = tuple(self.entries or ())
        if not entries:
            raise ValueError("quality coverage table must contain entries.")
        if len(entries) > _MAX_COVERAGE_ENTRIES:
            raise ValueError("quality coverage table exceeds its bound.")
        if any(not isinstance(item, CVQualityCoverageEntry) for item in entries):
            raise TypeError("entries must be CVQualityCoverageEntry values.")
        ordered = tuple(sorted(entries, key=lambda item: item.coverage_ref))
        if len({item.coverage_ref for item in ordered}) != len(ordered):
            raise ValueError("quality coverage contains duplicate entries.")
        object.__setattr__(self, "entries", ordered)

    @property
    def table_ref(self) -> str:
        return _canonical_ref("cv.quality.coverage_table", self._content_dict())

    def _content_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "surface_manifest_ref": self.surface_manifest_ref,
            "policy_revision": self.policy_revision,
            "entries": [item.to_dict() for item in self.entries],
        }

    def to_dict(self) -> dict[str, Any]:
        return {**self._content_dict(), "table_ref": self.table_ref}


def build_quality_coverage_table(
    surface_manifest: CVSurfaceInventoryManifest,
    policies: tuple[CVQualityCapabilityMetricPolicy, ...],
    metric_registry: CVQualityMetricRegistry,
    *,
    policy_revision: str,
) -> CVQualityCoverageTable:
    if not isinstance(surface_manifest, CVSurfaceInventoryManifest):
        raise TypeError(
            "surface_manifest must be a CVSurfaceInventoryManifest."
        )
    if not isinstance(metric_registry, CVQualityMetricRegistry):
        raise TypeError("metric_registry must be a CVQualityMetricRegistry.")
    typed_policies = tuple(policies or ())
    if any(
        not isinstance(item, CVQualityCapabilityMetricPolicy)
        for item in typed_policies
    ):
        raise TypeError(
            "policies must be CVQualityCapabilityMetricPolicy values."
        )
    if len({item.capability_key for item in typed_policies}) != len(
        typed_policies
    ):
        raise ValueError("quality coverage contains duplicate policies.")
    manifest_keys = {
        item.capability_key
        for item in surface_manifest.entries
        if item.capability_key
    }
    unknown_policy_keys = tuple(
        item.capability_key
        for item in typed_policies
        if item.capability_key not in manifest_keys
    )
    if unknown_policy_keys:
        raise ValueError(
            "quality metric policy references an unknown surface capability."
        )
    policy_by_key = {
        item.capability_key: item for item in typed_policies
    }
    entries: list[CVQualityCoverageEntry] = []
    for surface_entry in surface_manifest.entries:
        registration = surface_entry.registration
        base = {
            "registration_ref": registration.registration_ref,
            "capability_key": surface_entry.capability_key,
            "component_kind": registration.component_kind.value,
            "component_id": registration.component_id,
            "app_mode": registration.app_mode,
            "output_kind": registration.output_kind,
            "surface_status": surface_entry.status.value,
        }
        if surface_entry.identity is None:
            entries.append(
                CVQualityCoverageEntry(
                    **base,
                    status=CVQualityCoverageStatus.UNAVAILABLE,
                    issue_codes=("quality.surface_identity_unavailable",),
                    message=surface_entry.message,
                )
            )
            continue
        policy = policy_by_key.get(surface_entry.capability_key)
        if policy is None:
            entries.append(
                CVQualityCoverageEntry(
                    **base,
                    status=CVQualityCoverageStatus.UNAVAILABLE,
                    issue_codes=("quality.metric_policy_unavailable",),
                    message=(
                        "No owner metric policy maps this canonical surface."
                    ),
                )
            )
            continue
        policy_fields = {
            "metric_family_ref": policy.metric_family_ref,
            "metric_refs": policy.metric_refs,
            "primitive_success_ref": policy.primitive_success_ref,
            "workflow_success_ref": policy.workflow_success_ref,
            "policy_ref": policy.policy_ref,
        }
        if not policy.measurable:
            entries.append(
                CVQualityCoverageEntry(
                    **base,
                    **policy_fields,
                    status=CVQualityCoverageStatus.UNAVAILABLE,
                    issue_codes=("quality.measurable_contract_unavailable",),
                    message=policy.unavailable_reason,
                )
            )
            continue
        missing_metrics = tuple(
            metric_ref
            for metric_ref in policy.metric_refs
            if metric_registry.metric(metric_ref) is None
        )
        if missing_metrics:
            entries.append(
                CVQualityCoverageEntry(
                    **base,
                    **policy_fields,
                    status=CVQualityCoverageStatus.UNAVAILABLE,
                    issue_codes=("quality.metric_definition_unavailable",),
                    message=(
                        "Metric definitions are not registered: "
                        + ", ".join(missing_metrics)
                    ),
                )
            )
            continue
        entries.append(
            CVQualityCoverageEntry(
                **base,
                **policy_fields,
                status=CVQualityCoverageStatus.AVAILABLE,
            )
        )
    return CVQualityCoverageTable(
        surface_manifest_ref=surface_manifest.manifest_ref,
        policy_revision=policy_revision,
        entries=tuple(entries),
    )


def build_registered_quality_coverage(
    *,
    method_registry: object,
    method_app_modes: tuple[object, ...],
    temporal_provider_registry: object,
    temporal_app_modes: tuple[object, ...],
    association_backend_registry: object,
    association_app_modes: tuple[object, ...],
    surface_identity_policies: tuple[object, ...],
    metric_policies: tuple[CVQualityCapabilityMetricPolicy, ...],
    metric_registry: CVQualityMetricRegistry,
    inventory_revision: str,
    policy_revision: str,
) -> tuple[CVSurfaceInventoryManifest, CVQualityCoverageTable]:
    """Compose one explicit coverage table for all registered CV outputs.

    The caller must provide every app-mode scope and every approved policy.
    Missing policy is represented as an unavailable row; no registry or mode
    defaults are inferred here.
    """

    registrations = (
        *collect_method_registrations(
            method_registry,
            app_modes=method_app_modes,
        ),
        *collect_temporal_provider_registrations(
            temporal_provider_registry,
            app_modes=temporal_app_modes,
        ),
        *collect_association_backend_registrations(
            association_backend_registry,
            app_modes=association_app_modes,
        ),
    )
    surface_manifest = build_surface_inventory_manifest(
        registrations,
        surface_identity_policies,
        inventory_revision=inventory_revision,
    )
    coverage_table = build_quality_coverage_table(
        surface_manifest,
        metric_policies,
        metric_registry,
        policy_revision=policy_revision,
    )
    return surface_manifest, coverage_table


__all__ = [
    "CV_QUALITY_COVERAGE_SCHEMA_VERSION",
    "CVQualityCapabilityMetricPolicy",
    "CVQualityCoverageEntry",
    "CVQualityCoverageStatus",
    "CVQualityCoverageTable",
    "build_registered_quality_coverage",
    "build_quality_coverage_table",
]
