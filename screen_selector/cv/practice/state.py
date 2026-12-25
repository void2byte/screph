"""Exercise conditions, kept separate from Qt and from the document itself."""
from __future__ import annotations

from dataclasses import dataclass, field
import json
from uuid import uuid4

from screen_selector.cv.panel.result_observation import CVResultReceipt
from .catalog import EXERCISE, Exercise


@dataclass(frozen=True, slots=True)
class Observation:
    source_key: tuple = ()
    context_key: str = ""
    roi_ready: bool = False
    method_ready: bool = False
    result: CVResultReceipt | None = None
    method_available: bool = True


@dataclass
class PracticeState:
    exercise: Exercise = EXERCISE
    seen: set[str] = field(default_factory=set)
    satisfied_now: dict[str, bool] = field(default_factory=dict)
    bound_source: tuple = ()
    baseline: CVResultReceipt | None = None
    reviewed_job: str = ""
    independent: bool = False
    attempt_id: str = ""
    attempt_origin_job: str = ""
    assisted: bool = False
    last_attempt: dict | None = None
    transferred: bool = False  # Requires an independent assessment, not clicks/self-report.

    def bind(self, observation: Observation) -> None:
        self.bound_source = observation.source_key
        self.baseline = None
        self.reviewed_job = ""

    def evaluate(self, observation: Observation) -> str:
        if not self.bound_source and observation.source_key:
            self.bind(observation)
        source = bool(observation.source_key)
        bound = source and observation.source_key == self.bound_source
        roi = bound and observation.roi_ready
        method = roi and observation.method_ready
        result = observation.result if method else None
        if result and result.method_id != self.exercise.method_id:
            result = None
        if self.baseline and (self.baseline.context_key != observation.context_key
                              or (result and self.baseline.input_json != result.input_json)):
            self.baseline = None
            self.reviewed_job = ""
        if bound and result and self.baseline is None and not self.independent:
            self.baseline = result
        baseline = self.baseline
        changed = bool(
            result and baseline and result.job_id != baseline.job_id
            and result.mask_digest != baseline.mask_digest
            and any(json.loads(result.params_json).get(key)
                    != json.loads(baseline.params_json).get(key)
                    for key in self.exercise.comparison_keys)
        )
        reviewed = bool(changed and self.reviewed_job == result.job_id)
        self.satisfied_now = dict(source=source, roi=roi, method=method,
                                  calculate=result is not None, compare=changed, review=reviewed)
        if not observation.method_available:
            self.satisfied_now = {key: False for key in self.satisfied_now}
            return "unavailable"
        if self.independent:
            return "independent"
        if (result and self.last_attempt and self.last_attempt.get("assessment") == "self_report"
                and self.last_attempt.get("job_id") == result.job_id):
            return "attempt_done"
        if source and not bound:
            return "changed"
        for name, satisfied in self.satisfied_now.items():
            if not satisfied:
                self.seen.add(name)
                return name
        return "complete"

    def review(self, observation: Observation) -> bool:
        if self.evaluate(observation) != "review" or observation.result is None:
            return False
        self.reviewed_job = observation.result.job_id
        return True

    def start_independent(self, observation: Observation) -> bool:
        if self.evaluate(observation) != "complete":
            return False
        self.independent = True
        self.attempt_id = uuid4().hex
        self.attempt_origin_job = observation.result.job_id
        self.assisted = False
        return True

    def finish_independent(self, observation: Observation) -> bool:
        result = observation.result
        if not (self.independent and observation.source_key
                and observation.source_key != self.bound_source
                and observation.roi_ready and observation.method_ready and result
                and result.method_id == self.exercise.method_id
                and result.context_key == observation.context_key
                and result.job_id != self.attempt_origin_job):
            return False
        self.last_attempt = dict(
            task_id=self.exercise.task_id, guide_id=self.exercise.guide_id,
            revision=self.exercise.revision, attempt_id=self.attempt_id,
            job_id=result.job_id, assisted=self.assisted, assessment="self_report",
            rubric=self.exercise.rubric,
            transferred=False,
        )
        self.independent = False
        self.bind(observation)
        return True
