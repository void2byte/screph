"""Application-side links between a closed stop, optional launcher gestures and a new process."""

from __future__ import annotations

from dataclasses import fields
import json
from pathlib import Path
import sqlite3

from runtime.program.commands import ProcessExitProof
from runtime.program.history import HistoryError, HistoryView

from .liveness import StopReport
from .process_run import confirmed_exit
from .protocol import Refused, digest, require
from .verification import Interruption, interruption_ancestors
from .window_plan import LauncherBinding, TriggerRefusal


def _link(binding, purpose, ancestors, *, rejected=None):
    request = {f.name: getattr(binding, f.name) for f in fields(LauncherBinding) if f.name != "rejected_runs"}
    runs = binding.rejected_runs if rejected is None else rejected
    if runs:
        request["rejected_runs"] = list(runs)
    return dict(exit=request, purpose=purpose, ancestors=list(ancestors))


def _verified(root, run, link, *, preparation=None):
    """Match the terminal status, closed grant, original history context and command ID."""
    directory = Path(root).absolute() / run
    try:
        require(all((directory / p).resolve() == directory / p for p in ("status.json", "history.sqlite3", "STOP")),
                "session.invalid_launcher_history")
        require(not (directory / "STOP").exists(), "execution.stopped")
        state = json.loads((directory / "status.json").read_bytes())
        key = "preparation" if preparation is not None else "launcher"
        require(state["run_id"] == run and state["terminal"] is True
                and state["revoked"] is True and state["cleanup_complete"] is True and state[key] == link,
                "session.invalid_launcher_history")
        report = StopReport.read(state["stop_report"], state["grant"])
        event = state["events"][-1]
        history = HistoryView(directory / "history.sqlite3", run_id=run)
        late_frame = None
        # A closed, unused lease is a transport fact. The program can regard
        # a decision without dispatch as either a skip or a failed operation.
        empty = (preparation is not None and preparation.command_id is None and state["ok"] is False
                 and preparation.frame_id is None and not state["link_failure"]
                 and state["command_id"] is None and state["review"] is None and report.command_id is None
                 and report.release is None and all(e["command_id"] == "" for e in state["events"]))
        if state["ok"] is not True and not empty:
            from .late_effect import reviewed_frame
            require(link["purpose"] in ("trigger", "click") and event["status"] == "unconfirmed",
                    "session.launcher_unconfirmed")
            late_frame = reviewed_frame(directory, state, history)
        # A skipped step carries the empty ID in ProgramSession, while the
        # owner's unissued command is null. Do not equate any other IDs.
        skipped = (link["purpose"] == "focus" and event["status"] == "skipped"
                   and event["command_id"] == "" and report.command_id is None
                   and event.get("focus_observed") is True)
        read = (link["purpose"] == "observe" and len(state["events"]) == 1 and not state["operations"]
                and event["status"] == "skipped" and event["reason"] == "observed" and not event["command_id"]
                and report.command_id is None)
        confirmed = (link["purpose"] != "observe" and (event["status"] == "confirmed" or late_frame is not None)
                     and report.command_id is not None
                     and report.command_id == event["command_id"])
        require(report.reason == "execution.finished" and report.cancellation == "returned"
                and report.release != "unknown" and (skipped or confirmed or read or empty),
                "session.launcher_unconfirmed")
        if preparation is not None:
            require(state["release"] == preparation.release and report.command_id == preparation.command_id
                    and state["bound_source"]["instance_id"] == link["instance_id"]
                    and (not confirmed or (late_frame or event["frame_id"]) == preparation.frame_id),
                    "session.preparation_changed")
        last = history.activity(limit=1)["steps"][0]
        require(last["session_id"] == state["session_id"] and last["step_id"] == event["step_id"]
                and (last["command_id"] or None) == report.command_id and last["status"] == event["status"],
                "session.invalid_launcher_history")
        step = history.step(last["step_id"], session_id=last["session_id"])
        context = step["events"][0]["data"]["context"]
        if empty:
            final = step["events"][-1]
            require(not step["more"] and final["phase"] == "decision"
                    and final["data"]["status"] == event["status"] and final["data"]["command_id"] == ""
                    and final["data"]["reason"] == event["reason"]
                    and not final["data"]["confirmation_required"]
                    and not any(e["phase"] in ("receipt", "verification", "reconcile") for e in step["events"]),
                    "session.dispatch_unverified")
        require(context[key] == link and context["release"] == state["release"]
                and event["frame_id"] and step["events"][-1]["data"]["frame_id"] == event["frame_id"],
                "session.invalid_launcher_history")
    except (IndexError, KeyError, TypeError, ValueError, OSError, sqlite3.Error, HistoryError):
        raise Refused("session.invalid_launcher_history") from None


