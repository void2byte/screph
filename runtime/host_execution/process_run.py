"""Durable evidence for an application using a process resource. Never resumes an interrupted run."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import asdict
import json
from pathlib import Path
import sqlite3

from runtime.host_capture.protocol import CaptureError
from runtime.program.history import HistoryError, HistoryView, RunHistory
from runtime.program.notices import FileMailbox
from runtime.program.placement import PlacementError

from .liveness import StopReport
from .process_contract import RESOURCE, START, STOP, ProcessCommand, ProcessObservation
from .process_evidence import exit_reference
from .process_session import ProcessSession, process_lease
from .protocol import Refused, hex_string, require
from .recovery import assess
from .run import RunRecord, report_failure, write_document
from .session import supervising
from .session_plan import StartedProcess
from .verification import interrupted_run, interruption_ancestors
from .window_plan import LauncherBinding


def _versions(state):
    return {key: state[key] for key in ("placement", "grant", "after_run", "interruption")}


def _closed(root, run_id):
    """Use only the exact terminal status and its journal, never a 'latest' file or copied status."""
    require(hex_string(run_id, 32), "process.observation_required")
    directory = Path(root).absolute() / run_id
    try:
        require(all((directory / name).resolve() == directory / name
                    for name in ("status.json", "history.sqlite3", "STOP")), "process.invalid_history")
        require(not (directory / "STOP").exists(), "execution.stopped")
        state = json.loads((directory / "status.json").read_bytes())
        require(state["run_id"] == run_id and state["terminal"] is True and state["ok"] is True
                and state["cleanup_complete"] is True and state["revoked"] is True, "process.invalid_history")
        report = StopReport.read(state["stop_report"], state["grant"])
        require(report.reason == "execution.finished" and report.cancellation == "returned"
                and report.release != "unknown", "process.invalid_history")
        page = HistoryView(directory / "history.sqlite3", run_id=run_id).events(limit=6)
        events = page["events"]
        require(not page["more"] and events and page["versions"] == _versions(state)
                and all(event["session_id"] == state["session_id"] for event in events)
                and events[-1]["data"]["observation"] == state["process"]
                and report.command_id == events[-1]["data"].get("command_id"), "process.invalid_history")
        return state, events, ProcessObservation.read(state["process"], state["grant"])
    except (OSError, KeyError, TypeError, ValueError, sqlite3.Error, HistoryError):
        raise Refused("process.invalid_history") from None


def observed_run(root, run_id, placement):
    state, events, observation = _closed(root, run_id)
    expected = placement.describe()
    expected["executor"]["operations"] = []
    require(state.get("status") == "observed" and state["placement"] == expected
            and not state["after_run"] and not state["interruption"] and len(events) == 1
            and events[0]["phase"] == "observation" and events[0]["data"].get("status") == "observed"
            and not events[0]["data"].get("command_id"), "process.invalid_history")
    return observation


def _confirmed(root, run_id, *, client_id, node, slot, scopes):
    """Match the observation and every settled command against the exact closed execution."""
    state, events, after = _closed(root, run_id)
    try:
        executor = state["placement"]["executor"]
        operations = executor["operations"]
        require(state.get("status") == "confirmed" and hex_string(state["after_run"], 32)
                and executor["resource"] == RESOURCE and executor["node"] == node
                and executor["slot"] == slot and executor["client_id"] == client_id
                and operations in scopes
                and len(events) == 3 * len(operations), "process.wrong_successor")
        initial, reads, previous = _closed(root, state["after_run"])
        require(initial["status"] == "observed" and len(reads) == 1 and reads[0]["phase"] == "observation"
                and initial["placement"] == dict(state["placement"], executor=dict(executor, operations=[])),
                "process.invalid_history")
        commands = []
        for pos, operation in enumerate(operations):
            batch = events[pos * 3:pos * 3 + 3]
            intent, returned, confirmed = (event["data"] for event in batch)
            command_id = intent["command_id"]
            require([event["phase"] for event in batch] == ["intent", "receipt", "confirmation"]
                    and len({event["step_id"] for event in batch}) == 1
                    and all(event["data"]["operation"] == operation and event["data"]["command_id"] == command_id
                            for event in batch) and command_id not in commands
                    and returned["status"] == "completed" and confirmed["status"] == "confirmed",
                    "process.invalid_history")
            before = ProcessObservation.read(intent["observation"], state["grant"])
            require(before.same_instance(previous), "process.instance_changed")
            command = ProcessCommand(command_id, batch[0]["step_id"], run_id, operation, before)
            previous = ProcessObservation.read(confirmed["observation"], state["grant"])
            command.check_result(previous, returned["evidence"]["boundary_ns"])
            commands.append(command_id)
        require(previous == after and state["result"]["commands"] == commands, "process.invalid_history")
        return state, commands[-1], after
    except (AttributeError, IndexError, KeyError, TypeError, ValueError):
        raise Refused("process.invalid_history") from None


def confirmed_start(root, run_id, *, client_id, node, slot):
    state, command, after = _confirmed(root, run_id, client_id=client_id, node=node, slot=slot,
                                      scopes=([START], [STOP, START]))
    start = StartedProcess(node, slot, client_id, run_id, state["grant"], command,
                           after.instance_id, after.previous_instance_id)
    return start, state["after_run"], state["interruption"]


def _reviewed_exit(root, binding):
    """Match an owner's independent late-exit decision to the unchanged negative host receipt."""
    run_id = binding.stop_run
    directory = Path(root).absolute() / run_id
    try:
        require(all((directory / name).resolve() == directory / name
                    for name in ("status.json", "receipt.json", "history.sqlite3", "STOP")), "process.invalid_history")
        require(not (directory / "STOP").exists(), "execution.stopped")
        state = json.loads((directory / "status.json").read_bytes())
        require(state == json.loads((directory / "receipt.json").read_bytes())
                and state["run_id"] == run_id and state["terminal"] is True and state["ok"] is False
                and state["status"] == "blocked" and state["reason"] == "process.exit_unconfirmed"
                and state["cleanup_complete"] is True and state["revoked"] is True and not state["link_failure"]
                and state["retry_permitted"] is False and state["grant"] == binding.grant
                and state["command_id"] == binding.command_id, "process.invalid_history")
        executor = state["placement"]["executor"]
        require(executor["resource"] == RESOURCE and executor["operations"] == [STOP]
                and executor["client_id"] == binding.client_id and executor["release"] == state["release"]
                and executor["node"] == binding.node and executor["slot"] == binding.slot, "process.wrong_successor")
        initial, reads, previous = _closed(root, state["after_run"])
        require(initial["status"] == "observed" and len(reads) == 1 and reads[0]["phase"] == "observation"
                and initial["placement"] == dict(state["placement"], executor=dict(executor, operations=[])),
                "process.invalid_history")
        page = HistoryView(directory / "history.sqlite3", run_id=run_id).events(limit=3)
        events = page["events"]
        require(not page["more"] and page["versions"] == _versions(state)
                and [event["phase"] for event in events] == ["intent", "receipt"]
                and len(state["events"]) == 2 and events[0]["step_id"] == events[1]["step_id"],
                "process.invalid_history")
        for event, projection, status in zip(events, state["events"], ("incomplete", "unknown"), strict=True):
            require(event["session_id"] == projection["session_id"] == state["session_id"]
                    and projection["run_id"] == run_id and event["step_id"] == projection["step_id"]
                    and event["phase"] == projection["phase"] and event["data"]["operation"] == projection["operation"] == STOP
                    and event["data"]["command_id"] == projection["command_id"] == binding.command_id
                    and event["data"]["status"] == projection["status"] == status, "process.invalid_history")
        observation = events[0]["data"]["observation"]
        returned = events[1]["data"]
        require(observation == state["events"][0]["process"] and returned["confirmation_required"] is True
                and returned["reason"] == state["reason"] and returned["evidence"] == state["events"][1]["evidence"],
                "process.invalid_history")
        before = ProcessObservation.read(observation, binding.grant)
        require(before.same_instance(previous) and before.instance_id == binding.previous_instance_id,
                "process.instance_changed")
        command = ProcessCommand(binding.command_id, events[0]["step_id"], run_id, STOP, before)
        receipt = dict(id=command.id, status="unknown", evidence=returned["evidence"])
        require(binding.exit_review == exit_reference(command, release=state["release"], generation=state["session_id"],
                                                       receipt=receipt, termination=state["stop_report"]),
                "session.exit_unverified")
        return state
    except (OSError, KeyError, TypeError, ValueError, sqlite3.Error, HistoryError):
        raise Refused("process.invalid_history") from None


