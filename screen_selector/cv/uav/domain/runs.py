from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .diagnostics import UavDiagnostic


UAV_CV_RUN_SCHEMA = "uav-cv-run.v1"


@dataclass(frozen=True)
class UavCvRun:
    run_id: str
    plan_id: str
    status: str
    diagnostics: tuple[UavDiagnostic, ...] = ()
    inputs: tuple[dict[str, Any], ...] = ()
    outputs: dict[str, Any] = field(default_factory=dict)
    traces: tuple[dict[str, Any], ...] = ()
    artifact_refs: dict[str, str] = field(default_factory=dict)
    started_at: str = ""
    finished_at: str = ""
    schema_version: str = UAV_CV_RUN_SCHEMA

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "UavCvRun":
        if not isinstance(payload, dict):
            raise ValueError("UAV CV run payload must be an object.")
        schema_version = str(payload.get("schema_version") or UAV_CV_RUN_SCHEMA)
        if schema_version != UAV_CV_RUN_SCHEMA:
            raise ValueError("UAV CV run has an unsupported schema_version.")
        return cls(
            run_id=str(payload.get("run_id") or ""),
            plan_id=str(payload.get("plan_id") or ""),
            status=str(payload.get("status") or ""),
            started_at=str(payload.get("started_at") or ""),
            finished_at=str(payload.get("finished_at") or ""),
            inputs=tuple(
                dict(item)
                for item in payload.get("inputs", []) or []
                if isinstance(item, dict)
            ),
            outputs=dict(payload.get("outputs", {}) or {}),
            traces=tuple(
                dict(item)
                for item in payload.get("traces", []) or []
                if isinstance(item, dict)
            ),
            diagnostics=tuple(
                UavDiagnostic.from_dict(dict(item))
                for item in payload.get("diagnostics", []) or []
                if isinstance(item, dict)
            ),
            artifact_refs={
                str(key): str(value)
                for key, value in dict(payload.get("artifact_refs", {}) or {}).items()
            },
            schema_version=schema_version,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "run_id": self.run_id,
            "plan_id": self.plan_id,
            "status": self.status,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "inputs": [dict(item) for item in self.inputs],
            "outputs": dict(self.outputs or {}),
            "traces": [dict(item) for item in self.traces],
            "artifact_refs": dict(self.artifact_refs or {}),
            "diagnostics": [
                diagnostic.to_dict() for diagnostic in self.diagnostics
            ],
        }
