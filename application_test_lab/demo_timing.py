"""Console timing events for diagnosing demonstration playback."""

import json
from math import isfinite
from time import monotonic

from PySide6.QtCore import QObject
from shiboken6 import isValid


def emit_timing(execution, event, **details):
    origin = getattr(execution, "_demo_timing_origin", None)
    if origin is None:
        origin = monotonic()
        execution._demo_timing_origin = origin
    recording = getattr(execution, "recording", None) or getattr(execution, "annotation_recording", None)
    voice = getattr(execution, "demo_narration", None)
    cursor = getattr(execution, "cursor", None)
    # Diagnostics must not mask a lifecycle failure or prevent cleanup when
    # an owned window has already destroyed its presentation children.
    if isinstance(cursor, QObject) and not isValid(cursor):
        cursor = None
    cursor_position = getattr(cursor, "position", None)
    clock = getattr(execution, "clock", None)
    payload = {
        "event": event,
        "scenario": getattr(execution, "scenario_id", ""),
        "step": getattr(recording, "_trace_step", None),
        "wall_s": round(monotonic() - origin, 3),
        "active_s": round(clock.elapsed(), 3) if clock is not None else None,
        "audio_busy": bool(voice.busy) if voice is not None else False,
        "cursor_xy": [round(cursor_position.x()), round(cursor_position.y())]
                     if cursor_position is not None else None,
        "cursor_available": cursor is not None,
        "cursor_moving": bool(cursor is not None and
                              (getattr(cursor, "tracing", False) or
                               (getattr(getattr(cursor, "timer", None), "isActive", lambda: False)() and
                                getattr(cursor, "clock", None) is not None and
                                cursor.clock.elapsed() < getattr(cursor, "duration", 0)))),
        "hints_visible": bool(getattr(execution, "parameters", {}).get("show_hints", False)),
        **details,
    }
    print("[demo-timing] " + json.dumps(payload, ensure_ascii=True), flush=True)
    presentation_event = getattr(execution, "presentation_event", None)
    if presentation_event is not None:
        presentation_event.emit(payload)
    observation = getattr(recording, "observation", None)
    if observation is not None:
        observation.on_event(event, details)


def traced_predicate(execution, predicate, reason, *, timeout_s=None, expected_duration_s=None):
    timeout_s = timeout_s if timeout_s is not None and isfinite(timeout_s) else None
    started = monotonic()
    clock = getattr(execution, "clock", None)
    active_started = clock.elapsed() if clock is not None else started
    pending_reported = False
    timeout_reported = False
    completion_reported = False
    wait_id = getattr(execution, '_demo_wait_sequence', 0) + 1
    execution._demo_wait_sequence = wait_id

    def check():
        nonlocal pending_reported, timeout_reported, completion_reported
        try:
            completed = predicate()
        except Exception as error:
            emit_timing(execution, "wait_failed", wait_id=wait_id, reason=reason, error=str(error))
            raise
        elapsed = monotonic() - started
        active_elapsed = (clock.elapsed() if clock is not None else monotonic()) - active_started
        from .ui.demo_wait_status import update_wait_status
        update_wait_status(execution, wait_id, reason, active_elapsed, completed=completed,
                           timed_hold=expected_duration_s is not None)
        if completed and not completion_reported:
            completion_reported = True
            tolerance = max(0.15, expected_duration_s * 0.05) if expected_duration_s is not None else None
            emit_timing(execution, "wait_end", wait_id=wait_id, reason=reason, duration_s=round(elapsed, 3),
                        active_duration_s=round(active_elapsed, 3), expected_duration_s=expected_duration_s,
                        duration_tolerance_s=tolerance,
                        duration_matches=(abs(active_elapsed - expected_duration_s) <= tolerance
                                          if expected_duration_s is not None else None),
                        expected_timeout_s=timeout_s,
                        within_deadline=active_elapsed <= timeout_s if timeout_s is not None else None)
        elif not completed and elapsed >= 2 and not pending_reported:
            pending_reported = True
            emit_timing(execution, "wait_pending", wait_id=wait_id, reason=reason, duration_s=round(elapsed, 3),
                        expected_duration_s=expected_duration_s, expected_timeout_s=timeout_s)
        if not completed and timeout_s is not None and active_elapsed > timeout_s and not timeout_reported:
            timeout_reported = True
            emit_timing(execution, "wait_timeout", wait_id=wait_id, reason=reason, duration_s=round(elapsed, 3),
                        active_duration_s=round(active_elapsed, 3), expected_timeout_s=timeout_s)
        return completed

    return check
