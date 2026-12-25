"""Read a failed host attempt next to the exclusive owner's answer, without dispatching anything."""

from __future__ import annotations

from dataclasses import asdict
import json
from pathlib import Path
import sqlite3

from runtime.program.checkpoints import Checkpoint, attempt_digest
from runtime.program.history import HistoryError, HistoryView

from .attempts import INPUT_PAUSES, REVIEWABLE_TERMINATIONS, check_result
from .protocol import Refused, digest, require
from .window_plan import plan_admission

# Neither a new set of arguments nor a failure reported by a domain guard can reopen an old lease.
_COMMUNICATION = frozenset({
    "execution.resource_busy", "execution.disconnected", "execution.control_unavailable",
    "execution.commands_unavailable", "execution.frames_unavailable", "execution.lease_expired",
    "execution.shutdown_unconfirmed", "execution.uncertain", "window.cleanup_unconfirmed",
    "settlement_unconfirmed", "no_frame", "source_unavailable", "source_error", "capture.disconnected",
    "capture.zenoh_start", "capture.zenoh_open", "capture.unassigned", "capture.deadline",
    "capture.console_deadline", "capture.transport_cleanup_incomplete", "execution.timeout",
    "capture.stopped", "capture.execution.resource_busy", "capture.unavailable",
})


def input_pause(state, code):
    """Recognize only a tracked input attempt, never a focus request or an application veto."""
    if not state.get("backend") or not state.get("attempt_ref"):
        return False
    if state.get("attempt_state") == "reserved":
        # The offer may still be in flight. Only the owner can fence it during explicit review.
        return (not state.get("grant") and not state.get("session_id") and not state["events"]
                and code == "capture.window.operator_active")
    report = state.get("stop_report") or {}
    return (state.get("attempt_state") == "started" and code in INPUT_PAUSES and report.get("reason") == code
            and bool(state.get("grant")) and report.get("grant") == state["grant"])


def reviewable(state):
    if state.get("status") == "stopped" or state.get("verification_request"):
        return False
    if (state.get("recovery") or {}).get("cause") == "operator":
        return input_pause(state, state.get("reason"))
    if state.get("reason") == "window.receipt_unwritten":
        return bool(state.get("revoked") and state.get("cleanup_complete")
                    and (state.get("progress") or {}).get("next") is None)
    if state.get("reason") in _COMMUNICATION:
        return True
    events = state["events"]
    if state.get("grant") and events and events[-1]["status"] == "rejected":
        # The owner's matching journal still proves absence of dispatch.
        return events[-1]["reason"] == state["reason"]
    # Before any binding, the owner must still fence an offer even if the worker failed
    # to start or the installed plan was stale. Never relax a started grant.
    return (state.get("reason") in ("window.plan_changed", "capture.window.plan_changed", "capture.console_task",
                                    "capture.console_child_exited", "capture.console_identity", "capture.console_elevated",
                                    "capture.window.package_unavailable", "capture.window.device_unavailable",
                                    "capture.execution.release_guard_deadline", "capture.execution.open_deadline",
                                    "capture.execution.release_guard_unavailable")
            and not state.get("grant") and not state.get("session_id") and not state["events"])


def _check_host(directory, entry, contract, carried):
    attempt = entry.admission
    run = attempt.run
    path = directory / "status.json"
    require(path.resolve() == path and (directory / "STOP").resolve() == directory / "STOP"
            and not (directory / "STOP").exists(), "execution.stopped")
    state = json.loads(path.read_bytes())
    resume = asdict(attempt.resume) if attempt.resume else None
    require(state["run_id"] == run and state.get("resume") == resume
            and state["release"] == attempt.release and state.get("admission") == (attempt.number if resume else None)
            and state["progress"]["contract"] == contract
            and digest(state["progress"]["carried"]) == digest([asdict(point) for point in carried])
            and state.get("attempt_ref", attempt.reference) == attempt.reference
            and (state.get("grant") == entry.grant or (not state.get("session_id") and not state.get("grant"))), "resume.attempt_changed")
    require(not state["ok"] and not state.get("verification_request") and not entry.consumed,
            "resume.already_claimed")
    signal = (state.get("stop_report") or {}).get("reason")
    require(state["status"] != "stopped" and (signal is None or signal in REVIEWABLE_TERMINATIONS)
            and (signal not in INPUT_PAUSES or input_pause(state, signal)), "resume.owner_stopped")
    if state["terminal"] or state.get("recovery"):
        require(reviewable(state), "resume.review_denied")
    return state


