"""One host-side visual check or a stop-only peer. Never imports a desktop or an input backend."""

from __future__ import annotations

from dataclasses import asdict
import json
from time import monotonic
from uuid import uuid4

from runtime.host_capture.protocol import CaptureError
from runtime.portable_values import valid_code
from runtime.program.commands import Decision
from runtime.program.history import RunHistory
from runtime.program.notices import FileMailbox
from runtime.program.session import Observation, ProgramSession

from . import recipe
from .practice_route import open_practice
from .protocol import Refused, require
from .run import activity_event, report_failure, run_step, write_document
from .session import supervising


def recognize(packet):
    require((packet.width, packet.height) == recipe.SIZE and packet.pixel_format == "bgr8",
            "practice.format")

    def marker(position, rgb):
        x, y = position
        for dx in (-10, 0, 10):
            for dy in (-10, 0, 10):
                p = (y + dy) * packet.stride + 3 * (x + dx)
                if any(abs(a - b) > 5 for a, b in zip(packet.pixels[p:p + 3], reversed(rgb))):
                    return False
        return True

    ready = marker(recipe.START, recipe.ORIGIN) and marker(recipe.END, recipe.TARGET)
    done = marker(recipe.START, recipe.EMPTY) and marker(recipe.END, recipe.DONE)
    active = marker(recipe.FOCUS, recipe.ACTIVE)
    inactive = marker(recipe.FOCUS, recipe.INACTIVE)
    return Observation(packet.frame_ref, dict(ready=ready, done=done, active=active, inactive=inactive))


def decide(observation):
    if observation.values["ready"] and observation.values["active"]:
        return Decision("practice.ready", recipe.DRAG, recipe.arguments())
    return Decision("practice.unexpected_markers")


def _activate(observation):
    if observation.values["ready"] and observation.values["inactive"]:
        return Decision("practice.inactive", recipe.ACTIVATE)
    return Decision("practice.activation_unavailable")


def _exercise(link, output, save, result):
    with RunHistory(output / "history.sqlite3", run_id=link.run_id, versions={"recipe": recipe.RELEASE},
                    fields=("ready", "done", "active", "inactive", "start", "end")) as history:
        return _exercise_steps(link, history, save, result)


def _exercise_steps(link, history, save, result):
    program = ProgramSession(run_id=link.run_id, session_id=link.session_id, source=link, recognize=recognize,
                             executor=link.executor, history=history,
                             context=dict(recipe=recipe.RELEASE, grant=link.executor.grant.identity))
    result["events"] = []

    def record(step):
        result["events"].append(activity_event(step))
        result.update(status=step.status, reason=step.reason)
        save()

    def run(decision, postcondition):
        return run_step(program, decision, postcondition, record, verify_for=0)

    if recipe.ACTIVATE in link.executor.grant.operations:
        activated = run(_activate, lambda after: after.values["active"] and after.values["ready"])
        if activated.status != "confirmed":
            return activated
    return run(decide, lambda after: after.values["done"] and after.values["active"])


def _observe(link, output, save, result):
    packet = link.read_next(15)
    require(packet is not None and recognize(packet).values["ready"], "practice.unexpected_markers")
    result.update(status="observing", frame_id=packet.frame_ref.frame_id)
    save()
    end = monotonic() + 90
    while not (output / "STOP").is_file():
        require(monotonic() < end, "practice.stop_timeout")
        if link.executor.wait_stopped(.05):
            require((output / "STOP").is_file(), "practice.disconnected")
    link.request_stop("operator")
    result.update(status="stopped")


def practice(target, output, *, permission):
    """Stop-only is enforced at the node too. Each report belongs to a fresh run."""
    require(permission in recipe.PERMISSIONS, "practice.invalid_permission")
    allow_drag = permission != recipe.STOP_ONLY
    output = output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    run = uuid4().hex
    result = dict(ok=False, run_id=run, mode="practice", permission=permission,
                  status="opening", cleanup_complete=False, revoked=False)

    def save():
        write_document(output / "status.json", result)

    link = final = None
    save()
    try:
        with open_practice(target, run, permission=permission) as link:
            result.update(status="opened", session_id=link.session_id, source_id=link.spec.source_id,
                          generation=link.executor.grant.generation, grant=link.executor.grant.identity,
                          operations=list(link.executor.grant.operations))
            save()
            if allow_drag:
                with supervising(link, (output / "STOP").exists):
                    final = _exercise(link, output, save, result)
            else:
                _observe(link, output, save, result)
        result["ok"] = result["status"] == ("confirmed" if allow_drag else "stopped")
    except Exception as error:
        code = str(error) if isinstance(error, (Refused, CaptureError)) else ""
        result["error"] = code if valid_code(code) else "practice.failure"
        result["error_type"] = type(error).__name__
    finally:
        if link is not None:
            stop_report = link.executor.stop_report
            result.update(cleanup_complete=link.cleanup_complete, revoked=link.executor.revoked,
                          stop_report=asdict(stop_report) if stop_report else None)
        if not result["ok"]:
            sink = FileMailbox(output / "mailbox", "runtime", "observer")
            result["notice"] = asdict(report_failure(sink, run, code=result.get("error"), step=final))
        save()
    print(json.dumps({key: value for key, value in result.items() if key != "events"}), flush=True)
    return 0 if result["ok"] else 2
