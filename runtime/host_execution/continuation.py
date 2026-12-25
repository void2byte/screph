"""Resume a settled, interrupted prefix in a new lease. No private arguments, frames or commands migrate."""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
import sqlite3

from runtime.program.checkpoints import Checkpoint, checkpoint_digest
from runtime.program.commands import Decision
from runtime.program.history import HistoryError, HistoryView

from . import attempts
from .attempt_review import preflight_review, verified_attempt
from .protocol import Refused, digest, hex_string, require
from .scenario_store import ScenarioDefinition
from .attempts import AttemptJournal, ResumeBinding, next_permit, refused
from .window_plan import ResumedWindow, WindowPlan, plan_admission


def _context(state):
    progress = state["progress"]
    return dict(contract=progress["contract"], continuation=state.get("resume"),
                instance_id=state["bound_source"]["instance_id"], release=state["release"],
                placement=state["placement"])


def seal_checkpoint(directory, state):
    """Seal the original proof and the closed history. Never infer a completed unit from a counter."""
    try:
        progress = state["progress"]
        if progress.get("kind") == "milestones":
            from .milestone_evidence import seal_milestones

            return seal_milestones(directory, state, context=_context(state))
        inherited = [Checkpoint(**row) for row in progress["carried"]]
        checked = [Checkpoint(**row) for row in progress["rechecked"]]
        local = [Checkpoint(**row) for row in progress["completed"]]
        units = progress["units"]
        actions = bool(state["operations"])
        prefix = inherited + local
        require(type(progress["interrupted_ns"]) is int and progress["interrupted_ns"] > 0, "resume.invalid_progress")
        require(not progress["ancestors"] or local, "resume.no_progress")
        require(hex_string(progress["contract"]) and len(prefix) < len(units)
                and [p.unit for p in prefix] == units[:len(prefix)]
                and progress["next"] == units[len(prefix)]
                and all(p.run_id in progress["ancestors"] and p.run_id != state["run_id"] for p in inherited)
                and [p.unit for p in checked] == [p.unit for p in inherited[:len(checked)]]
                and all(not p.command_id and p.reason == "resume.verified" for p in checked)
                and (not actions or (list(state["operations"]) == units[len(inherited):]
                                     and (not local or len(checked) == len(inherited))))
                and (actions or (not checked and all(p.reason == "observed" for p in prefix))),
                "resume.invalid_progress")
        view = HistoryView(directory / "history.sqlite3", run_id=state["run_id"])
        proof = checkpoint_digest(view, session_id=state["session_id"], context=_context(state),
                                  checkpoints=checked + local, interruption_step=state["events"][-1]["step_id"],
                                  reason=state["reason"])
        return digest(dict(history=proof, progress=progress))
    except (AttributeError, IndexError, KeyError, TypeError, ValueError, OSError, sqlite3.Error, HistoryError):
        raise Refused("resume.invalid_history") from None


