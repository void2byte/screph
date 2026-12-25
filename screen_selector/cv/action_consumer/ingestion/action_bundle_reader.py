"""Read existing action-sequence artifacts into stable action CV bundles."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..domain.coordinates import CAPTURE_FRAME_PX
from ..domain.models import (
    ActionBundle,
    ActionCvDiagnostic,
    ActionEvent,
    ActionImageRef,
    screen_to_capture_transform,
)
from .frame_resolver import FilesystemFrameResolver
from .legacy_automation_import import (
    reconstruct_events_from_task_trace,
    resolve_legacy_automation_inputs,
)

_PHASE_ORDER = {
    "before": 0,
    "action": 1,
    "after": 2,
    "release": 3,
    "session_start": 10,
    "session_stop": 11,
}


@dataclass(frozen=True)
class ActionBundleReadResult:
    session_dir: Path
    bundles: tuple[ActionBundle, ...]
    diagnostics: tuple[ActionCvDiagnostic, ...]
    source_paths: dict[str, str]

    @property
    def action_count(self) -> int:
        return len(self.bundles)


class ActionBundleReader:
    """Build `ActionBundle` objects from capture sidecars."""

    def __init__(
        self,
        session_dir: Path | str,
        *,
        allow_legacy_automation_context: bool = False,
    ):
        self.session_dir = Path(session_dir)
        self.allow_legacy_automation_context = bool(allow_legacy_automation_context)

    def read(self) -> ActionBundleReadResult:
        diagnostics: list[ActionCvDiagnostic] = []
        source_paths: dict[str, str] = {}

        session_manifest = self._read_optional_json(self.session_dir / "manifest.json")
        legacy_inputs = (
            resolve_legacy_automation_inputs(self.session_dir)
            if self.allow_legacy_automation_context
            else None
        )
        if session_manifest:
            source_paths["manifest"] = "manifest.json"
        if legacy_inputs is not None and legacy_inputs.has_manifest:
            source_paths["automation_manifest"] = _relative_to_session(
                legacy_inputs.automation_manifest_path,
                self.session_dir,
            )

        events_path = self._events_path()
        if events_path is None and legacy_inputs is not None:
            events_path = legacy_inputs.events_path
        frame_index_path = self._frame_index_path()
        if frame_index_path is None and legacy_inputs is not None:
            frame_index_path = legacy_inputs.frame_index_path
        task_trace_path = (
            legacy_inputs.task_trace_path if legacy_inputs is not None else None
        )

        events: list[dict[str, Any]] = []
        if events_path is not None:
            events = _read_jsonl(events_path)
            source_paths["action_events"] = _relative_to_session(
                events_path,
                self.session_dir,
            )
        elif task_trace_path is not None:
            events, task_trace_diagnostic = reconstruct_events_from_task_trace(
                task_trace_path
            )
            if task_trace_diagnostic is not None:
                diagnostics.append(task_trace_diagnostic)
            source_paths["task_trace"] = _relative_to_session(
                task_trace_path,
                self.session_dir,
            )
        else:
            diagnostics.append(
                ActionCvDiagnostic(
                    code="action_events_missing",
                    message="No action event sidecar was found.",
                    severity="error",
                )
            )

        frame_rows: list[dict[str, Any]] = []
        if frame_index_path is not None:
            frame_rows = _read_jsonl(frame_index_path)
            source_paths["action_frame_index"] = _relative_to_session(
                frame_index_path,
                self.session_dir,
            )
        else:
            diagnostics.append(
                ActionCvDiagnostic(
                    code="action_frame_index_missing",
                    message="No action frame index sidecar was found.",
                    severity="error",
                )
            )

        result = self._build_bundles(
            events,
            frame_rows,
            source_paths=source_paths,
            diagnostics=diagnostics,
        )
        return ActionBundleReadResult(
            session_dir=self.session_dir,
            bundles=tuple(result),
            diagnostics=tuple(diagnostics),
            source_paths=source_paths,
        )

    def _events_path(self) -> Path | None:
        top_level = self.session_dir / "action_events.jsonl"
        if top_level.exists():
            return top_level
        return None

    def _frame_index_path(self) -> Path | None:
        top_level = self.session_dir / "action_frame_index.jsonl"
        if top_level.exists():
            return top_level
        return None

    def _build_bundles(
        self,
        events: list[dict[str, Any]],
        frame_rows: list[dict[str, Any]],
        *,
        source_paths: dict[str, str],
        diagnostics: list[ActionCvDiagnostic],
    ) -> list[ActionBundle]:
        frames_by_action: dict[str, list[dict[str, Any]]] = {}
        for row in frame_rows:
            action_id = str(row.get("action_id") or "")
            if not action_id:
                continue
            frames_by_action.setdefault(action_id, []).append(row)

        seen_actions: set[str] = set()
        resolver = FilesystemFrameResolver(self.session_dir)
        bundles: list[ActionBundle] = []
        for row in sorted(events, key=lambda event: int(event.get("time_ms", 0) or 0)):
            event = ActionEvent.from_dict(row)
            if not event.action_id:
                diagnostics.append(
                    ActionCvDiagnostic(
                        code="action_event_missing_action_id",
                        message="Action event has no action_id and cannot be bundled.",
                        severity="warning",
                        event_id=event.event_id,
                    )
                )
                continue
            if event.action_id in seen_actions:
                diagnostics.append(
                    ActionCvDiagnostic(
                        code="duplicate_action_event",
                        message=(
                            "More than one event used the same action_id; "
                            "the duplicate event was skipped to avoid artifact overwrite."
                        ),
                        severity="error",
                        action_id=event.action_id,
                        event_id=event.event_id,
                    )
                )
                continue
            seen_actions.add(event.action_id)

            frame_refs = [
                ActionImageRef.from_dict(frame)
                for frame in sorted(
                    frames_by_action.get(event.action_id, []),
                    key=_frame_sort_key,
                )
            ]
            bundle_diagnostics = self._bundle_diagnostics(event, frame_refs)
            for frame_ref in frame_refs:
                resolution = resolver.resolve(frame_ref)
                if resolution.diagnostic is not None:
                    bundle_diagnostics.append(
                        _diagnostic_for_action(resolution.diagnostic, event.action_id)
                    )

            transform_region = _first_frame_region(frame_refs)
            transforms = (screen_to_capture_transform(transform_region),)
            if event.has_screen_point:
                try:
                    _ = event.screen_point()
                    target = ActionBundle(
                        action_id=event.action_id,
                        event=event,
                        frames=tuple(frame_refs),
                        transforms=transforms,
                    ).target_point(CAPTURE_FRAME_PX)
                    if target is not None and transform_region is not None:
                        if (
                            target.x < 0
                            or target.y < 0
                            or target.x > transform_region.width
                            or target.y > transform_region.height
                        ):
                            bundle_diagnostics.append(
                                ActionCvDiagnostic(
                                    code="action_point_outside_capture_region",
                                    message=(
                                        "Action point maps outside the captured "
                                        "region."
                                    ),
                                    severity="warning",
                                    action_id=event.action_id,
                                    event_id=event.event_id,
                                    details={
                                        "target": target.to_dict(),
                                        "capture_region": transform_region.to_dict(),
                                    },
                                )
                            )
                except ValueError as exc:
                    bundle_diagnostics.append(
                        ActionCvDiagnostic(
                            code="coordinate_transform_failed",
                            message=str(exc),
                            severity="error",
                            action_id=event.action_id,
                            event_id=event.event_id,
                        )
                    )

            bundles.append(
                ActionBundle(
                    action_id=event.action_id,
                    event=event,
                    frames=tuple(frame_refs),
                    transforms=transforms,
                    diagnostics=tuple(bundle_diagnostics),
                    source_paths=dict(source_paths),
                )
            )
        return bundles

    @staticmethod
    def _bundle_diagnostics(
        event: ActionEvent,
        frames: list[ActionImageRef],
    ) -> list[ActionCvDiagnostic]:
        diagnostics: list[ActionCvDiagnostic] = []
        if not frames:
            diagnostics.append(
                ActionCvDiagnostic(
                    code="action_frames_missing",
                    message="No frames were recorded for this action.",
                    severity="error",
                    action_id=event.action_id,
                    event_id=event.event_id,
                )
            )
        if event.type.startswith("mouse_") and not event.has_screen_point:
            diagnostics.append(
                ActionCvDiagnostic(
                    code="mouse_action_coordinates_missing",
                    message="Mouse action has no screen coordinates.",
                    severity="warning",
                    action_id=event.action_id,
                    event_id=event.event_id,
                )
            )
        phase_counts: dict[str, int] = {}
        for frame in frames:
            phase_counts[frame.phase] = phase_counts.get(frame.phase, 0) + 1
        duplicates = {
            phase: count for phase, count in phase_counts.items() if count > 1
        }
        if duplicates:
            diagnostics.append(
                ActionCvDiagnostic(
                    code="duplicate_action_phase_frames",
                    message="More than one frame exists for at least one action phase.",
                    severity="info",
                    action_id=event.action_id,
                    event_id=event.event_id,
                    details={"phase_counts": duplicates},
                )
            )
        return diagnostics

    @staticmethod
    def _read_optional_json(path: Path) -> dict[str, Any]:
        if not path.exists():
            return {}
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid JSON in {path}: line {exc.lineno}") from exc
        return payload if isinstance(payload, dict) else {}


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid JSONL in {path}: line {line_number}") from exc
        if isinstance(payload, dict):
            rows.append(payload)
    return rows


def _relative_to_session(path: Path, session_dir: Path) -> str:
    try:
        return path.relative_to(session_dir).as_posix()
    except ValueError:
        return str(path)


def _frame_sort_key(row: dict[str, Any]) -> tuple[int, int, int]:
    phase = str(row.get("phase", ""))
    return (
        int(row.get("time_ms", 0) or 0),
        _PHASE_ORDER.get(phase, 99),
        int(row["frame_index"]) if row.get("frame_index") is not None else -1,
    )


def _first_frame_region(frames: list[ActionImageRef]):
    for frame in frames:
        if frame.region is not None:
            return frame.region
    return None


def _diagnostic_for_action(
    diagnostic: ActionCvDiagnostic,
    action_id: str,
) -> ActionCvDiagnostic:
    if diagnostic.action_id:
        return diagnostic
    return ActionCvDiagnostic(
        code=diagnostic.code,
        message=diagnostic.message,
        severity=diagnostic.severity,
        action_id=action_id,
        event_id=diagnostic.event_id,
        frame_id=diagnostic.frame_id,
        details=dict(diagnostic.details),
    )
