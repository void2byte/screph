"""Serializable contracts for action-based CV labeling."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from .coordinates import (
    CAPTURE_FRAME_PX,
    SCREEN_PX,
    CoordinateSpace,
    CoordinateTransform,
    Point,
    Rect,
    map_point_through,
)

ACTION_BUNDLE_ROLE = "action_cv_bundle"
DiagnosticSeverity = Literal["info", "warning", "error"]


@dataclass(frozen=True)
class ActionCvDiagnostic:
    code: str
    message: str
    severity: DiagnosticSeverity = "warning"
    action_id: str = ""
    event_id: str = ""
    frame_id: str = ""
    details: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "ActionCvDiagnostic":
        return cls(
            code=str(payload.get("code", "")),
            message=str(payload.get("message", "")),
            severity=_severity(payload.get("severity", "warning")),
            action_id=str(payload.get("action_id", "")),
            event_id=str(payload.get("event_id", "")),
            frame_id=str(payload.get("frame_id", "")),
            details=dict(payload.get("details", {}) or {}),
        )

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "code": self.code,
            "message": self.message,
            "severity": self.severity,
        }
        _add_if(payload, "action_id", self.action_id)
        _add_if(payload, "event_id", self.event_id)
        _add_if(payload, "frame_id", self.frame_id)
        _add_if(payload, "details", self.details)
        return payload


@dataclass(frozen=True)
class ActionEvent:
    event_id: str
    action_id: str
    type: str
    time_ms: int
    time_seconds: float = 0.0
    source: str = ""
    button: str | None = None
    key: str | None = None
    x: int | None = None
    y: int | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "ActionEvent":
        known = {
            "event_id",
            "action_id",
            "type",
            "time_ms",
            "time_seconds",
            "source",
            "button",
            "key",
            "x",
            "y",
        }
        return cls(
            event_id=str(payload.get("event_id", "")),
            action_id=str(payload.get("action_id", "")),
            type=str(payload.get("type", "unknown") or "unknown"),
            time_ms=int(payload.get("time_ms", 0) or 0),
            time_seconds=float(payload.get("time_seconds", 0.0) or 0.0),
            source=str(payload.get("source", "")),
            button=_optional_str(payload.get("button")),
            key=_optional_str(payload.get("key")),
            x=_optional_int(payload.get("x")),
            y=_optional_int(payload.get("y")),
            extra={key: value for key, value in payload.items() if key not in known},
        )

    @property
    def has_screen_point(self) -> bool:
        return self.x is not None and self.y is not None

    def screen_point(self) -> Point | None:
        if not self.has_screen_point:
            return None
        return Point(float(self.x), float(self.y), SCREEN_PX)

    def to_dict(self) -> dict[str, Any]:
        payload = dict(self.extra)
        payload.update(
            {
                "event_id": self.event_id,
                "action_id": self.action_id,
                "type": self.type,
                "time_ms": self.time_ms,
                "time_seconds": self.time_seconds,
                "source": self.source,
            }
        )
        _add_if(payload, "button", self.button)
        _add_if(payload, "key", self.key)
        _add_if(payload, "x", self.x)
        _add_if(payload, "y", self.y)
        return payload


@dataclass(frozen=True)
class ActionImageRef:
    phase: str
    frame_index: int
    frame_id: str
    event_id: str = ""
    event_type: str = ""
    time_ms: int = 0
    capture_elapsed_ms: int = 0
    capture_latency_ms: int = 0
    source: str = "screen"
    storage_mode: str = ""
    path: str = ""
    disk_save_status: str = ""
    region: Rect | None = None
    physical_capture: bool = True
    ring_buffer_age_ms: int | None = None
    ring_buffer_captured_elapsed_ms: int | None = None
    derived_from: dict[str, Any] = field(default_factory=dict)
    extra: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "ActionImageRef":
        nested_derived_from = payload.get("derived_from")
        top_level_derived_from = {
            "frame_index": payload.get("derived_from_frame_index"),
            "frame_id": payload.get("derived_from_frame_id", ""),
            "action_id": payload.get("derived_from_action_id", ""),
            "event_id": payload.get("derived_from_event_id", ""),
            "phase": payload.get("derived_from_phase", ""),
        }
        derived_from = {
            **(
                dict(nested_derived_from)
                if isinstance(nested_derived_from, dict)
                else {}
            ),
            **{
                key: value
                for key, value in top_level_derived_from.items()
                if value not in (None, "")
            },
        }
        derived_from = {
            key: value for key, value in derived_from.items() if value not in (None, "")
        }
        known = {
            "phase",
            "frame_index",
            "frame_id",
            "event_id",
            "event_type",
            "time_ms",
            "capture_elapsed_ms",
            "capture_latency_ms",
            "source",
            "storage_mode",
            "path",
            "disk_save_status",
            "region",
            "physical_capture",
            "ring_buffer_age_ms",
            "ring_buffer_captured_elapsed_ms",
            "derived_from",
            "derived_from_frame_index",
            "derived_from_frame_id",
            "derived_from_action_id",
            "derived_from_event_id",
            "derived_from_phase",
        }
        region_payload = payload.get("region")
        return cls(
            phase=str(payload.get("phase", "")),
            frame_index=_int(payload.get("frame_index"), default=-1),
            frame_id=str(payload.get("frame_id", "")),
            event_id=str(payload.get("event_id", "")),
            event_type=str(payload.get("event_type", "")),
            time_ms=int(payload.get("time_ms", 0) or 0),
            capture_elapsed_ms=int(payload.get("capture_elapsed_ms", 0) or 0),
            capture_latency_ms=int(payload.get("capture_latency_ms", 0) or 0),
            source=str(payload.get("source", "screen") or "screen"),
            storage_mode=str(payload.get("storage_mode", "")),
            path=str(payload.get("path", "")),
            disk_save_status=str(payload.get("disk_save_status", "")),
            region=(
                Rect.from_dict({**region_payload, "space": SCREEN_PX})
                if isinstance(region_payload, dict)
                else None
            ),
            physical_capture=bool(payload.get("physical_capture", True)),
            ring_buffer_age_ms=_optional_int(payload.get("ring_buffer_age_ms")),
            ring_buffer_captured_elapsed_ms=_optional_int(
                payload.get("ring_buffer_captured_elapsed_ms")
            ),
            derived_from=derived_from,
            extra={key: value for key, value in payload.items() if key not in known},
        )

    @property
    def is_durable(self) -> bool:
        return bool(self.path)

    @property
    def needs_materialization(self) -> bool:
        return not self.is_durable

    def to_dict(self) -> dict[str, Any]:
        payload = dict(self.extra)
        payload.update(
            {
                "phase": self.phase,
                "frame_index": self.frame_index,
                "frame_id": self.frame_id,
                "event_id": self.event_id,
                "event_type": self.event_type,
                "time_ms": self.time_ms,
                "capture_elapsed_ms": self.capture_elapsed_ms,
                "capture_latency_ms": self.capture_latency_ms,
                "source": self.source,
                "storage_mode": self.storage_mode,
                "physical_capture": self.physical_capture,
            }
        )
        _add_if(payload, "path", self.path)
        _add_if(payload, "disk_save_status", self.disk_save_status)
        if self.region is not None:
            payload["region"] = self.region.to_dict()
        _add_if(payload, "ring_buffer_age_ms", self.ring_buffer_age_ms)
        _add_if(
            payload,
            "ring_buffer_captured_elapsed_ms",
            self.ring_buffer_captured_elapsed_ms,
        )
        _add_if(payload, "derived_from", self.derived_from)
        return payload


@dataclass(frozen=True)
class ActionBundle:
    action_id: str
    event: ActionEvent
    frames: tuple[ActionImageRef, ...] = ()
    transforms: tuple[CoordinateTransform, ...] = ()
    diagnostics: tuple[ActionCvDiagnostic, ...] = ()
    context_refs: dict[str, Any] = field(default_factory=dict)
    source_paths: dict[str, str] = field(default_factory=dict)
    schema_version: int = 1
    json_role: str = ACTION_BUNDLE_ROLE

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "ActionBundle":
        return cls(
            action_id=str(payload.get("action_id", "")),
            event=ActionEvent.from_dict(dict(payload.get("event", {}) or {})),
            frames=tuple(
                ActionImageRef.from_dict(dict(item))
                for item in payload.get("frames", [])
                if isinstance(item, dict)
            ),
            transforms=tuple(
                CoordinateTransform.from_dict(dict(item))
                for item in payload.get("transforms", [])
                if isinstance(item, dict)
            ),
            diagnostics=tuple(
                ActionCvDiagnostic.from_dict(dict(item))
                for item in payload.get("diagnostics", [])
                if isinstance(item, dict)
            ),
            context_refs=dict(payload.get("context_refs", {}) or {}),
            source_paths=dict(payload.get("source_paths", {}) or {}),
            schema_version=int(payload.get("schema_version", 1) or 1),
            json_role=str(payload.get("json_role", ACTION_BUNDLE_ROLE)),
        )

    @property
    def durable_image_count(self) -> int:
        return sum(1 for frame in self.frames if frame.is_durable)

    def frames_for_phase(self, phase: str) -> tuple[ActionImageRef, ...]:
        return tuple(frame for frame in self.frames if frame.phase == phase)

    def primary_frame(
        self,
        phases: tuple[str, ...] = ("action", "after", "before"),
    ) -> ActionImageRef | None:
        for phase in phases:
            frames = self.frames_for_phase(phase)
            if frames:
                return frames[0]
        return self.frames[0] if self.frames else None

    def target_point(self, space: CoordinateSpace = SCREEN_PX) -> Point | None:
        point = self.event.screen_point()
        if point is None:
            return None
        return map_point_through(point, self.transforms, space)

    def to_dict(self) -> dict[str, Any]:
        return {
            "json_role": self.json_role,
            "schema_version": self.schema_version,
            "action_id": self.action_id,
            "event": self.event.to_dict(),
            "frames": [frame.to_dict() for frame in self.frames],
            "transforms": [transform.to_dict() for transform in self.transforms],
            "diagnostics": [
                diagnostic.to_dict() for diagnostic in self.diagnostics
            ],
            "context_refs": dict(self.context_refs),
            "source_paths": dict(self.source_paths),
        }


@dataclass(frozen=True)
class ActionLabelingJob:
    job_id: str
    action_id: str
    bundle_ref: str
    status: str = "pending"
    delegate_to_llm: bool = False
    priority: int = 0
    created_at: str = ""
    diagnostics: tuple[ActionCvDiagnostic, ...] = ()

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "ActionLabelingJob":
        return cls(
            job_id=str(payload.get("job_id", "")),
            action_id=str(payload.get("action_id", "")),
            bundle_ref=str(payload.get("bundle_ref", "")),
            status=str(payload.get("status", "pending") or "pending"),
            delegate_to_llm=bool(payload.get("delegate_to_llm", False)),
            priority=int(payload.get("priority", 0) or 0),
            created_at=str(payload.get("created_at", "")),
            diagnostics=tuple(
                ActionCvDiagnostic.from_dict(dict(item))
                for item in payload.get("diagnostics", [])
                if isinstance(item, dict)
            ),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "action_id": self.action_id,
            "bundle_ref": self.bundle_ref,
            "status": self.status,
            "delegate_to_llm": self.delegate_to_llm,
            "priority": self.priority,
            "created_at": self.created_at,
            "diagnostics": [
                diagnostic.to_dict() for diagnostic in self.diagnostics
            ],
        }


@dataclass(frozen=True)
class ActionCvPlan:
    plan_id: str
    action_id: str
    planner: str = "deterministic"
    roi: Rect | None = None
    steps: tuple[dict[str, Any], ...] = ()
    parameters: dict[str, Any] = field(default_factory=dict)
    rationale: str = ""
    requires_review: bool = True
    created_at: str = ""

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "ActionCvPlan":
        roi_payload = payload.get("roi")
        return cls(
            plan_id=str(payload.get("plan_id", "")),
            action_id=str(payload.get("action_id", "")),
            planner=str(payload.get("planner", "deterministic") or "deterministic"),
            roi=Rect.from_dict(roi_payload) if isinstance(roi_payload, dict) else None,
            steps=tuple(
                dict(item) for item in payload.get("steps", []) if isinstance(item, dict)
            ),
            parameters=dict(payload.get("parameters", {}) or {}),
            rationale=str(payload.get("rationale", "")),
            requires_review=bool(payload.get("requires_review", True)),
            created_at=str(payload.get("created_at", "")),
        )

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "plan_id": self.plan_id,
            "action_id": self.action_id,
            "planner": self.planner,
            "steps": [dict(step) for step in self.steps],
            "parameters": dict(self.parameters),
            "requires_review": self.requires_review,
            "created_at": self.created_at,
        }
        if self.roi is not None:
            payload["roi"] = self.roi.to_dict()
        _add_if(payload, "rationale", self.rationale)
        return payload


@dataclass(frozen=True)
class ActionTargetCandidate:
    candidate_id: str
    action_id: str
    frame_phase: str
    bbox: Rect | None = None
    score: float = 0.0
    method: str = ""
    evidence: dict[str, Any] = field(default_factory=dict)
    labels: dict[str, Any] = field(default_factory=dict)
    diagnostics: tuple[ActionCvDiagnostic, ...] = ()

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "ActionTargetCandidate":
        bbox_payload = payload.get("bbox")
        return cls(
            candidate_id=str(payload.get("candidate_id", "")),
            action_id=str(payload.get("action_id", "")),
            frame_phase=str(payload.get("frame_phase", "")),
            bbox=Rect.from_dict(bbox_payload) if isinstance(bbox_payload, dict) else None,
            score=float(payload.get("score", 0.0) or 0.0),
            method=str(payload.get("method", "")),
            evidence=dict(payload.get("evidence", {}) or {}),
            labels=dict(payload.get("labels", {}) or {}),
            diagnostics=tuple(
                ActionCvDiagnostic.from_dict(dict(item))
                for item in payload.get("diagnostics", [])
                if isinstance(item, dict)
            ),
        )

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "candidate_id": self.candidate_id,
            "action_id": self.action_id,
            "frame_phase": self.frame_phase,
            "score": self.score,
            "method": self.method,
            "evidence": dict(self.evidence),
            "labels": dict(self.labels),
            "diagnostics": [
                diagnostic.to_dict() for diagnostic in self.diagnostics
            ],
        }
        if self.bbox is not None:
            payload["bbox"] = self.bbox.to_dict()
        return payload


@dataclass(frozen=True)
class ActionCvRun:
    run_id: str
    action_id: str
    plan_id: str
    status: str = "pending"
    candidates: tuple[ActionTargetCandidate, ...] = ()
    artifact_refs: dict[str, str] = field(default_factory=dict)
    diagnostics: tuple[ActionCvDiagnostic, ...] = ()
    started_at: str = ""
    finished_at: str = ""

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "ActionCvRun":
        return cls(
            run_id=str(payload.get("run_id", "")),
            action_id=str(payload.get("action_id", "")),
            plan_id=str(payload.get("plan_id", "")),
            status=str(payload.get("status", "pending") or "pending"),
            candidates=tuple(
                ActionTargetCandidate.from_dict(dict(item))
                for item in payload.get("candidates", [])
                if isinstance(item, dict)
            ),
            artifact_refs=dict(payload.get("artifact_refs", {}) or {}),
            diagnostics=tuple(
                ActionCvDiagnostic.from_dict(dict(item))
                for item in payload.get("diagnostics", [])
                if isinstance(item, dict)
            ),
            started_at=str(payload.get("started_at", "")),
            finished_at=str(payload.get("finished_at", "")),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "action_id": self.action_id,
            "plan_id": self.plan_id,
            "status": self.status,
            "candidates": [candidate.to_dict() for candidate in self.candidates],
            "artifact_refs": dict(self.artifact_refs),
            "diagnostics": [
                diagnostic.to_dict() for diagnostic in self.diagnostics
            ],
            "started_at": self.started_at,
            "finished_at": self.finished_at,
        }


@dataclass(frozen=True)
class ReviewDecision:
    decision_id: str
    action_id: str
    candidate_id: str
    status: str
    reviewer: str = "human"
    bbox: Rect | None = None
    notes: str = ""
    created_at: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "ReviewDecision":
        bbox_payload = payload.get("bbox")
        return cls(
            decision_id=str(payload.get("decision_id", "")),
            action_id=str(payload.get("action_id", "")),
            candidate_id=str(payload.get("candidate_id", "")),
            status=str(payload.get("status", "")),
            reviewer=str(payload.get("reviewer", "human") or "human"),
            bbox=Rect.from_dict(bbox_payload) if isinstance(bbox_payload, dict) else None,
            notes=str(payload.get("notes", "")),
            created_at=str(payload.get("created_at", "")),
            metadata=dict(payload.get("metadata", {}) or {}),
        )

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "decision_id": self.decision_id,
            "action_id": self.action_id,
            "candidate_id": self.candidate_id,
            "status": self.status,
            "reviewer": self.reviewer,
            "notes": self.notes,
            "created_at": self.created_at,
            "metadata": dict(self.metadata),
        }
        if self.bbox is not None:
            payload["bbox"] = self.bbox.to_dict()
        return payload


def screen_to_capture_transform(region: Rect | None) -> CoordinateTransform:
    if region is None:
        return CoordinateTransform(
            "screen_to_capture_frame_identity",
            SCREEN_PX,
            CAPTURE_FRAME_PX,
        )
    return CoordinateTransform(
        "screen_to_capture_frame",
        SCREEN_PX,
        CAPTURE_FRAME_PX,
        offset_x=-region.x,
        offset_y=-region.y,
    )


def _severity(value: Any) -> DiagnosticSeverity:
    text = str(value or "warning")
    if text not in {"info", "warning", "error"}:
        return "warning"
    return text  # type: ignore[return-value]


def _optional_str(value: Any) -> str | None:
    if value is None:
        return None
    return str(value)


def _optional_int(value: Any) -> int | None:
    if value is None:
        return None
    return int(value)


def _int(value: Any, *, default: int = 0) -> int:
    if value is None:
        return default
    return int(value)


def _add_if(payload: dict[str, Any], key: str, value: Any) -> None:
    if value is None:
        return
    if value == "" or value == {} or value == ():
        return
    payload[key] = value
