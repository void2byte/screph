"""Legacy automation_context import boundary for Action CV inputs."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..domain.models import ActionCvDiagnostic


@dataclass(frozen=True)
class LegacyAutomationInputs:
    automation_manifest: dict[str, Any]
    automation_manifest_path: Path | None
    events_path: Path | None
    frame_index_path: Path | None
    task_trace_path: Path | None

    @property
    def has_manifest(self) -> bool:
        return bool(self.automation_manifest and self.automation_manifest_path)


def resolve_legacy_automation_inputs(
    session_dir: Path | str,
) -> LegacyAutomationInputs:
    session_path = Path(session_dir)
    automation_root = session_path / "automation_context"
    automation_manifest_path = automation_root / "manifest.json"
    automation_manifest = _read_optional_json(automation_manifest_path)
    manifest_path = automation_manifest_path if automation_manifest else None
    return LegacyAutomationInputs(
        automation_manifest=automation_manifest,
        automation_manifest_path=manifest_path,
        events_path=_events_path(session_path, automation_manifest),
        frame_index_path=_frame_index_path(session_path, automation_manifest),
        task_trace_path=_task_trace_path(session_path, automation_manifest),
    )


def reconstruct_events_from_task_trace(
    path: Path,
) -> tuple[list[dict[str, Any]], ActionCvDiagnostic | None]:
    payload = _read_optional_json(path)
    rows: list[dict[str, Any]] = []
    for index, step in enumerate(payload.get("steps", []) if payload else []):
        if not isinstance(step, dict):
            continue
        event = dict(step.get("event", {}) or {})
        source_event_ids = step.get("source_event_ids", [])
        time_range_ms = step.get("time_range_ms", [0, 0])
        time_ms = time_range_ms[0] if time_range_ms else 0
        event.setdefault("event_id", source_event_ids[0] if source_event_ids else "")
        event.setdefault("action_id", step.get("action_id") or f"act_{index + 1:06d}")
        event.setdefault("time_ms", int(time_ms or 0))
        event.setdefault("time_seconds", float(int(time_ms or 0)) / 1000.0)
        event.setdefault("type", event.get("kind") or step.get("kind") or "unknown")
        rows.append(event)
    if not rows:
        return rows, None
    return rows, ActionCvDiagnostic(
        code="action_events_reconstructed_from_task_trace",
        message=(
            "Raw action events were not found; events were reconstructed "
            "from automation_context task_trace."
        ),
        severity="info",
    )


def _events_path(
    session_dir: Path,
    automation_manifest: dict[str, Any],
) -> Path | None:
    automation_root = session_dir / "automation_context"
    artifact = _manifest_artifact(automation_manifest, "raw_events")
    if artifact:
        path = automation_root / artifact
        if path.exists():
            return path
    raw_path = automation_root / "raw" / "events_000001.jsonl"
    return raw_path if raw_path.exists() else None


def _frame_index_path(
    session_dir: Path,
    automation_manifest: dict[str, Any],
) -> Path | None:
    automation_root = session_dir / "automation_context"
    artifact = _manifest_artifact(automation_manifest, "frame_index")
    if artifact:
        path = automation_root / artifact
        if path.exists():
            return path
    frame_index = automation_root / "frames" / "frame_index.jsonl"
    return frame_index if frame_index.exists() else None


def _task_trace_path(
    session_dir: Path,
    automation_manifest: dict[str, Any],
) -> Path | None:
    automation_root = session_dir / "automation_context"
    artifact = _manifest_artifact(automation_manifest, "task_trace")
    if artifact:
        path = automation_root / artifact
        if path.exists():
            return path
    task_trace = automation_root / "derived" / "task_trace.json"
    return task_trace if task_trace.exists() else None


def _manifest_artifact(manifest: dict[str, Any], key: str) -> str:
    artifacts = manifest.get("artifacts", {}) if isinstance(manifest, dict) else {}
    if not isinstance(artifacts, dict):
        return ""
    return str(artifacts.get(key, "") or "")


def _read_optional_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON in {path}: line {exc.lineno}") from exc
    return payload if isinstance(payload, dict) else {}
