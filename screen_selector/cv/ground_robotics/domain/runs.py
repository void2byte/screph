from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from ...app_mode import AppMode, parse_app_mode


GROUND_ROBOTICS_CV_RUN_SCHEMA = "ground-robotics-cv-run.v1"


def utc_now() -> str:
    return datetime.now(UTC).isoformat()


@dataclass(frozen=True)
class GroundRoboticsCvRun:
    run_id: str
    plan_id: str
    source_id: str
    status: str = "completed"
    source_bundle_ref: str = ""
    inputs: tuple[dict[str, Any], ...] = ()
    outputs: dict[str, Any] = field(default_factory=dict)
    artifact_refs: dict[str, str] = field(default_factory=dict)
    diagnostics: tuple[dict[str, Any], ...] = ()
    traces: tuple[dict[str, Any], ...] = ()
    sync_groups: tuple[dict[str, Any], ...] = ()
    started_at: str = field(default_factory=utc_now)
    finished_at: str = field(default_factory=utc_now)
    metadata: dict[str, Any] = field(default_factory=dict)
    cv_mode: AppMode = AppMode.GROUND_ROBOTICS
    schema_version: str = GROUND_ROBOTICS_CV_RUN_SCHEMA

    def __post_init__(self) -> None:
        if str(self.schema_version or "") != GROUND_ROBOTICS_CV_RUN_SCHEMA:
            raise ValueError("Ground robotics CV run has an unsupported schema_version.")
        if self.cv_mode is not AppMode.GROUND_ROBOTICS:
            raise ValueError("Ground robotics CV run cv_mode must be ground_robotics.")
        object.__setattr__(self, "run_id", _required(self.run_id, "run_id"))
        object.__setattr__(self, "plan_id", _required(self.plan_id, "plan_id"))
        object.__setattr__(self, "source_id", _required(self.source_id, "source_id"))
        object.__setattr__(self, "status", str(self.status or "completed").strip())
        object.__setattr__(
            self,
            "source_bundle_ref",
            str(self.source_bundle_ref or "").strip(),
        )
        object.__setattr__(self, "inputs", _object_tuple(self.inputs, "inputs"))
        object.__setattr__(self, "outputs", _object_mapping(self.outputs, "outputs"))
        object.__setattr__(
            self,
            "artifact_refs",
            {
                str(key): str(value)
                for key, value in dict(self.artifact_refs or {}).items()
                if str(key or "").strip() and str(value or "").strip()
            },
        )
        object.__setattr__(
            self,
            "diagnostics",
            _object_tuple(self.diagnostics, "diagnostics"),
        )
        object.__setattr__(self, "traces", _object_tuple(self.traces, "traces"))
        object.__setattr__(
            self,
            "sync_groups",
            _object_tuple(self.sync_groups, "sync_groups"),
        )
        object.__setattr__(self, "started_at", str(self.started_at or "").strip())
        object.__setattr__(self, "finished_at", str(self.finished_at or "").strip())
        object.__setattr__(self, "metadata", _object_mapping(self.metadata, "metadata"))

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "GroundRoboticsCvRun":
        if not isinstance(payload, dict):
            raise ValueError("Ground robotics CV run payload must be an object.")
        schema_version = str(payload.get("schema_version") or "")
        if schema_version != GROUND_ROBOTICS_CV_RUN_SCHEMA:
            raise ValueError("Ground robotics CV run has an unsupported schema_version.")
        raw_mode = payload.get("cv_mode")
        if raw_mode in (None, ""):
            raise ValueError("Ground robotics CV run cv_mode is required.")
        return cls(
            run_id=str(payload.get("run_id") or payload.get("id") or ""),
            plan_id=str(payload.get("plan_id") or ""),
            source_id=str(payload.get("source_id") or ""),
            status=str(payload.get("status") or "completed"),
            source_bundle_ref=str(payload.get("source_bundle_ref") or ""),
            inputs=tuple(payload.get("inputs", []) or []),
            outputs=dict(payload.get("outputs", {}) or {}),
            artifact_refs=dict(payload.get("artifact_refs", {}) or {}),
            diagnostics=tuple(payload.get("diagnostics", []) or []),
            traces=tuple(payload.get("traces", []) or payload.get("trace", []) or []),
            sync_groups=tuple(payload.get("sync_groups", []) or []),
            started_at=str(payload.get("started_at") or ""),
            finished_at=str(payload.get("finished_at") or ""),
            metadata=dict(payload.get("metadata", {}) or {}),
            cv_mode=parse_app_mode(raw_mode),
            schema_version=schema_version,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "cv_mode": self.cv_mode.value,
            "run_id": self.run_id,
            "plan_id": self.plan_id,
            "source_id": self.source_id,
            "status": self.status,
            "source_bundle_ref": self.source_bundle_ref,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "inputs": [dict(item) for item in self.inputs],
            "outputs": dict(self.outputs or {}),
            "artifact_refs": dict(self.artifact_refs or {}),
            "diagnostics": [dict(item) for item in self.diagnostics],
            "traces": [dict(item) for item in self.traces],
            "sync_groups": [dict(item) for item in self.sync_groups],
            "metadata": dict(self.metadata or {}),
        }


def _required(value: object, field_name: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise ValueError(f"Ground robotics CV run {field_name} is required.")
    return text


def _object_tuple(values: object, field_name: str) -> tuple[dict[str, Any], ...]:
    if values in (None, ""):
        return ()
    if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
        raise ValueError(f"Ground robotics CV run {field_name} must be a list.")
    rows: list[dict[str, Any]] = []
    for index, item in enumerate(values):
        if not isinstance(item, Mapping):
            raise ValueError(
                f"Ground robotics CV run {field_name} #{index + 1} must be an object."
            )
        rows.append(dict(item))
    return tuple(rows)


def _object_mapping(value: object, field_name: str) -> dict[str, Any]:
    if value in (None, ""):
        return {}
    if not isinstance(value, Mapping):
        raise ValueError(f"Ground robotics CV run {field_name} must be an object.")
    return dict(value)
