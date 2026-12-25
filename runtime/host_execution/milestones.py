"""Resume a bounded program at a verified application boundary, never by replaying its steps."""

from __future__ import annotations

from dataclasses import asdict
import sqlite3

from runtime.host_capture.protocol import token
from runtime.program.checkpoints import Checkpoint
from runtime.program.commands import Decision
from runtime.program.history import HistoryError

from .continuation import ScenarioProgress, _context
from .milestone_evidence import Milestone, debits, seal_milestones
from .milestone_plan import MilestoneWindow, check_catalogue
from .protocol import Refused, digest, hex_string, require
from .window_plan import WindowPlan


class MilestoneProgress(ScenarioProgress):
    """A fixed sequence of results with a variable sequence of individually verified actions."""

    def __init__(self, placement, plan, *, scenario, scope, definition, parameters, milestones, verify_results):
        require(type(plan) is WindowPlan and not plan.verification, "resume.unsupported_plan")
        check_catalogue(plan)
        require(isinstance(milestones, tuple) and milestones and all(token(m) for m in milestones)
                and len(set(milestones)) == len(milestones), "resume.invalid_milestones")
        require(callable(verify_results), "resume.invalid_result_verifier")
        self._verify = verify_results
        self._initialize(placement, plan, scenario, scope, definition,
                         dict(mode="milestones", parameters=parameters), milestones)
        self._effects = []
        self._recheck_tried = False

    def verify_results(self, points):
        if not points:
            return
        require(all(type(p) is Milestone for p in points), "resume.invalid_milestone")
        try:
            require(self._verify(self.definition.workspace.runs, tuple(points)) is not False,
                    "resume.invalid_result")
        except (AttributeError, IndexError, KeyError, TypeError, ValueError, OSError):
            raise Refused("resume.invalid_result") from None

    def seal(self, directory, state):
        self.verify_results((*self.carried, *self.completed))
        return super().seal(directory, state)

    def _load_carried(self, progress):
        require(progress.get("kind") == "milestones", "resume.contract_changed")
        self.carried = tuple(Milestone.read(row) for row in progress["carried"] + progress["completed"])
        require(self.carried, "resume.no_progress")
        self._original_grants = len(debits(self.carried, self.full.capabilities))

    def _suffix(self, binding, number, previous):
        require(self.pending, "resume.effects_complete")
        return MilestoneWindow(**{**asdict(self.full), "capabilities": self.full.capabilities},
                               resume=binding, admission=number, previous=previous,
                               boundary=digest(asdict(self.carried[-1])),
                               debits=debits(self.carried, self.full.capabilities),
                               original_grants=self._original_grants)

    @property
    def checking(self):
        return bool(self.carried and not self.rechecked)

    def snapshot(self):
        return dict(super().snapshot(), kind="milestones", open_effects=len(self._effects))

    def recheck(self, program, verify, record, executor, *, checkpoint, timeout):
        """One observation can unlock only its own grant. A negative result is final for this attempt."""
        require(self.checking and not self._recheck_tried and self.pending and callable(verify),
                "resume.recheck_denied")
        self._recheck_tried = True
        self.verify_results(self.carried)
        checkpoint()
        step = program.step(lambda obs: Decision("resume.verified" if verify(obs) is True
                                                 else "resume.state_changed"), timeout=timeout, confirm=lambda _: False)
        record(step)
        checkpoint()
        require(step.status == "skipped" and step.reason == "resume.verified"
                and step.run_id == self.admission.run, "resume.state_changed")
        last = self.carried[-1]
        point = Checkpoint.observed(last.unit, step, result_ref=last.result_ref)
        executor.recheck_milestone(step.frame, self.plan.boundary)
        checkpoint()
        self.rechecked.append(point)
        return step

    def decision(self, unit, decide, confirm):
        require(not self.checking, "resume.recheck_required")
        require(self.pending, "resume.effects_complete")

        def choose(observation):
            action = decide(observation)
            require(not action.operation or action.operation == unit and unit in self.plan.operations,
                    "resume.changed_assignment")
            return action

        return choose

    def finish(self, unit, result, *, result_ref=""):
        """Record a confirmed operation. Only finish_milestone can advance the program."""
        require(not self.checking and self.pending and not result_ref and unit in self.plan.operations
                and result.run_id == self.admission.run and result.status == "confirmed"
                and result.reason == "effect_observed" and result.operation == unit, "resume.invalid_progress")
        point = Checkpoint.observed(unit, result)
        require(not self._effects or self._effects[-1].step_id != point.step_id, "resume.duplicate_effect")
        require(not self.completed or self.completed[-1].step_id != point.step_id, "resume.duplicate_effect")
        self._effects.append(point)

    def finish_milestone(self, unit, last, *, result_ref):
        require(not self.checking and self.pending and unit == self.pending[0], "resume.wrong_order")
        require(hex_string(result_ref) and last.run_id == self.admission.run
                and (not self.completed or self.completed[-1].step_id != last.step_id), "resume.invalid_result")
        observation = None
        if last.status == "skipped" and last.reason == "observed":
            observation = Checkpoint.observed(unit, last)
        else:
            require(self._effects and self._effects[-1].step_id == last.step_id
                    and self._effects[-1].command_id == last.command_id, "resume.uncheckpointed_effect")
        point = Milestone(unit, last.run_id, self.grant, result_ref, tuple(self._effects), observation)
        self.verify_results((*self.carried, *self.completed, point))
        self.journal.append(self.admission, f"point.{len(self.completed) + 1}", asdict(point))
        self.completed.append(point)
        self._effects.clear()

    def verify_completion(self, directory, state):
        self.verify_results((*self.carried, *self.completed))
        try:
            seal_milestones(directory, state, context=_context(state), complete=True)
        except (AttributeError, IndexError, KeyError, TypeError, ValueError, OSError, sqlite3.Error, HistoryError):
            raise Refused("resume.invalid_history") from None
