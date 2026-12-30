"""Resolve the selected CV run once, without borrowing another run's frame or trace."""

from dataclasses import dataclass

from .result_identity import ResultPublication, trace_publication, variant_publication


@dataclass(frozen=True, slots=True)
class RuntimeSelection:
    source: str
    frame: object
    trace: object
    publication: ResultPublication | None
    frame_index: int | None = None


def selected_runtime(panel) -> RuntimeSelection:
    from ..frame_trials.runtime import active_trials, trial_publication
    from ..variant_lab.editor_scope import active_scope

    trials = active_trials(panel)
    if trials is not None:
        result = trials.selected_result
        return RuntimeSelection(
            "frame_trial", result.frame if result is not None else None,
            result.pipeline_trace if result is not None else None,
            trial_publication(trials), getattr(trials, "frame_index", None),
        )
    scope = active_scope(panel)
    if scope is not None:
        run = scope.lab.selected_run()
        if run is None or run.frame is None:
            return RuntimeSelection("variant", None, None, None)
        return RuntimeSelection(
            "variant", run.frame, run.trace,
            variant_publication(run, scope.lab.study, getattr(panel, "mw", None)),
        )
    trace = getattr(panel, "_pipeline_step_previews", None)
    return RuntimeSelection(
        "main", getattr(panel, "_pipeline_frame", None), trace, trace_publication(panel, trace),
    )
