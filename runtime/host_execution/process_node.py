"""Explicit client owner for one assigned program. No service installation, application or device discovery."""

from __future__ import annotations

import argparse
from contextlib import ExitStack
from dataclasses import asdict
import json
from pathlib import Path
from threading import Event, Thread
from time import perf_counter_ns, time

from runtime.transport import zenoh_link as link
from runtime.host_capture.protocol import number

from .ledger import Ledger, journal_directory
from .liveness import ControlLoss
from .process_contract import ProcessBinding, ProcessPlan, START, STOP
from .process_link import LANES, OWNER, Endpoint, ProcessAccess
from .process_owner import ProcessOwner, ProcessSlot
from .process_windows import LocalApplication, WindowsProcess
from .protocol import LIMIT, Refused, digest, require, respond


def _revision(application, endpoint):
    return digest(dict(application=asdict(application), host=endpoint.host, caller=endpoint.caller,
                       commands=endpoint.commands, control=endpoint.control,
                       owner=endpoint.identity["certificate_base64"], program=endpoint.trust))


def prepare(directory, application, *, node, client_id, slot, allowed, duration_s, host, caller, commands, control):
    """Issue a short-lived assignment in a new private directory on the owning client."""
    require(number(duration_s, 1, 43200), "process.invalid_duration")
    application.verify_owner()
    owner, program = link.identity(host), link.identity(caller)
    local = Endpoint(host, caller, commands, control, owner, program["certificate_base64"])
    remote = Endpoint(host, caller, commands, control, program, owner["certificate_base64"])
    plan = ProcessPlan(node, client_id, slot, _revision(application, local), int(time()) + duration_s, allowed)
    directory = Path(directory).resolve()
    directory.mkdir(mode=0o700, exist_ok=False)
    private = dict(ProcessAccess(plan, local).document(), schema=OWNER, application=asdict(application))
    for name, data in (("owner.json", private), ("access.json", ProcessAccess(plan, remote).document())):
        with (directory / name).open("x", encoding="utf-8") as file:
            json.dump(data, file, allow_nan=False, indent=2)
    return dict(node=plan.node, client_id=plan.client_id, slot=plan.slot, release=plan.release,
                expires_at=plan.expires_at, allowed=plan.allowed)


class _Contact:
    """One pair of pinned peers, one grant. Never carry a lease into a later connection."""

    def __init__(self, journal, slot, revoked):
        self.journal, self.slot, self.revoked = journal, slot, revoked
        self.owner = None
        self.closed = Event()
        self.lost = Event()

    def _interlock(self):
        if self.lost.is_set() or self.closed.is_set():
            return ControlLoss("execution.disconnected", perf_counter_ns())
        if self.revoked.is_set():
            return ControlLoss("execution.stopped", perf_counter_ns())
        if time() >= self.slot.plan.expires_at:
            return ControlLoss("process.expired", perf_counter_ns())
        return None

    def _open(self, op, fields):
        plan = self.slot.plan
        require(op == "open" and set(fields) == {"run", "release", "binding"}
                and fields["release"] == plan.release, "execution.binding")
        binding = ProcessBinding.resolve(plan, fields["binding"])
        require(self._interlock() is None, "execution.stopped")
        self.owner = ProcessOwner(self.journal, self.slot, binding, fields["run"], interlock=self._interlock)
        return self.owner.open_grant(fields)

    def exchange(self, name, request):
        if self.owner is None:
            require(name == "commands", "execution.not_open")
            return respond(request, self._open)
        return self.owner.exchange(name, request)

    def _listen(self, peer, name):
        try:
            peer.serve(lambda body: self.exchange(name, body), self.closed, idle=45)
        finally:
            self.lost.set()
            if self.owner:
                self.owner.watch.stop("execution.disconnected")
            # Leave control available for a final status and STOP if the command reply was lost.
            if name == "control" or not self.owner:
                self.closed.set()

    def serve(self, access, *, ready):
        with ExitStack() as stack:
            peers = {}
            for name in LANES:
                peer = link.Responder(*access.endpoint.lane(access.plan, name),
                                      client=access.endpoint.caller, limit=LIMIT)
                stack.callback(peer.close)
                peers[name] = peer
            workers = []
            try:
                for name, peer in peers.items():
                    worker = Thread(target=self._listen, args=(peer, name), name="process-" + name)
                    worker.start()
                    workers.append(worker)
                ready()
                while not self.closed.wait(.05):
                    if self.revoked.is_set() or time() >= access.plan.expires_at:
                        if self.owner:
                            self.owner.watch.observe()
                        break
            finally:
                self.closed.set()
                if self.owner:
                    self.owner.watch.stop("execution.disconnected")
                for worker in workers:
                    worker.join()
                if self.owner:
                    self.owner.close()


def serve(access, device, journal, *, revoked, ready):
    """Only the owner retains the child. Loss of either peer ends both lanes and all authority."""
    slot = ProcessSlot(access.plan, device)
    while not revoked.is_set() and time() < access.plan.expires_at:
        _Contact(journal, slot, revoked).serve(access, ready=ready)


def run(path):
    access, private = ProcessAccess.load(path, owner=True)
    application = LocalApplication.read(private)
    require(access.plan.revision == _revision(application, access.endpoint), "process.assignment_changed")
    journal = journal_directory()
    stop = path.parent / "STOP"
    require(not stop.exists(), "execution.stopped")
    revoked = Event()

    def watch():
        while not revoked.wait(.05):
            if stop.exists():
                revoked.set()

    def ready():
        print(json.dumps(dict(status="ready", release=access.plan.release)), flush=True)

    supervisor = Ledger(journal, "client.process.supervisor")
    try:
        device = WindowsProcess(application)
        try:
            Thread(target=watch, daemon=True, name="process-owner-stop").start()
            serve(access, device, journal, revoked=revoked, ready=ready)
        finally:
            revoked.set()
            try:
                print(json.dumps(dict(status="draining")), flush=True)
            finally:
                device.retire()
    finally:
        supervisor.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    modes = parser.add_subparsers(dest="action", required=True)
    setup = modes.add_parser("prepare", allow_abbrev=False)
    for name in ("node", "client-id", "slot", "host", "caller"):
        setup.add_argument("--" + name, required=True)
    for name in ("duration-s", "commands", "control"):
        setup.add_argument("--" + name, type=int, required=True)
    setup.add_argument("--out", type=Path, required=True)
    setup.add_argument("--executable", type=Path, required=True)
    setup.add_argument("--script", type=Path)
    setup.add_argument("--initial-window", type=int)
    setup.add_argument("--allow-stop", action="store_true")
    setup.add_argument("--allow-start", action="store_true")
    modes.add_parser("serve", allow_abbrev=False).add_argument("--owner", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.action == "prepare":
            app = LocalApplication.prepare(args.executable, script=args.script, hwnd=args.initial_window)
            allowed = tuple(op for op, enabled in ((STOP, args.allow_stop), (START, args.allow_start)) if enabled)
            result = prepare(args.out, app, node=args.node, client_id=args.client_id, slot=args.slot,
                             duration_s=args.duration_s, host=args.host, caller=args.caller,
                             commands=args.commands, control=args.control, allowed=allowed)
            print(json.dumps(dict(ok=True, **result)))
        else:
            run(args.owner)
        return 0
    except Exception as error:
        print(json.dumps(dict(ok=False, reason=error.code if isinstance(error, Refused) else "process.unavailable")))
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
