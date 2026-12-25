"""An explicitly assigned auxiliary window between a confirmed exit and a witnessed child birth."""

from __future__ import annotations

from contextlib import closing
from dataclasses import asdict, replace
import re
from time import time

from screph_process.windows_lineage import live_lineage

from .attempt_owner import OwnerAttempt
from .ledger import Ledger, journal_directory
from .protocol import DESKTOP_RESOURCE, require
from .successor_node import _active, _launcher, _now, _private, _process, scope
from .window_identity import create_document, inspect_surface, read_document
from .window_plan import CLICK, LauncherWindow, TriggerRefusal, WindowOperation, WindowPlan


def _approval(journal, release):
    require(isinstance(release, str) and re.fullmatch(r"launcher\.1\.[0-9a-f]{64}", release), "window.assignment")
    return _private(journal, release.split(".")[-1]) / "launcher.json"


def approved(journal, release):
    record = read_document(_approval(journal, release))
    plan = WindowPlan.from_document(record["plan"])
    require(isinstance(plan, LauncherWindow) and plan.release == release, "window.plan_changed")
    return plan, record["hwnd"]


def _trigger_file(path, index):
    return path / ("trigger.json" if index == 0 else f"trigger-{index+1}.json")


def _triggers(path):
    files = set(path.glob("trigger*.json"))
    ordered = [_trigger_file(path, index) for index in range(len(files))]
    require(set(ordered) == files, "session.invalid_rejection")
    return [read_document(file) for file in ordered]


def used_actions(path):
    focus = path / "focus.json"
    actions = {"focus": read_document(focus)} if focus.exists() else {}
    triggers = _triggers(path)
    if triggers:
        actions["trigger"] = triggers[-1]
    return actions


def _prior(journal, plan, hwnd, rows):
    """No effect, exactly the same owner, operation, markup and surface. Preserve every old grant."""
    chain = []
    for record in rows:
        old, old_hwnd = approved(journal, record["release"])
        require(old_hwnd == hwnd and old == replace(plan, trigger_refusals=tuple(chain)),
                "session.launcher_changed")
        run = record["run_id"]
        receipt, origin, stop = LauncherAdmission(journal, old, run).rejected_admission()
        chain.append(TriggerRefusal.from_receipt(
            run_id=run, grant=stop.grant, command_id=receipt["id"], step=origin["step_id"],
            instance=old.instance_id, release=old.release, operation=old.operations[0],
            evidence=receipt["evidence"], stop=stop))
    return tuple(chain)


def checked_effect(journal, plan, run_id, *, resolve):
    """Only the locally settled command for this admission can advance the recovery chain."""
    result = OwnerAttempt(journal, plan, run_id).inspect(resolve=resolve)
    require(result["status"] == "released" and result["reason"] == "execution.finished",
            "session.launcher_unconfirmed")
    commands = result["commands"]
    if plan.purpose != "trigger" and not commands:
        return None
    require(len(commands) == 1 and commands[0]["outcome"] == "effect_confirmed"
            and plan.operations == (commands[0]["operation"],), "session.launcher_unconfirmed")
    return commands[0]


def _focus(journal, path, actions):
    record = actions.get("focus")
    if record is None:
        return ()
    plan, _ = approved(journal, record["release"])
    require(plan.purpose == "focus" and plan.launcher.command_id == path.name, "session.launcher_changed")
    checked_effect(journal, plan, record["run_id"], resolve=True)
    return (record["run_id"],)


def checked_actions(journal, path):
    """A child is not proof of dispatch. Resolve the last trigger and prove all earlier refusals."""
    actions = used_actions(path)
    ancestors = _focus(journal, path, actions)
    if "trigger" in actions:
        record = actions["trigger"]
        plan, hwnd = approved(journal, record["release"])
        rows = _triggers(path)
        require(rows and record == rows[-1] and plan.purpose == "trigger" and plan.launcher.command_id == path.name
                and plan.ancestors == ancestors
                and plan.trigger_refusals == TriggerRefusal.read_chain(record.get("trigger_refusals", []))
                and plan.trigger_refusals == _prior(journal, plan, hwnd, rows[:-1]), "session.launcher_changed")
        checked_effect(journal, plan, record["run_id"], resolve=True)
    return actions