def preflight_review(root, entry, plan, contract, carried, ancestors):
    """Reject local vetoes before asking the owner to fence a possibly undelivered offer."""
    try:
        root = Path(root).absolute()
        require(not any((root / run / "STOP").exists() for run in ancestors), "execution.stopped")
        require(entry.admission == plan_admission(plan, entry.admission.run), "resume.changed_assignment")
        return _check_host(root / entry.admission.run, entry, contract, carried)
    except (AttributeError, KeyError, TypeError, ValueError, OSError):
        raise Refused("resume.invalid_history") from None


def _account(entry, result, units, carried):
    """Only acknowledged checkpoints and effects attributable to the closed grant can advance."""
    points = [Checkpoint(**row) for row in entry.points]
    pending = units[len(carried):]
    require(tuple(p.unit for p in points) == pending[:len(points)] and
            all(p.run_id == entry.admission.run for p in points), "resume.invalid_progress")
    expected = [p for p in points if p.command_id]
    for row in result["commands"]:
        if row["outcome"] == "no_effect":
            require(row["operation"] in pending[len(points):], "resume.command_changed")
            continue
        if expected:
            point = expected.pop(0)
            require((point.unit, point.step_id, point.command_id, point.frame_id)
                    == (row["operation"], row["step"], row["id"], row["frame"]), "resume.command_changed")
        else:
            # The owner confirmed the change but the host died before writing finish_unit.
            require(len(points) < len(pending) and row["operation"] == pending[len(points)],
                    "resume.command_changed")
            points.append(Checkpoint(row["operation"], entry.admission.run, row["step"], row["frame"],
                                     row["id"], "resume.reconciled"))
    require(not expected, "resume.command_changed")
    return tuple(points)


def verified_attempt(root, entry, result, instance_id, contract, units, carried):
    """Validate again on plan preparation and before opening. Preserve the interrupted run as evidence."""
    try:
        check_result(entry.admission, result)
        directory = Path(root).absolute() / entry.admission.run
        state = _check_host(directory, entry, contract, carried)
        signal = (state.get("stop_report") or {}).get("reason")
        if signal in INPUT_PAUSES:
            require(result["reason"] == signal, "resume.owner_stopped")
        path = directory / "history.sqlite3"
        proof = None
        dynamic = state["progress"].get("kind") == "milestones"
        if dynamic:
            from .milestone_evidence import checked_attempt

            points, checkpoints = checked_attempt(entry, result, state, units, carried)
        else:
            points = _account(entry, result, units, carried)
            checkpoints = [Checkpoint(**row) for row in entry.points]
        if result["status"] == "refused" or not state.get("session_id"):
            require(not (entry.points or result["commands"] or state.get("session_id")
                         or state["events"]), "resume.invalid_refusal")
        else:
            require(entry.grant == result["grant"] and state["bound_source"]["instance_id"] == instance_id
                    and path.resolve() == path, "resume.grant_changed")
            if path.exists():
                context = dict(contract=contract, continuation=state.get("resume"), instance_id=instance_id,
                               release=entry.admission.release, placement=state["placement"])
                proof = attempt_digest(HistoryView(path, run_id=entry.admission.run), session_id=state["session_id"],
                                       context=context, checkpoints=checkpoints,
                                       commands=result["commands"], strict_intents=dynamic)
            else:
                require(not entry.points and not state["events"] and not result["commands"], "resume.invalid_history")
        reference = digest(dict(attempt=entry.admission.reference, history=proof, points=[asdict(p) for p in points]))
        require(entry.history is None or entry.history == reference, "resume.history_changed")
        return points, reference
    except (AttributeError, IndexError, KeyError, TypeError, ValueError, OSError, sqlite3.Error, HistoryError):
        raise Refused("resume.invalid_history") from None
