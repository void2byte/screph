"""Bounded semantic steps, timings and snapshots for live-test evidence."""

from contextlib import contextmanager
from time import monotonic

from .contracts import utc_now
from .reports import write_document
from .verification_log import bounded_json


class StepJournal:
    def __init__(self, output, *, scenario_id, parameters):
        self.output = output
        self.scenario_id = scenario_id
        self.parameters = dict(parameters)
        self.steps = []

    @contextmanager
    def step(self, action, expected, *, screenshot=None):
        if len(self.steps) >= 5000:
            raise RuntimeError("Scenario step budget exceeded")
        record = {"index": len(self.steps)+1, "action": str(action), "expected": str(expected),
                  "actual": None, "status": "running", "started_at": utc_now()}
        self.steps.append(record)
        started = monotonic()
        try:
            yield record
            record["status"] = "passed"
        except BaseException as error:
            record.update(status="cancelled" if isinstance(error, GeneratorExit) else "failed", error=str(error))
            if screenshot is not None:
                try:
                    record["screenshot"] = screenshot("step-failure")
                except Exception as capture_error:
                    record["screenshot_error"] = str(capture_error)
            raise
        finally:
            record["duration_ms"] = round((monotonic()-started)*1000, 2)
            print("[demo-check] " + bounded_json(dict(event="check", scenario=self.scenario_id, **record)), flush=True)

    def check(self, action, expected, actual, *, matches=True, screenshot=None):
        with self.step(action, expected, screenshot=screenshot) as record:
            record["actual"] = actual
            if not matches:
                raise AssertionError(f"{action}: expected {expected}; actual {actual!r}")

    def save(self):
        path = self.output / "steps.json"
        write_document(path, {"format": "screph.live-steps.v1", "scenario_id": self.scenario_id,
                              "parameters": self.parameters, "steps": self.steps})
        return str(path)
