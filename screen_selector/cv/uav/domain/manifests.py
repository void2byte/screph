from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from screen_selector.selector.persistence.artifact_refs import (
    compact_artifact_part,
    sanitize_artifact_part,
)

from ...app_mode import AppMode


UAV_CV_SESSION_SCHEMA = "uav-cv-session.v1"


def utc_now() -> str:
    return datetime.now(UTC).isoformat()


@dataclass(frozen=True)
class UavCvArtifactLayout:
    root: Path

    @property
    def manifest_path(self) -> Path:
        return self.root / "manifest.json"

    @property
    def sources_dir(self) -> Path:
        return self.root / "sources"

    @property
    def inputs_dir(self) -> Path:
        return self.root / "inputs"

    @property
    def telemetry_dir(self) -> Path:
        return self.root / "telemetry"

    @property
    def calibration_dir(self) -> Path:
        return self.root / "calibration"

    @property
    def plans_dir(self) -> Path:
        return self.root / "plans"

    @property
    def runs_dir(self) -> Path:
        return self.root / "runs"

    @property
    def review_dir(self) -> Path:
        return self.root / "review"

    @property
    def exports_dir(self) -> Path:
        return self.root / "exports"

    @property
    def collection_dir(self) -> Path:
        return self.root / "collection"

    def run_dir(self, run_id: str) -> Path:
        return self.runs_dir / _safe_component(run_id, "run_id")

    def plan_path(self, plan_id: str) -> Path:
        return self.plans_dir / sanitize_artifact_part(
            f"{_safe_component(plan_id, 'plan_id')}.json",
            fallback="plan.json",
        )

    def ensure(self) -> None:
        for directory in (
            self.root,
            self.sources_dir,
            self.inputs_dir,
            self.telemetry_dir,
            self.calibration_dir,
            self.plans_dir,
            self.runs_dir,
            self.review_dir,
            self.exports_dir,
            self.collection_dir,
        ):
            directory.mkdir(parents=True, exist_ok=True)


@dataclass(frozen=True)
class UavCvSessionManifest:
    session_id: str
    source_refs: tuple[str, ...] = ()
    telemetry_ref: str = ""
    calibration_ref: str = ""
    plan_refs: tuple[str, ...] = ()
    run_refs: tuple[str, ...] = ()
    created_at: str = field(default_factory=utc_now)
    schema_version: str = UAV_CV_SESSION_SCHEMA
    cv_mode: AppMode = AppMode.UAV
    metadata: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "UavCvSessionManifest":
        if not isinstance(payload, dict):
            raise ValueError("UAV CV session manifest must be an object.")
        schema_version = str(payload.get("schema_version") or "")
        if schema_version != UAV_CV_SESSION_SCHEMA:
            raise ValueError("UAV CV session manifest has an unsupported schema_version.")
        cv_mode = str(payload.get("cv_mode") or "")
        if cv_mode != AppMode.UAV.value:
            raise ValueError("UAV CV session manifest cv_mode must be uav.")
        session_id = str(payload.get("session_id") or "").strip()
        if not session_id:
            raise ValueError("UAV CV session manifest session_id is required.")
        source = payload.get("source", {})
        if not isinstance(source, dict):
            raise ValueError("UAV CV session manifest source must be an object.")
        return cls(
            session_id=session_id,
            source_refs=tuple(str(item) for item in source.get("refs", []) or []),
            telemetry_ref=str(source.get("telemetry_ref") or ""),
            calibration_ref=str(source.get("calibration_ref") or ""),
            plan_refs=tuple(str(item) for item in payload.get("plans", []) or []),
            run_refs=tuple(str(item) for item in payload.get("runs", []) or []),
            created_at=str(payload.get("created_at") or ""),
            metadata=dict(payload.get("metadata", {}) or {}),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "session_id": self.session_id,
            "created_at": self.created_at,
            "cv_mode": self.cv_mode.value,
            "source": {
                "kind": "uav_source_bundle",
                "refs": list(self.source_refs),
                "telemetry_ref": self.telemetry_ref,
                "calibration_ref": self.calibration_ref,
            },
            "plans": list(self.plan_refs),
            "runs": list(self.run_refs),
            "metadata": dict(self.metadata or {}),
        }


def _safe_component(value: str, label: str) -> str:
    normalized = str(value or "").strip()
    if not normalized:
        raise ValueError(f"UAV {label} is required for artifact storage.")
    if any(
        char
        not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_"  # pragma: allowlist secret
        for char in normalized
    ):
        raise ValueError(
            f"UAV {label} may contain only letters, numbers, '-' and '_'."
        )
    return compact_artifact_part(normalized, max_length=48)

