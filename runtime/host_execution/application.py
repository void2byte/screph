"""Application-side owner for one assigned window run, on either program node."""

from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
import json
from pathlib import Path

from runtime.host_capture.protocol import CaptureError
from runtime.portable_values import valid_code
from runtime.program.clients import Client
from runtime.program.commands import ProcessExitCondition
from runtime.program.history import RunHistory
from runtime.program.notices import FileMailbox
from runtime.program.observations import ObservationSequence
from runtime.program.placement import Placement, PlacementError
from runtime.program.readiness import ReadinessWait
from runtime.program.session import ObservationRefused
from runtime.sources import SourceSpec

from . import window_route
from .continuation import ScenarioProgress
from .milestones import MilestoneProgress
from .protocol import Refused, require
from .attempt_review import input_pause, reviewable
from .recovery import assess
from .verification import Interruption, interruption_ancestors, predecessor, request_fields
from .run import RunRecord, activity_event, report_failure, run_step, write_document
from .session import supervising
from .session_plan import PreparationWindow, SessionWindow
from .window_commands import WindowCommands, check_window_assignment
from .window_plan import PLAN_BYTES, ExitWindow, LauncherWindow, ResumedWindow, WindowPlan


def _check_access(placement, access):
    if access not in ("observe", "focus", "input"):
        raise PlacementError("placement.invalid_access")
    if (access != "observe") != (placement.resource is not None):
        raise PlacementError("placement.executor_required" if access != "observe" else "placement.unexpected_executor")


@dataclass(frozen=True, slots=True, repr=False)
class WindowInstallation:
    """A private installation alone grants no access. Resolve the saved scenario before selecting input."""

    placement: Placement
    route: window_route.LocalWindow | window_route.ResidentWindow
    spec: dict
    client: Client

    def select(self, access, *, restored=None):
        _check_access(self.placement, access)
        spec = dict(restored.spec if restored is not None else self.spec)
        if access != "input":
            spec["backend"] = None
        elif spec.get("backend") is None:
            raise PlacementError("placement.invalid_window")
        return self.placement, self.route, spec, self.client


def window_installation(document, deployment, *, from_session=False, requested=None):
    """Match the portable assignment to a private installation before opening a device."""
    if not isinstance(deployment, dict) or "node" not in deployment:
        raise PlacementError("placement.missing_node")
    placement = Placement.from_document(document, local_node=deployment["node"])
    if requested is not None:
        _check_access(placement, requested)
    # Aliases select an enrolled owner, never a second installation or a different channel.
    client = Client.resolve(placement.capture_node)
    placement = replace(placement, capture_node=client.node, client_id=client.id)
    windows = deployment.get("windows")
    if not isinstance(windows, dict) or not isinstance(windows.get(placement.capture_node), dict):
        raise PlacementError("placement.missing_window")
    client.check_mapping(windows)
    spec = dict(windows[placement.capture_node])
    installation = spec.pop("installation", None)
    if not isinstance(installation, dict):
        raise PlacementError("placement.missing_installation")
    try:
        route = window_route.window_route(placement, installation)
    except (OSError, KeyError, TypeError, ValueError):
        raise PlacementError("placement.invalid_installation") from None
    spec.setdefault("backend", None)
    # A client installation can supply the device alone. The program discovers
    # live surfaces later. Legacy plan creation still requires a concrete target.
    if set(spec) == {"backend"} and (from_session or requested is None):
        if spec["backend"] not in (None, "hid", "serial", "faker_input"):
            raise PlacementError("placement.invalid_window")
        return WindowInstallation(placement, route, spec, client)
    if from_session:
        # A confirmed start supplies the private identity. Never fall back to the installation's earlier PID.
        spec.pop("pid", None)
        spec.pop("created_at", None)
    keys = {"width", "height", "backend"}
    if set(spec) != (keys if from_session else keys | {"pid", "created_at"}):
        raise PlacementError("placement.invalid_window")
    return WindowInstallation(placement, route, spec, client)


def assigned_window(document, deployment, *, access, from_session=False):
    """Select a known role before reading a device or admitting an ordinary run."""
    return window_installation(document, deployment, from_session=from_session, requested=access).select(access)


