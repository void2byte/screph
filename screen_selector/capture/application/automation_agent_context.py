"""Capture-owned validation/projection of an explicitly selected agent export."""
from __future__ import annotations

from datetime import datetime
from uuid import UUID

from .automation_context_exporter import WINDOWS_UI_GUIDANCE


def project_agent_context(recording: dict, manifest: dict, context: dict) -> dict:
    """Validate the export gate and session identity; never consult raw events."""
    if recording.get("schema_version") != 1 or recording.get("mode") != "action_sequence":
        raise ValueError("Choose a completed action-sequence recording")
    if manifest.get("schema_version") != 1 or context.get("schema_version") != 1:
        raise ValueError("Unsupported automation context version")
    mode = manifest.get("agent_export_mode")
    if mode != "unfiltered":
        raise ValueError("Agent export is disabled for this recording")
    if (manifest.get("agent_context_exported") is not True
            or context.get("agent_export_mode") != mode):
        raise ValueError("Recording agent export policy is inconsistent")
    export_id = manifest.get("export_id")
    if not isinstance(export_id, str) or str(UUID(export_id)) != export_id:
        raise ValueError("Recording export identity is missing; export the recording again")
    session = {
        "started_at": recording.get("session_started_at"),
        "ended_at": recording.get("session_ended_at"),
    }
    try:
        started, ended = (datetime.fromisoformat(session[key])
                          for key in ("started_at", "ended_at"))
        valid_session = started.tzinfo is not None and ended.tzinfo is not None and ended >= started
    except (ValueError, TypeError):
        valid_session = False
    if (not valid_session or manifest.get("recording_session") != session
            or context.get("recording_session") != session
            or context.get("export_id") != export_id):
        raise ValueError("Recording context belongs to another export or session")
    steps = context.get("steps")
    if not isinstance(steps, list) or not steps or not all(isinstance(step, dict) for step in steps):
        raise ValueError("Recording contains no valid action steps")
    step_ids = set()
    for step in steps:
        step_id = step.get("step_id")
        if not isinstance(step_id, str) or not step_id.strip() or step_id in step_ids:
            raise ValueError("Recording steps require unique identities")
        step_ids.add(step_id)
        event = step.get("event")
        event_ids = step.get("source_event_ids")
        if (not isinstance(event, dict) or not isinstance(event_ids, list) or not event_ids
                or not all(isinstance(item, str) and item.strip() for item in event_ids)):
            raise ValueError("Recording action has no source event identity")
        uia = event.get("uia")
        if uia is not None and (not isinstance(uia, dict)
                               or uia.get("source_event_id") not in event_ids):
            raise ValueError("Windows UI observation does not match the recorded action")
    return {
        "schema": "screph.recording-code-context.v1",
        "export_id": export_id,
        "recording_session": session,
        "agent_export_mode": mode,
        "ai_trust_level": "hypothesis",
        "windows_ui_guidance": WINDOWS_UI_GUIDANCE,
        "frames_included": False,
        "steps": steps,
    }
