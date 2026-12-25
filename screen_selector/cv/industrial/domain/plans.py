from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ...app_mode import AppMode, parse_app_mode
from ...pipeline.models import PipelineSpec, StepSpec, canonicalize_pipeline_spec
from .actions import IndustrialAction
from .coordinates import SpatialContract


INDUSTRIAL_CV_PLAN_SCHEMA = "industrial-cv-plan.v1"


@dataclass(frozen=True)
class IndustrialCvPlan:
    plan_id: str
    actions: tuple[IndustrialAction, ...]
    cv_mode: AppMode = AppMode.INDUSTRIAL
    schema_version: str = INDUSTRIAL_CV_PLAN_SCHEMA
    spatial: SpatialContract = field(default_factory=SpatialContract)
    metadata: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "IndustrialCvPlan":
        if not isinstance(payload, dict):
            raise ValueError("Industrial CV plan payload must be an object.")
        raw_mode = payload.get("cv_mode")
        if raw_mode in (None, ""):
            raise ValueError("Industrial CV plan cv_mode is required.")
        return cls(
            plan_id=str(payload.get("plan_id", "")),
            cv_mode=parse_app_mode(raw_mode),
            schema_version=str(payload.get("schema_version") or INDUSTRIAL_CV_PLAN_SCHEMA),
            spatial=SpatialContract.from_dict(payload.get("spatial")),
            metadata=dict(payload.get("metadata", {}) or {}),
            actions=tuple(
                IndustrialAction.from_dict(dict(item))
                for item in payload.get("actions", []) or []
                if isinstance(item, dict)
            ),
        )

    def to_pipeline_spec(
        self,
        action: IndustrialAction,
        *,
        spatial: SpatialContract | None = None,
    ) -> PipelineSpec:
        effective_spatial = spatial or self.spatial
        return canonicalize_pipeline_spec(
            PipelineSpec(
                cv_mode=AppMode.INDUSTRIAL,
                metadata={
                    **dict(self.metadata or {}),
                    "industrial": {
                        "plan_id": self.plan_id,
                        "action_id": action.action_id,
                        "action_type": action.action_type,
                        "spatial": effective_spatial.to_dict(),
                    },
                    "spatial_contract": effective_spatial.to_dict(),
                },
                steps=[
                    StepSpec(
                        id=step.id,
                        type=step.step_type,
                        enabled=step.enabled,
                        params=dict(step.params or {}),
                    )
                    for step in action.steps
                ],
            )
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "cv_mode": self.cv_mode.value,
            "plan_id": self.plan_id,
            "spatial": self.spatial.to_dict(),
            "actions": [action.to_dict() for action in self.actions],
            "metadata": dict(self.metadata or {}),
        }
