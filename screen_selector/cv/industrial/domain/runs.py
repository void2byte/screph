from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .diagnostics import IndustrialDiagnostic


INDUSTRIAL_CV_RUN_SCHEMA = "industrial-cv-run.v1"


@dataclass(frozen=True)
class IndustrialCvRun:
    run_id: str
    plan_id: str
    status: str
    diagnostics: tuple[IndustrialDiagnostic, ...] = ()
    inputs: tuple[dict[str, Any], ...] = ()
    outputs: dict[str, Any] = field(default_factory=dict)
    traces: tuple[dict[str, Any], ...] = ()
    artifact_refs: dict[str, str] = field(default_factory=dict)
    execution_recipes: dict[str, Any] = field(default_factory=dict)
    schema_version: str = INDUSTRIAL_CV_RUN_SCHEMA

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "IndustrialCvRun":
        if not isinstance(payload, dict):
            raise ValueError("Industrial CV run payload must be an object.")
        schema_version = str(payload.get("schema_version") or INDUSTRIAL_CV_RUN_SCHEMA)
        if schema_version != INDUSTRIAL_CV_RUN_SCHEMA:
            raise ValueError("Industrial CV run has an unsupported schema_version.")
        from ..measurement_values import validate_encoded_output_values
        validate_encoded_output_values(payload.get("outputs", {}))
        return cls(
            run_id=str(payload.get("run_id") or ""),
            plan_id=str(payload.get("plan_id") or ""),
            status=str(payload.get("status") or ""),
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
            artifact_refs={
                str(key): str(value)
                for key, value in dict(payload.get("artifact_refs", {}) or {}).items()
            },
            execution_recipes={
                str(key): dict(value)
                for key, value in dict(
                    payload.get("execution_recipes", {}) or {}
                ).items()
                if isinstance(value, dict)
            },
            diagnostics=tuple(
                IndustrialDiagnostic.from_dict(dict(item))
                for item in payload.get("diagnostics", []) or []
                if isinstance(item, dict)
            ),
            schema_version=schema_version,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "run_id": self.run_id,
            "plan_id": self.plan_id,
            "status": self.status,
            "inputs": [dict(item) for item in self.inputs],
            "outputs": dict(self.outputs or {}),
            "traces": [dict(item) for item in self.traces],
            "artifact_refs": dict(self.artifact_refs or {}),
            "execution_recipes": {
                str(key): dict(value)
                for key, value in dict(self.execution_recipes or {}).items()
            },
            "diagnostics": [
                diagnostic.to_dict() for diagnostic in self.diagnostics
            ],
        }
