from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any


GROUND_ROBOTICS_CV_EXPORT_MANIFEST_SCHEMA = "ground-robotics-cv-export-manifest.v1"
GROUND_ROBOTICS_CV_EXPORT_PROJECTION_MANIFEST_SCHEMA = (
    "ground-robotics-cv-export-projection-manifest.v1"
)


def utc_now() -> str:
    return datetime.now(UTC).isoformat()


@dataclass(frozen=True)
class GroundRoboticsExportManifest:
    session_id: str
    run_id: str
    run_ref: str
    plan_ref: str
    sensor_bundle_ref: str
    source_refs: tuple[str, ...] = ()
    artifacts: tuple[dict[str, Any], ...] = ()
    review_required: bool = True
    review_decision_ref: str = ""
    review_decision_refs: tuple[str, ...] = ()
    markup_refs_ref: str = ""
    type_catalog_id: str = "ground_robotics"
    publishes_control: bool = False
    created_at: str = field(default_factory=utc_now)
    metadata: dict[str, Any] = field(default_factory=dict)
    schema_version: str = GROUND_ROBOTICS_CV_EXPORT_MANIFEST_SCHEMA
    training_performed_by_screph: bool = False

    def __post_init__(self) -> None:
        if str(self.schema_version or "") != GROUND_ROBOTICS_CV_EXPORT_MANIFEST_SCHEMA:
            raise ValueError(
                "Ground robotics export manifest has an unsupported schema_version."
            )
        object.__setattr__(self, "session_id", str(self.session_id or "").strip())
        object.__setattr__(self, "run_id", str(self.run_id or "").strip())
        object.__setattr__(self, "run_ref", str(self.run_ref or "").strip())
        object.__setattr__(self, "plan_ref", str(self.plan_ref or "").strip())
        object.__setattr__(
            self,
            "sensor_bundle_ref",
            str(self.sensor_bundle_ref or "").strip(),
        )
        object.__setattr__(self, "source_refs", _string_tuple(self.source_refs, "source_refs"))
        object.__setattr__(self, "artifacts", _artifact_rows(self.artifacts))
        object.__setattr__(
            self,
            "review_decision_ref",
            str(self.review_decision_ref or "").strip(),
        )
        object.__setattr__(
            self,
            "review_decision_refs",
            _string_tuple(self.review_decision_refs, "review_decision_refs"),
        )
        object.__setattr__(
            self,
            "markup_refs_ref",
            str(self.markup_refs_ref or "").strip(),
        )
        object.__setattr__(
            self,
            "type_catalog_id",
            str(self.type_catalog_id or "ground_robotics").strip(),
        )
        object.__setattr__(self, "publishes_control", bool(self.publishes_control))
        object.__setattr__(self, "metadata", _metadata(self.metadata))
        object.__setattr__(self, "training_performed_by_screph", False)

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "GroundRoboticsExportManifest":
        if not isinstance(payload, dict):
            raise ValueError("Ground robotics export manifest must be an object.")
        schema_version = str(payload.get("schema_version") or "")
        if schema_version != GROUND_ROBOTICS_CV_EXPORT_MANIFEST_SCHEMA:
            raise ValueError(
                "Ground robotics export manifest has an unsupported schema_version."
            )
        return cls(
            session_id=str(payload.get("session_id") or ""),
            run_id=str(payload.get("run_id") or ""),
            run_ref=str(payload.get("run_ref") or ""),
            plan_ref=str(payload.get("plan_ref") or ""),
            sensor_bundle_ref=str(payload.get("sensor_bundle_ref") or ""),
            source_refs=tuple(str(item) for item in payload.get("source_refs", []) or []),
            artifacts=tuple(payload.get("artifacts", []) or []),
            review_required=bool(payload.get("review_required", True)),
            review_decision_ref=str(payload.get("review_decision_ref") or ""),
            review_decision_refs=tuple(
                str(item) for item in payload.get("review_decision_refs", []) or []
            ),
            markup_refs_ref=str(payload.get("markup_refs_ref") or ""),
            type_catalog_id=str(payload.get("type_catalog_id") or "ground_robotics"),
            publishes_control=bool(payload.get("publishes_control", False)),
            created_at=str(payload.get("created_at") or ""),
            metadata=dict(payload.get("metadata", {}) or {}),
            training_performed_by_screph=False,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "session_id": self.session_id,
            "run_id": self.run_id,
            "run_ref": self.run_ref,
            "plan_ref": self.plan_ref,
            "sensor_bundle_ref": self.sensor_bundle_ref,
            "source_refs": list(self.source_refs),
            "artifacts": [dict(item) for item in self.artifacts],
            "review_required": bool(self.review_required),
            "review_decision_ref": self.review_decision_ref,
            "review_decision_refs": list(self.review_decision_refs),
            "markup_refs_ref": self.markup_refs_ref,
            "type_catalog_id": self.type_catalog_id,
            "publishes_control": bool(self.publishes_control),
            "created_at": self.created_at,
            "metadata": dict(self.metadata or {}),
            "training_performed_by_screph": False,
        }


