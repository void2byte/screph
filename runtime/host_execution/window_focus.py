"""One application-side request to focus an already assigned window. No local desktop access."""

from runtime.program.frames import FrameView
from runtime.program.commands import Decision
from runtime.program.history import RunHistory
from runtime.program.session import Observation, ObservationRefused

from .protocol import Refused, require
from .window_plan import FOCUS, WindowOperation


def focus_window(run, *, revision, versions, check_frame):
    """Check the application guard on each frame and verify the OS result through its owner."""
    require(callable(check_frame), "window.guard_required")
    with RunHistory(run.directory / "history.sqlite3", run_id=run.run_id, versions=versions,
                    fields=("foreground", "element", "transfer")) as history:
        return _focus(run, revision, check_frame, history)


def _focus(run, revision, check_frame, history):
    def recognize(packet):
        view = FrameView(packet)
        if check_frame(view) is False:
            raise ObservationRefused("window.guard_refused")
        return Observation(view.frame_ref, dict(foreground=run.condition(FOCUS, view)))

    def decide(observation):
        if observation.values["foreground"]:
            return Decision("already_active")
        return commands.focus(reason="foreground_required")

    program, commands = run.bind_program(
        revision=revision, operations=(WindowOperation.focus(run.placement.source),), recognize=recognize,
        history=history, context=dict(cycle=FOCUS, recognize="window.foreground", decision=FOCUS))
    boundary = None

    def record(step):
        nonlocal boundary
        if step.status == "completed":
            boundary = step.evidence.boundary_ns
        run.record("verify" if boundary is not None and step.status != "completed" else "focus", step)

    step = run.run_unit(FOCUS, program, decide, lambda observation: observation.values["foreground"], record,
                        max_verifications=3)
    already = step.status == "skipped" and step.reason == "already_active"
    if not already and step.status != "confirmed":
        raise Refused(step.reason if step.status != "unknown" else "window.focus_unknown")
    run.finish_unit(FOCUS)
    return dict(status="already_active" if already else "confirmed", foreground=True, operation=FOCUS,
                changed=not already, command_id=step.command_id or None, frame_id=step.frame.frame_id,
                boundary_ns=boundary, retry_permitted=False)
