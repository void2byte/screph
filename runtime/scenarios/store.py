"""Explicit ArtifactStore persistence for runtime scenarios and reports."""

from __future__ import annotations

import hashlib
from dataclasses import fields, is_dataclass
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any, Mapping

from project_core import ArtifactStore, canonical_json_bytes
from runtime.inspection import ArtifactPayloadRef
from runtime.sources import (
    BackpressurePolicy,
    CoordinateSpace,
    SourceKind,
    SourceRect,
    SourceSpec,
    SourceTimingMode,
)

from .contracts import (
    RuntimeAssertionSpec,
    RuntimeScenarioSpec,
    RuntimeSessionReport,
    RuntimeSubjectRef,
)

RUNTIME_REPORT_STORE_OWNER = "runtime.reports"
RUNTIME_REPORT_MEDIA_TYPE = "application/vnd.screph.runtime-report+json"
RUNTIME_SCENARIO_STORE_OWNER = "runtime.scenarios"
RUNTIME_SCENARIO_MEDIA_TYPE = "application/vnd.screph.runtime-scenario+json"
RUNTIME_SCENARIO_CATALOG_SCHEMA = "1.0"
RUNTIME_SCENARIO_CATALOG_NAME = "runtime-scenarios-v1"
RUNTIME_SCENARIO_CATALOG_REF = "manifests/runtime-scenarios-v1.json"


class RuntimeReportStoreError(RuntimeError):
    """A runtime report could not be published or resolved exactly."""


class RuntimeScenarioStoreError(RuntimeError):
    """A runtime scenario could not be published or resolved exactly."""