@dataclass(frozen=True)
class GroundRoboticsExportProjectionManifest:
    session_id: str
    run_id: str
    export_manifest_ref: str
    artifacts: tuple[dict[str, Any], ...] = ()
    format_mappings: tuple[dict[str, Any], ...] = ()
    review_decision_refs: tuple[str, ...] = ()
    publishes_control: bool = False
    created_at: str = field(default_factory=utc_now)
    metadata: dict[str, Any] = field(default_factory=dict)
    schema_version: str = GROUND_ROBOTICS_CV_EXPORT_PROJECTION_MANIFEST_SCHEMA
    training_performed_by_screph: bool = False

    def __post_init__(self) -> None:
        if (
            str(self.schema_version or "")
            != GROUND_ROBOTICS_CV_EXPORT_PROJECTION_MANIFEST_SCHEMA
        ):
            raise ValueError(
                "Ground robotics export projection manifest has an unsupported "
                "schema_version."
            )
        object.__setattr__(self, "session_id", str(self.session_id or "").strip())
        object.__setattr__(self, "run_id", str(self.run_id or "").strip())
        object.__setattr__(
            self,
            "export_manifest_ref",
            str(self.export_manifest_ref or "").strip(),
        )
        object.__setattr__(self, "artifacts", _artifact_rows(self.artifacts))
        object.__setattr__(
            self,
            "format_mappings",
            _object_tuple(self.format_mappings, "format_mappings"),
        )
        object.__setattr__(
            self,
            "review_decision_refs",
            _string_tuple(self.review_decision_refs, "review_decision_refs"),
        )
        object.__setattr__(self, "publishes_control", bool(self.publishes_control))
        object.__setattr__(self, "metadata", _metadata(self.metadata))
        object.__setattr__(self, "training_performed_by_screph", False)

    @classmethod
    def from_dict(
        cls,
        payload: dict[str, Any],
    ) -> "GroundRoboticsExportProjectionManifest":
        if not isinstance(payload, dict):
            raise ValueError("Ground robotics export projection manifest must be an object.")
        schema_version = str(payload.get("schema_version") or "")
        if schema_version != GROUND_ROBOTICS_CV_EXPORT_PROJECTION_MANIFEST_SCHEMA:
            raise ValueError(
                "Ground robotics export projection manifest has an unsupported "
                "schema_version."
            )
        return cls(
            session_id=str(payload.get("session_id") or ""),
            run_id=str(payload.get("run_id") or ""),
            export_manifest_ref=str(payload.get("export_manifest_ref") or ""),
            artifacts=tuple(payload.get("artifacts", []) or []),
            format_mappings=tuple(payload.get("format_mappings", []) or []),
            review_decision_refs=tuple(
                str(item) for item in payload.get("review_decision_refs", []) or []
            ),
            publishes_control=bool(payload.get("publishes_control", False)),
            created_at=str(payload.get("created_at") or ""),
            metadata=dict(payload.get("metadata", {}) or {}),
            training_performed_by_screph=False,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "session_id": self.session_id,
            "run_id": self.run_id,
            "export_manifest_ref": self.export_manifest_ref,
            "artifacts": [dict(item) for item in self.artifacts],
            "format_mappings": [dict(item) for item in self.format_mappings],
            "review_decision_refs": list(self.review_decision_refs),
            "publishes_control": bool(self.publishes_control),
            "created_at": self.created_at,
            "metadata": dict(self.metadata or {}),
            "training_performed_by_screph": False,
        }


def _string_tuple(values: Any, field_name: str) -> tuple[str, ...]:
    if values in (None, ""):
        return ()
    if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
        raise ValueError(
            f"Ground robotics export manifest {field_name} must be a list."
        )
    return tuple(str(item or "").strip() for item in values)


def _artifact_rows(values: Any) -> tuple[dict[str, Any], ...]:
    if values in (None, ""):
        return ()
    if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
        raise ValueError("Ground robotics export manifest artifacts must be a list.")
    rows: list[dict[str, Any]] = []
    for index, item in enumerate(values):
        if not isinstance(item, dict):
            raise ValueError(
                f"Ground robotics export manifest artifact #{index + 1} must be an object."
            )
        row = dict(item)
        artifact_key = str(row.get("artifact_key") or "").strip()
        artifact_ref = str(row.get("artifact_ref") or row.get("ref") or "").strip()
        if not artifact_key:
            raise ValueError(
                "Ground robotics export manifest artifact "
                f"#{index + 1} is missing artifact_key."
            )
        if not artifact_ref:
            raise ValueError(
                "Ground robotics export manifest artifact "
                f"#{index + 1} is missing artifact_ref."
            )
        row["artifact_key"] = artifact_key
        row["artifact_ref"] = artifact_ref
        if "ref" in row:
            row["ref"] = str(row.get("ref") or artifact_ref).strip()
        rows.append(row)
    return tuple(rows)


def _object_tuple(values: Any, field_name: str) -> tuple[dict[str, Any], ...]:
    if values in (None, ""):
        return ()
    if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
        raise ValueError(
            f"Ground robotics export projection manifest {field_name} must be a list."
        )
    rows: list[dict[str, Any]] = []
    for index, item in enumerate(values):
        if not isinstance(item, dict):
            raise ValueError(
                "Ground robotics export projection manifest "
                f"{field_name} #{index + 1} must be an object."
            )
        rows.append(dict(item))
    return tuple(rows)


def _metadata(value: Any) -> dict[str, Any]:
    if value in (None, ""):
        return {}
    if not isinstance(value, dict):
        raise ValueError("Ground robotics export manifest metadata must be an object.")
    return dict(value)
