"""Owner of the final, frame-bound confirmation in an application that closes its own window."""

from __future__ import annotations

from dataclasses import asdict, replace
import re
from time import monotonic, sleep, time

from runtime.program.commands import ProcessExitProof

from . import successor_node as owner
from .attempt_owner import OwnerAttempt
from .ledger import Ledger
from .liveness import StopReport
from .process_evidence import exit_intent
from .protocol import DESKTOP_RESOURCE, Refused, digest, hex_string, require
from .window_identity import create_document, read_document
from .window_plan import CLICK, ExitWindow, WindowOperation, WindowPlan


def _approval(journal, release):
    require(isinstance(release, str) and re.fullmatch(r"exit\.1\.[0-9a-f]{64}", release), "session.invalid_exit")
    return owner._private(journal, release.split(".")[-1]) / "exit.json"


def _action(path, index):
    return path / ("exit-action.json" if index == 0 else f"exit-action-{index + 1}.json")


def _actions(path):
    files = set(path.glob("exit-action*.json"))
    ordered = [_action(path, index) for index in range(len(files))]
    require(set(ordered) == files, "session.invalid_rejection")
    return [read_document(file) for file in ordered]


def _check_rejected(journal, plan, entry):
    run, grant, command = entry["run_id"], entry["grant"], entry["command_id"]
    require(hex_string(run, 32) and hex_string(grant) and hex_string(command, 32)
            and entry["release"] == plan.release, "session.invalid_rejection")
    receipt, origin, stop = ExitAdmission(journal, plan, run).rejected_admission()
    require(stop.grant == grant and receipt["id"] == command == stop.command_id
            and stop.reason == "execution.finished" and stop.cancellation == "returned"
            and stop.release == "not_held" and origin["frame_id"]
            and receipt["evidence"] == dict(phase="admission", code=receipt["evidence"]["code"], state_version=0,
                                             release="not_held", boundary_ns=None), "session.invalid_rejection")


def _prior(journal, plan, entries, anchor):
    """Both local journals, the immutable old approval and this same assignment must agree."""
    runs = plan.request.rejected_runs
    require(len(entries) == len(runs), "window.approval_used")
    for index, entry in enumerate(entries):
        old, hwnd = approved(journal, entry["release"])
        original = read_document(_approval(journal, old.release))["anchor"]
        require(entry["run_id"] == runs[index] and hwnd == anchor["old"]["hwnd"]
                and original in (digest(anchor), anchor.get("renewed_from"))
                and old == replace(plan, request=replace(plan.request, rejected_runs=runs[:index]),
                                   expires_at=old.expires_at), "session.invalid_rejection")
        owner._active(owner._private(journal, original))
        _check_rejected(journal, old, entry)


def _unused(journal, request_id):
    path = owner._private(journal, request_id)
    owner._active(path)
    require(not any((path / name).exists() for name in ("armed.json", "exit-witness.json")),
            "window.approval_used")
    return path


def _pending(journal, anchor, record, grant, command_id):
    require(not record["settled"] and not record["decision"], "session.exit_unverified")
    reference = exit_intent(record, grant, command_id)
    require(anchor.get("renewed_exit", reference) == reference, "session.exit_unverified")
    owner._same_predecessor(anchor, record["origin"])
    owner._check_stop_time(owner._recorded_anchor(journal, anchor.get("renewed_from", digest(anchor))), record)
    return owner._binding(anchor, record["origin"], grant, command_id, review=reference)


def _surface(anchor, hwnd):
    previous = anchor["previous"]
    require(hwnd == anchor["old"]["hwnd"] and owner._process(previous["pid"]) == previous
            and owner._image(previous) == anchor["application_image"], "session.wrong_predecessor")
    surface = owner.inspect_surface(hwnd, previous["pid"])
    require(surface.stamp == anchor["old"]["stamp"] and surface.created_at == previous["created_at"],
            "window.target_changed")
    return surface