class RuntimeScenarioStore:
    """Immutable scenario documents plus a CAS-protected project catalog."""

    def __init__(self, artifacts: ArtifactStore) -> None:
        if not isinstance(artifacts, ArtifactStore):
            raise TypeError("artifacts must be an ArtifactStore")
        self._artifacts = artifacts

    @property
    def artifact_root(self) -> Path:
        return self._artifacts.root_dir

    def publish(self, scenario: RuntimeScenarioSpec) -> ArtifactPayloadRef:
        if not isinstance(scenario, RuntimeScenarioSpec):
            raise TypeError("scenario must be a RuntimeScenarioSpec")
        identity = hashlib.sha256(scenario.scenario_id.encode("utf-8")).hexdigest()
        artifact_id = f"runtime/scenarios/{identity}.json"
        document = runtime_scenario_document(scenario)
        try:
            if self._artifacts.has_artifact(artifact_id):
                existing = self._artifacts.load_json(artifact_id)
                if existing != document:
                    raise RuntimeScenarioStoreError(
                        "scenario_id already identifies a different document"
                    )
                digest = self._artifacts.current_digest(artifact_id)
                if digest is None:
                    raise RuntimeScenarioStoreError(
                        "existing scenario digest is unavailable"
                    )
                size_bytes = len(canonical_json_bytes(document))
            else:
                record = self._artifacts.write_json(
                    artifact_id,
                    document,
                    producer=RUNTIME_SCENARIO_STORE_OWNER,
                    metadata={
                        "scenario_id": scenario.scenario_id,
                        "project_id": scenario.project_id,
                        "project_revision": scenario.project_revision,
                        "target_id": scenario.target_id,
                        "schema_version": scenario.schema_version,
                    },
                )
                digest = record.content_sha256
                size_bytes = record.size_bytes
        except RuntimeScenarioStoreError:
            raise
        except Exception as exc:
            raise RuntimeScenarioStoreError(
                f"Runtime scenario publication failed: {exc}"
            ) from exc
        ref = ArtifactPayloadRef(
            owner_id=RUNTIME_SCENARIO_STORE_OWNER,
            artifact_id=artifact_id,
            artifact_revision=digest,
            digest=digest,
            schema_version=scenario.schema_version,
            media_type=RUNTIME_SCENARIO_MEDIA_TYPE,
            metadata={
                "scenario_id": scenario.scenario_id,
                "project_id": scenario.project_id,
                "project_revision": scenario.project_revision,
                "target_id": scenario.target_id,
                "size_bytes": size_bytes,
            },
        )
        self._catalog_add(ref)
        return ref

    def load(self, ref: ArtifactPayloadRef) -> RuntimeScenarioSpec:
        document = self.load_document(ref)
        scenario = runtime_scenario_from_document(document)
        for field_name in (
            "scenario_id",
            "project_id",
            "project_revision",
            "target_id",
        ):
            if getattr(scenario, field_name) != ref.metadata.get(field_name):
                raise RuntimeScenarioStoreError(
                    f"Runtime scenario {field_name} metadata mismatch"
                )
        return scenario

    def load_document(self, ref: ArtifactPayloadRef) -> dict[str, Any]:
        _validate_artifact_ref(
            ref,
            owner_id=RUNTIME_SCENARIO_STORE_OWNER,
            media_type=RUNTIME_SCENARIO_MEDIA_TYPE,
            error_type=RuntimeScenarioStoreError,
        )
        if not ref.artifact_id.startswith("runtime/scenarios/") or not (
            ref.artifact_id.endswith(".json")
        ):
            raise RuntimeScenarioStoreError(
                "Runtime scenario artifact path is outside its owner namespace"
            )
        current = self._artifacts.current_digest(ref.artifact_id)
        if current != ref.digest or ref.artifact_revision != ref.digest:
            raise RuntimeScenarioStoreError(
                "Runtime scenario digest is stale or unavailable"
            )
        document = self._artifacts.load_json(ref.artifact_id)
        if not isinstance(document, dict):
            raise RuntimeScenarioStoreError(
                "Runtime scenario document must be an object"
            )
        if document.get("schema_version") != ref.schema_version:
            raise RuntimeScenarioStoreError("Runtime scenario schema mismatch")
        if document.get("scenario_id") != ref.metadata.get("scenario_id"):
            raise RuntimeScenarioStoreError("Runtime scenario identity mismatch")
        return document

    def list_refs(self) -> tuple[ArtifactPayloadRef, ...]:
        if not self._artifacts.has_artifact(RUNTIME_SCENARIO_CATALOG_REF):
            return ()
        try:
            document = self._artifacts.load_manifest(
                RUNTIME_SCENARIO_CATALOG_NAME
            )
            refs = _scenario_catalog_refs(document)
        except RuntimeScenarioStoreError:
            raise
        except Exception as exc:
            raise RuntimeScenarioStoreError(
                f"Runtime scenario catalog could not be loaded: {exc}"
            ) from exc
        return refs

    def _catalog_add(self, ref: ArtifactPayloadRef) -> None:
        current_digest = self._artifacts.current_digest(
            RUNTIME_SCENARIO_CATALOG_REF
        )
        refs = list(self.list_refs()) if current_digest is not None else []
        by_scenario_id = {
            str(item.metadata["scenario_id"]): item for item in refs
        }
        scenario_id = str(ref.metadata["scenario_id"])
        existing = by_scenario_id.get(scenario_id)
        if existing is not None:
            if existing != ref:
                raise RuntimeScenarioStoreError(
                    "Scenario catalog contains a conflicting scenario_id"
                )
            return
        refs.append(ref)
        refs.sort(key=lambda item: str(item.metadata["scenario_id"]))
        document = {
            "schema_version": RUNTIME_SCENARIO_CATALOG_SCHEMA,
            "owner_id": RUNTIME_SCENARIO_STORE_OWNER,
            "scenarios": [_artifact_ref_document(item) for item in refs],
        }
        try:
            self._artifacts.write_manifest(
                RUNTIME_SCENARIO_CATALOG_NAME,
                document,
                expected_current_digest=current_digest,
            )
        except Exception as exc:
            raise RuntimeScenarioStoreError(
                f"Runtime scenario catalog update failed: {exc}"
            ) from exc