def confirmed_exit(root, successor, *, client_id, node, slot):
    """An observed successor needs a stop-only run linked to this exact interrupted instance."""
    require(isinstance(successor, LauncherBinding) and (successor.node, successor.slot, successor.client_id)
            == (node, slot, client_id), "process.wrong_successor")
    if successor.exit_review:
        state = _reviewed_exit(root, successor)
    else:
        state, command, after = _confirmed(root, successor.stop_run, client_id=client_id, node=node, slot=slot,
                                           scopes=([STOP],))
        require(command == successor.command_id and state["grant"] == successor.grant
                and after.instance_id is None and after.previous_instance_id == successor.previous_instance_id,
                "process.wrong_successor")
    origin = state["interruption"]
    require(isinstance(origin, dict) and origin.get("previous_run") == successor.previous_run
            and origin.get("previous_release") == successor.previous_release
            and origin.get("previous_instance") == successor.previous_instance_id, "process.wrong_successor")
    evidence = interrupted_run(root, run_id=successor.previous_run, client_id=client_id, node=node, slot=slot,
                               revision=origin.get("evidence_revision", origin.get("recovery_revision")),
                               interruption_ref=origin.get("interruption_ref"))
    require(origin == evidence, "session.interruption_changed")
    return state["after_run"], origin