def approve(journal, anchor_ref, grant, command_id, *, hwnd, title_prefix, revision, operation, element, backend, area,
            after_rejection=None):
    """Bind the final action to the original surface. Only the application knows what that element means."""
    require(hex_string(grant) and hex_string(command_id, 32), "session.invalid_exit")
    with Ledger.exit_witness(journal), Ledger.exit_review(journal, grant, command_id, settled=False) as record:
        entries = _actions(_unused(journal, command_id))
        require((not entries and after_rejection is None) or
                (entries and hex_string(after_rejection, 32) and entries[-1]["run_id"] == after_rejection),
                "window.approval_used")
        anchor = owner._anchor(journal, anchor_ref)
        request = _pending(journal, anchor, record, grant, command_id)
        request = replace(request, rejected_runs=tuple(entry["run_id"] for entry in entries))
        owner._launcher(anchor)
        surface = _surface(anchor, hwnd)
        require(surface.title.startswith(title_prefix) and surface.title[len(title_prefix):].strip(),
                "window.wrong_target")
        operation = WindowOperation(operation, CLICK, element)
        plan = ExitWindow(request.node, request.slot, surface.pid, surface.created_at, title_prefix, surface.width,
                          surface.height, revision, backend, (operation,), request=request, stamp=surface.stamp,
                          expires_at=anchor["expires_at"], area=tuple(area))
        _prior(journal, plan, entries, anchor)
        private = _approval(journal, plan.release)
        private.parent.mkdir(parents=True, exist_ok=True)
        require(owner._anchor(journal, anchor_ref) == anchor, "session.anchor_changed")
        create_document(private, dict(plan=asdict(plan), anchor=anchor_ref, hwnd=hwnd))
        return plan


def approved(journal, release):
    record = read_document(_approval(journal, release))
    plan = WindowPlan.from_document(record["plan"])
    require(type(plan) is ExitWindow and plan.release == release, "window.plan_changed")
    return plan, record["hwnd"]


def _anchor(journal, plan, *, closed=False):
    file = read_document(_approval(journal, plan.release))
    require(WindowPlan.from_document(file["plan"]) == plan, "window.plan_changed")
    anchor = (owner._chain if closed else owner._anchor)(journal, file["anchor"])
    require(plan.expires_at == anchor["expires_at"] and file["hwnd"] == anchor["old"]["hwnd"],
            "session.anchor_changed")
    return anchor


def validate_pending(journal, plan, record):
    """Invoked only while the desktop and process locks are both held."""
    request = plan.request
    entries = _actions(_unused(journal, request.command_id))
    anchor = _anchor(journal, plan)
    _prior(journal, plan, entries, anchor)
    require(replace(request, rejected_runs=()) == _pending(journal, anchor, record, request.grant, request.command_id),
            "session.exit_unverified")
    owner._launcher(anchor)


def selected(journal, plan, hwnd):
    require(len(_actions(_unused(journal, plan.request.command_id))) == len(plan.request.rejected_runs),
            "window.approval_used")
    surface = _surface(_anchor(journal, plan), hwnd)
    require(surface.stamp == plan.stamp, "window.target_changed")
    return surface


def check_active(journal, plan):
    owner._active(owner._private(journal, plan.request.command_id))
    require(time() < plan.expires_at, "window.approval_expired")


