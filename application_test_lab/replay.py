"""Replay means validated saved parameters and seed, never executable report steps."""

import json
from pathlib import Path

from .contracts import RUN_REPORT_FORMAT
from .plans import RunPlan


def replay_plan(report, *, scenario_id=None):
    if not isinstance(report, dict) or report.get("format") != RUN_REPORT_FORMAT:
        raise ValueError("Unsupported live test report")
    plan = RunPlan.from_document(report.get("plan"))
    if scenario_id is None:
        return plan
    if scenario_id not in plan.scenario_ids:
        raise ValueError("The report does not contain the selected scenario")
    return RunPlan((scenario_id,), {scenario_id: plan.parameters[scenario_id]},
                   repetitions=1, timeout_multiplier=plan.timeout_multiplier,
                   stop_on_failure=plan.stop_on_failure, model_limits=plan.model_limits).validated()


def load_replay(path):
    path = Path(path)
    if path.stat().st_size > 16*1024*1024:
        raise ValueError("Live report exceeds the replay size limit")
    return replay_plan(json.loads(path.read_text(encoding="utf-8")))
