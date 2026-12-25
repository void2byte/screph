from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

from .plans import GroundRobotCvPlan
from .runs import GroundRoboticsCvRun


@dataclass(frozen=True)
class GroundRoboticsExecutionRequest:
    plan: GroundRobotCvPlan
    sensor_bundle_ref: str
    source_id: str
    source_bundle: dict[str, Any] = field(default_factory=dict)
    parameters: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.plan, GroundRobotCvPlan):
            raise TypeError("Ground robotics execution request plan must be typed.")
        object.__setattr__(
            self,
            "sensor_bundle_ref",
            str(self.sensor_bundle_ref or "").strip(),
        )
        object.__setattr__(self, "source_id", str(self.source_id or "").strip())
        if not self.sensor_bundle_ref:
            raise ValueError(
                "Ground robotics execution request sensor_bundle_ref is required."
            )
        if not self.source_id:
            raise ValueError("Ground robotics execution request source_id is required.")
        object.__setattr__(self, "source_bundle", dict(self.source_bundle or {}))
        object.__setattr__(self, "parameters", dict(self.parameters or {}))


@dataclass(frozen=True)
class GroundRoboticsExecutionResult:
    run: GroundRoboticsCvRun
    artifacts: dict[str, str] = field(default_factory=dict)
    diagnostics: tuple[dict[str, Any], ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.run, GroundRoboticsCvRun):
            raise TypeError("Ground robotics execution result run must be typed.")
        object.__setattr__(
            self,
            "artifacts",
            {
                str(key): str(value)
                for key, value in dict(self.artifacts or {}).items()
                if str(key or "").strip() and str(value or "").strip()
            },
        )
        object.__setattr__(
            self,
            "diagnostics",
            tuple(dict(item) for item in self.diagnostics if isinstance(item, dict)),
        )


@runtime_checkable
class GroundRoboticsExecutionBackend(Protocol):
    def preflight(
        self,
        request: GroundRoboticsExecutionRequest,
    ) -> dict[str, Any]:
        """Return readiness diagnostics without executing perception."""

    def execute(
        self,
        request: GroundRoboticsExecutionRequest,
    ) -> GroundRoboticsExecutionResult:
        """Run perception/localization and return a typed run result."""
