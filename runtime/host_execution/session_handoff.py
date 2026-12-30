"""Resume only from a proved process identity, a fresh observation and a closed read lease."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import asdict, dataclass
import json
from pathlib import Path
from time import monotonic_ns

from runtime.host_capture.protocol import token
from runtime.program.history import HistoryError, HistoryView

from .application import WindowRun
from .attempts import ResumeBinding
from .launcher_handoff import verify_successor_runs
from .liveness import StopReport
from .process_run import confirmed_exit, confirmed_start
from .protocol import Refused, hex_string, require
from .run import write_document
from .session_plan import ExternalSuccessor, RetainedWindow, SessionRequest, SessionWindow
from .verification import interrupted_run, interruption_ancestors
from .window_identity import read_document


def _start_document(start):
    row = asdict(start)
    if isinstance(start, ExternalSuccessor):
        row["rejected_runs"] = list(row["rejected_runs"])
        row["trigger_refusals"] = list(row["trigger_refusals"])
        row["preparations"] = list(row["preparations"])
    return row


@dataclass(frozen=True, slots=True)
class SessionHandoff:
    """A portable request plus local links to previous STOPs, never a new command capability."""

    request: SessionRequest
    after_run: str | None
    interruption: dict | None

    @classmethod
    def load(cls, root, placement, *, title_prefix, width, height, revision, process_run, interruption,
             reconciled_state=None):
        require(placement.resource is None, "session.observation_required")
        start, after_run, origin = confirmed_start(root, process_run, client_id=placement.client_id,
                                                  node=placement.capture_node, slot=placement.source)
        return cls._transition(root, SessionRequest(start, title_prefix, width, height, revision),
                               after_run, origin, interruption, reconciled_state)

    @classmethod
    def external(cls, root, placement, *, title_prefix, width, height, revision, successor, interruption,
                 reconciled_state=None):
        """A local owner witnessed a launch after a stop. Never send a start or infer one from a PID."""
        require(placement.resource is None, "session.observation_required")
        try:
            start = ExternalSuccessor.read(read_document(Path(successor).absolute()))
        except (OSError, ValueError, TypeError, Refused):
            raise Refused("session.invalid_successor") from None
        after_run, origin = confirmed_exit(root, start, client_id=placement.client_id,
                                           node=placement.capture_node, slot=placement.source)
        verify_successor_runs(root, start, after_run, origin)
        return cls._transition(root, SessionRequest(start, title_prefix, width, height, revision),
                               after_run, origin, interruption, reconciled_state)

    @classmethod
    def _transition(cls, root, request, after_run, origin, interruption, reconciled_state):
        start = request.start
        if origin and origin.get("recovery_grant"):
            require(interruption is None and reconciled_state is not None, "session.interruption_changed")
            interruption = reconciled_state
        require((origin is None) == (interruption is None), "session.interruption_changed")
        if origin is not None:
            require(isinstance(origin, dict) and origin.get("previous_instance") == start.previous_instance_id,
                    "session.wrong_predecessor")
            expected = interrupted_run(root, run_id=origin.get("previous_run"), client_id=start.client_id,
                                       node=start.node, slot=start.slot, revision=interruption.revision,
                                       interruption_ref=interruption.reference)
            require(expected == origin, "session.interruption_changed")
        return cls(request, after_run, origin)

    @classmethod
    def current(cls, root, placement, *, title_prefix, width, height, revision, current_run, interruption):
        """Only an explicitly reconciled first grant can request qualification of its surviving surface."""
        require(placement.resource is None and interruption is not None, "session.observation_required")
        origin = interrupted_run(root, run_id=current_run, client_id=placement.client_id,
                                 node=placement.capture_node, slot=placement.source,
                                 revision=interruption.revision, interruption_ref=interruption.reference)
        require(origin.get("recovery_grant"), "session.invalid_predecessor")
        start = RetainedWindow(placement.capture_node, placement.source, placement.client_id, current_run,
                               origin["previous_release"], origin["recovery_grant"],
                               origin["previous_instance"], origin["resolution_ref"])
        return cls(SessionRequest(start, title_prefix, width, height, revision), None, origin)

    def write_request(self, path):
        try:
            with Path(path).open("x", encoding="utf-8") as file:
                json.dump(asdict(self.request), file, allow_nan=False, indent=2)
        except FileExistsError:
            raise Refused("window.plan_exists") from None
        except OSError:
            raise Refused("window.plan_write_failed") from None
        return dict(authorized=False, operations=[], real_input=False, **self.request.start.reference())

    def approved(self, path):
        try:
            path = Path(path).absolute()
            require(path.is_file() and path.resolve() == path and path.stat().st_size <= 16384, "session.invalid_window")
            plan = SessionWindow.from_document(json.loads(path.read_bytes()))
        except (OSError, ValueError):
            raise Refused("session.invalid_window") from None
        require(plan.request == self.request, "session.wrong_assignment")
        return plan

    @property
    def ancestors(self):
        chain = interruption_ancestors(self.interruption)
        if isinstance(self.request.start, RetainedWindow):
            require(self.after_run is None and chain and self.request.start.window_run == chain[0],
                    "session.invalid_predecessor")
            return list(chain)
        start = self.request.start
        if isinstance(start, ExternalSuccessor):
            return [self.after_run, start.stop_run, *start.rejected_runs, *((start.exit_run,) if start.exit_run else ()),
                    *start.launcher_runs, *start.preparation_runs, *chain]
        return [self.after_run, start.process_run, *chain]

    def describe(self):
        return dict(start=_start_document(self.request.start), after_run=self.after_run, interruption=self.interruption,
                    resume_commands=False, retry_permitted=False)


def _observation(directory, run_id, step, session):
    page = HistoryView(directory / "history.sqlite3", run_id=run_id).step(step, session_id=session, limit=12)
    rows = [e["data"] for e in page["events"] if e["phase"] == "observation"]
    require(not page["more"] and len(rows) == 1 and not rows[0]["command_id"]
            and rows[0]["values"].get("session_ready") is True
            and token(rows[0]["values"].get("session_mode")), "session.readiness_unproved")
    return rows[0], page["events"]


def _resume_request(session_run, origin):
    """This reference selects work for a future approval, without granting input or starting a run."""
    if not origin or "checkpoint_ref" not in origin:
        return None
    return asdict(ResumeBinding(origin["previous_run"], session_run, origin["checkpoint_ref"]))


class SessionRun(WindowRun):
    """The application recognizes readiness. Runtime controls freshness, closure and the commit boundary."""

    _restoring = True

    def __init__(self, root, placement, *, scenario, scope):
        super().__init__(root, placement, scenario=scenario, scope=scope)
        self._history = self._qualified = self._deadline = None

    @contextmanager
    def open(self, route, plan, *, handoff, markup_revision):
        require(isinstance(plan, SessionWindow) and plan.request == handoff.request
                and self.placement.client_id == plan.start.client_id, "session.wrong_assignment")
        for run in handoff.ancestors:
            self._link_stop(run)
        self._publish(handoff=handoff.describe(), retry_permitted=False)
        try:
            with super().open(route, plan, markup_revision=markup_revision):
                yield self
                require(self._qualified is not None, "session.readiness_unproved")
        except BaseException:
            self._close_history()
            raise

    def _close_history(self):
        if self._history is not None:
            self._history.close()

    def fail(self, error, **kwargs):
        self._close_history()
        super().fail(error, **kwargs)

    def bind_observations(self, *, revision, stages, versions, context):
        require(len(stages) == 1, "session.observation_required")
        return super().bind_observations(revision=revision, stages=stages, versions=versions,
                                         context=dict(context, handoff=self.state["handoff"]))

    def qualify(self, view):
        """Seal the final recognized frame while the exact surface is still leased."""
        instance = self.identify_frame(view)
        step = self.last
        require(self._sequence and self._qualified is None and step and step.frame == view.frame_ref
                and instance == self._plan.start.instance_id and not self._plan.operations
                and len(self.state["events"]) <= self._plan.max_frames, "session.wrong_frame")
        self._history = self._sequence.seal(step)
        observation, _ = _observation(self.directory, self.run_id, step.step_id, step.session_id)
        before = monotonic_ns()
        proof = self._link.executor.attest_window(view.frame_ref, instance)
        # A local duration starting before the exchange is conservative, even with unsynchronized clocks.
        self._deadline = before + proof["valid_for_ns"]
        frame = observation["frame"]
        require(frame["frame_id"] == proof["frame"]["frame"] and frame["xxh3_128"] == proof["frame"]["xxh3_128"]
                and frame["sequence"] == proof["frame"]["sequence"]
                and frame["captured_at_ns"] == proof["frame"]["timestamp"], "session.wrong_frame")
        self._check_commit()
        self._qualified = dict(step_id=step.step_id, frame_id=frame["frame_id"], instance_id=instance,
                               mode=observation["values"]["session_mode"], proof=proof)
        self._history.append(step.step_id, step.session_id, "window_confirmed", status="observed",
                             qualification=self._qualified)
        self._publish(status="window_confirmed", qualification=self._qualified)

    def _check_commit(self):
        self.checkpoint()
        require(self._deadline is not None and monotonic_ns() < self._deadline, "session.proof_expired")

    def complete(self, *, plan, result, receipt, commit):
        """The caller atomically replaces application state under its existing exclusive client reservation."""
        try:
            self._commit(plan, result, receipt, commit)
        finally:
            self._close_history()

    def _commit(self, plan, result, receipt, commit):
        self._settled()
        require(self._qualified is not None and self._qualified["step_id"] == self.last.step_id
                and self.state["release"] == plan.release and self.state.get("transition") is None
                and not self.state["link_failure"] and not self.last.command_id, "session.readiness_unproved")
        self._check_commit()
        step, session = self.last.step_id, self.last.session_id
        self._history.append(step, session, "session_intent", status="incomplete", qualification=self._qualified)
        self._publish(status="committing", transition="pending")
        # A private reference, usable only after status and history both confirm the commit.
        write_document(self.directory / "session-window.json", asdict(plan))
        self._check_commit()
        checked = False

        def before_publish():
            nonlocal checked
            require(not checked, "session.commit_reused")
            self._check_commit()
            checked = True

        # The application returns an opaque reference after rereading the durable state.
        reference = commit(before_publish)
        require(checked and hex_string(reference), "session.commit_unverified")
        self._history.append(step, session, "session_committed", status="confirmed",
                             qualification=self._qualified, state_ref=reference)
        final = dict(status="session_restored", transition="committed", state_ref=reference,
                     qualification=self._qualified,
                     handoff=self.state["handoff"], retry_permitted=False, cleanup_complete=True)
        request = _resume_request(self.run_id, self.state["handoff"]["interruption"])
        if request:
            final["resume_request"] = request
        write_document(self.receipt, dict(receipt, run_id=self.run_id, **final))
        self._publish(ok=True, terminal=True, result=result, **final)


@dataclass(frozen=True, slots=True)
class RestoredWindow:
    spec: dict
    ancestors: tuple[str, ...]
    state_ref: str
    interruption: dict | None


def restored_binding(root, run_id, placement, spec):
    """Select a private process reference for a new plan. The old approval confers no further rights."""
    require(hex_string(run_id, 32), "session.invalid_run")
    directory = Path(root).absolute() / run_id
    try:
        require(all((directory / name).resolve() == directory / name
                    for name in ("status.json", "history.sqlite3", "session-window.json", "STOP")),
                "session.invalid_history")
        state = json.loads((directory / "status.json").read_bytes())
        plan = SessionWindow.from_document(json.loads((directory / "session-window.json").read_bytes()))
        start = plan.start
        require(state["run_id"] == run_id and state["terminal"] is True and state["ok"] is True
                and state["status"] == "session_restored" and state["transition"] == "committed"
                and state["cleanup_complete"] is True and state["revoked"] is True and hex_string(state["state_ref"])
                and state["release"] == plan.release and state["handoff"]["start"] == _start_document(start)
                and start.client_id == placement.client_id and plan.node == placement.capture_node
                and plan.slot == placement.source and (plan.width, plan.height) == (spec["width"], spec["height"]),
                "session.invalid_history")
        stop = StopReport.read(state["stop_report"], state["grant"])
        require(stop.reason == "execution.finished" and stop.cancellation == "returned"
                and not stop.command_id, "session.invalid_history")
        qualified = state["qualification"]
        row, events = _observation(directory, run_id, qualified["step_id"], state["session_id"])
        require(qualified["instance_id"] == plan.instance_id == state["bound_source"]["instance_id"]
                and row["frame"]["frame_id"] == qualified["frame_id"]
                and row["values"]["session_mode"] == qualified["mode"]
                and [event["phase"] for event in events[-3:]] == [
                    "window_confirmed", "session_intent", "session_committed"]
                and all(event["data"]["qualification"] == qualified for event in events[-3:])
                and events[-1]["data"]["state_ref"] == state["state_ref"]
                and events[0]["data"]["context"]["handoff"] == state["handoff"]
                and events[0]["data"]["context"]["release"] == plan.release, "session.invalid_history")
        if isinstance(start, RetainedWindow):
            saved = state["handoff"]["interruption"]
            origin = interrupted_run(root, run_id=start.window_run, client_id=start.client_id, node=plan.node,
                                     slot=plan.slot, revision=saved["recovery_revision"],
                                     interruption_ref=saved["interruption_ref"])
            require((start.instance_id, start.release, start.grant, start.resolution_ref) == (
                origin["previous_instance"], origin["previous_release"], origin["recovery_grant"],
                origin["resolution_ref"]), "session.invalid_predecessor")
            handoff = SessionHandoff(plan.request, None, origin)
        elif isinstance(start, ExternalSuccessor):
            after, origin = confirmed_exit(root, start, node=plan.node, slot=plan.slot,
                                           client_id=placement.client_id)
            verify_successor_runs(root, start, after, origin)
            handoff = SessionHandoff(plan.request, after, origin)
        else:
            current, after, origin = confirmed_start(root, start.process_run, node=plan.node, slot=plan.slot,
                                                     client_id=placement.client_id)
            require(current == start, "session.invalid_history")
            handoff = SessionHandoff(plan.request, after, origin)
        origin = handoff.interruption
        require(handoff.request == plan.request and handoff.describe() == state["handoff"]
                and state.get("resume_request") == _resume_request(run_id, origin), "session.invalid_history")
        ancestors = (run_id, *handoff.ancestors)
        require(all(hex_string(r, 32) and not (directory.parent / r / "STOP").exists() for r in ancestors),
                "execution.stopped")
        return RestoredWindow(dict(spec, pid=plan.pid, created_at=plan.created_at), ancestors, state["state_ref"], origin)
    except (OSError, KeyError, TypeError, ValueError, IndexError, HistoryError):
        raise Refused("session.invalid_history") from None