class ExitAdmission(OwnerAttempt):
    """Consume only at the first command, before any movement. A missed preview never performs an action."""

    @property
    def pending_exit(self):
        return self.plan

    def reserve_action(self, grant, command_id):
        plan = self.plan
        path = _unused(self.directory, plan.request.command_id)
        _anchor(self.directory, plan)
        require(hex_string(command_id, 32) and command_id != plan.request.command_id, "session.invalid_exit")
        path.mkdir(parents=True, exist_ok=True)
        attempts = _actions(path)
        require(len(attempts) == len(plan.request.rejected_runs)
                and all(command_id != e["command_id"] and grant != e["grant"]
                        and self.admission.run != e["run_id"] for e in attempts), "window.approval_used")
        create_document(_action(path, len(attempts)), dict(run_id=self.admission.run, release=plan.release,
                                                           grant=grant, command_id=command_id))

    def observe_exit(self, grant, command_id, boundary, timeout_ms, clock_ns, check):
        plan = self.plan
        deadline = monotonic() + timeout_ms / 1000
        anchor = _anchor(self.directory, plan)
        while True:
            check()
            check_active(self.directory, plan)
            require(monotonic() < deadline, "process.exit_unconfirmed")
            try:
                owner._gone(anchor)
            except Refused as error:
                if error.code != "window.previous_active":
                    raise
                sleep(min(.05, max(0, deadline - monotonic())))
                continue
            observed = clock_ns()
            check()
            require(monotonic() < deadline and _anchor(self.directory, plan) == anchor, "process.exit_unconfirmed")
            return asdict(ProcessExitProof(plan.request.command_id, plan.instance_id, command_id,
                                           grant, boundary, observed))


def _verified_action(journal, plan, entry):
    run, grant = entry["run_id"], entry["grant"]
    offer = ExitAdmission(journal, plan, run)
    entries = offer.journal.entries()
    require(len(entries) == 1 and entries[0].admission == offer.admission and entries[0].grant == grant
            and entries[0].closed, "resume.release_unverified")
    command, receipt, origin, confirmation, report = Ledger.closed_exit_action(journal, grant)
    stop = StopReport.read(report, grant)
    proof = ProcessExitProof(**confirmation["process_exit"])
    require(command == entry["command_id"] == stop.command_id == proof.command_id == receipt["id"]
            and stop.reason == "execution.finished" and stop.cancellation == "returned" and stop.release == "confirmed"
            and receipt["status"] == "completed" and receipt["evidence"]["release"] == "confirmed"
            and receipt["evidence"]["boundary_ns"] == proof.boundary_ns and proof.observed_ns <= stop.revoked_ns
            and (origin["node"], origin["slot"], origin["run_id"], origin["release"], origin["resource"])
            == (plan.node, plan.slot, run, plan.release, DESKTOP_RESOURCE)
            and origin["instance_id"] == proof.instance_id == plan.instance_id and origin["frame_id"]
            and origin["operation"] == plan.operations[0] and proof.request_id == plan.request.command_id
            and proof.grant == grant, "session.exit_unverified")
    return dict(run_id=run, release=plan.release, step_id=origin["step_id"], frame_id=origin["frame_id"],
                process_exit=asdict(proof))


def confirmed(journal, anchor, grant, command_id, run_id, *, commit):
    """Only a closed, positively observed action can advance the original request. Never resend either one."""
    path = owner._private(journal, command_id)
    owner._active(path)
    actions = _actions(path)
    require(actions, "session.invalid_exit")
    entry = actions[-1]
    require(entry["run_id"] == run_id and hex_string(run_id, 32), "session.invalid_exit")
    plan, _ = approved(journal, entry["release"])
    require(_anchor(journal, plan, closed=not commit) == anchor and plan.request.grant == grant
            and plan.request.command_id == command_id, "session.exit_unverified")

    def verify(record):
        _prior(journal, plan, actions[:-1], anchor)
        reference = exit_intent(record, grant, command_id)
        require(owner._binding(anchor, record["origin"], grant, command_id, review=reference)
                == replace(plan.request, rejected_runs=()),
                "session.exit_unverified")
        proof = _verified_action(journal, plan, entry)
        owner._gone(anchor)
        owner._active(path)
        require(_anchor(journal, plan, closed=not commit) == anchor, "session.anchor_changed")
        return proof

    proof = Ledger.confirm_window_exit(journal, grant, command_id, verify=verify, commit=commit)
    return replace(plan.request, exit_run=run_id, exit_proof=digest(proof))