def _pending(journal, path, plan, hwnd):
    actions = used_actions(path)
    prior = _triggers(path)
    focus = (actions["focus"]["run_id"],) if "focus" in actions else ()
    require(not (path / "observed.json").exists() and len(prior) == len(plan.trigger_refusals)
            and plan.ancestors == focus and plan.trigger_refusals == _prior(journal, plan, hwnd, prior),
            "window.approval_used")


def _surface(hwnd, anchor):
    launcher = _launcher(anchor)
    surface = inspect_surface(hwnd)
    proc = _process(surface.pid)
    require(proc["created_at"] == surface.created_at and live_lineage(proc, launcher)
            and inspect_surface(hwnd, surface.pid) == surface, "session.launcher_unproved")
    return surface


def approve(journal, command_id, *, hwnd, title_prefix, revision, focus, operation, element, backend,
            after_rejection=None):
    """The owner chooses a visible surface and one capability, never an arbitrary keyboard or pointer."""
    path = _private(journal, command_id)
    actions = used_actions(path)
    ancestors = _focus(journal, path, actions)
    with closing(Ledger(journal, DESKTOP_RESOURCE)):
        path, anchor, binding, _ = scope(journal, command_id)
        require(used_actions(path) == actions, "session.launcher_changed")
        prior = _triggers(path)
        require(not (path / "observed.json").exists() and (not focus or not actions)
                and ((not prior and after_rejection is None)
                     or (prior and not focus and prior[-1]["run_id"] == after_rejection)), "window.approval_used")
        surface = _surface(hwnd, anchor)
        require(surface.title.startswith(title_prefix) and surface.title[len(title_prefix):].strip(),
                "window.wrong_target")
        if "focus" in actions:
            previous, old_hwnd = approved(journal, actions["focus"]["release"])
            require(previous.stamp == surface.stamp and old_hwnd == hwnd, "window.target_changed")
        if focus:
            require((operation, element, backend) == (None, None, None), "window.invalid_focus_plan")
            capability = WindowOperation.focus(binding.slot)
        else:
            capability = WindowOperation(operation, CLICK, element)
        plan = LauncherWindow(binding.node, binding.slot, surface.pid, surface.created_at, title_prefix,
                              surface.width, surface.height, revision, backend, (capability,),
                              launcher=binding, stamp=surface.stamp, expires_at=anchor["expires_at"], ancestors=ancestors)
        if prior:
            plan = replace(plan, trigger_refusals=_prior(journal, plan, hwnd, prior))
        target = _approval(journal, plan.release)
        target.parent.mkdir(parents=True, exist_ok=True)
        _active(path)
        require(time() < plan.expires_at, "window.approval_expired")
        create_document(target, dict(plan=asdict(plan), hwnd=hwnd))
        return plan


def selected(journal, plan, hwnd):
    """Check under the desktop lease, without consuming an assignment on a device preflight failure."""
    path, anchor, binding, _ = scope(journal, plan.launcher.command_id)
    require(plan.launcher == binding and plan.expires_at == anchor["expires_at"], "session.launcher_changed")
    _pending(journal, path, plan, hwnd)
    surface = _surface(hwnd, anchor)
    require(surface.stamp == plan.stamp and (surface.pid, surface.created_at) == (plan.pid, plan.created_at),
            "window.target_changed")
    _active(path)
    require(time() < plan.expires_at, "window.approval_expired")
    return surface


def check_active(plan):
    _active(_private(journal_directory(), plan.launcher.command_id))
    require(time() < plan.expires_at, "window.approval_expired")


class LauncherAdmission(OwnerAttempt):
    """The desktop stays locked from selection through admission. The grant cannot precede this entry."""

    def started(self, grant):
        plan = self.plan
        path = _private(self.directory, plan.launcher.command_id)
        _active(path)
        installed, hwnd = approved(self.directory, plan.release)
        require(installed == plan, "session.launcher_changed")
        _pending(self.directory, path, plan, hwnd)
        require(time() < plan.expires_at, "window.approval_expired")
        file = path / "focus.json" if plan.conditions else _trigger_file(path, len(plan.trigger_refusals))
        record = dict(run_id=self.admission.run, release=plan.release, started_at=_now())
        if plan.trigger_refusals:
            record["trigger_refusals"] = [asdict(r) for r in plan.trigger_refusals]
        create_document(file, record)
        super().started(grant)
