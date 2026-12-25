"""Neutral read port for the existing final CV publication; no computation/store."""
from __future__ import annotations

from dataclasses import dataclass
import json
import secrets

from screen_selector.cv.async_ops.processing import CVApplyWorkerResult
from screen_selector.cv.methods.core.types import CVResultStatus
from screen_selector.cv.pipeline.result_identity import ResultPublication, displayed_publication, project_binding
from .constants import get_current_algo_mode_key, get_current_algo_ui_mode
from .result_observation import CVPublishedResultObservation, input_matches_current
from utils.qt_threading import require_qt_gui_thread


def validated_current_publication(panel):
    """Validate owner acceptance and the *current* project, source and editor.

    Return owner references only inside the process. Callers must not expose
    raw frames or requests as model/plugin payloads.
    """
    if getattr(panel, "_cv_shutdown", False):
        raise RuntimeError("extension_cv_results_owner_disposed")
    ports = getattr(panel, "context_ports", None)
    jobs = getattr(ports, "jobs", None)
    if bool(getattr(jobs, "is_running", False)):
        raise RuntimeError("extension_cv_results_operation_active")
    worker = getattr(getattr(ports, "result", None), "last_result", None)
    observation = getattr(panel, "_published_result_observation", None)
    publication = displayed_publication(panel)
    if not isinstance(worker, CVApplyWorkerResult) or not isinstance(observation, CVPublishedResultObservation):
        raise ValueError("extension_cv_results_unavailable")
    request, frame = worker.request, worker.frame
    if (publication is None or observation.worker_identity != id(worker)
            or observation.job_id != publication.run_id
            or frame is not getattr(panel, "_result_publication_frame", None)
            or frame.normalized_status() not in {CVResultStatus.OK, CVResultStatus.OK_EMPTY}):
        raise RuntimeError("extension_cv_results_stale")
    project = project_binding(panel.mw)
    if ((publication.project_id, publication.project_generation) != project
            or request.owner_id != panel.execution_context.owner_id
            or request.context_revision != panel.current_selection_context_token().stable_key
            or getattr(panel, "_selection_context_status", "") == "editing"
            or request.execution_recipe_hash != publication.recipe_digest
            or request.execution_recipe_hash != getattr(panel, "_last_execution_recipe_hash", "")
            or request.mode != get_current_algo_mode_key(panel)
            or request.ui_mode != get_current_algo_ui_mode(panel)):
        raise RuntimeError("extension_cv_results_stale")
    policy = getattr(panel, "automatic_compute", None)
    if policy is None or observation.parameter_revision != policy.revision:
        raise RuntimeError("extension_cv_results_stale")
    input_token = request.roi_input_token()
    # Empty tokens cannot prove which material/source produced a result.
    if not input_token or not input_matches_current(panel, input_token):
        raise RuntimeError("extension_cv_results_input_stale")
    if request.ui_mode == "single_method":
        if json.loads(request.params_json) != panel.method_params_editor.get_params():
            raise RuntimeError("extension_cv_results_stale")
    elif request.ui_mode == "pipeline_graph":
        from screen_selector.cv.pipeline.method_graph_ui.models import (
            deserialize_graph_spec_strict, graph_spec_semantic_digest, serialize_graph_spec,
        )
        editor = getattr(panel, "pipeline_editor", None)
        if (not request.method_flow_json or editor is None or graph_spec_semantic_digest(
                deserialize_graph_spec_strict(serialize_graph_spec(editor.get_graph_spec())))
                != graph_spec_semantic_digest(deserialize_graph_spec_strict(json.loads(request.method_flow_json)))):
            raise RuntimeError("extension_cv_results_stale")
    elif request.ui_mode == "pipeline_linear" and request.pipeline_json:
        from screen_selector.cv.pipeline.models import (
            deserialize_pipeline_spec_strict, pipeline_spec_semantic_digest, serialize_pipeline_spec,
        )
        editor = getattr(panel, "pipeline_editor", None)
        if (editor is None or pipeline_spec_semantic_digest(
                deserialize_pipeline_spec_strict(serialize_pipeline_spec(editor.get_spec())))
                != pipeline_spec_semantic_digest(deserialize_pipeline_spec_strict(json.loads(request.pipeline_json)))):
            raise RuntimeError("extension_cv_results_stale")
    else:
        raise RuntimeError("extension_cv_results_editor_unavailable")

    identity = (project, observation, id(worker), publication)
    return worker, publication, observation, identity


@dataclass(frozen=True, slots=True)
class CVCurrentPublication:
    publication_id: str
    worker: CVApplyWorkerResult
    publication: ResultPublication
    observation: CVPublishedResultObservation
    identity: tuple


class CVCurrentPublicationPort:
    """Volatile handles on one explicitly supplied panel and Canvas owner.

    Handles certify technical publication, never human review, image consent,
    durable saving or cancellation authority over the original UI run.
    """
    def __init__(self, panel):
        from screen_selector.cv.extension_policy import panel_context
        if not require_qt_gui_thread("cv.current_publication"):
            raise RuntimeError("cv_publication_requires_gui_thread")
        self.panel = panel
        self._context = panel_context(panel)
        self._canvas = getattr(getattr(panel, "mw", None), "canvas_controller", None)
        if self._canvas is None:
            raise ValueError("cv_publication_canvas_owner_unavailable")
        self._manager = getattr(self._canvas, "data_manager", None)
        self._handle: CVCurrentPublication | None = None

    def _current(self):
        from screen_selector.cv.extension_policy import panel_context
        if not require_qt_gui_thread("cv.current_publication"):
            raise RuntimeError("cv_publication_requires_gui_thread")
        if panel_context(self.panel) != self._context:
            raise RuntimeError("cv_publication_context_changed")
        if (getattr(getattr(self.panel, "mw", None), "canvas_controller", None) is not self._canvas
                or getattr(self._canvas, "data_manager", None) is not self._manager):
            raise RuntimeError("cv_publication_owner_changed")
        worker, publication, observation, identity = validated_current_publication(self.panel)
        if getattr(self.panel, "_last_result_frame", None) is not worker.frame:
            raise RuntimeError("cv_publication_display_changed")
        return worker, publication, observation, identity

    def inspect(self):
        worker, publication, observation, identity = self._current()
        # Repeated reads do not evict the current publication's adoption handle.
        if self._handle is not None and self._handle.identity == identity:
            return self._handle
        handle = CVCurrentPublication(secrets.token_hex(32), worker, publication, observation, identity)
        # Superseded publications cannot be adopted; do not keep old pixel
        # owners alive solely for expired read tokens.
        self._handle = handle
        return handle

    def require_current(self, publication_id):
        handle = self._handle
        if handle is None or handle.publication_id != publication_id:
            raise ValueError("cv_publication_unknown_or_expired")
        if self._current()[3] != handle.identity:
            raise RuntimeError("cv_publication_stale")
        return handle