class RuntimeReportStore:
    def __init__(self, artifacts: ArtifactStore) -> None:
        if not isinstance(artifacts, ArtifactStore):
            raise TypeError("artifacts must be an ArtifactStore")
        self._artifacts = artifacts

    @property
    def artifact_root(self) -> Path:
        return self._artifacts.root_dir

    def publish(self, report: RuntimeSessionReport) -> ArtifactPayloadRef:
        if not isinstance(report, RuntimeSessionReport):
            raise TypeError("report must be a RuntimeSessionReport")
        identity = hashlib.sha256(report.report_id.encode("utf-8")).hexdigest()
        artifact_ref = f"runtime/reports/{identity}.json"
        document = runtime_session_report_document(report)
        try:
            record = self._artifacts.write_json(
                artifact_ref,
                document,
                producer=RUNTIME_REPORT_STORE_OWNER,
                metadata={
                    "report_id": report.report_id,
                    "session_id": report.session_id,
                    "status": report.status.value,
                    "schema_version": report.schema_version,
                },
            )
        except Exception as exc:
            raise RuntimeReportStoreError(
                f"Runtime report publication failed: {exc}"
            ) from exc
        read_back = self._artifacts.load_json(artifact_ref)
        if read_back != document:
            raise RuntimeReportStoreError(
                "Runtime report read-back differs from the published document"
            )
        return ArtifactPayloadRef(
            owner_id=RUNTIME_REPORT_STORE_OWNER,
            artifact_id=record.artifact_ref,
            artifact_revision=record.content_sha256,
            digest=record.content_sha256,
            schema_version=report.schema_version,
            media_type=RUNTIME_REPORT_MEDIA_TYPE,
            metadata={
                "report_id": report.report_id,
                "session_id": report.session_id,
                "status": report.status.value,
                "size_bytes": record.size_bytes,
            },
        )

    def load_document(self, ref: ArtifactPayloadRef) -> dict[str, Any]:
        if not isinstance(ref, ArtifactPayloadRef):
            raise TypeError("ref must be an ArtifactPayloadRef")
        if ref.owner_id != RUNTIME_REPORT_STORE_OWNER:
            raise RuntimeReportStoreError("Runtime report owner mismatch")
        if ref.media_type != RUNTIME_REPORT_MEDIA_TYPE:
            raise RuntimeReportStoreError("Runtime report media type mismatch")
        if not ref.artifact_id.startswith("runtime/reports/") or not (
            ref.artifact_id.endswith(".json")
        ):
            raise RuntimeReportStoreError(
                "Runtime report artifact path is outside its owner namespace"
            )
        current = self._artifacts.current_digest(ref.artifact_id)
        if current != ref.digest or ref.artifact_revision != ref.digest:
            raise RuntimeReportStoreError(
                "Runtime report digest is stale or unavailable"
            )
        document = self._artifacts.load_json(ref.artifact_id)
        if not isinstance(document, dict):
            raise RuntimeReportStoreError("Runtime report document must be an object")
        if document.get("schema_version") != ref.schema_version:
            raise RuntimeReportStoreError("Runtime report schema mismatch")
        if document.get("report_id") != ref.metadata.get("report_id"):
            raise RuntimeReportStoreError("Runtime report identity mismatch")
        return document


def runtime_session_report_document(
    report: RuntimeSessionReport,
) -> dict[str, Any]:
    if not isinstance(report, RuntimeSessionReport):
        raise TypeError("report must be a RuntimeSessionReport")
    value = _json_value(report)
    if not isinstance(value, dict):
        raise RuntimeReportStoreError("Runtime report did not serialize to an object")
    return value


def runtime_scenario_document(
    scenario: RuntimeScenarioSpec,
) -> dict[str, Any]:
    if not isinstance(scenario, RuntimeScenarioSpec):
        raise TypeError("scenario must be a RuntimeScenarioSpec")
    value = _json_value(scenario)
    if not isinstance(value, dict):
        raise RuntimeScenarioStoreError(
            "Runtime scenario did not serialize to an object"
        )
    return value


