"""Owner-only admission on one witnessed successor before the ordinary readiness check."""

from __future__ import annotations

from contextlib import closing
from dataclasses import asdict, replace
import re
from time import time

from .attempt_owner import OwnerAttempt
from .launcher_node import checked_effect
from .ledger import Ledger, journal_directory
from .protocol import DESKTOP_RESOURCE, require
from .session_plan import PreparationProof, PreparationWindow
from .successor_node import _active, _private, _record, child_deadline, match_subject, scope, select_instance
from .window_identity import Surface, create_document, inspect_surface, read_document
from .window_plan import CLICK, WindowOperation, WindowPlan


def _approval(journal, release):
    require(isinstance(release, str) and re.fullmatch(r"prepare\.1\.[0-9a-f]{64}", release), "window.assignment")
    return _private(journal, release.split(".")[-1]) / "preparation.json"


def _load(journal, release):
    record = read_document(_approval(journal, release))
    plan = WindowPlan.from_document(record["plan"])
    surface = Surface(**record["surface"])
    require(type(plan) is PreparationWindow and plan.release == release and surface.stamp == plan.stamp,
            "window.plan_changed")
    return plan, surface


def approved(journal, release):
    plan, surface = _load(journal, release)
    return plan, surface.hwnd


def _marker(path, index):
    return path / f"step-{index:02}.json"


def checked(journal, path, *, resolve):
    """Append only closed owner evidence to the immutable child proof. Never perform a gesture here."""
    start = _record(path / "observed.json")
    # iterdir propagates directory read errors. A failed enumeration must not
    # look like an empty prefix and authorize an earlier proof.
    markers = (p for p in path.iterdir() if p.name.startswith("step-"))
    for record in sorted(markers, key=lambda p: (len(p.name), p.name)):
        require(record == _marker(path, len(start.preparations)), "session.preparation_changed")
        step = read_document(record)
        plan, _ = approved(journal, step["release"])
        require(plan.successor == start, "session.preparation_changed")
        effect = checked_effect(journal, plan, step["run_id"], resolve=resolve)
        proof = PreparationProof(step["run_id"], plan.release, plan.purpose,
                                 effect["id"] if effect else None, effect["frame"] if effect else None)
        start = replace(start, preparations=(*start.preparations, proof))
    return start


def check_unsealed(journal, start, *, expires_at=None):
    path = _private(journal, start.command_id)
    _active(path)
    deadline = child_deadline(journal, path, read_document(path / "armed.json"))
    require(expires_at is None or expires_at == deadline, "session.anchor_changed")
    require(not (path / "qualified.json").exists(), "session.already_qualified")
    return path


def seal(journal, start, run):
    """Under both leases, permanently end preparation before issuing final frame evidence."""
    path = check_unsealed(journal, start)
    create_document(path / "qualified.json", dict(run=run, successor_ref=start.successor_ref,
                                                  preparation_runs=start.preparation_runs))


def _pending(path, start):
    _active(path)
    require(not (path / "qualified.json").exists(), "session.already_qualified")
    require(not _marker(path, len(start.preparations)).exists(), "window.approval_used")


def _same_or_restored(journal, plan, before, current, *, delivered):
    if current == before:
        return
    # The final selection may restore the old subject's title. It cannot change
    # the process, HWND, owner, class, position or geometry, or authorize input.
    require(delivered and plan.purpose == "click" and replace(current, title=before.title) == before,
            "window.target_changed")
    previous = journal / "window-subjects" / (plan.successor.previous_instance_id + ".json")
    match_subject(journal, plan.successor, current, read_document(previous)["subject"])


def _check_prefix(journal, plan, surface):
    """Keep the same surface. Which operation comes next belongs to the application."""
    if plan.successor.preparations:
        step = plan.successor.preparations[-1]
        old, before = _load(journal, step.release)
        _same_or_restored(journal, old, before, surface, delivered=step.command_id is not None)


def approve(journal, command_id, *, hwnd, title_prefix, revision, observe, focus, operation, element, backend):
    """Issue a single, private assignment. Inspection never enables an executor."""
    require(type(observe) is bool and type(focus) is bool and not (observe and focus),
            "session.invalid_preparation")
    path = _private(journal, command_id)
    start = checked(journal, path, resolve=True)
    with closing(Ledger(journal, DESKTOP_RESOURCE)):
        path, _, binding, armed = scope(journal, command_id, child=True)
        _pending(path, start)
        pid, birth = select_instance(journal, start)
        surface = inspect_surface(hwnd, pid)
        require(surface.created_at == birth and surface.title.startswith(title_prefix), "window.wrong_target")
        if observe or focus:
            require((operation, element, backend) == (None, None, None), "session.invalid_preparation")
            ops = () if observe else (WindowOperation.focus(binding.slot),)
        else:
            ops = (WindowOperation(operation, CLICK, element),)
        plan = PreparationWindow(binding.node, binding.slot, pid, birth, title_prefix, surface.width, surface.height,
                                 revision, backend, ops, successor=start, stamp=surface.stamp,
                                 expires_at=child_deadline(journal, path, armed))
        _check_prefix(journal, plan, surface)
        target = _approval(journal, plan.release)
        target.parent.mkdir(parents=True, exist_ok=True)
        _pending(path, start)
        require(time() < plan.expires_at and inspect_surface(hwnd, pid) == surface, "window.target_changed")
        create_document(target, dict(plan=asdict(plan), surface=asdict(surface)))
        return plan


def selected(owner, journal, plan, hwnd):
    if not plan.operations:
        owner.enter_context(closing(Ledger(journal, DESKTOP_RESOURCE)))
    path = _private(journal, plan.successor.command_id)
    _pending(path, plan.successor)
    require(select_instance(journal, plan.successor) == (plan.pid, plan.created_at), "session.wrong_instance")
    surface = inspect_surface(hwnd, plan.pid)
    require(surface.stamp == plan.stamp, "window.target_changed")
    _check_prefix(journal, plan, surface)
    check_active(journal, plan)
    return surface


def check_active(journal, plan):
    require(time() < plan.expires_at, "window.approval_expired")
    check_unsealed(journal, plan.successor, expires_at=plan.expires_at)


def check_frame(plan, before, *, delivered):
    journal = journal_directory()
    check_active(journal, plan)
    _same_or_restored(journal, plan, before, inspect_surface(before.hwnd, plan.pid), delivered=delivered)


class PreparationAdmission(OwnerAttempt):
    """Consume one position after preflight under the same desktop lock, before returning a grant."""

    def started(self, grant):
        plan = self.plan
        path = _private(self.directory, plan.successor.command_id)
        _pending(path, plan.successor)
        check_active(self.directory, plan)
        create_document(_marker(path, len(plan.successor.preparations)),
                        dict(release=plan.release, run_id=self.admission.run))
        super().started(grant)
