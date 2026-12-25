"""Immutable identity of a displayed CV execution, independent of its pixels."""

from dataclasses import dataclass
import hashlib
import re


@dataclass(frozen=True, slots=True)
class ResultPublication:
    run_id: str
    run_kind: str
    project_id: str
    project_generation: int
    recipe_digest: str
    context_digest: str
    runtime: str


@dataclass(frozen=True, slots=True)
class ResultDisplay:
    publication: ResultPublication
    stage_id: str
    direction: str
    port_key: str
    kind: str
    available: bool = True


def project_binding(window):
    controller = getattr(window, "canvas_controller", None)
    manager = getattr(controller, "data_manager", None)
    registry = getattr(window, "undo_context_registry", None)
    generation = getattr(registry, "project_generation", getattr(controller, "_project_generation", None))
    project = getattr(manager, "current_project_id", None)
    if (type(project) is not str or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", project)
            or type(generation) is not int or generation < 0):
        raise ValueError("Exact CV project binding is unavailable")
    return project, generation


def publish_apply_identity(panel, request, job_id, frame):
    """Called only after the existing CV owner accepts the job and input lineage."""
    panel._result_publication = None
    panel._result_publication_trace = None
    panel._result_publication_frame = frame
    try:
        project, generation = project_binding(panel.mw)
    except (AttributeError, ValueError):
        return
    runtime = ("graph" if request.method_flow_json else "chain") if request.mode == "Pipeline" else "method"
    context = request.context_revision + "\n" + request.input_token_json
    panel._result_publication = ResultPublication(
        job_id, "cv_apply", project, generation, request.execution_recipe_hash,
        hashlib.sha256(context.encode("utf-8")).hexdigest(), runtime)
    panel._result_publication_trace = getattr(panel, "_pipeline_step_previews", None) if request.mode == "Pipeline" else None


def displayed_publication(panel):
    """Use the output binding set by the frame owner, never the newest job."""
    value = getattr(panel, "_result_publication", None)
    if (not isinstance(value, ResultPublication)
            or getattr(panel, "_result_publication_mask", object()) is not getattr(panel, "last_mask", None)
            or getattr(panel, "_result_publication_roi", object()) is not getattr(panel, "last_roi", None)):
        return None
    return value


def trace_publication(panel, trace):
    """A later trace replacement must not borrow the previous job's identity."""
    if trace is not getattr(panel, "_result_publication_trace", None):
        return None
    value = getattr(panel, "_result_publication", None)
    return value if isinstance(value, ResultPublication) else None


def variant_publication(run, study, window):
    if run is None or study is None or run.state not in {"completed", "failed", "cancelled"}:
        return None
    try:
        project, generation = project_binding(window)
    except ValueError:
        return None
    if study.project_id != project or not run.compiled_digest:
        return None
    runtime = run.case_snapshot.get("runtime_kind")
    if runtime not in {"linear", "graph"}:
        return None
    context = study.study_id + "\n" + run.case_digest + "\n" + run.input_digest
    return ResultPublication(run.run_id, "variant_run", project, generation,
                             run.compiled_digest, hashlib.sha256(context.encode("utf-8")).hexdigest(),
                             "chain" if runtime == "linear" else "graph")