def runtime_scenario_from_document(
    document: Mapping[str, Any],
) -> RuntimeScenarioSpec:
    value = _object(document, "scenario")
    _exact_keys(
        value,
        {
            "scenario_id",
            "project_id",
            "project_revision",
            "target_id",
            "target_provider_id",
            "target_version",
            "source",
            "subjects",
            "assertions",
            "configuration",
            "runtime_profile",
            "safety_policy",
            "budgets",
            "evidence_policy",
            "retention_policy",
            "schema_version",
        },
        "scenario",
    )
    source_document = value["source"]
    source = (
        None
        if source_document is None
        else _source_from_document(_object(source_document, "scenario.source"))
    )
    subjects_document = _array(value["subjects"], "scenario.subjects")
    assertions_document = _array(value["assertions"], "scenario.assertions")
    return RuntimeScenarioSpec(
        scenario_id=_string(value["scenario_id"], "scenario.scenario_id"),
        project_id=_string(value["project_id"], "scenario.project_id"),
        project_revision=_string(
            value["project_revision"],
            "scenario.project_revision",
        ),
        target_id=_string(value["target_id"], "scenario.target_id"),
        target_provider_id=_string(
            value["target_provider_id"],
            "scenario.target_provider_id",
        ),
        target_version=_string(
            value["target_version"],
            "scenario.target_version",
        ),
        source=source,
        subjects=tuple(
            _subject_from_document(
                _object(item, f"scenario.subjects[{index}]")
            )
            for index, item in enumerate(subjects_document)
        ),
        assertions=tuple(
            _assertion_from_document(
                _object(item, f"scenario.assertions[{index}]")
            )
            for index, item in enumerate(assertions_document)
        ),
        configuration=_object(
            value["configuration"],
            "scenario.configuration",
        ),
        runtime_profile=_object(
            value["runtime_profile"],
            "scenario.runtime_profile",
        ),
        safety_policy=_object(
            value["safety_policy"],
            "scenario.safety_policy",
        ),
        budgets=_object(value["budgets"], "scenario.budgets"),
        evidence_policy=_object(
            value["evidence_policy"],
            "scenario.evidence_policy",
        ),
        retention_policy=_object(
            value["retention_policy"],
            "scenario.retention_policy",
        ),
        schema_version=_string(
            value["schema_version"],
            "scenario.schema_version",
        ),
    )


def _source_from_document(value: Mapping[str, Any]) -> SourceSpec:
    _exact_keys(
        value,
        {
            "source_id",
            "kind",
            "source_ref",
            "source_revision",
            "coordinate_space",
            "color_space",
            "roi",
            "timing",
            "fixed_fps",
            "backpressure",
            "queue_capacity",
            "details",
            "contract_version",
        },
        "scenario.source",
    )
    coordinate = _object(
        value["coordinate_space"],
        "scenario.source.coordinate_space",
    )
    _exact_keys(
        coordinate,
        {
            "coordinate_space_id",
            "revision",
            "width",
            "height",
            "origin",
            "unit",
        },
        "scenario.source.coordinate_space",
    )
    roi_value = value["roi"]
    roi = None
    if roi_value is not None:
        roi_document = _object(roi_value, "scenario.source.roi")
        _exact_keys(
            roi_document,
            {"left", "top", "width", "height"},
            "scenario.source.roi",
        )
        roi = SourceRect(
            left=_integer(roi_document["left"], "scenario.source.roi.left"),
            top=_integer(roi_document["top"], "scenario.source.roi.top"),
            width=_integer(roi_document["width"], "scenario.source.roi.width"),
            height=_integer(
                roi_document["height"],
                "scenario.source.roi.height",
            ),
        )
    fixed_fps = value["fixed_fps"]
    if fixed_fps is not None and (
        isinstance(fixed_fps, bool) or not isinstance(fixed_fps, (int, float))
    ):
        raise RuntimeScenarioStoreError(
            "scenario.source.fixed_fps must be a number or null"
        )
    return SourceSpec(
        source_id=_string(value["source_id"], "scenario.source.source_id"),
        kind=SourceKind(
            _string(value["kind"], "scenario.source.kind")
        ),
        source_ref=_string(value["source_ref"], "scenario.source.source_ref"),
        source_revision=_string(
            value["source_revision"],
            "scenario.source.source_revision",
        ),
        coordinate_space=CoordinateSpace(
            coordinate_space_id=_string(
                coordinate["coordinate_space_id"],
                "scenario.source.coordinate_space.coordinate_space_id",
            ),
            revision=_string(
                coordinate["revision"],
                "scenario.source.coordinate_space.revision",
            ),
            width=_integer(
                coordinate["width"],
                "scenario.source.coordinate_space.width",
            ),
            height=_integer(
                coordinate["height"],
                "scenario.source.coordinate_space.height",
            ),
            origin=_string(
                coordinate["origin"],
                "scenario.source.coordinate_space.origin",
            ),
            unit=_string(
                coordinate["unit"],
                "scenario.source.coordinate_space.unit",
            ),
        ),
        color_space=_string(
            value["color_space"],
            "scenario.source.color_space",
        ),
        roi=roi,
        timing=SourceTimingMode(
            _string(value["timing"], "scenario.source.timing")
        ),
        fixed_fps=(float(fixed_fps) if fixed_fps is not None else None),
        backpressure=BackpressurePolicy(
            _string(value["backpressure"], "scenario.source.backpressure")
        ),
        queue_capacity=_integer(
            value["queue_capacity"],
            "scenario.source.queue_capacity",
        ),
        details=_object(value["details"], "scenario.source.details"),
        contract_version=_string(
            value["contract_version"],
            "scenario.source.contract_version",
        ),
    )