def confirmed_successor(root, run_id, window, previous):
    """Link the new, separately approved window to the specific confirmed start after this interruption."""
    start, after_run, origin = confirmed_start(root, run_id, node=window.node, slot=window.slot,
                                               client_id=window.verification.client_id)
    require(isinstance(origin, dict) and origin and all(previous.get(k) == v for k, v in origin.items())
            and origin.get("previous_run") == previous["previous_run"]
            and start.instance_id == window.instance_id and start.previous_instance_id == previous["previous_instance"],
            "process.wrong_successor")
    return dict(run_id=run_id, after_run=after_run, command_id=start.command_id, instance_id=start.instance_id)


class ProcessRun(RunRecord):
    """A read-only observation, one operation or a checked sequence chosen by the application."""

    def _record(self, step, phase, **fields):
        session = self.state["session_id"]
        self._history.append(step, session, phase, **fields)
        event = dict(run_id=self.run_id, session_id=session, step_id=step, phase=phase, frame_id=None,
                     command_id=fields.get("command_id"), operation=fields["operation"], status=fields["status"])
        if "evidence" in fields:
            event["evidence"] = fields["evidence"]
        if "observation" in fields:
            event["process"] = fields["observation"]
        self.state["events"].append(event)
        self._publish(status=fields["status"], phase=phase, command_id=event["command_id"])

    @contextmanager
    def open(self, access, *, after_run=None, interrupted=None, validate=None):
        """The application may additionally bind this transition to a specific interrupted window run."""
        require(not self._opened, "process.already_opened")
        self._opened = True
        self.checkpoint()
        binding = self.placement.binding
        require(bool(binding.operations) == bool(after_run), "process.observation_required")
        previous = None
        if after_run:
            previous = observed_run(self.directory.parent, after_run, self.placement)
            self._link_stop(after_run)
            previous.permits(binding.operations[0])
        origin = None
        if interrupted is not None:
            require(previous is not None, "process.observation_required")
            run_id, interruption = interrupted
            plan = binding.plan
            origin = interrupted_run(self.directory.parent, run_id=run_id, client_id=plan.client_id,
                                     node=plan.node, slot=plan.slot, revision=interruption.revision,
                                     interruption_ref=interruption.reference)
            for ancestor in interruption_ancestors(origin):
                self._link_stop(ancestor)
            require((previous.instance_id or previous.previous_instance_id) == origin["previous_instance"],
                    "process.wrong_predecessor")
        self._publish(status="opening", after_run=after_run, release=binding.plan.release, interruption=origin)

        def checkpoint():
            self.checkpoint()
            if validate is not None:
                validate(previous, origin)
            self.checkpoint()

        checkpoint()
        lease = None
        try:
            with process_lease(access, binding, self.run_id) as lease:
                grant = lease.grant
                self._publish(status="active", grant=grant.identity, session_id=grant.generation)
                with RunHistory(self.directory / "history.sqlite3", run_id=self.run_id,
                                versions=_versions(self.state)) as self._history:
                    self._history.claim_session(grant.generation)
                    session = ProcessSession(lease, expected=previous, checkpoint=checkpoint, record=self._record)
                    with supervising(session, self.stopped):
                        yield session
                        checkpoint()
        finally:
            if lease is not None:
                report = lease.stop_report
                self._publish(revoked=lease.revoked, cleanup_complete=bool(lease.revoked and report
                              and report.cancellation == "returned" and not lease.link_failure),
                              stop_report=asdict(report) if report else None, link_failure=lease.link_failure)

    def complete(self):
        self.checkpoint()
        state = self.state
        stop = state.get("stop_report")
        require(state["cleanup_complete"] and stop and stop["reason"] == "execution.finished"
                and stop["release"] != "unknown", "process.cleanup_unconfirmed")
        operations = self.placement.binding.operations
        events = state["events"]
        confirmed = [e for e in events if e["status"] == "confirmed"]
        require(events and tuple(e["operation"] for e in confirmed) == operations
                and ((not operations and len(events) == 1 and events[0]["status"] == "observed")
                     or (operations and events[-1]["status"] == "confirmed"))
                and stop["command_id"] == events[-1]["command_id"], "process.not_confirmed")
        status = "confirmed" if operations else "observed"
        observation = ProcessObservation.read(events[-1]["process"], state["grant"])
        result = dict(state=observation.state, instance_id=observation.instance_id,
                      commands=[e["command_id"] for e in confirmed], window_verified=False)
        self._finish(ok=True, status=status, process=asdict(observation), result=result)

    def fail(self, error):
        reason = error.code if isinstance(error, (Refused, CaptureError, PlacementError)) else "process.failed"
        stopped = self.stopped() or reason == "execution.stopped"
        if stopped:
            reason = "execution.stopped"
        owner = dict(node=self.placement.binding.plan.node, resource=RESOURCE)
        command, review, recovery = assess(self.state, reason, owner=owner)
        fields = {}
        if not stopped or review or recovery.checks[0] == "verify_owner_stop":
            sink = FileMailbox(self.directory / "mailbox", "runtime", "observer")
            fields["notice"] = asdict(report_failure(sink, self.run_id, code=reason, recovery=recovery))
        self._finish(ok=False, status="stopped" if stopped else "blocked", reason=reason, command_id=command,
                     recovery=recovery.describe(), review=review, **fields)

    def _finish(self, **fields):
        final = dict(fields, terminal=True, retry_permitted=False)
        write_document(self.receipt, dict(self.state, **final))
        self._publish(**final)
