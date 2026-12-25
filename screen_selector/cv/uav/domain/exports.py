from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from .manifests import utc_now


UAV_CV_EXPORT_MANIFEST_SCHEMA = "uav-cv-export-manifest.v1"


@dataclass(frozen=True)
class UavExportManifest:
    session_id: str
    run_id: str
    run_ref: str
    plan_ref: str
    source_refs: tuple[str, ...] = ()
    artifacts: tuple[dict[str, Any], ...] = ()
    review_required: bool = True
    review_decision_ref: str = ""
    review_decision_refs: tuple[str, ...] = ()
    markup_refs_ref: str = ""
    type_catalog_id: str = ""
    created_at: str = field(default_factory=utc_now)
    metadata: dict[str, Any] = field(default_factory=dict)
    schema_version: str = UAV_CV_EXPORT_MANIFEST_SCHEMA
    training_performed_by_screph: bool = False

    def __post_init__(self) -> None:
        if str(self.schema_version or "") != UAV_CV_EXPORT_MANIFEST_SCHEMA:
            raise ValueError("UAV export manifest has an unsupported schema_version.")
        object.__setattr__(self, "session_id", str(self.session_id or "").strip())
        object.__setattr__(self, "run_id", str(self.run_id or "").strip())
        object.__setattr__(self, "run_ref", str(self.run_ref or "").strip())
        object.__setattr__(self, "plan_ref", str(self.plan_ref or "").strip())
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
        object.__setattr__(self, "markup_refs_ref", str(self.markup_refs_ref or "").strip())
        object.__setattr__(self, "type_catalog_id", str(self.type_catalog_id or "").strip())
        object.__setattr__(self, "metadata", _metadata(self.metadata))
        object.__setattr__(self, "training_performed_by_screph", False)

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "UavExportManifest":
        if not isinstance(payload, dict):
            raise ValueError("UAV export manifest must be an object.")
        schema_version = str(payload.get("schema_version") or "")
        if schema_version != UAV_CV_EXPORT_MANIFEST_SCHEMA:
            raise ValueError("UAV export manifest has an unsupported schema_version.")
        return cls(
            session_id=str(payload.get("session_id") or ""),
            run_id=str(payload.get("run_id") or ""),
            run_ref=str(payload.get("run_ref") or ""),
            plan_ref=str(payload.get("plan_ref") or ""),
            source_refs=tuple(str(item) for item in payload.get("source_refs", []) or []),
            artifacts=tuple(payload.get("artifacts", []) or []),
            review_required=bool(payload.get("review_required", True)),
            review_decision_ref=str(payload.get("review_decision_ref") or ""),
            review_decision_refs=tuple(
                str(item) for item in payload.get("review_decision_refs", []) or []
            ),
            markup_refs_ref=str(payload.get("markup_refs_ref") or ""),
            type_catalog_id=str(payload.get("type_catalog_id") or ""),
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
            "source_refs": list(self.source_refs),
            "artifacts": [dict(item) for item in self.artifacts],
            "review_required": bool(self.review_required),
            "review_decision_ref": self.review_decision_ref,
            "review_decision_refs": list(self.review_decision_refs),
            "markup_refs_ref": self.markup_refs_ref,
            "type_catalog_id": self.type_catalog_id,
            "created_at": self.created_at,
            "metadata": dict(self.metadata or {}),
            "training_performed_by_screph": False,
        }


def _string_tuple(values: Any, field_name: str) -> tuple[str, ...]:
    if values in (None, ""):
        return ()
    if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
        raise ValueError(f"UAV export manifest {field_name} must be a list.")
    return tuple(str(item or "").strip() for item in values)


def _artifact_rows(values: Any) -> tuple[dict[str, Any], ...]:
    if values in (None, ""):
        return ()
    if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
        raise ValueError("UAV export manifest artifacts must be a list.")
    rows: list[dict[str, Any]] = []
    for index, item in enumerate(values):
        if not isinstance(item, dict):
            raise ValueError(f"UAV export manifest artifact #{index + 1} must be an object.")
        row = dict(item)
        artifact_key = str(row.get("artifact_key") or "").strip()
        artifact_ref = str(row.get("artifact_ref") or row.get("ref") or "").strip()
        if not artifact_key:
            raise ValueError(
                f"UAV export manifest artifact #{index + 1} is missing artifact_key."
            )
        if not artifact_ref:
            raise ValueError(
                f"UAV export manifest artifact #{index + 1} is missing artifact_ref."
            )
        row["artifact_key"] = artifact_key
        row["artifact_ref"] = artifact_ref
        if "ref" in row:
            row["ref"] = str(row.get("ref") or artifact_ref).strip()
        rows.append(row)
    return tuple(rows)


def _metadata(value: Any) -> dict[str, Any]:
    if value in (None, ""):
        return {}
    if not isinstance(value, dict):
        raise ValueError("UAV export manifest metadata must be an object.")
    return dict(value)