class ScenarioProgress:
    """One linear series of explicitly acknowledged units. The application defines each postcondition."""

    def __init__(self, placement, plan, *, scenario, scope, definition: ScenarioDefinition, parameters, read_count=0,
                 verify_read_results=None):
        require(type(plan) is WindowPlan and not plan.verification and type(read_count) is int
                and (read_count == 0 if plan.operations else read_count > 0)
                and all(op.max_uses == 1 and (len(plan.operations) == 1 or op.order == i)
                        for i, op in enumerate(plan.capabilities)), "resume.unsupported_plan")
        require(verify_read_results is None or (read_count and callable(verify_read_results)),
                "resume.invalid_result_verifier")
        self._verify_read_results = verify_read_results
        units = plan.operations or tuple(f"read.{i+1}" for i in range(read_count))
        self._initialize(placement, plan, scenario, scope, definition, parameters, units)

    def _initialize(self, placement, plan, scenario, scope, definition, parameters, units):
        require(isinstance(definition, ScenarioDefinition), "resume.invalid_definition")
        self.definition = definition
        self.scenario, self.scope = scenario, scope
        self.placement = placement
        self.full = self.plan = plan
        self.units = units
        # Bind the full original assignment except the identity that the verified start must replace.
        template = asdict(plan)
        del template["pid"], template["created_at"]
        self.contract = digest(dict(scenario=scenario, scope=scope, parameters=parameters,
                                    definition=definition.reference, units=self.units,
                                    placement=placement.describe(), window=template))
        self.ancestors = ()
        self.attempt = 1
        self.interrupted_ns = None
        self.carried, self.rechecked, self.completed = (), [], []
        self.resume = None
        self._review = self._draft = None
        self.admission = self._reconciled_start = None

    def verify_results(self, points):
        """Check application-owned read receipts before accepting a prefix or retiring the private draft."""
        if self._verify_read_results is not None and points:
            self._verify_read_results(self.definition.workspace.runs, points)

    def interrupted(self):
        # The whole continuation family shares the first interruption, including later process changes.
        if self.interrupted_ns is None:
            self.interrupted_ns = attempts.time_ns()
        return self.snapshot()

    def seal(self, directory, state):
        """Missing private data may not yield a public, apparently usable checkpoint."""
        checkpoint = seal_checkpoint(directory, state)
        reference = self.definition.save(state["run_id"], checkpoint)
        self._retire_origin()
        return dict(checkpoint_ref=checkpoint, definition_ref=reference)

    def restore(self, restored, interrupted, *, revision, review_run=None):
        from .verification import verified_interruption

        require(restored is not None and restored.ancestors, "resume.wrong_session")
        origin = restored.interruption
        if interrupted is None:
            require(review_run is None, "resume.wrong_attempt")
            # A fresh assignment on this restoration may not silently replay a completed prefix.
            if origin:
                require(not (self.full.operations and origin.get("actions_unverified")), "resume.unverified")
                require(origin.get("started_contract") != self.contract
                        and not set(self.full.operations).intersection(origin.get("confirmed_operations", ())),
                        "resume.required")
                if self.full.operations and "checkpoint_ref" in origin:
                    binding = ResumeBinding(origin["previous_run"], restored.ancestors[0], origin["checkpoint_ref"])
                    journal = AttemptJournal(self.definition.workspace.home, binding)
                    if journal.path.exists():
                        # An earlier continuation can have acted even with no initial confirmed prefix.
                        entries = journal.entries()
                        require(not entries or not entries[0].admission.rights or
                                not set(self.full.operations).intersection(origin["assigned_operations"]),
                                "resume.required")
            return
        require(origin and origin["previous_run"] == interrupted and self.resume is None
                and (self.full.pid, self.full.created_at) == (restored.spec["pid"], restored.spec["created_at"]),
                "resume.wrong_session")
        root = self.definition.workspace.runs
        previous, progress = verified_interruption(
            root, run_id=interrupted, client_id=self.placement.client_id, node=self.plan.node, slot=self.plan.slot,
            revision=revision, interruption_ref=origin["interruption_ref"])
        require(previous == origin and progress, "resume.unverified")
        if origin.get("recovery_grant"):
            from .start_recovery import check_pending
            check_pending(self.definition.workspace, origin)
            self._reconciled_start = interrupted
        require(not progress.get("ancestors") or progress.get("completed"), "resume.no_progress")
        require("checkpoint_ref" in origin, "resume.unverified")
        require(progress["contract"] == self.contract and progress["units"] == list(self.units),
                "resume.contract_changed")
        saved = ScenarioDefinition.for_session(self.definition.workspace, restored, interrupted)
        require(saved.reference == self.definition.reference, "resume.definition_changed")
        self.interrupted_ns = progress["interrupted_ns"]
        self.attempt = progress["attempt"] + 1
        self.ancestors = tuple(dict.fromkeys((*restored.ancestors, *progress["ancestors"])))
        root = Path(root).absolute()
        require(all(hex_string(r, 32) and not (root / r / "STOP").exists() for r in self.ancestors),
                "execution.stopped")
        self._load_carried(progress)
        binding = ResumeBinding(interrupted, restored.ancestors[0], origin["checkpoint_ref"])
        self.resume = asdict(binding)
        self.journal = AttemptJournal(self.definition.workspace.home, binding)
        entries = self.journal.entries()
        self.ancestors = tuple(dict.fromkeys((*self.ancestors, *(entry.admission.run for entry in entries))))
        require(all(not (root / r / "STOP").exists() for r in self.ancestors), "execution.stopped")
        if review_run is not None:
            require(entries and entries[-1].admission.run == review_run and not entries[-1].consumed,
                    "resume.wrong_attempt")
        for entry in entries:
            ticket = entry.admission
            self.plan = self._suffix(binding, ticket.number, ticket.previous)
            require(plan_admission(self.plan, ticket.run) == ticket, "resume.attempt_changed")
            if ticket.run == review_run:
                self.verify_results(self.carried)
                self._review = entry
                return
            require(entry.resolution is not None, "resume.already_claimed")
            self._inherit(entry, entry.resolution)
            self.attempt += 1
        self.verify_results(self.carried)
        self.plan = self._suffix(binding, *next_permit(entries))

    def _load_carried(self, progress):
        require("kind" not in progress, "resume.contract_changed")
        self.carried = tuple(Checkpoint(**row) for row in progress["carried"] + progress["completed"])

    def _suffix(self, binding, number, previous):
        require(bool(self.pending), "resume.effects_complete")
        remaining = self.full.capabilities[len(self.carried):]
        return ResumedWindow(**{**asdict(self.full), "capabilities": remaining},
                             resume=binding, admission=number, previous=previous)

    def _inherit(self, entry, result):
        points, history = verified_attempt(self.definition.workspace.runs, entry, result, self.plan.instance_id,
                                           self.contract, self.units, self.carried)
        self.carried += points
        return history

    def resolve(self, route):
        """Close a single outstanding reservation. It cannot issue a plan or dispatch a command."""
        from .window_route import review_attempt

        entry = self._review
        require(entry is not None, "resume.wrong_attempt")
        admission = entry.admission
        preflight_review(self.definition.workspace.runs, entry, self.plan, self.contract, self.carried, self.ancestors)
        result = entry.resolution or review_attempt(route, admission.run, self.plan, resolve=True)
        history = self._inherit(entry, result)
        self.verify_results(self.carried)
        require(not any((self.definition.workspace.runs / run / "STOP").exists() for run in self.ancestors),
                "execution.stopped")
        if entry.resolution is None:
            self.journal.append(admission, "resolved", result, history=history)
        if not self.pending and self._reconciled_start and self.definition.pending(self.definition.workspace):
            self._retire_origin()
        followup = self._followup() if self.pending else dict(next="effects_accounted")
        return dict(status=result["status"], reason=result["reason"], run_id=admission.run,
                    resolution_ref=digest(result), history_ref=history, resume=self.resume,
                    reconciled=result["commands"], progress=self.snapshot(), input_authorized=False,
                    retry_permitted=False, **followup)

    def _followup(self):
        try:
            next_permit(self.journal.entries())
        except Refused as exc:
            return dict(next="blocked", blocked_by=exc.code)
        return dict(next="prepare_new_plan")

    def recovery(self, *, refused):
        """Return opaque identifiers, never original arguments, credentials or automatic replay."""
        if self.resume is None:
            return dict(next="resolve_start", attempt_run=self.admission.run, retry_permitted=False)
        action = self._followup() if refused else dict(next="resolve_attempt")
        return dict(**self.resume, attempt_run=self.admission.run, retry_permitted=False, **action)

    def reserve(self, run_id, ancestors=(), *, publish):
        require(self._review is None and not self.admission, "resume.review_only")
        ticket = plan_admission(self.plan, run_id)
        workspace = self.definition.workspace
        require(self.definition.pending(workspace) == self._reconciled_start, "resume.start_review_required")
        fields = dict(attempt_state="reserved", attempt_ref=ticket.reference)
        if self.resume:
            if self._reconciled_start:
                self.definition.active(workspace, self._reconciled_start, contract=self.contract)
        else:
            self.journal = AttemptJournal(workspace.home, ticket.binding)
            fields.update(start_ref=self.definition.start_reference(run_id, self.contract, ancestors),
                          stop_ancestors=list(ancestors))
        self.journal.append(ticket, "reserved")
        self.admission = ticket
        # A visible draft must always have its own admission and reviewable status, even on hard exit.
        publish(**fields)
        if not self.resume:
            self._draft = self.definition.begin(run_id, self.contract, ancestors)
            require(self._draft == fields["start_ref"], "resume.start_changed")

    def retire(self):
        if self._draft and self.admission:
            self.definition.retire(self.admission.run, self._draft)
            self._draft = None

    def _retire_origin(self):
        if self._reconciled_start:
            run = self._reconciled_start
            _, _, reference = self.definition.active(self.definition.workspace, run, contract=self.contract)
            self.definition.retire(run, reference)
            self._reconciled_start = None

    def started(self, grant):
        self.journal.append(self.admission, "started", grant)
        self.grant = grant

    def consume(self):
        # At this point all units have durable proofs and the owner has returned the resource.
        # An exit before the draft is retired must still be reviewable by the original run ID.
        self.retire()
        self._retire_origin()
        self.journal.append(self.admission, "consumed", self.grant)

    def confirm_busy(self, route):
        """Only a correlated owner record can turn an exception during open into a new permit."""
        from .window_route import review_attempt

        result = review_attempt(route, self.admission.run, self.plan, resolve=False)
        require(result == refused(self.admission, "execution.resource_busy"), "resume.invalid_refusal")
        self.journal.append(self.admission, "resolved", result)
        return result

    @property
    def read_offset(self):
        return 0 if self.full.operations else len(self.carried)

    @property
    def pending(self):
        return self.units[len(self.carried) + len(self.completed):]

    @property
    def checking(self):
        return bool(self.full.operations) and len(self.rechecked) < len(self.carried)

    def snapshot(self):
        return dict(contract=self.contract, units=list(self.units), attempt=self.attempt, ancestors=list(self.ancestors),
                    interrupted_ns=self.interrupted_ns,
                    carried=[asdict(p) for p in self.carried], rechecked=[asdict(p) for p in self.rechecked],
                    completed=[asdict(p) for p in self.completed], next=self.pending[0] if self.pending else None)

    def _expect(self, unit):
        expected = self.carried[len(self.rechecked)].unit if self.checking else self.pending[0] if self.pending else None
        require(expected and unit == expected, "resume.wrong_order")

    def decision(self, unit, decide, confirm):
        self._expect(unit)
        if self.checking:
            # Even a failed check must never fall through to the action-producing function.
            return lambda observation: Decision("resume.verified" if confirm(observation) is True
                                                else "resume.state_changed")

        def choose(observation):
            decision = decide(observation)
            require(not decision.operation or decision.operation == unit, "resume.wrong_order")
            return decision

        return choose

    def finish(self, unit, result, *, result_ref=""):
        self._expect(unit)
        require(not result_ref or (not self.full.operations and hex_string(result_ref)), "resume.invalid_result")
        point = Checkpoint.observed(unit, result, result_ref=result_ref)
        if self.checking:
            require(not point.command_id and point.reason == "resume.verified", "resume.state_changed")
            self.rechecked.append(point)
        else:
            require(point.reason != "resume.verified" and (self.full.operations or point.reason == "observed"),
                    "resume.invalid_progress")
            if self.admission:
                self.journal.append(self.admission, f"point.{len(self.completed) + 1}", asdict(point))
            self.completed.append(point)
