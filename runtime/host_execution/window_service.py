"""Three independent, paired Windows lanes. No device is opened when the owner logs in."""

from __future__ import annotations

import argparse
from contextlib import ExitStack, closing, contextmanager
from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path
from threading import Event

from runtime.transport import zenoh_link as link
from runtime.host_capture.protocol import CaptureError

from .assigned_channel import AssignedChannel, opening_reason
from .protocol import DESKTOP_RESOURCE, LIMIT, PROCESS_RESOURCE, Refused, invoke, require, respond
from .window_access import Binding, KIT, LANES, WindowAccess, pair, prepare


REOPEN_TRIES = 60


class WindowConnectError(Refused):
    """Local establishment failure before prepare. Never inferred from a remote refusal code."""

    def __init__(self, lane, reason):
        require(lane in LANES, "window.invalid_lane")
        self.lane = lane
        self.reason = reason if reason in ("bind_deadline", "bind_disconnected") else opening_reason(reason)
        super().__init__(f"window.connect.{lane}.{self.reason}")


def connect(access, lane, *, purpose="run", response_limit=LIMIT, address=None):
    require(not access.owner, "window.wrong_peer")
    with ExitStack() as opening:
        try:
            channel = AssignedChannel(access.lane(lane, address), response_limit=response_limit)
        except CaptureError as error:
            raise WindowConnectError(lane, error.code.removeprefix("capture.")) from None
        opening.callback(channel.close)
        try:
            answer = invoke(channel, "window.bind", lane=lane, pairing=access.pairing, purpose=purpose)
        except CaptureError as error:
            reason = "bind_deadline" if error.code == "capture.deadline" else "bind_disconnected"
            raise WindowConnectError(lane, reason) from None
        expected = dict(node=access.binding.node, kit=KIT, lane=lane, purpose=purpose)
        if lane == "frames" and purpose == "run":
            # Negotiate presentation on this connection, before any prepare. An
            # installed kit may still be serving an earlier run during rollout.
            if answer == dict(expected, optional=["presentation_run"]):
                expected["optional"] = ["presentation_run"]
            channel.prepare_fields = tuple(expected.get("optional", ()))
        require(answer == expected, "window.wrong_peer")
        opening.pop_all()
        return channel


class ResidentWindowPresentation:
    """The interactive owner shows the input presentation only while a window lease is open.

    STOP of a program survives between its leases; the native overlay does not, so it never
    outlives a finished or broken connection."""

    def __init__(self):
        self._presentation = None
        self._run = None
        self._stopped = None

    def _close_presentation(self):
        if self._presentation is not None:
            presentation, self._presentation = self._presentation, None
            presentation.__exit__(None, None, None)

    def close(self):
        self._close_presentation()
        self._run = None

    @contextmanager
    def worker(self, assignment):
        from .ledger import journal_directory
        from .window_resource_node import mount
        from screph_input.safety_presentation import SupervisedInputPresentation
        from screph_process.messages import translate

        run = assignment.get("presentation_run")
        if run is None:
            # A different kind of execution has its own existing native owner.
            self.close()
            yield None
            return
        try:
            mounted = mount(journal_directory(), node=assignment["node"], pairing=assignment["owner_pairing"],
                            release=assignment["release"])
            require(mounted.endpoint.access in ("input", "focus"), "window.input_required")
            resumed = self._run == run
            self._close_presentation()
            if not resumed:
                self._stopped = Event()
                self._run = run
            require(not self._stopped.is_set(), "execution.stopped")
            host = SupervisedInputPresentation(stop=self._stopped.set, label=translate("InputEmergencySafety", "Screph · подготовка ввода"))
            require(host.bind_window(mounted.surface.hwnd, mounted.pid), "window.target_changed")
            self._presentation = host.__enter__()
            if mounted.endpoint.access == "focus":
                label = translate("InputEmergencySafety", "Screph · восстанавливаю фокус приложения")
            elif resumed:
                label = translate("InputEmergencySafety", "Screph · восстановление связи")
            else:
                label = translate("InputEmergencySafety", "Screph · подготовка ввода")
            self._presentation.set_phase(label)
        except Refused as error:
            raise CaptureError("capture." + error.code) from None
        except (RuntimeError, OSError):
            raise CaptureError("capture.window.input_admission_failed") from None
        try:
            with self._presentation.child_environment() as environment:
                yield environment
        finally:
            self._close_presentation()