def _verified_exit(root, binding, ancestors):
    """Match the separate positive process observation to its one visible decision frame and original request."""
    run = binding.exit_run
    directory = Path(root).absolute() / run
    try:
        require(all((directory / p).resolve() == directory / p
                    for p in ("status.json", "receipt.json", "history.sqlite3", "STOP")),
                "session.invalid_exit_history")
        require(not (directory / "STOP").exists(), "execution.stopped")
        state = json.loads((directory / "status.json").read_bytes())
        receipt = json.loads((directory / "receipt.json").read_bytes())
        link = _link(binding, "confirm_exit", ancestors)
        link["exit"].update(exit_run=None, exit_proof=None)
        require(state["run_id"] == run and state["terminal"] is True and state["ok"] is True
                and state["revoked"] is True and state["cleanup_complete"] is True and not state["link_failure"]
                and state["exit_action"] == receipt["exit_action"] == link and receipt["retry_permitted"] is False
                and state["bound_source"]["instance_id"] == binding.previous_instance_id,
                "session.invalid_exit_history")
        event = state["events"][-1]
        proof = ProcessExitProof(**receipt["process_exit"])
        stop = StopReport.read(state["stop_report"], state["grant"])
        require(event["status"] == "confirmed" and event["reason"] == "process_exited" and event["frame_id"] is None
                and event["process_exit"] == receipt["process_exit"] and proof.grant == stop.grant
                and event["command_id"] == proof.command_id == stop.command_id and stop.release == "confirmed"
                and stop.reason == "execution.finished" and stop.cancellation == "returned"
                and proof.observed_ns <= stop.revoked_ns and proof.request_id == binding.command_id
                and proof.instance_id == binding.previous_instance_id, "session.invalid_exit_history")
        page = HistoryView(directory / "history.sqlite3", run_id=run).step(event["step_id"], session_id=state["session_id"])
        events = page["events"]
        context = events[0]["data"]["context"]
        intent, = [e["data"] for e in events if e["phase"] == "intent"]
        sent, = [e["data"] for e in events if e["phase"] in ("receipt", "reconcile") and e["data"]["status"] == "completed"]
        final = events[-1]["data"]
        require(not page["more"] and context["exit_action"] == link and context["release"] == state["release"]
                and context["instance_id"] == proof.instance_id and events[-1]["phase"] == "verification"
                and final["status"] == "confirmed" and final["process_exit"] == receipt["process_exit"]
                and final["command_id"] == sent["command_id"] == intent["command_id"] == proof.command_id
                and sent["execution"]["release"] == "confirmed" and sent["execution"]["boundary_ns"] == proof.boundary_ns
                and sent["frame_id"] == intent["frame_id"] and final["frame_id"] is None
                and digest(dict(run_id=run, release=state["release"], step_id=event["step_id"],
                                frame_id=intent["frame_id"], process_exit=receipt["process_exit"])) == binding.exit_proof,
                "session.invalid_exit_history")
    except (IndexError, KeyError, TypeError, ValueError, OSError, sqlite3.Error, HistoryError):
        raise Refused("session.invalid_exit_history") from None


def _rejected(root, run, link, *, previous_instance=None, trigger=None):
    """Match the failed command against the closed run and the original intent in application history."""
    key = "launcher" if trigger is not None else "exit_action"
    directory = Path(root).absolute() / run
    try:
        require(all((directory / f).resolve() == directory / f for f in ("status.json", "history.sqlite3", "STOP")),
                "session.invalid_rejection")
        require(not (directory / "STOP").exists(), "execution.stopped")
        state = json.loads((directory / "status.json").read_bytes())
        require(state["run_id"] == run and state["terminal"] is True and state["ok"] is False
                and state["revoked"] is True and state["cleanup_complete"] is True and not state["link_failure"]
                and state["status"] == "blocked" and state[key] == link, "session.invalid_rejection")
        instance = state["bound_source"]["instance_id"]
        stop = StopReport.read(state["stop_report"], state["grant"])
        event, = [e for e in state["events"] if e["command_id"]]
        page = HistoryView(directory / "history.sqlite3", run_id=run).step(event["step_id"],
                                                                          session_id=state["session_id"])
        events = page["events"]
        context = events[0]["data"]["context"]
        intent, = [e["data"] for e in events if e["phase"] == "intent"]
        receipt = events[-1]["data"]
        require(not page["more"] and context[key] == link and context["release"] == state["release"]
                and context["instance_id"] == instance and events[-1]["phase"] == "receipt"
                and receipt["status"] == event["status"] == "rejected" and receipt["execution"] == event["evidence"]
                and receipt["command_id"] == intent["command_id"] == event["command_id"]
                and event["reason"] == receipt["execution"]["code"]
                and receipt["frame_id"] == intent["frame_id"] == event["frame_id"], "session.invalid_rejection")
        if trigger is not None:
            require(state["operations"] == [intent["operation"]] and trigger == TriggerRefusal.from_receipt(
                run_id=run, grant=state["grant"], command_id=event["command_id"], step=event["step_id"],
                instance=instance, release=state["release"], operation=intent["operation"],
                evidence=event["evidence"], stop=stop), "session.invalid_rejection")
        else:
            require(instance == previous_instance
                    and stop.reason == "execution.finished" and stop.cancellation == "returned"
                    and stop.release == "not_held" and event["command_id"] == stop.command_id
                    and event["evidence"] == dict(phase="admission", code=event["reason"],
                                                 release="not_held", boundary_ns=None, state_version=0),
                    "session.invalid_rejection")
    except (IndexError, KeyError, TypeError, ValueError, OSError, sqlite3.Error, HistoryError):
        raise Refused("session.invalid_rejection") from None


