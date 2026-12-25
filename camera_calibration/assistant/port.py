"""Sanitized, revocable owner boundary for the shared Agent workspace."""
from __future__ import annotations

from dataclasses import dataclass, field
from copy import deepcopy
import json
from typing import Callable, Mapping, Any

from ai_agent.contracts import AgentContextSnapshot
from .diagnostic_context import InvalidDiagnosticContext, diagnostic_summary, observation_quality


class CameraAssistantError(ValueError):
    pass


@dataclass
class CameraCalibrationAgentPort:
    snapshot_provider: Callable[[], Mapping]
    callbacks: Mapping[str, Callable[[Mapping], Mapping]] = field(default_factory=dict)
    admitted: Callable[[], bool] = lambda: True
    cancel: Callable[[], None] = lambda: None
    _closed: bool = field(default=False, init=False)

    def require_active(self):
        if self._closed or not self.admitted():
            raise CameraAssistantError("camera.owner_unavailable")

    def capture_context(self) -> dict:
        self.require_active()
        raw = dict(self.snapshot_provider())
        # Explicit projection: paths, device handles, images, serial numbers,
        # arbitrary metadata and raw points never enter automatic context.
        fields = ("session_id", "revision", "source_key", "model", "target", "training_count",
                  "validation_count", "qualification", "locks", "capabilities", "guidance",
                  "observations", "busy", "job_id", "program_mode", "profile_ref")
        fields += ("binding_template", "dataset_source_key", "validation_profile_ref", "new_validation_count")
        value = {key: deepcopy(raw[key]) for key in fields if key in raw}
        if not value.get("session_id") or "revision" not in value:
            raise CameraAssistantError("camera.invalid_snapshot")
        value["revision"] = str(value["revision"])
        if not isinstance(value.get("observations", []), list):
            raise CameraAssistantError("camera.invalid_snapshot")
        value["observations"] = [
            {key: deepcopy(item[key]) for key in ("uid", "role", "reason") if key in item}
            for item in value.get("observations", [])[:200] if isinstance(item, Mapping)
        ]
        try:
            raw_observations = [item for item in raw.get("observations", [])[:200] if isinstance(item, Mapping)]
            for projected, original in zip(value["observations"], raw_observations):
                projected["quality"] = observation_quality(original.get("quality", {}))
            if raw.get("diagnostics_summary") is not None:
                value["diagnostics_summary"] = diagnostic_summary(raw["diagnostics_summary"])
        except (InvalidDiagnosticContext, KeyError) as exc:
            raise CameraAssistantError("camera.invalid_diagnostics_summary") from exc
        if len(json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")) > 96_000:
            raise CameraAssistantError("camera.context_limit")
        self.require_active()
        return value

    def revision(self) -> tuple[str, str, str]:
        value = self.capture_context()
        return str(value["session_id"]), str(value["revision"]), str(value.get("source_key", ""))

    def require_revision(self, revision):
        if tuple(revision) != self.revision():
            raise CameraAssistantError("camera.context_stale")

    def dispatch(self, operation: str, arguments: Mapping) -> dict:
        # Cancellation authority comes from the adapter's exact owned job ID;
        # it must remain usable after source/mode revocation to drain that job.
        if operation != "cancel_job":
            self.require_active()
        if operation not in self.callbacks:
            raise CameraAssistantError("camera.operation_unavailable")
        return dict(self.callbacks[operation](deepcopy(dict(arguments))))

    def capture_snapshot(self, *, session_id=""):
        value = self.capture_context()
        return AgentContextSnapshot(source="camera_calibration", competence="camera_calibration",
            subject_type="calibration_session", subject_id=str(value["session_id"]), session_id=session_id,
            metadata={"camera_context": value, "project_ref": str(value["session_id"]),
                      "project_bound": True, "privacy_mode": "sanitized_text_metadata"})

    def close(self):
        self._closed = True
        self.cancel()


def resolve_camera_agent_runtime(owner, *, initialize=False):
    """Borrow an already composed application runtime, without creating an engine."""
    seen = set()
    selector_owner = None
    while owner is not None and id(owner) not in seen:
        seen.add(id(owner))
        runtime = getattr(owner, "ai_agent_runtime", None)
        if runtime is not None:
            return runtime
        runtime = getattr(owner, "runtime", None)
        if runtime is not None and hasattr(runtime, "action_router"):
            return runtime
        if hasattr(owner, "canvas_controller") and hasattr(owner, "settings_manager"):
            selector_owner = owner
        owner = owner.parent() if callable(getattr(owner, "parent", None)) else None
    if initialize and selector_owner is not None:
        # Called only by the explicit Open Assistant action. This is the
        # shared application's existing composition factory, not a new engine.
        from ai_agent.ui.selector_integration import ensure_selector_agent_runtime
        return ensure_selector_agent_runtime(selector_owner)
    return None
