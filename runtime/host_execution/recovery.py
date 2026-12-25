"""Translate a closed run into bounded evidence and the next check, never a restart."""

from dataclasses import dataclass
from enum import Enum

from runtime.portable_values import valid_code

from .protocol import DESKTOP_RESOURCE, PROCESS_RESOURCE


class ApplicationIssue(str, Enum):
    """Domain codes stay in each application. These classifications can only restrict recovery."""

    CLIENT_DISCONNECTED = "client_disconnected"
    SERVICE_PAUSE = "service_pause"
    CLIENT_STATE = "client_state"


_CHECK = {
    "source": "check_source",
    "recognition": "check_recognition",
    "control": "check_control",
    "executor": "check_executor",
    "operator": "await_operator",
    "assignment": "check_assignment",
    "client_disconnected": "check_client",
    "service_pause": "check_service_readiness",
    "client_state": "verify_client_state",
    "application": "inspect_history",
}


@dataclass(frozen=True, slots=True)
class Recovery:
    cause: str
    code: str
    checks: tuple[str, ...]
    last_confirmed: dict | None

    def summary(self):
        # The mailbox never needs the application phase, command arguments, process or frame data.
        return dict(cause=self.cause, code=self.code, next=self.checks[0], retry_permitted=False)

    def describe(self):
        return dict(self.summary(), checks=list(self.checks), last_confirmed=self.last_confirmed)


def _classify(code, issues):
    if code.startswith("window.connect."):
        lane = code.split(".", 3)[2]
        return {"commands": "executor", "control": "control", "frames": "source"}.get(lane, "assignment")
    if code.startswith(("capture.execution.", "capture.window.")):
        code = code.removeprefix("capture.")
    if code in ("execution.stopped", "operator_stopped", "window.operator_active"):
        return "operator"
    if code in ("execution.control_unavailable", "execution.disconnected", "execution.lease_expired",
                "execution.shutdown_unconfirmed", "window.cleanup_unconfirmed"):
        return "control"
    if code in ("execution.source_failed", "no_frame", "invalid_frame", "window.invalid_pixels",
                "window.wrong_frame") or code.startswith(("source_", "capture.", "frame_")):
        return "source"
    if code.startswith("recognition.") or code in ("recognition_error", "observation_mismatch"):
        return "recognition"
    if code.startswith(("execution.", "target_")) or code == "settlement_unconfirmed":
        return "executor"
    if code.startswith(("window.", "placement.")):
        return "assignment"
    if code.startswith(("process.", "session.", "resume.")):
        return "client_state"
    issue = issues.get(code) if issues else None
    return issue.value if isinstance(issue, ApplicationIssue) else "application"


def _command(state, stop, owner, reason):
    last = next((e for e in reversed(state["events"]) if e["command_id"]), None)
    command = last["command_id"] if last else None
    if not owner:
        return command, None
    # A transport/process failure can occur between reservation and publishing the step.
    reported = stop.get("command_id")
    settled = {"confirmed", "rejected"}
    if reported and reported != command and not any(
            e["command_id"] == reported and e["status"] in settled for e in state["events"]):
        if last and last["status"] not in settled:
            return command, dict(**owner, action="pending")
        command, last = reported, None
    if command and (not last or last["status"] not in settled or stop.get("release") == "unknown"):
        if not state.get("grant"):
            return command, dict(**owner, action="pending")
        return command, dict(**owner, action="inspect", grant=state["grant"], command_id=command)
    # A process change and desktop input share an interlock, but have different journals.
    review_resources = {"execution.reconciliation_required": owner["resource"],
                        "execution.process_reconciliation_required": PROCESS_RESOURCE,
                        "execution.input_reconciliation_required": DESKTOP_RESOURCE}
    resource = review_resources.get(reason.removeprefix("capture.")) if isinstance(reason, str) else None
    if resource:
        return command, dict(owner, resource=resource, action="pending")
    return command, None


def assess(state, reason, *, owner, issues=None):
    """Use only the parsed owner report and the host's ordered step records, never exception text."""
    stop = state.get("stop_report") or {}
    command, review = _command(state, stop, owner, reason)
    signal = stop.get("reason")
    code = reason if valid_code(reason) else "application.failed"
    last = state["events"][-1] if state["events"] else {}
    # A recorded read failure survives a second failure during teardown.
    # Explicit STOP, a device interlock and an unresolved effect still take precedence.
    read_failed = (not review and last.get("status") == "blocked" and not last.get("command_id")
                   and last.get("reason") in ("capture.deadline", "capture.disconnected", "no_frame")
                   and signal in (None, "execution.finished", "execution.disconnected"))
    # An owner interlock or channel loss can surface to a reader only as 'no_frame'.
    if read_failed and code != "execution.stopped":
        code = last["reason"]
    elif valid_code(signal) and signal not in ("execution.finished", "execution.uncertain", "execution.disconnected"):
        code = signal
    elif valid_code(state.get("link_failure")):
        code = state["link_failure"]
    elif signal in ("execution.disconnected", "execution.uncertain"):
        code = signal
    elif (code != "execution.stopped" and state["events"]
          and state["events"][-1]["status"] in ("unknown", "accepted")):
        code = "execution.uncertain"
    cause = _classify(code, issues)
    checks = []
    if "revoked" in state and (not state["revoked"] or not state["cleanup_complete"]
                               or stop.get("cancellation") != "returned" or stop.get("release") == "unknown"):
        checks.append("verify_owner_stop")
    if review:
        checks.append("review_command")
    if reason == "execution.stopped" and cause != "operator":
        checks.append("await_operator")
    if read_failed and cause == "source" and (state.get("link_failure") or signal == "execution.disconnected"):
        checks.append("check_control")
    checks.append(_CHECK[cause])
    checkpoint = next(({k: e[k] for k in ("run_id", "session_id", "step_id", "phase", "command_id",
                                           "operation", "frame_id", "sequence", "captured_at_ns")}
                       for e in reversed(state["events"])
                       if e["status"] == "confirmed" and e["command_id"] and e["frame_id"]), None)
    if not checkpoint:
        for event in reversed(state["events"]):
            if event["status"] == "confirmed" and event.get("process"):
                checkpoint = {k: event[k] for k in ("run_id", "session_id", "step_id",
                                                   "command_id", "operation", "process")}
                break
    return command, review, Recovery(cause, code, tuple(checks), checkpoint)