def _session(stack, access, lane, *, contact, presentation=None):
    """The first envelope selects one protocol for this connection, never a path or a command."""
    from . import bridge, window_console

    b = access.binding
    exchange = None

    def validate(assignment):
        a = window_console._assignment(assignment)
        require((a["node"], a["driver"], a["encoding"]) == (b.node, b.driver, "zstd"),
                "window.assignment")
        # This is local evidence from the authenticated lane, never a request field.
        return dict(a, owner_pairing=access.pairing) if a["release"].startswith("resource.") else a

    def review(fields, *, resolve):
        require(fields.get("node") == b.node, "window.assignment")
        return window_console._review(fields, resolve=resolve)

    def window_query(op, fields):
        require(fields.get("node") == b.node, "window.assignment")
        return window_console._query(op, fields, pairing=access.pairing)

    def bind(op, fields):
        nonlocal exchange
        require(op == "window.bind" and set(fields) == {"lane", "pairing", "purpose"}
                and fields["lane"] == lane and fields["pairing"] == access.pairing, "window.wrong_peer")
        purpose = fields["purpose"]
        if purpose == "run":
            exchange = bridge.relay(stack, lane, "window", validate, review, contact=contact,
                                    resident=True, window_query=window_query, presentation=presentation)
        elif purpose in ("review", "process-review") and lane == "control":
            from .ledger import journal_directory
            from .review_node import ReviewService
            resource = PROCESS_RESOURCE if purpose == "process-review" else DESKTOP_RESOURCE
            exchange = ReviewService(journal_directory(), assigned=(b.node, resource)).exchange
        else:
            require(purpose == "health", "window.invalid_purpose")
            exchange = lambda body: respond(body, reject)
        answer = dict(node=b.node, kit=KIT, lane=lane, purpose=purpose)
        if lane == "frames" and purpose == "run" and presentation is not None:
            answer["optional"] = ["presentation_run"]
        return answer

    def reject(op, fields):
        raise Refused("window.already_bound")

    def dispatch(body):
        nonlocal exchange
        if exchange is None:
            # Even a failed first envelope cannot be upgraded in-place.
            exchange = lambda other: respond(other, reject)
            return respond(body, bind)
        return exchange(body)

    return dispatch


def serve_once(access, lane, stopped, *, ready=None, presentation=None):
    """Each peer gets new pipes and tickets. Closing a link revokes its worker, including on failure."""
    from .bridge import WorkerContact

    require(access.owner, "window.wrong_peer")
    with ExitStack() as stack:
        peer = link.Responder(*access.lane(lane), client=access.binding.caller if access.loopback else None,
                              limit=LIMIT, image_sender=lane == "frames")
        stack.callback(peer.close)
        contact = WorkerContact()
        dispatch = _session(stack, access, lane, contact=contact, presentation=presentation)
        if ready is not None:
            ready.set()
        peer.serve(dispatch, stopped, resident=True, active_lease=contact.active)


def check_owner(path):
    access = WindowAccess.load(path, owner=True)
    public = json.loads(path.with_name("public.json").read_bytes())
    require(public.get("owner") is True and public.get("kit") == KIT
            and public.get("binding") == asdict(access.binding)
            and public.get("certificate") == access.identity["certificate_base64"], "window.wrong_peer")
    root = Path(__file__).resolve().parents[2]
    manifest = json.loads((root / "window-node.json").read_bytes())
    require(manifest["schema"] == KIT and "runtime/host_execution/window_service.py" in manifest["files"],
            "window.incompatible_node")
    for name, checksum in manifest["files"].items():
        module = (root / name).resolve(strict=True)
        require(module.is_relative_to(root) and module.is_file() and sha256(module.read_bytes()).hexdigest() == checksum,
                "window.incompatible_node")
    return access


def release_virtual_input():
    """Send an all-up keyboard and mouse report to FakerInput. Never raises.

    A killed service or a close interrupted during native I/O leaves the virtual HID at its
    last report, for example a held left button that blocks every click on the desktop.
    Zero reports never move the pointer and do not touch physical devices.
    """
    import logging
    import sys

    if sys.platform != "win32":
        return False
    try:
        from screph_input.windows_native.faker_input_transport import FakerInputTransport

        transport = FakerInputTransport()
        transport.open()
        transport.close(send_release=True)
        return True
    except Exception as error:
        logging.getLogger(__name__).info("FakerInput release skipped: %s", error)
        return False


def serve(path, lane):
    from runtime.host_capture._interactive import require_console
    from screph_process.platform_support import raise_process_priority
    import os

    raise_process_priority()
    require_console(os.getpid())
    check_owner(path)
    stopped = Event()
    with ExitStack() as owner:
        presentation = ResidentWindowPresentation() if lane == "frames" else None
        if presentation is not None:
            owner.callback(presentation.close)
        if lane == "commands":
            release_virtual_input()
            owner.callback(release_virtual_input)
        served, failures = False, 0
        while not stopped.is_set():
            # Re-read the owner file and expiry before listening for each *new* caller.
            try:
                serve_once(WindowAccess.load(path, owner=True), lane, stopped, presentation=presentation)
                served, failures = True, 0
            except link.LinkError:
                # A session whose close timed out can hold the port a little longer.
                failures += 1
                if not served or failures > REOPEN_TRIES:
                    raise
                stopped.wait(1)
            finally:
                if lane == "commands":
                    # A finished, broken or abandoned lease never leaves a button or key held.
                    release_virtual_input()