def describe_window(placement: Placement, plan: WindowPlan):
    """Report the requested roles and typed operations without opening or authorizing a window."""
    resource = plan.resource if plan.operations else None
    require((plan.node, plan.slot, resource) == (placement.capture_node, placement.source, placement.resource),
            "window.assignment_changed")
    capabilities = [op.describe() for op in plan.permitted]
    summary = dict(placement=placement.describe(), release=plan.release, backend=plan.backend,
                   operations=plan.operations, conditions=plan.conditions, capabilities=capabilities)
    if isinstance(plan, ResumedWindow):
        summary.update(resume=asdict(plan.resume), admission=plan.admission, previous=plan.previous)
    return summary


def write_window_plan(path, placement: Placement, plan: WindowPlan):
    """Write a new private plan once. Return only the description safe for the caller's status."""
    summary = describe_window(placement, plan)
    data = json.dumps(asdict(plan), indent=2, allow_nan=False).encode("ascii")
    require(len(data) <= PLAN_BYTES, "window.plan_too_large")
    try:
        with Path(path).open("xb") as output:
            output.write(data)
    except FileExistsError:
        raise Refused("window.plan_exists") from None
    except OSError:
        raise Refused("window.plan_write_failed") from None
    return summary


@dataclass(frozen=True, slots=True)
class BoundWindowSource:
    """Public identity for project caches and persistent checks. Carries no device or command port."""

    session_id: str
    spec: SourceSpec
    instance_id: str

    @classmethod
    def from_link(cls, plan, link, run_id):
        check_window_assignment(plan, link, run_id)
        binding = link.binding
        require(link.session_id == binding.session_id and link.spec.source_id == binding.spec().source_id
                and link.spec.details.get("capture") == asdict(binding), "window.binding_changed")
        # A new grant or capture session must not clear state for a still-running client.
        # The checked release covers the private process identity verified by the window owner.
        return cls(binding.session_id, link.spec, plan.instance_id)


