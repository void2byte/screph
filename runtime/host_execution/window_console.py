"""Open one local assignment. A caller supplies only the owner-issued reference."""

from pathlib import Path
import re

from runtime.host_capture.protocol import CaptureError, token
from screph_input.input_warning import InputWarning

from . import bridge
from .ledger import journal_directory
from .protocol import Refused, require
from .window_identity import inspect_surface


def _warning(a):
    try:
        return InputWarning(a.get("input_warning_timer"), a.get("input_warning_ms")).options()
    except (TypeError, ValueError):
        raise Refused("window.invalid_input_warning") from None


def _assignment(a):
    presentation = {"presentation_run"} if "presentation_run" in a else set()
    require(set(a) == {"run", "release", "driver", "node", "encoding", *bridge.LANES, *_warning(a), *presentation}
            and a["encoding"] in ("raw", "zstd") and a["driver"] in ("hardware", "warp") and bridge.identifiers(a)
            and isinstance(a["release"], str) and re.fullmatch(
                r"(?:(?:window|observe|verify)\.4|(?:manual|launcher|prepare|exit)\.1|session\.2|"
                r"resource\.1\.(?:observe|input|focus)|resume\.(?:window|observe)\.2)\.[0-9a-f]{64}",
                a["release"]),
            "window.assignment")
    if presentation:
        require(token(a["presentation_run"]) and a["release"].startswith(("resource.1.input.", "resource.1.focus.")),
                "window.invalid_presentation_run")
    return bridge.validate_routes(a)


def _review(fields, *, resolve):
    """No worker or desktop. The same owner and the still-assigned plan must match exactly."""
    from .attempt_owner import OwnerAttempt
    from .verification_node import approved_plan
    from .window_plan import ResumedWindow, WindowPlan

    fields = dict(fields)
    closure_only = fields.pop("closure_only", False)
    require(set(fields) == {"run", "node", "release"} and bridge.identifiers(fields)
            and isinstance(fields["release"], str)
            and fields["release"].startswith(("resume.", "window.4.", "observe.4.", "manual.1.")), "window.assignment")
    journal = journal_directory()
    plan, _ = approved_plan(Path(__file__).resolve().parents[2], journal, fields["release"])
    require(plan.node == fields["node"] and (isinstance(plan, ResumedWindow)
            or (resolve and type(plan) is WindowPlan and not plan.verification)), "window.plan_changed")
    return OwnerAttempt(journal, plan, fields["run"]).inspect(resolve=resolve, closure_only=closure_only)


def _start(stack, assignment, *, opening_deadline=None):
    if assignment["release"].startswith("resource."):
        from .window_resource_node import serve
        return serve(stack, assignment, _warning(assignment), opening_deadline)

    from . import session_node
    from .attempt_owner import OwnerAttempt
    from .session_plan import PreparationWindow
    from .verification_node import approved_plan, consume
    from .window_plan import ExitWindow, LauncherWindow, ResumedWindow

    journal = journal_directory()
    release = assignment["release"]
    qualifying = release.startswith("session.")
    if qualifying:
        plan, hwnd = session_node.approved(journal, release)
    elif release.startswith("exit."):
        from . import exit_node
        plan, hwnd = exit_node.approved(journal, release)
    elif release.startswith("launcher."):
        from . import launcher_node
        plan, hwnd = launcher_node.approved(journal, release)
    elif release.startswith("prepare."):
        from . import preparation_node
        plan, hwnd = preparation_node.approved(journal, release)
    else:
        plan, hwnd = approved_plan(Path(__file__).resolve().parents[2], journal, release)
    require(plan.node == assignment["node"], "window.plan_changed")
    options = _warning(assignment)
    require(not options or (plan.operations and not plan.conditions), "window.input_required")

    def prepare(owner):
        from runtime.host_capture.window import WindowSource
        from .window_device import SessionWindowDevice, WindowDevice, WindowFocusDevice

        limit = witness = None
        if qualifying:
            session_node.consume(owner, journal, plan, hwnd, assignment["run"])
            limit = plan.max_frames
        elif isinstance(plan, ExitWindow):
            witness = exit_node.selected(journal, plan, hwnd)
        elif isinstance(plan, LauncherWindow):
            witness = launcher_node.selected(journal, plan, hwnd)
        elif isinstance(plan, PreparationWindow):
            witness = preparation_node.selected(owner, journal, plan, hwnd)
            if not plan.operations:
                limit = 1
        elif isinstance(plan, ResumedWindow):
            witness = session_node.resumed_surface(journal, plan)
        elif plan.verification:
            consume(owner, journal, plan, hwnd, assignment["run"])
            limit = 1
        source = WindowSource(plan.pid, hwnd=witness.hwnd if witness else hwnd, read_limit=limit)

        def bind(window):
            adapter = WindowFocusDevice if plan.conditions else WindowDevice
            if qualifying:
                adapter = SessionWindowDevice
            elif not plan.verification:
                surface = inspect_surface(window.reference.native_id, plan.pid)
                require(surface.title == window.title, "window.target_changed")
                if witness:
                    require(surface == witness, "window.target_changed")
                else:
                    session_node.remember_start(journal, assignment["run"], plan, surface)
            device = adapter(window, plan, **options)

            def check_frame():
                try:
                    device.check_frame()
                    if isinstance(plan, PreparationWindow):
                        preparation_node.check_frame(plan, witness, delivered=device.preparation_delivered)
                    elif witness:
                        require(inspect_surface(witness.hwnd, plan.pid) == witness, "window.target_changed")
                except Refused as error:
                    raise CaptureError("capture." + error.code) from error

            source.check_frame = check_frame
            return device

        return source, bind

    attempt = None
    if not qualifying and not plan.verification:
        if isinstance(plan, ExitWindow):
            admission = exit_node.ExitAdmission
        elif isinstance(plan, LauncherWindow):
            admission = launcher_node.LauncherAdmission
        elif isinstance(plan, PreparationWindow):
            admission = preparation_node.PreparationAdmission
        else:
            admission = OwnerAttempt
        attempt = admission(journal, plan, assignment["run"])
    return bridge.serve(stack, assignment, prepare, resource=plan.resource, slot=plan.slot, admission=attempt,
                        instance_id=plan.instance_id, release=plan.release,
                        encoding=assignment["encoding"], opening_deadline=opening_deadline)


def _query(op, fields, *, pairing=None):
    if op == "window.find":
        from .window_catalog import discover
        return discover(journal_directory(), fields, pairing=pairing)
    from .window_resource_node import input_state, receipt
    if op == "window.input_state":
        return input_state(journal_directory(), fields, pairing=pairing)
    require(op == "window.receipt")
    return receipt(journal_directory(), fields, pairing=pairing)


if __name__ == "__main__":
    bridge.main("window", _assignment, _start, review=_review, window_query=_query)