def _subject_from_document(value: Mapping[str, Any]) -> RuntimeSubjectRef:
    _exact_keys(
        value,
        {
            "subject_kind",
            "owner_id",
            "subject_id",
            "revision",
            "digest",
            "schema_version",
            "metadata",
        },
        "scenario.subject",
    )
    return RuntimeSubjectRef(
        subject_kind=_string(value["subject_kind"], "subject.subject_kind"),
        owner_id=_string(value["owner_id"], "subject.owner_id"),
        subject_id=_string(value["subject_id"], "subject.subject_id"),
        revision=_string(value["revision"], "subject.revision"),
        digest=_string(value["digest"], "subject.digest"),
        schema_version=_string(
            value["schema_version"],
            "subject.schema_version",
        ),
        metadata=_object(value["metadata"], "subject.metadata"),
    )


def _assertion_from_document(value: Mapping[str, Any]) -> RuntimeAssertionSpec:
    _exact_keys(
        value,
        {
            "assertion_id",
            "owner_id",
            "assertion_type",
            "version",
            "expected",
            "channel_id",
            "scope",
        },
        "scenario.assertion",
    )
    channel_id = value["channel_id"]
    if channel_id is not None:
        channel_id = _string(channel_id, "assertion.channel_id")
    return RuntimeAssertionSpec(
        assertion_id=_string(value["assertion_id"], "assertion.assertion_id"),
        owner_id=_string(value["owner_id"], "assertion.owner_id"),
        assertion_type=_string(
            value["assertion_type"],
            "assertion.assertion_type",
        ),
        version=_string(value["version"], "assertion.version"),
        expected=_object(value["expected"], "assertion.expected"),
        channel_id=channel_id,
        scope=_object(value["scope"], "assertion.scope"),
    )


def _artifact_ref_document(ref: ArtifactPayloadRef) -> dict[str, Any]:
    return {
        "owner_id": ref.owner_id,
        "artifact_id": ref.artifact_id,
        "artifact_revision": ref.artifact_revision,
        "digest": ref.digest,
        "schema_version": ref.schema_version,
        "media_type": ref.media_type,
        "metadata": _json_value(ref.metadata),
    }


def _artifact_ref_from_document(value: Mapping[str, Any]) -> ArtifactPayloadRef:
    _exact_keys(
        value,
        {
            "owner_id",
            "artifact_id",
            "artifact_revision",
            "digest",
            "schema_version",
            "media_type",
            "metadata",
        },
        "scenario catalog ref",
    )
    return ArtifactPayloadRef(
        owner_id=_string(value["owner_id"], "ref.owner_id"),
        artifact_id=_string(value["artifact_id"], "ref.artifact_id"),
        artifact_revision=_string(
            value["artifact_revision"],
            "ref.artifact_revision",
        ),
        digest=_string(value["digest"], "ref.digest"),
        schema_version=_string(
            value["schema_version"],
            "ref.schema_version",
        ),
        media_type=_string(value["media_type"], "ref.media_type"),
        metadata=_object(value["metadata"], "ref.metadata"),
    )