class WindowRun(RunRecord):
    """One run directory, leased window, STOP and incident queue. Policy stays in the application."""

    _finished = "window.run_finished"
    _restoring = False

    def __init__(self, root, placement, *, scenario, scope):
        super().__init__(root, placement, scenario=scenario, scope=scope)
        self.last = None
        self._source = self._plan = self._link = None
        self._bound = False
        self._recovery_focus = None
        self._progress = None
        self._program = None
        self._sequence = None

    def checkpoint(self):
        """Stop a waiting caller on loss of control, even without an outstanding I/O request."""
        super().checkpoint()
        if self._link is not None:
            lease = self._link.executor
            require(not lease.wait_stopped(0), lease.link_failure or "execution.stopped")

    def track(self, progress: ScenarioProgress):
        require(not self._opened and not self._restoring and self._progress is None
                and progress.definition.workspace.runs.absolute() == self.directory.parent.absolute()
                and (progress.placement, progress.scenario, progress.scope)
                == (self.placement, self.state["scenario"], self.state["scope"]), "resume.wrong_run")
        if progress.resume:
            require(self.state.get("session_run") == progress.resume["session_run"], "resume.wrong_session")
            for ancestor in progress.ancestors:
                self._link_stop(ancestor)
            self.checkpoint()
            self._publish(resume=progress.resume)
        self._progress = progress
        self._publish(progress=progress.snapshot())

    @property
    def read_offset(self):
        return self._progress.read_offset if self._progress else 0

    def run_unit(self, unit, program, decide, confirm, record, **limits):
        """Re-observe each inherited postcondition without invoking its original decision."""
        self.checkpoint()
        if isinstance(self._progress, MilestoneProgress):
            require(self._source is not None and program is self._program, "resume.wrong_run")
        if self._progress:
            decide = self._progress.decision(unit, decide, confirm)
        step = run_step(program, decide, confirm, record, **limits)
        if self._progress and self._progress.checking and step.status == "skipped":
            require(step.reason == "resume.verified", "resume.state_changed")
        return step

    def finish_unit(self, unit, *, result_ref=""):
        if self._progress:
            self.checkpoint()
            require(self.last is not None and self._source is not None, "resume.missing_result")
            self._progress.finish(unit, self.last, result_ref=result_ref)
            self._publish(progress=self._progress.snapshot())

    def finish_milestone(self, unit, *, result_ref):
        """Close a variable sequence of effects against a private, already published result."""
        self.checkpoint()
        require(isinstance(self._progress, MilestoneProgress) and self._source is not None
                and self.last is not None, "resume.missing_result")
        self._progress.finish_milestone(unit, self.last, result_ref=result_ref)
        self._publish(progress=self._progress.snapshot())

    def recheck_milestone(self, program, verify, record, *, timeout=15):
        """An explicit read-only check precedes every resumed dynamic grant."""
        self.checkpoint()
        require(isinstance(self._progress, MilestoneProgress) and self._source is not None
                and program is self._program, "resume.wrong_run")

        def remember(step):
            record(step)
            require(self.last is step, "resume.missing_result")

        result = self._progress.recheck(program, verify, remember, self._link.executor,
                                        checkpoint=self.checkpoint, timeout=timeout)
        self._publish(progress=self._progress.snapshot())
        return result

    def link_session(self, ancestors):
        """Keep STOP ancestry without transferring the old approval, command rights or frames."""
        require(not self._opened and ancestors, "session.invalid_run")
        for run in ancestors:
            self._link_stop(run)
        self.checkpoint()
        self._publish(session_run=ancestors[0])

    @contextmanager
    def open(self, route, plan, *, markup_revision, interruption_ref=None, process_run=None,
             launcher_interruption=None, successor_interruption=None, exit_interruption=None,
             input_warning_timer=None, input_warning_ms=None):
        require(isinstance(plan, SessionWindow) == self._restoring, "session.wrong_assignment")
        if input_warning_timer is not None or input_warning_ms is not None:
            require(plan.operations and not plan.conditions, "window.input_required")
            route = window_route.with_input_warning(route, input_warning_timer=input_warning_timer,
                                                     input_warning_ms=input_warning_ms)
        require(not self._opened, "window.run_already_opened")
        require(self._progress.plan == plan if self._progress else not isinstance(plan, ResumedWindow),
                "resume.wrong_plan")
        self._opened = True
        require(process_run is None or (plan.verification and plan.verification.instance == "replacement"),
                "process.replacement_required")
        require(isinstance(plan, LauncherWindow) == (launcher_interruption is not None), "session.invalid_launcher")
        require(isinstance(plan, PreparationWindow) == (successor_interruption is not None),
                "session.invalid_preparation")
        require(isinstance(plan, ExitWindow) == (exit_interruption is not None), "session.invalid_exit")
        if isinstance(plan, (ExitWindow, LauncherWindow, PreparationWindow)):
            from .launcher_handoff import link_exit, link_launcher, link_preparation

            require(not self._progress and not self._linked_stops and interruption_ref is None
                    and markup_revision == plan.revision, "session.invalid_launcher")
            if isinstance(plan, ExitWindow):
                key = "exit_action"
                handoff = link_exit(self.directory.parent, self.placement, plan, exit_interruption)
            elif isinstance(plan, PreparationWindow):
                key = "preparation"
                handoff = link_preparation(self.directory.parent, self.placement, plan, successor_interruption)
            else:
                key = "launcher"
                handoff = link_launcher(self.directory.parent, self.placement, plan, launcher_interruption)
            for ancestor in handoff["ancestors"]:
                self._link_stop(ancestor)
            self._publish(**{key: handoff})
        if plan.verification:
            previous = predecessor(self.directory.parent, plan, self.placement, interruption_ref)
            for ancestor in interruption_ancestors(previous):
                self._link_stop(ancestor)
            if process_run is not None:
                from .process_run import confirmed_successor

                link = confirmed_successor(self.directory.parent, process_run, plan, previous)
                self._link_stop(link["run_id"])
                self._link_stop(link["after_run"])
                previous["process"] = link
            self._publish(verification=previous)
        self.checkpoint()
        require(markup_revision is None or markup_revision == plan.revision, "window.assignment_changed")
        self._publish(status="opening", markup_revision=markup_revision, **describe_window(self.placement, plan))
        # A Windows reader can hold the old status until publication completes.
        self.checkpoint()
        continuing = isinstance(plan, ResumedWindow)
        if self._progress:
            ancestors = tuple(path.parent.name for path in self._linked_stops)
            self._progress.reserve(self.run_id, ancestors, publish=self._publish)
            self.checkpoint()
        link = None
        try:
            with window_route.open_window(route, self.run_id, plan) as link, supervising(link, self.stopped):
                try:
                    if self._progress:
                        self._progress.started(link.executor.grant.identity)
                        self._publish(attempt_state="started")
                    self._source = BoundWindowSource.from_link(plan, link, self.run_id)
                    self._plan, self._link = plan, link
                    if isinstance(plan, ExitWindow):
                        link.executor.exit_condition = ProcessExitCondition(plan.request.command_id, plan.instance_id)
                    binding = link.binding
                    source = dict(instance_id=self._source.instance_id, geometry=binding.geometry,
                                  width=binding.width, height=binding.height,
                                  clock=binding.clock, timestamp_origin=binding.timestamp_origin,
                                  encoding=binding.encoding)
                    self._publish(status="running", session_id=link.session_id, source_id=link.spec.source_id,
                                  bound_source=source, grant=link.executor.grant.identity,
                                  input_warning_ms=getattr(link.executor, "input_warning_ms", None))
                    yield self
                finally:
                    self._source = self._plan = self._link = self._program = None
                    if self._sequence is not None:
                        self._sequence.close()
                        self._sequence = None
        except (Refused, CaptureError) as error:
            if (continuing and link is None and not self.stopped()
                    and error.code in ("execution.resource_busy", "capture.execution.resource_busy")):
                try:
                    resolution = self._progress.confirm_busy(route)
                except (Refused, CaptureError, OSError) as exc:
                    self._publish(attempt_error=getattr(exc, "code", "resume.owner_unverified"))
                else:
                    self._publish(attempt_state="refused", resolution=resolution)
            raise
        finally:
            if link is not None:
                stop_report = link.executor.stop_report
                self._publish(cleanup_complete=link.cleanup_complete, revoked=link.executor.revoked,
                              stop_report=asdict(stop_report) if stop_report else None,
                              link_failure=link.executor.link_failure)

    @property
    def source(self) -> BoundWindowSource:
        require(self._source is not None, "window.not_open")
        return self._source

    def identify_frame(self, view) -> str:
        """Resolve a view only inside its active lease. ProgramSession separately enforces freshness."""
        from runtime.program.frames import FrameView

        self.checkpoint()
        source = self.source
        require(isinstance(view, FrameView), "window.wrong_frame")
        ref, packet, capture = view.frame_ref, view.packet, source.spec.details["capture"]
        require(ref.session_id == source.session_id and ref.source_id == source.spec.source_id
                and ref.coordinate_space_revision == capture["geometry"]
                and (packet.width, packet.height) == (capture["width"], capture["height"])
                and all(ref.metadata.get(k) == capture[k] for k in ("node", "clock", "timestamp_origin")),
                "window.wrong_frame")
        return source.instance_id

    @property
    def exit_condition(self):
        require(isinstance(self._plan, ExitWindow) and self._bound, "session.invalid_exit")
        return self._link.executor.exit_condition

    def condition(self, operation, view) -> bool:
        """Observe a resource fact attached to the current frame. No native handles cross the link."""
        try:
            self.identify_frame(view)
            require(self._bound and operation in self._plan.conditions, "execution.condition_denied")
            observed = self._link.executor.condition(operation, view.frame_ref)
            if isinstance(self._plan, (LauncherWindow, PreparationWindow)):
                self._recovery_focus = view.frame_ref if observed else None
            return observed
        except (CaptureError, Refused) as exc:
            raise ObservationRefused(exc.code) from exc

    def _claim(self, revision, context, *, commands):
        self.checkpoint()
        source = self.source
        require(not self._bound, "window.already_bound")
        require(revision == self._plan.revision and bool(self._plan.operations) == commands,
                "window.assignment_changed")
        self._bound = True
        if self._plan.verification:
            context = dict(context, verification=self.state["verification"])
        for key in ("launcher", "preparation", "exit_action"):
            if key in self.state:
                context = dict(context, **{key: self.state[key]})
        if "session_run" in self.state:
            context = dict(context, session_run=self.state["session_run"],
                           stop_ancestors=[path.parent.name for path in self._linked_stops])
        if self._progress:
            context = dict(context, contract=self._progress.contract, continuation=self._progress.resume)
        operations = [op.describe() for op in self._plan.permitted] if commands else None
        return dict(context, instance_id=source.instance_id, release=self._plan.release,
                    execute=operations, conditions=self._plan.conditions)

    def bind_program(self, *, revision, operations, recognize, history, context):
        """One program for the leased pair. Keep the link and private plan out of the application."""
        context = self._claim(revision, context, commands=True)
        require(isinstance(history, RunHistory) and history.run_id == self.run_id
                and history.path == (self.directory / "history.sqlite3").absolute(), "window.wrong_history")
        if self._progress:
            require(operations == self._progress.full.capabilities, "window.assignment_changed")
            operations = self._plan.permitted
        commands = WindowCommands(self._plan, self._link, revision=revision, operations=operations)
        program = self.placement.bind(self._link, run_id=self.run_id, recognize=recognize,
                                      history=history, context=context)
        self._program = program
        return program, commands

    def bind_observations(self, *, revision, stages, versions, context):
        context = self._claim(revision, context, commands=False)
        self._sequence = ObservationSequence(self.placement, self._link, stages=stages,
                                             history_path=self.directory / "history.sqlite3", versions=versions,
                                             context=context, checkpoint=self.checkpoint, completed=self.read_offset)
        return self._sequence

    def record(self, phase, step, *, stage=None):
        require(self._source is not None and step.run_id == self.run_id and step.session_id == self.state["session_id"],
                "execution.wrong_run")
        self.last = step
        event = dict(activity_event(step), phase=phase)
        if self._recovery_focus is not None and self._recovery_focus == step.frame:
            event["focus_observed"] = True
        if stage is not None:
            event["stage"] = self.state["stage"] = stage
        self.state["events"].append(event)
        self._publish(status=step.status, phase=phase, reason=step.reason)

    def _settled(self):
        self.checkpoint()
        require(self._source is None and self.state["cleanup_complete"] and self.state["revoked"],
                "window.cleanup_unconfirmed")
        stop = self.state["stop_report"]
        require(stop and stop["cancellation"] == "returned" and stop["release"] != "unknown",
                "window.cleanup_unconfirmed")
        require(stop["reason"] == "execution.finished", stop["reason"])
        effect = next((e for e in reversed(self.state["events"]) if e["command_id"]), None)
        require((effect is None and stop["command_id"] is None)
                or (effect and effect["status"] == "confirmed" and effect["command_id"] == stop["command_id"]),
                "execution.settlement_missing")

    def complete(self, *, status, result, receipt):
        self._settled()
        if "exit_action" in self.state:
            require(self.last is not None and self.last.status == "confirmed" and self.last.process_exit
                    and self.last.frame is None and self.last.process_exit.command_id == self.last.command_id
                    and self.last.process_exit.grant == self.state["grant"]
                    and self.last.process_exit.request_id == self.state["exit_action"]["exit"]["command_id"],
                    "session.exit_unverified")
            receipt = dict(receipt, retry_permitted=False, exit_action=self.state["exit_action"],
                           process_exit=asdict(self.last.process_exit))
        if "launcher" in self.state or "preparation" in self.state:
            key = "launcher" if "launcher" in self.state else "preparation"
            handoff = self.state[key]
            purpose = handoff["purpose"]
            require(self.last is not None and self.last.frame is not None and (
                    (purpose != "observe" and self.last.status == "confirmed" and self.last.command_id)
                    or (purpose == "observe" and len(self.state["events"]) == 1 and self.last.status == "skipped"
                        and self.last.reason == "observed" and self.state["stop_report"]["command_id"] is None)
                    or (purpose == "focus" and self.last.status == "skipped"
                        and self.state["events"][-1].get("focus_observed") is True
                        and self.state["stop_report"]["command_id"] is None)),
                    "session.launcher_unconfirmed")
            receipt = dict(receipt, retry_permitted=False, **{key: handoff})
        if "verification" in self.state:
            require(len(self.state["events"]) == 1 and self.last.status == "skipped"
                    and self.last.reason == "observed" and self.last.frame is not None,
                    "window.observation_required")
            status = self.state["verification"]["instance"] + "_observed"
            receipt = dict(receipt, status=status, verification=self.state["verification"])
        if self._progress:
            require(not self._progress.pending and not self._progress.checking, "resume.incomplete")
            if isinstance(self._progress, MilestoneProgress):
                self._progress.verify_completion(self.directory, self.state)
                self.checkpoint()
            receipt = dict(receipt, progress=self.state["progress"])
            if self._progress.resume:
                receipt.update(resume=self._progress.resume, admission=self._progress.plan.admission)
        try:
            write_document(self.receipt, dict(receipt, cleanup_complete=True))
        except OSError:
            raise Refused("window.receipt_unwritten") from None
        if self._progress:
            # Until the final receipt exists the original admission must remain reviewable.
            self._progress.consume()
        self._publish(ok=True, terminal=True, status=status, result=result)

    def fail(self, error, *, reason=None, issues=None, readiness: ReadinessWait | None = None,
             interruption: Interruption | None = None):
        """Map an exception to bounded status. Do not copy exception text or private settings."""
        if isinstance(error, (Refused, CaptureError, PlacementError)):
            reason = error.code
        if reason is None and self.last and self.last.status not in ("confirmed", "skipped"):
            reason = self.last.reason
        stop = self.state.get("stop_report") or {}
        # The final frame read may only have observed no_frame after an authenticated STOP.
        owner_stopped = (stop.get("reason") == "execution.stopped" and bool(self.state.get("grant"))
                         and stop.get("grant") == self.state["grant"])
        stopped = (self.stopped() or owner_stopped
                   or (reason == "execution.stopped" and not self.state.get("link_failure")))
        if stopped:
            reason = "execution.stopped"
        elif not valid_code(reason):
            reason = "application.failed"
        owner = None
        if self.placement.resource:
            owner = dict(node=self.placement.capture_node, resource=self.placement.resource)
        command, review, recovery = assess(self.state, reason, owner=owner, issues=issues)
        if not stopped and (self.state.get("link_failure") or (self.last and self.last.status in ("unknown", "accepted"))):
            reason = recovery.code
        observe = (isinstance(readiness, ReadinessWait) and not stopped and self._source is None
                   and recovery.cause in ("client_disconnected", "service_pause")
                   and self.state.get("revoked") and self.state["cleanup_complete"] and not review
                   and stop.get("reason") == "execution.finished" and len(recovery.checks) == 1)
        # A pause ends the physical grant but keeps the application's private checkpoint.
        # Unknown effects and incomplete release still require an incident, not a clean pause.
        handover = not stopped and input_pause(self.state, recovery.code)
        if handover:
            reason = recovery.code
        paused = handover and recovery.checks == ("await_operator",)
        status = "stopped" if stopped else "paused" if paused else "blocked"
        self._publish(ok=False, status="waiting" if observe else status, error_type=type(error).__name__,
                      reason=reason, command_id=command, review=review, recovery=recovery.describe())
        if not ((paused or stopped) and recovery.checks == ("await_operator",)):
            sink = FileMailbox(self.directory / "mailbox", "runtime", "observer")
            notice = report_failure(sink, self.run_id, code=reason, step=self.last, recovery=recovery)
            self._publish(notice=asdict(notice))
        if observe:
            result = readiness.observe(stopped=self.stopped,
                                       publish=lambda row: self._publish(readiness=row))
            stopped = result["status"] == "stopped" or self.stopped()
            if stopped:
                recovery = replace(recovery, checks=("await_operator", *recovery.checks))
            elif result["status"] == "ready":
                recovery = replace(recovery, checks=("verify_client_state",))
            if not result["cleanup_complete"]:
                recovery = replace(recovery, checks=("verify_probe_stop", *recovery.checks))
            self._publish(status="stopped" if stopped else "blocked", readiness=result,
                          recovery=recovery.describe(), reason="execution.stopped" if stopped else reason)
        # A step can already say "blocked" while the incident or service check is still being written.
        # Publish exactly one terminal snapshot together with the one-use request (or its failure).
        final = {}
        if interruption is not None and not self.stopped():
            request = request_fields(self.state, interruption.revision)
            if request:
                try:
                    write_document(self.directory / "verification-request.json", request)
                except OSError:
                    final["verification_error"] = "window.request_write_failed"
                else:
                    final.update(verification_request=request, interruption_ref=interruption.reference)
                    if self._progress:
                        try:
                            self._publish(progress=self._progress.interrupted())
                            final.update(self._progress.seal(self.directory, self.state))
                        except Refused as exc:
                            # Keep independent diagnosis and restoration available, but never offer replay.
                            final["resume_error"] = exc.code
        if (self.state.get("attempt_ref") and not self.stopped() and not final.get("verification_request")
                and reviewable(self.state)):
            final["attempt_recovery"] = self._progress.recovery(refused=self.state["attempt_state"] == "refused")
        if self._progress and "attempt_recovery" not in final:
            self._progress.retire()
        self._publish(terminal=True, **final)
