"""Selected trial material for the existing preview and runtime inspectors."""
import hashlib

from ..pipeline.result_identity import ResultPublication, project_binding


def active_trials(panel):
    trials = getattr(panel, "frame_trials", None)
    return trials if trials is not None and trials.viewing else None


def trial_publication(trials):
    result = trials.selected_result
    if result is None:
        return None
    try:
        project, generation = project_binding(trials.panel.mw)
    except (AttributeError, ValueError):
        return None
    runtime = {"pipeline_linear": "chain", "pipeline_graph": "graph"}.get(result.ui_mode, "method")
    identity = f"{trials.run_id}:{trials.frame_index}"
    return ResultPublication(identity, "frame_trial", project, generation,
                             result.recipe_hash, hashlib.sha256(identity.encode()).hexdigest(), runtime)