def _scenario_catalog_refs(document: object) -> tuple[ArtifactPayloadRef, ...]:
    value = _object(document, "scenario catalog")
    _exact_keys(
        value,
        {"schema_version", "owner_id", "scenarios"},
        "scenario catalog",
    )
    if value["schema_version"] != RUNTIME_SCENARIO_CATALOG_SCHEMA:
        raise RuntimeScenarioStoreError("Runtime scenario catalog schema mismatch")
    if value["owner_id"] != RUNTIME_SCENARIO_STORE_OWNER:
        raise RuntimeScenarioStoreError("Runtime scenario catalog owner mismatch")
    refs = tuple(
        _artifact_ref_from_document(
            _object(item, f"scenario catalog.scenarios[{index}]")
        )
        for index, item in enumerate(
            _array(value["scenarios"], "scenario catalog.scenarios")
        )
    )
    for ref in refs:
        _validate_artifact_ref(
            ref,
            owner_id=RUNTIME_SCENARIO_STORE_OWNER,
            media_type=RUNTIME_SCENARIO_MEDIA_TYPE,
            error_type=RuntimeScenarioStoreError,
        )
    scenario_ids = tuple(str(ref.metadata.get("scenario_id") or "") for ref in refs)
    if any(not item for item in scenario_ids):
        raise RuntimeScenarioStoreError(
            "Runtime scenario catalog ref lacks scenario_id"
        )
    if scenario_ids != tuple(sorted(scenario_ids)):
        raise RuntimeScenarioStoreError(
            "Runtime scenario catalog must be sorted by scenario_id"
        )
    if len(scenario_ids) != len(set(scenario_ids)):
        raise RuntimeScenarioStoreError(
            "Runtime scenario catalog contains duplicate scenario_id"
        )
    return refs


def _validate_artifact_ref(
    ref: ArtifactPayloadRef,
    *,
    owner_id: str,
    media_type: str,
    error_type: type[RuntimeError],
) -> None:
    if not isinstance(ref, ArtifactPayloadRef):
        raise TypeError("ref must be an ArtifactPayloadRef")
    if ref.owner_id != owner_id:
        raise error_type("Artifact owner mismatch")
    if ref.media_type != media_type:
        raise error_type("Artifact media type mismatch")


def _object(value: object, field_name: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise RuntimeScenarioStoreError(f"{field_name} must be an object")
    if any(not isinstance(key, str) for key in value):
        raise RuntimeScenarioStoreError(f"{field_name} keys must be strings")
    return dict(value)


def _array(value: object, field_name: str) -> list[Any]:
    if not isinstance(value, list):
        raise RuntimeScenarioStoreError(f"{field_name} must be an array")
    return value


def _exact_keys(
    value: Mapping[str, Any],
    expected: set[str],
    field_name: str,
) -> None:
    if set(value) != expected:
        raise RuntimeScenarioStoreError(
            f"{field_name} keys must be exactly {sorted(expected)}"
        )


def _string(value: object, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise RuntimeScenarioStoreError(
            f"{field_name} must be a non-empty string"
        )
    return value.strip()


def _integer(value: object, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise RuntimeScenarioStoreError(f"{field_name} must be an integer")
    return value


def _json_value(value: object) -> Any:
    if isinstance(value, Enum):
        return value.value
    if value is None or type(value) in {str, bool, int, float}:
        return value
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Mapping):
        if any(not isinstance(key, str) for key in value):
            raise RuntimeReportStoreError("Report mapping keys must be strings")
        return {key: _json_value(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_json_value(item) for item in value]
    if is_dataclass(value):
        return {
            item.name: _json_value(getattr(value, item.name))
            for item in fields(value)
        }
    raise RuntimeReportStoreError(
        f"Runtime report contains unsupported {type(value).__name__}"
    )


__all__ = [
    "RUNTIME_REPORT_MEDIA_TYPE",
    "RUNTIME_REPORT_STORE_OWNER",
    "RUNTIME_SCENARIO_CATALOG_NAME",
    "RUNTIME_SCENARIO_CATALOG_SCHEMA",
    "RUNTIME_SCENARIO_MEDIA_TYPE",
    "RUNTIME_SCENARIO_STORE_OWNER",
    "RuntimeReportStore",
    "RuntimeReportStoreError",
    "RuntimeScenarioStore",
    "RuntimeScenarioStoreError",
    "runtime_scenario_document",
    "runtime_scenario_from_document",
    "runtime_session_report_document",
]