def _exit_ancestors(root, binding, after_run, origin):
    """Check every rejected, unapplied predecessor in order. Its STOP remains effective."""
    ancestors = [after_run, binding.stop_run, *interruption_ancestors(origin)]
    for index, run in enumerate(binding.rejected_runs):
        link = _link(binding, "confirm_exit", ancestors, rejected=binding.rejected_runs[:index])
        link["exit"].update(exit_run=None, exit_proof=None)
        _rejected(root, run, link, previous_instance=binding.previous_instance_id)
        ancestors.append(run)
    return ancestors


def link_exit(root, placement, plan, incident):
    after_run, origin = _interrupted_exit(root, placement, plan.request, incident)
    return _link(plan.request, "confirm_exit", _exit_ancestors(root, plan.request, after_run, origin))


def verify_launcher_runs(root, binding, after_run, origin, *, focus_run, trigger_run=None, trigger_refusals=()):
    ancestors = _exit_ancestors(root, binding, after_run, origin)
    if binding.exit_run:
        _verified_exit(root, binding, ancestors)
        ancestors.append(binding.exit_run)
    if focus_run:
        _verified(root, focus_run, _link(binding, "focus", ancestors))
        ancestors.append(focus_run)
    for rejected in trigger_refusals:
        _rejected(root, rejected.run_id, _link(binding, "trigger", ancestors), trigger=rejected)
        ancestors.append(rejected.run_id)
    if trigger_run:
        _verified(root, trigger_run, _link(binding, "trigger", ancestors))
        ancestors.append(trigger_run)
    return ancestors


def _interrupted_exit(root, placement, binding, incident):
    after_run, origin = confirmed_exit(root, binding, client_id=placement.client_id,
                                       node=placement.capture_node, slot=placement.source)
    require(isinstance(incident, Interruption) and incident.reference == origin["interruption_ref"]
            and incident.revision == origin.get("evidence_revision", origin.get("recovery_revision")),
            "session.interruption_changed")
    return after_run, origin


def link_launcher(root, placement, plan, incident):
    binding = plan.launcher
    after_run, origin = _interrupted_exit(root, placement, binding, incident)
    ancestors = verify_launcher_runs(root, binding, after_run, origin,
                                     focus_run=plan.ancestors[0] if plan.ancestors else None,
                                     trigger_refusals=plan.trigger_refusals)
    return _link(binding, plan.purpose, ancestors)


def _preparation(start, purpose, ancestors):
    return dict(_link(start, purpose, ancestors), successor_ref=start.successor_ref, instance_id=start.instance_id)


def verify_successor_runs(root, start, after_run, origin):
    ancestors = verify_launcher_runs(root, start, after_run, origin,
                                     focus_run=start.focus_run, trigger_run=start.trigger_run,
                                     trigger_refusals=start.trigger_refusals)
    for step in start.preparations:
        link = _preparation(start, step.purpose, ancestors)
        _verified(root, step.run_id, link, preparation=step)
        ancestors.append(step.run_id)
    return ancestors


def link_preparation(root, placement, plan, incident):
    after_run, origin = _interrupted_exit(root, placement, plan.successor, incident)
    ancestors = verify_successor_runs(root, plan.successor, after_run, origin)
    return _preparation(plan.successor, plan.purpose, ancestors)