def status(access, address=None):
    lanes = {}
    for name in LANES:
        with closing(connect(access, name, purpose="health", address=address)):
            lanes[name] = "paired"
    return dict(node=access.binding.node, kit=KIT, lanes=lanes, device_opened=False)


def _qualification(backend):
    """Report package identifiers only. No driver setup, hardware access or local paths."""
    from screph_input.backend_qualification import qualify_gui_input_backend

    check = qualify_gui_input_backend(backend)
    return dict(backend=backend, ready=check.ready, device_opened=False,
                issues=[dict(code=item.code, component=item.component) for item in check.issues])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    enroll = commands.add_parser("prepare")
    enroll.add_argument("role", choices=("owner", "caller"))
    enroll.add_argument("binding", type=Path)
    enroll.add_argument("directory", type=Path)
    confirm = commands.add_parser("pair")
    confirm.add_argument("directory", type=Path)
    confirm.add_argument("peer", type=Path)
    for action in ("approve-observation", "approve-manual"):
        approval = commands.add_parser(action)
        approval.add_argument("access", type=Path)
        approval.add_argument("plan", type=Path)
    listener = commands.add_parser("serve")
    listener.add_argument("lane", choices=LANES)
    listener.add_argument("access", type=Path)
    commands.add_parser("status").add_argument("access", type=Path)
    check = commands.add_parser("check-owner")
    check.add_argument("access", type=Path)
    check.add_argument("--backend", choices=("faker_input", "hid", "serial"))
    catalog = commands.add_parser("enable-catalog")
    catalog.add_argument("access", type=Path)
    catalog.add_argument("--slot", default="assigned-window")
    catalog.add_argument("--backend", choices=("faker_input", "hid", "serial"))
    from .window_actions import RESOURCE_ACTIONS
    catalog.add_argument("--allow", choices=RESOURCE_ACTIONS, nargs="+", default=[])
    update_catalog = commands.add_parser("update-catalog")
    update_catalog.add_argument("access", type=Path)
    update_catalog.add_argument("--slot", default="assigned-window")
    update_catalog.add_argument("--backend", choices=("faker_input", "hid", "serial"))
    update_catalog.add_argument("--allow", choices=RESOURCE_ACTIONS, nargs="+", required=True)
    update_catalog.add_argument("--expected", required=True)
    args = parser.parse_args(argv)
    try:
        if args.action == "prepare":
            binding = Binding(**json.loads(args.binding.read_bytes()))
            prepare(args.directory, binding, owner=args.role == "owner")
            result = dict(node=binding.node, role=args.role, prepared=True)
        elif args.action == "pair":
            access = pair(args.directory, args.peer)
            result = dict(node=access.binding.node, pairing=access.pairing)
        elif args.action in ("approve-observation", "approve-manual"):
            from .verification_node import approve_manual, approve_observation
            from .window_plan import WindowPlan
            access = check_owner(args.access)
            plan = WindowPlan.read(args.plan.absolute())
            if args.action == "approve-manual":
                require(plan.manual, "window.invalid_manual_plan")
                require(_qualification(plan.backend)["ready"], "window.package_unavailable")
            approve = approve_manual if args.action == "approve-manual" else approve_observation
            approve(Path(__file__).resolve().parents[2], access.binding.node, plan)
            result = dict(node=access.binding.node, release=plan.release, operations=plan.operations)
        elif args.action == "enable-catalog":
            from .ledger import journal_directory
            from .window_catalog import enable
            access = check_owner(args.access)
            if args.backend:
                require(_qualification(args.backend)["ready"], "window.package_unavailable")
            policy = enable(journal_directory(), node=access.binding.node, pairing=access.pairing,
                            slot=args.slot, backend=args.backend, operations=args.allow)
            result = dict(node=access.binding.node, policy=policy, operations=args.allow, device_opened=False)
        elif args.action == "update-catalog":
            from .ledger import journal_directory
            from .window_catalog import update
            access = check_owner(args.access)
            if args.backend:
                require(_qualification(args.backend)["ready"], "window.package_unavailable")
            policy = update(journal_directory(), node=access.binding.node, pairing=access.pairing,
                            slot=args.slot, backend=args.backend, operations=args.allow, expected=args.expected)
            result = dict(node=access.binding.node, previous_policy=args.expected, policy=policy,
                          operations=args.allow, device_opened=False)
        elif args.action == "check-owner":
            result = dict(kit=KIT, node=check_owner(args.access).binding.node)
            if args.backend:
                result.update(_qualification(args.backend))
                if not result["ready"]:
                    print(json.dumps(dict(result, error="window.package_unavailable"), sort_keys=True))
                    return 2
        elif args.action == "serve":
            serve(args.access, args.lane)
            return 0
        else:
            result = status(WindowAccess.load(args.access, owner=False))
        print(json.dumps(result, sort_keys=True))
        return 0
    except Exception as error:
        # Never serialize certificate material, paths or arbitrary backend messages.
        code = error.code if isinstance(error, Refused) else "window.service_unavailable"
        print(json.dumps(dict(error=code)))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
