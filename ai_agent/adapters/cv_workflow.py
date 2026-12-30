"""Bounded Agent control of the existing CV panel execution owner.

The panel owns source selection, frozen requests, background execution, result
publication and canonical markup.  This adapter keeps only short-lived job
receipts and bounded, non-image observations for the Agent conversation.
"""

from __future__ import annotations

from collections import OrderedDict
import hashlib
import math
import weakref
from typing import Any, Callable, Mapping

from PySide6.QtCore import QCoreApplication

from ..contracts import ActionRequest, ActionResult, ActionRiskLevel, ActionSpec, ActionStatus
from ..external import refusals
from ..settings_access import AIAgentSettingsAccess, agent_refusal, agent_refusal_text
from .cv_payloads import canonical_json
from screen_selector.cv.programmable.values_projection import project_cv_values
from screen_selector.cv.programmable.failure_evidence import (
    project_frame_code_failures, validate_code_failures,
)



CV_WORKFLOW_KINDS = frozenset({
    "cv.describe_operation",
    "cv.list_available_methods", "cv.inspect_workflow", "cv.select_method",
    "cv.run_current", "cv.run_status", "cv.read_run_result", "cv.apply_result_regions",
    "cv.assign_current_workflow",
    "cv.inspect_bound_workflow", "cv.restore_bound_workflow", "cv.set_bound_template_threshold",
    "cv.set_input_scope", "cv.inspect_run_image", "cv.inspect_runs",
})


def cv_workflow_specs() -> tuple[ActionSpec, ...]:
    empty = {"type": "object", "properties": {}, "additionalProperties": False}
    revision = {"type": "string", "pattern": "^[a-f0-9]{64}$"}
    job = {"type": "string", "pattern": "^[a-f0-9]{32}$"}
    rows = (
        ("cv.describe_operation", QCoreApplication.translate('AgentCVWorkflow', "Describe a registered CV operation without changing the current recipe"), {
            "type": "object", "additionalProperties": False, "required": ["category", "key"],
            "properties": {"category": {"type": "string", "enum": ["method", "step", "node"]},
                           "key": {"type": "string", "minLength": 1, "maxLength": 96}},
        }, False),
        ("cv.list_available_methods", QCoreApplication.translate('AgentCVWorkflow', "List available CV methods"), empty, False),
        ("cv.inspect_workflow", QCoreApplication.translate('AgentCVWorkflow', "Inspect current CV source and recipe"), empty, False),
        ("cv.inspect_bound_workflow", QCoreApplication.translate('AgentCVWorkflow', "Inspect a Canvas element's saved CV workflow"), {
            "type": "object", "additionalProperties": False,
            "required": ["subject_id", "expected_canvas_revision"],
            "properties": {"subject_id": {"type": "string", "minLength": 1, "maxLength": 160},
                           "expected_canvas_revision": revision},
        }, False),
        ("cv.set_bound_template_threshold", QCoreApplication.translate('AgentCVWorkflow', "Change the threshold of a saved template match"), {
            "type": "object", "additionalProperties": False,
            "required": ["subject_id", "expected_binding_digest", "expected_cv_revision", "expected_canvas_revision", "threshold"],
            "properties": {"subject_id": {"type": "string", "minLength": 1, "maxLength": 160},
                           "expected_binding_digest": revision, "expected_cv_revision": revision,
                           "expected_canvas_revision": revision,
                           "threshold": {"type": "number", "minimum": 0.0, "maximum": 1.0}},
        }, True),
        ("cv.restore_bound_workflow", QCoreApplication.translate('AgentCVWorkflow', "Restore a Canvas element's saved CV workflow into the panel"), {
            "type": "object", "additionalProperties": False,
            "required": ["subject_id", "expected_binding_digest", "expected_cv_revision", "expected_canvas_revision"],
            "properties": {"subject_id": {"type": "string", "minLength": 1, "maxLength": 160},
                           "expected_binding_digest": revision, "expected_cv_revision": revision,
                           "expected_canvas_revision": revision},
        }, True),
        ("cv.select_method", QCoreApplication.translate('AgentCVWorkflow', "Select a registered CV method or pipeline mode"), {
            "type": "object", "additionalProperties": False,
            "required": ["method_key", "expected_revision"],
            "properties": {"method_key": {"type": "string", "minLength": 1, "maxLength": 96},
                           "expected_revision": revision},
        }, True),
        ("cv.run_current", QCoreApplication.translate('AgentCVWorkflow', "Run the current CV recipe on the current source"), {
            "type": "object", "additionalProperties": False,
            "required": ["expected_revision"],
            "properties": {"expected_revision": revision},
        }, True),
        ("cv.run_status", QCoreApplication.translate('AgentCVWorkflow', "Read a CV run publication status"), {
            "type": "object", "additionalProperties": False, "required": ["job_id"],
            "properties": {"job_id": job},
        }, False),
        ("cv.read_run_result", QCoreApplication.translate('AgentCVWorkflow', "Read bounded CV run evidence"), {
            "type": "object", "additionalProperties": False, "required": ["job_id"],
            "properties": {"job_id": job},
        }, False),
        ("cv.inspect_runs", QCoreApplication.translate('AgentCVWorkflow', "List recent CV runs or read one by its number, including failed and empty runs"), {
            "type": "object", "additionalProperties": False,
            "properties": {"run_id": job,
                           "element_id": {"type": "string", "minLength": 1, "maxLength": 160},
                           "node_id": {"type": "string", "minLength": 1, "maxLength": 160},
                           "limit": {"type": "integer", "minimum": 1, "maximum": 64}},
        }, False),
        ("cv.inspect_run_image", QCoreApplication.translate('AgentCVWorkflow', "Inspect the accepted CV result image or mask"), {
            "type": "object", "additionalProperties": False,
            "required": ["job_id", "image_kind"],
            "properties": {"job_id": job, "image_kind": {"type": "string", "enum": ["result", "mask"]}},
        }, False),
        ("cv.set_input_scope", QCoreApplication.translate('AgentCVWorkflow', "Choose full image or selection as CV input"), {
            "type": "object", "additionalProperties": False,
            "required": ["scope", "expected_revision"],
            "properties": {"scope": {"type": "string", "enum": ["full_image", "selection"]},
                           "expected_revision": revision},
        }, True),
        ("cv.apply_result_regions", QCoreApplication.translate('AgentCVWorkflow', "Add selected CV detection or layout boxes to Canvas"), {
            "type": "object", "additionalProperties": False,
            "required": ["job_id", "expected_canvas_revision", "regions"],
            "properties": {
                "job_id": job,
                "expected_canvas_revision": revision,
                "regions": {"type": "array", "minItems": 1, "maxItems": 16,
                            "items": {"type": "object", "additionalProperties": False,
                                      "required": ["candidate_kind", "candidate_index", "name"],
                                      "properties": {
                                          "candidate_kind": {"type": "string", "enum": ["detection", "element"]},
                                          "candidate_index": {"type": "integer", "minimum": 0, "maximum": 15},
                                          "name": {"type": "string", "minLength": 1, "maxLength": 160},
                                      }}},
            },
        }, True),
        ("cv.assign_current_workflow", QCoreApplication.translate('AgentCVWorkflow', "Assign current CV workflow to a Canvas element"), {
            "type": "object", "additionalProperties": False,
            "required": ["subject_id", "expected_cv_revision", "expected_canvas_revision"],
            "properties": {
                "subject_id": {"type": "string", "minLength": 1, "maxLength": 160},
                "expected_cv_revision": revision,
                "expected_canvas_revision": revision,
            },
        }, True),
    )
    return tuple(ActionSpec(
        kind=kind, competence="cv", adapter_key="cv", title=title,
        summary=QCoreApplication.translate('AgentCVWorkflow', "After inspecting the active element and its saved binding, change only its single Template-Match threshold. "
                    "Preserves the project reference, mask, scale and source identity. Does not restore, run or replace the CV panel draft.") if kind == "cv.set_bound_template_threshold" else
                QCoreApplication.translate('AgentCVWorkflow', "Read a persisted element binding independently of the current panel draft. "
                    "Returns exact recipe identity, parameters and published code digests without code source or pixels. "
                    "Activate the element, inspect the current CV draft, then explicitly restore the inspected saved binding. "
                    "Restoration is undoable, preserves code trust and source identity, and never executes CV.")
                if kind in {"cv.inspect_bound_workflow", "cv.restore_bound_workflow"} else
                QCoreApplication.translate('AgentCVWorkflow', "Read exact catalog method_key, step_type or node_type with category method, step or node. "
                    "Returns complete defaults, parameter constraints, typed ports and scoped passive dependency evidence. "
                    "Does not select, edit or run; unknown dependencies are not ready.") if kind == "cv.describe_operation" else
                QCoreApplication.translate('AgentCVWorkflow', "Without run_id returns the newest runs of the current project first, optionally only those of one element_id or node_id. "
                    "With run_id (the job_id of cv.run_current or the runtime_job_id of an adopted publication) "
                    "returns the recipe, the source and every step with its outcome; "
                    "problem_step names the step that failed or lost the data of an empty result. "
                    "Runs started by the user, by an agent and automatically are listed alike. "
                    "The history is kept only while the project is open and never contains pixels.") if kind == "cv.inspect_runs" else
                QCoreApplication.translate('AgentCVWorkflow', "Uses the current CV panel and its source/ROI; results are bound to exact material and recipe revisions. "
                    "A completed worker is not a published result."),
        input_schema=schema, risk_level=ActionRiskLevel.MEDIUM if mutation else ActionRiskLevel.READ_ONLY,
        permission_required=mutation,
    ) for kind, title, schema, mutation in rows)


class _Run:
    """Receipt of one Agent CV run; it never owns pixels after the run ends.

    ``request`` is the live request of the CV owner only while the run is
    ``running`` (cancellation compares identities); afterwards it is a
    pixel-free record. ``frame_owner`` identifies the displayed result frame
    without keeping it alive: the CV panel owns the frame and replaces it with
    the next result.
    """

    def __init__(self, request: object, input_token: dict[str, Any], revision: str,
                 state: str = "running", runtime_job_id: str = "", reason: str = "",
                 frame_owner: object | None = None, result: dict[str, Any] | None = None,
                 completion_listener: object | None = None, adopted_publication_id: str = "",
                 publication_guard: Callable[[], object] | None = None) -> None:
        self.request = request
        self.input_token = input_token
        self.revision = revision
        self.state = state
        self.runtime_job_id = runtime_job_id
        self.reason = reason
        self._frame_owner: object | None = None
        self.frame_owner = frame_owner
        self.result = result
        self.completion_listener = completion_listener
        self.adopted_publication_id = adopted_publication_id
        self.publication_guard = publication_guard
        if state != "running":
            self.release_pixels()

    @property
    def frame_owner(self) -> object | None:
        owner = self._frame_owner
        return owner() if isinstance(owner, weakref.ReferenceType) else owner

    @frame_owner.setter
    def frame_owner(self, frame: object | None) -> None:
        try:
            self._frame_owner = None if frame is None else weakref.ref(frame)
        except TypeError:
            self._frame_owner = frame

    def release_pixels(self) -> None:
        record = getattr(self.request, "record", None)
        if callable(record):
            self.request = record()


class CVWorkflowActions:
    def __init__(self, panel: object, previews: object):
        self.panel = panel
        self.previews = previews
        self._runs: OrderedDict[str, _Run] = OrderedDict()
        from .cv_result_regions import CVResultRegionActions
        self.result_regions = CVResultRegionActions(panel, previews, self._runs, self._run_still_current)
        from .cv_assignment import CVAssignmentActions
        self.assignment = CVAssignmentActions(panel, previews, self._snapshot)

    def dispatch(self, request: ActionRequest, spec: ActionSpec, status: ActionStatus) -> ActionResult:
        kind = spec.kind
        if kind in {"cv.inspect_bound_workflow", "cv.restore_bound_workflow", "cv.set_bound_template_threshold"}:
            return self.assignment.saved_bindings.dispatch(request, spec, status)
        if kind == "cv.describe_operation":
            from .cv_operation_description import describe_operation
            return describe_operation(self.panel, request, spec)
        if kind == "cv.list_available_methods":
            try:
                return self._read(spec, self._method_catalog())
            except (AttributeError, TypeError, ValueError, RuntimeError) as exc:
                return self._blocked(spec, "agent.cv.method_catalog_unavailable", str(exc))
        if kind == "cv.inspect_workflow":
            try:
                snapshot = self._snapshot()
                return self._read(spec, {key: value for key, value in snapshot.items()
                                         if key != "input_token"})
            except (AttributeError, TypeError, ValueError, RuntimeError) as exc:
                return self._blocked(spec, "agent.cv.workflow_unavailable", str(exc))
        if kind == "cv.run_status":
            return self._status(spec, str(request.input_payload["job_id"]))
        if kind == "cv.read_run_result":
            return self._result(spec, str(request.input_payload["job_id"]))
        if kind == "cv.inspect_runs":
            return self._inspect_runs(spec, request.input_payload)
        if kind == "cv.inspect_run_image":
            # Binary delivery and original-image consent belong to ToolSession.
            return self._result(spec, str(request.input_payload["job_id"]))
        if kind == "cv.set_input_scope":
            return self._set_input_scope(request, spec, status)
        if kind == "cv.select_method":
            return self._select_method(request, spec, status)
        if kind == "cv.run_current":
            return self._run_current(request, spec, status)
        if kind == "cv.apply_result_regions":
            return self.result_regions.dispatch(request, spec, status)
        if kind == "cv.assign_current_workflow":
            try:
                if not self._snapshot()["recipe_available"]:
                    return self._blocked(spec, "agent.cv.assignment_unavailable", QCoreApplication.translate('AgentCVWorkflow', "Choose a CV method or pipeline before assignment."))
            except (AttributeError, TypeError, ValueError, RuntimeError) as exc:
                return self._blocked(spec, "agent.cv.assignment_unavailable", str(exc))
            return self.assignment.dispatch(request, spec, status)
        return ActionResult.unsupported_action(kind=kind, competence=spec.competence, adapter_key="cv")

    def revert(self, token: Mapping[str, Any]) -> ActionResult:
        if token.get("kind") == "cv.set_input_scope":
            spec = next(s for s in cv_workflow_specs() if s.kind == "cv.set_input_scope")
            from screen_selector.cv.panel.input_scope import set_input_scope
            try:
                if self._snapshot()["revision"] != token.get("after_revision"):
                    return self._blocked(spec, "agent.cv.scope_revert_stale", QCoreApplication.translate('AgentCVWorkflow', "CV source or recipe changed after this action."))
                set_input_scope(self.panel, str(token["before_scope"]))
                after = self._snapshot()
            except (AttributeError, KeyError, TypeError, ValueError, RuntimeError) as exc:
                return self._blocked(spec, "agent.cv.scope_revert_failed", str(exc))
            return self._read(spec, {"scope": after["scope"], "revision": after["revision"]})
        spec = next(s for s in cv_workflow_specs() if s.kind == "cv.select_method")
        before = str(token.get("before_selection") or "")
        after = str(token.get("after_selection") or "")
        try:
            if _selection(self._snapshot()) != after:
                return self._blocked(spec, "agent.cv.method_revert_stale", QCoreApplication.translate('AgentCVWorkflow', "The CV method changed after this action."))
            self._set_method(before)
            if _selection(self._snapshot()) != before:
                raise RuntimeError(QCoreApplication.translate('AgentCVWorkflow', "CV method restoration did not reach the prior selection"))
        except (AttributeError, TypeError, ValueError, RuntimeError) as exc:
            return self._blocked(spec, "agent.cv.method_revert_failed", str(exc))
        return self._read(spec, {"method_key": before})

    def _method_catalog(self) -> dict[str, Any]:
        from screen_selector.cv.panel.method_catalog import available_single_method_entries
        from screen_selector.cv.settings_access import cv_method_catalog_mode_for_panel
        from screen_selector.cv.methods.core.registry import get_method_descriptor
        from screen_selector.cv.pipeline.registry import get_step_definitions_from_registry
        from screen_selector.cv.pipeline.method_graph_ui.catalog import get_graph_node_authoring_catalog

        catalog_mode = cv_method_catalog_mode_for_panel(self.panel, context="CVAgent.workflow")
        if catalog_mode is None:
            raise ValueError(QCoreApplication.translate('AgentCVWorkflow', "CV method catalog is unavailable for this panel"))
        entries = available_single_method_entries(self.panel)
        methods = []
        for category, label, key in entries:
            descriptor = get_method_descriptor(key, cv_mode=catalog_mode)
            methods.append({"method_key": key, "label": label[:120], "category": category,
                            "step_type": str(getattr(descriptor, "step_type", "") or "")})
        return {"cv_mode": str(getattr(catalog_mode, "value", catalog_mode)),
                "methods": methods,
                "pipeline_modes": ["pipeline_linear", "pipeline_graph"],
                "pipeline_step_types": list(get_step_definitions_from_registry(cv_mode=catalog_mode)),
                "graph_node_types": list(get_graph_node_authoring_catalog(catalog_mode)),
                "temporal_node_types": list(get_graph_node_authoring_catalog(catalog_mode, execution_family="temporal")),
                "operation_description_guidance": {
                    "tool": "cv.describe_operation", "selector": "category=method|step|node, key=exact catalog key",
                    "categories": {"method": "methods[].method_key", "step": "pipeline_step_types[]", "node": "graph_node_types[] (frame) or temporal_node_types[] (temporal)"},
                    "contract": "Reads complete parameter defaults/constraints and typed ports without selecting or running. "
                                "Use this for operations inside a pipeline; cv.explain_method reads only the current single-operation editor. "
                                "Dependency checks are passive and scoped; unknown is not ready. Oversized descriptions are explicitly blocked.",
                    "graph_connections": "Use cv.describe_operation(category='node') for port keys and kinds. "
                                         "Connect matching kinds. For a multi_input port, repeat connect with distinct "
                                         "source outputs and the same target port. Check all edges with cv.inspect_graph.",
                },
                "layout_regions_guidance": {
                    "step_type": "layout_regions", "inputs": {"image": "image", "elements": "elements", "anchors": "optional detections with text"},
                    "parameter": "rules: version=1, regions[]; each region has name and four boundary selectors",
                    "coordinate_contract": "Observed candidates must share current image coordinates and explicit unchanged spatial lineage; transformed inherited candidates are rejected.",
                    "selection_rule": "edge chooses candidate min/max/center along the boundary axis; selection chooses unique/min/max coordinate or nearest_anchor. "
                                      "Normalized range filters bound search, never produce coordinates. Missing or ambiguous candidates/anchors produce no region. "
                                      "Equal edge coordinates share one boundary; selected candidate IDs and failures are in read_run_result.layout_regions.",
                    "example": {"version": 1, "regions": [{"name": "observed_panel", "boundaries": {
                        side: {"kind": "candidate", "role": "separator", "orientation": "vertical" if side in {"left", "right"} else "horizontal",
                               "edge": "center", "selection": "min" if side in {"left", "top"} else "max"}
                        for side in ("left", "right", "top", "bottom")}}]},
                }}

    def _snapshot(self, *, scope_override: str | None = None) -> dict[str, Any]:
        from screen_selector.cv.panel.constants import (
            ALGO_MODE_INVALID, UI_MODE_INVALID, UI_MODE_NO_PROCESSING,
            get_current_algo_mode_key, get_current_algo_ui_mode,
        )
        from screen_selector.cv.panel.apply_handler import NO_PROCESSING_MODE
        from screen_selector.cv.panel.roles import CVPanelRole

        context = getattr(self.panel, "execution_context", None)
        token_getter = getattr(self.panel, "current_selection_context_token", None)
        token = token_getter() if callable(token_getter) else None
        if context is None or token is None or not getattr(token, "stable_key", ""):
            raise ValueError(QCoreApplication.translate('AgentCVWorkflow', "CV selection context is unavailable"))
        ports = getattr(self.panel, "context_ports", None)
        input_port = getattr(ports, "input", None)
        if input_port is None:
            raise ValueError(QCoreApplication.translate('AgentCVWorkflow', "CV input port is unavailable"))
        presentation = getattr(context, "role", None) is CVPanelRole.PRESENTATION_FULL_IMAGE
        full_check = getattr(self.panel, "apply_to_full_image_chk", None)
        full = presentation or bool(full_check is not None and full_check.isChecked())
        if scope_override is not None:
            from screen_selector.cv.panel.input_scope import capture_input_scope
            input_snapshot = capture_input_scope(self.panel, scope_override)
            full = scope_override == "full_image"
        else:
            input_snapshot = (input_port.capture_full_image(self.panel) if full
                              else input_port.capture_selected_roi(self.panel))
        input_available = input_snapshot is not None
        if not input_available and not full and scope_override is None:
            # Inspect source metadata so an explicit scope action remains
            # available without a selected object. This is not a run input.
            input_snapshot = input_port.capture_full_image(self.panel)
        if input_snapshot is None:
            raise ValueError(QCoreApplication.translate('AgentCVWorkflow', "Current CV ROI or image material is unavailable"))
        mode = get_current_algo_mode_key(self.panel)
        ui_mode = get_current_algo_ui_mode(self.panel)
        if mode in {"", "invalid", ALGO_MODE_INVALID} or ui_mode in {"", "invalid", UI_MODE_INVALID}:
            raise ValueError(QCoreApplication.translate('AgentCVWorkflow', "CV method selection is invalid"))
        # No processing is a valid authoring starting point. Inspection and
        # mode/scope selection must remain available to activate a recipe.
        recipe_available = mode != NO_PROCESSING_MODE and ui_mode != UI_MODE_NO_PROCESSING
        editor = getattr(self.panel, "method_params_editor", None)
        params = dict(editor.get_params()) if editor is not None and callable(getattr(editor, "get_params", None)) else {}
        pipeline_editor = getattr(self.panel, "pipeline_editor", None)
        authored = None
        if mode == "Pipeline" and pipeline_editor is not None:
            if str(getattr(pipeline_editor, "get_runtime_mode_key", lambda: "")()) == "pipeline_graph":
                from screen_selector.cv.pipeline.method_graph_ui.models import serialize_graph_spec
                authored = serialize_graph_spec(pipeline_editor.get_graph_spec())
            else:
                from screen_selector.cv.pipeline.models import serialize_pipeline_spec
                authored = serialize_pipeline_spec(pipeline_editor.get_spec())
        input_token = input_snapshot.roi_input_token_payload()
        identity = {"context": token.stable_key, "source": input_snapshot.canonical_source_ref,
                    "source_revision": input_snapshot.source_revision,
                    "material_revision": input_snapshot.material_revision,
                    "input_token": input_token, "mode": mode, "ui_mode": ui_mode,
                    "params": params, "authored": authored,
                    "input_available": input_available,
                    "scope": "full_image" if full else "selected_roi"}
        digest = hashlib.sha256(canonical_json(identity).encode("utf-8")).hexdigest()
        width, height = int(input_snapshot.image.shape[1]), int(input_snapshot.image.shape[0])
        return {"revision": digest, "mode": mode, "ui_mode": ui_mode,
                "recipe_available": recipe_available,
                "calls_screph_model": _calls_screph_model(mode, authored),
                "scope": identity["scope"], "source_revision": input_snapshot.source_revision,
                "material_revision": input_snapshot.material_revision,
                "source_identity_sha256": hashlib.sha256(input_snapshot.canonical_source_ref.encode("utf-8")).hexdigest(),
                "input_available": input_available,
                "roi_rect": [float(v) for v in input_snapshot.rect] if input_available else None,
                "input_size": [width, height] if input_available else None, "input_token": input_token,
                "recipe_kind": "none" if not recipe_available else
                               "graph" if mode == "Pipeline" and authored and "nodes" in authored else
                               "linear" if mode == "Pipeline" else "single_method"}

    def _set_input_scope(self, request, spec, status):
        from screen_selector.cv.panel.input_scope import set_input_scope
        scope = str(request.input_payload["scope"])
        try:
            before = self._snapshot()
            if before["revision"] != request.input_payload["expected_revision"]:
                return self._blocked(spec, "agent.cv.workflow_stale", QCoreApplication.translate('AgentCVWorkflow', "CV source or recipe changed; inspect it again."))
            target = self._snapshot(scope_override=scope)
        except (AttributeError, KeyError, TypeError, ValueError, RuntimeError) as exc:
            return self._blocked(spec, "agent.cv.scope_unavailable", str(exc))
        prepared = {"before_revision": before["revision"], "target_revision": target["revision"],
                    "before_scope": "full_image" if before["scope"] == "full_image" else "selection",
                    "scope": scope, "input_size": target["input_size"], "roi_rect": target["roi_rect"],
                    "source_revision": target["source_revision"]}
        payload, error, token = self.previews.resolve(
            request, spec, status, lambda: (prepared, None), owner=self.panel)
        if error is not None:
            return error
        if status is ActionStatus.PREVIEW:
            return ActionResult(status=status, kind=spec.kind, competence=spec.competence,
                                message=QCoreApplication.translate('AgentCVWorkflow', "Choose CV input scope {scope}; processing is a separate action.").format(scope=scope),
                                preview_payload=payload, preview_token=token, requires_confirmation=True)
        if payload != prepared:
            return self._blocked(spec, "agent.cv.scope_stale", QCoreApplication.translate('AgentCVWorkflow', "CV input changed after preview."))
        try:
            set_input_scope(self.panel, scope)
            after = self._snapshot()
            if after["revision"] != target["revision"]:
                raise RuntimeError(QCoreApplication.translate('AgentCVWorkflow', "CV owner did not select the inspected input scope."))
        except (AttributeError, TypeError, ValueError, RuntimeError) as exc:
            try:
                set_input_scope(self.panel, prepared["before_scope"])
            except (AttributeError, TypeError, ValueError, RuntimeError):
                pass
            return self._blocked(spec, "agent.cv.scope_apply_failed", str(exc))
        return ActionResult(status=status, kind=spec.kind, competence=spec.competence,
                            message=QCoreApplication.translate('AgentCVWorkflow', "CV input scope changed."), output_payload={
                                "scope": scope, "revision": after["revision"],
                                "revert_token": {"kind": spec.kind, "adapter_key": "cv",
                                                 "before_scope": prepared["before_scope"],
                                                 "after_revision": after["revision"]}})

    def _select_method(self, request, spec, status):
        method_key = str(request.input_payload.get("method_key") or "")
        try:
            before = self._snapshot()
            if request.input_payload.get("expected_revision") != before["revision"]:
                return self._blocked(spec, "agent.cv.workflow_stale", QCoreApplication.translate('AgentCVWorkflow', "CV source or recipe changed; inspect it again."))
            catalog = self._method_catalog()
            allowed = {item["method_key"] for item in catalog["methods"]}
            allowed.update(catalog["pipeline_modes"])
            if method_key not in allowed:
                return self._blocked(spec, "agent.cv.method_not_available", QCoreApplication.translate('AgentCVWorkflow', "Method is not in this panel's available catalog."))
        except (AttributeError, TypeError, ValueError, RuntimeError) as exc:
            return self._blocked(spec, "agent.cv.workflow_unavailable", str(exc))
        payload, error, preview_token = self.previews.resolve(
            request, spec, status,
            lambda: ({"before_selection": _selection(before), "after_selection": method_key,
                      "before_revision": before["revision"], "scope": before["scope"],
                      "source_revision": before["source_revision"]}, None), owner=self.panel)
        if error is not None:
            return error
        assert payload is not None
        if status is ActionStatus.PREVIEW:
            return ActionResult(status=status, kind=spec.kind, competence=spec.competence,
                                message=QCoreApplication.translate('AgentCVWorkflow', "Select CV method {method} for the current ROI.").format(method=method_key),
                                preview_payload=payload, preview_token=preview_token,
                                requires_confirmation=True)
        try:
            self._set_method(method_key)
            after = self._snapshot()
            if _selection(after) != method_key:
                raise RuntimeError(QCoreApplication.translate('AgentCVWorkflow', "CV owner did not select the requested method"))
        except (AttributeError, TypeError, ValueError, RuntimeError) as exc:
            try:
                if _selection(self._snapshot()) != _selection(before):
                    self._set_method(_selection(before))
            except (AttributeError, TypeError, ValueError, RuntimeError):
                pass
            return self._blocked(spec, "agent.cv.method_selection_failed", str(exc))
        kept = self._params_kept_from_previous_use()
        message = QCoreApplication.translate('AgentCVWorkflow', "Selected CV method {method}.").format(method=method_key)
        if kept:
            message += " " + QCoreApplication.translate(
                'AgentCVWorkflow',
                "These parameters keep values from the method's previous use, not its defaults: {names}.",
            ).format(names=", ".join(row["name"] for row in kept))
        return ActionResult(status=status, kind=spec.kind, competence=spec.competence,
                            message=message,
                            output_payload={"method_key": method_key, "revision": after["revision"],
                                            "params_kept_from_previous_use": kept,
                                            "revert_token": {"kind": spec.kind, "adapter_key": "cv",
                                                             "before_selection": payload["before_selection"],
                                                             "after_selection": method_key}})

    def _params_kept_from_previous_use(self) -> list[dict[str, Any]]:
        """Parameters the selected method did not start from its defaults with.

        The panel remembers a method's parameters between uses. An agent that
        patches only the parameters it cares about would otherwise bind the
        rest from another element without seeing it.
        """
        editor = getattr(self.panel, "method_params_editor", None)
        differing = getattr(editor, "params_differing_from_defaults", None)
        if not callable(differing):
            return []
        rows = []
        for name, (value, default) in sorted(differing().items()):
            row: dict[str, Any] = {"name": str(name)}
            # Numbers and flags only: a text value may be a local file path.
            if all(isinstance(item, (bool, int, float)) for item in (value, default)):
                row.update(value=value, default=default)
            rows.append(row)
        return rows[:32]

    def _set_method(self, method_key: str) -> None:
        from screen_selector.cv.panel.constants import set_current_algo_mode
        if not set_current_algo_mode(self.panel, method_key, emit_signal=False):
            raise ValueError(QCoreApplication.translate('AgentCVWorkflow', "CV panel rejected the method selection"))
        editor = getattr(self.panel, "method_params_editor", None)
        if method_key not in {"no_processing", "pipeline_linear", "pipeline_graph"}:
            if editor is None or not callable(getattr(editor, "set_mode", None)):
                raise ValueError(QCoreApplication.translate('AgentCVWorkflow', "CV parameter editor is unavailable"))
            editor.set_mode(method_key)
        from screen_selector.cv.panel.mode import update_visible_groups_for_mode
        update_visible_groups_for_mode(self.panel)

    def _run_current(self, request, spec, status):
        try:
            snapshot = self._snapshot()
            if not snapshot["recipe_available"]:
                return self._blocked(spec, "agent.cv.recipe_unavailable", QCoreApplication.translate('AgentCVWorkflow', "Choose a CV method or pipeline before running."))
            if not snapshot["input_available"]:
                return self._blocked(spec, "agent.cv.input_unavailable", QCoreApplication.translate('AgentCVWorkflow', "Select a CV input region or explicitly choose full image before running."))
            if request.input_payload.get("expected_revision") != snapshot["revision"]:
                return self._blocked(spec, "agent.cv.workflow_stale", QCoreApplication.translate('AgentCVWorkflow', "CV source or recipe changed; inspect it again."))
            if snapshot["calls_screph_model"] and (code := agent_refusal(
                    AIAgentSettingsAccess(self.panel.mw.settings_manager).load())):
                return ActionResult.blocked(kind=spec.kind, competence=spec.competence, code=code,
                                            message=agent_refusal_text(code), details=refusals.explanation(code))
            coordinator = getattr(getattr(self.panel, "context_ports", None), "jobs", None)
            if coordinator is None or not callable(getattr(coordinator, "submit", None)) or not hasattr(coordinator, "completed"):
                return self._blocked(spec, "agent.cv.job_owner_unavailable", QCoreApplication.translate('AgentCVWorkflow', "CV job owner is unavailable."))
            if bool(getattr(coordinator, "is_running", False)):
                return self._blocked(spec, "agent.cv.job_busy", QCoreApplication.translate('AgentCVWorkflow', "Another CV run is active."))
        except (AttributeError, TypeError, ValueError, RuntimeError) as exc:
            return self._blocked(spec, "agent.cv.workflow_unavailable", str(exc))
        payload, error, preview_token = self.previews.resolve(
            request, spec, status,
            lambda: ({"revision": snapshot["revision"], "method": snapshot["mode"],
                      "scope": snapshot["scope"], "roi_rect": snapshot["roi_rect"],
                      "input_size": snapshot["input_size"],
                      "source_revision": snapshot["source_revision"],
                      "material_revision": snapshot["material_revision"]}, None), owner=self.panel)
        if error is not None:
            return error
        assert payload is not None
        if status is ActionStatus.PREVIEW:
            return ActionResult(status=status, kind=spec.kind, competence=spec.competence,
                                message=QCoreApplication.translate('AgentCVWorkflow', "Run current CV recipe on the inspected source and ROI."),
                                preview_payload=payload, preview_token=preview_token,
                                requires_confirmation=True)
        job_id = ""

        def finished(owner_request, result, publication):
            run = self._runs.get(job_id)
            if run is None or owner_request is not run.request:
                return
            try:
                coordinator.completed.disconnect(finished)
            except (RuntimeError, TypeError):
                pass
            run.completion_listener = None
            # The receipt outlives the run; the frame stays with the CV panel.
            run.release_pixels()
            run.runtime_job_id = str(getattr(getattr(result, "request", None), "job_id", "") or "")
            run.reason = str(getattr(publication, "reason", "") or "")
            frame = getattr(getattr(result, "value", None), "frame", None)
            if not bool(getattr(publication, "accepted", False)) or frame is None:
                run.state = "failed"
                return
            evidence = _frame_evidence(frame, owner_request)
            if evidence["status"] not in {"ok", "ok_empty"}:
                run.state = "failed"
                run.result = evidence
                return
            run.state = "completed"
            run.frame_owner = getattr(self.panel, "_last_result_frame", None)
            run.result = evidence

        coordinator.completed.connect(finished)
        try:
            self.panel.apply(force_save=False, show_warning_dialogs=False, explicit_run=True, initiator="agent")
            owner_request = getattr(coordinator, "active_request", None)
            if owner_request is None:
                raise RuntimeError("CV owner did not accept the run; cv.inspect_runs gives the reason")
            if (getattr(owner_request, "mode", None) != snapshot["mode"]
                    or getattr(owner_request, "ui_mode", None) != snapshot["ui_mode"]
                    or tuple(float(v) for v in getattr(owner_request, "roi_rect", ())) != tuple(snapshot["roi_rect"])
                    or owner_request.roi_input_token() != snapshot["input_token"]):
                coordinator.cancel(QCoreApplication.translate('AgentCVWorkflow', "Agent CV run source or recipe changed during dispatch"))
                raise RuntimeError(QCoreApplication.translate('AgentCVWorkflow', "CV owner submitted a different source or method"))
            job_id = owner_request.run_id
            self._runs[job_id] = _Run(owner_request, dict(snapshot["input_token"]), snapshot["revision"],
                                      completion_listener=finished)
            while len(self._runs) > 24:
                self._retire(self._runs.popitem(last=False)[1], coordinator)
        except Exception as exc:
            try:
                coordinator.completed.disconnect(finished)
            except (RuntimeError, TypeError):
                pass
            return self._blocked(spec, "agent.cv.run_not_started", str(exc))
        return ActionResult(status=status, kind=spec.kind, competence=spec.competence,
                            message=QCoreApplication.translate('AgentCVWorkflow', "CV run submitted; read cv.run_status before inspecting results."),
                            output_payload={"job_id": job_id, "state": "running",
                                            "revision": snapshot["revision"]})

    def _status(self, spec, job_id):
        run = self._runs.get(job_id)
        if run is None:
            return self._blocked(spec, "agent.cv.job_unknown", QCoreApplication.translate('AgentCVWorkflow', "This CV job belongs to another panel or expired."))
        current = self._run_still_current(run)
        return self._read(spec, {"job_id": job_id, "state": run.state if current else "stale",
                                 "runtime_job_id": run.runtime_job_id,
                                 "publication_reason": run.reason,
                                 "code_failures": validate_code_failures((run.result or {}).get("code_failures")) if current else [],
                                 "current_source": current})

    def cancel_owned_run(self, job_id: str) -> bool:
        """Stop only the currently submitted job created by this adapter."""
        run = self._runs.get(str(job_id))
        coordinator = getattr(getattr(self.panel, "context_ports", None), "jobs", None)
        if (run is None or run.state != "running" or coordinator is None
                or getattr(coordinator, "active_request", None) is not run.request):
            return False
        if not coordinator.cancel(QCoreApplication.translate('AgentCVWorkflow', "Agent CV task was stopped.")):
            return False
        listener = run.completion_listener
        if listener is not None:
            try:
                coordinator.completed.disconnect(listener)
            except (RuntimeError, TypeError):
                pass
        run.completion_listener = None
        run.state = "cancelled"
        run.release_pixels()
        run.frame_owner = None
        run.result = None
        run.reason = "cancelled_by_agent_task"
        return True

    @staticmethod
    def _retire(run: _Run, coordinator) -> None:
        """Drop the listener of an evicted receipt so it cannot keep a request alive."""
        listener, run.completion_listener = run.completion_listener, None
        if listener is not None:
            try:
                coordinator.completed.disconnect(listener)
            except (RuntimeError, TypeError):
                pass
        run.release_pixels()

    def _result(self, spec, job_id):
        run = self._runs.get(job_id)
        if run is None:
            return self._blocked(spec, "agent.cv.job_unknown", QCoreApplication.translate('AgentCVWorkflow', "This CV job belongs to another panel or expired."))
        if run.state != "completed" or run.result is None:
            details = {}
            if run.state == "failed" and run.result is not None and self._run_still_current(run):
                details = {"job_id": job_id, "state": "failed",
                           "code_failures": validate_code_failures(run.result.get("code_failures"))}
            return ActionResult.blocked(kind=spec.kind, competence=spec.competence,
                                        code="agent.cv.result_not_published",
                                        message=QCoreApplication.translate('AgentCVWorkflow', "The CV run has no successful published result; cv.inspect_runs with this number as run_id gives its outcome and steps."), details=details)
        if not self._run_still_current(run) or run.frame_owner is not getattr(self.panel, "_last_result_frame", None):
            return self._blocked(spec, "agent.cv.result_stale", QCoreApplication.translate('AgentCVWorkflow', "CV source or displayed result changed."))
        return self._read(spec, {"job_id": job_id, "runtime_job_id": run.runtime_job_id,
                                 "source_revision": run.result["source_revision"], **run.result})

    def _inspect_runs(self, spec, arguments: Mapping[str, Any]) -> ActionResult:
        jobs = getattr(getattr(self.panel, "context_ports", None), "jobs", None)
        history = getattr(jobs, "runs", None)
        if history is None:
            return self._blocked(spec, "agent.cv.run_history_unavailable", QCoreApplication.translate('AgentCVWorkflow', "This CV panel keeps no run history."))
        try:
            if "run_id" not in arguments:
                return self._read(spec, {"runs": history.recent(self.panel.mw, **arguments)})
            run = history.read(self.panel.mw, arguments["run_id"])
        except (AttributeError, ValueError) as exc:
            return self._blocked(spec, "agent.cv.run_history_unavailable", str(exc))
        if run is None:
            return self._blocked(spec, "agent.cv.run_unknown", QCoreApplication.translate('AgentCVWorkflow', "This CV run belongs to another project or is no longer in the history."))
        return self._read(spec, {"run": run})

    def _run_still_current(self, run: _Run) -> bool:
        from screen_selector.cv.panel.result_observation import input_matches_current
        if getattr(self.panel, "_cv_shutdown", False):
            return False
        try:
            publication_guard = getattr(run, "publication_guard", None)
            if publication_guard is not None:
                publication_guard()
            if self._snapshot()["revision"] != run.revision:
                return False
        except (AttributeError, TypeError, ValueError, RuntimeError):
            return False
        if not input_matches_current(self.panel, run.input_token):
            return False
        return str(getattr(self.panel, "_last_execution_recipe_hash", "") or "") == str(
            getattr(run.request, "execution_recipe_hash", "") or "") if run.state == "completed" else True

    @staticmethod
    def _read(spec, payload):
        return ActionResult(status=ActionStatus.APPLIED, kind=spec.kind,
                            competence=spec.competence, message=spec.title,
                            output_payload=payload)

    @staticmethod
    def _blocked(spec, code, message):
        return ActionResult.blocked(kind=spec.kind, competence=spec.competence,
                                    code=code, message=message)


def _calls_screph_model(operation: str, recipe: Mapping[str, Any] | None = None) -> bool:
    """Whether a run asks the model which Screph calls itself: an enabled AI request, also in a nested graph."""
    from screen_selector.cv.results.programmable_outputs import programmable_operation_type

    if programmable_operation_type(operation) == "ai_request":
        return True
    rows = (*(recipe or {}).get("steps", ()), *(recipe or {}).get("nodes", ()))
    return any(row.get("enabled", True) and _calls_screph_model(
        row.get("type") or row.get("node_type"),
        ((row.get("params") or {}).get("definition") or {}).get("graph")) for row in rows)


def _selection(snapshot: Mapping[str, Any]) -> str:
    ui_mode = str(snapshot.get("ui_mode") or "")
    return ui_mode if ui_mode in {"no_processing", "pipeline_linear", "pipeline_graph"} else str(snapshot.get("mode") or "")


def _bounded(value: object, *, depth: int = 0) -> Any:
    if depth > 3:
        return "<nested>"
    if type(value) is float and not math.isfinite(value):
        return None
    if value is None or type(value) in {bool, int, float}:
        return value
    if isinstance(value, str):
        return value[:500]
    if isinstance(value, Mapping):
        return {str(key)[:64]: _bounded(item, depth=depth + 1)
                for key, item in list(value.items())[:24]
                if str(key).lower() not in {"path", "image", "mask", "url", "uri"}
                and not str(key).lower().endswith(("_path", "_file", "_url", "_uri"))}
    if isinstance(value, (list, tuple)):
        return [_bounded(item, depth=depth + 1) for item in value[:16]]
    item = getattr(value, "item", None)
    if callable(item):
        try:
            return _bounded(item(), depth=depth + 1)
        except (ValueError, TypeError):
            pass
    return "<non-text payload>"


def _numeric_metrics(values: Mapping) -> dict:
    numbers = {}
    for key, value in values.items():
        if type(value) in (bool, int, float):
            numbers[str(key)] = _bounded(value)
            if len(numbers) == 24:
                break
    return numbers


def _frame_evidence(frame: object, request: object) -> dict[str, Any]:
    from screen_selector.cv.programmable.values import CVValuePayload

    status = getattr(frame, "normalized_status", lambda: "unknown")()
    status = str(getattr(status, "value", status))
    issues = getattr(frame, "issue_data", lambda: [])()
    text = getattr(frame, "text", None)
    detections = getattr(frame, "detections", None)
    elements = getattr(frame, "elements", None)
    contours = getattr(frame, "contours", None)
    metrics = getattr(frame, "metrics", None) or {}
    values = getattr(frame, "values", None)
    node_metrics = {
        row["id"]: _numeric_metrics(row["numeric_metrics"])
        for row in metrics.get("pipeline_steps", ())
        if isinstance(row, Mapping) and isinstance(row.get("id"), str)
        and isinstance(row.get("numeric_metrics"), Mapping) and row["numeric_metrics"]
    }
    evidence = {
        "status": status, "issues": _bounded(issues), "text": _bounded(text),
        "code_failures": project_frame_code_failures(frame),
        "detections": _bounded(detections), "elements": _bounded(elements),
        "contour_count": len(contours) if isinstance(contours, (list, tuple)) else 0,
        "values_summary": values.summary() if isinstance(values, CVValuePayload) else None,
        **project_cv_values(values),
        "numeric_metrics": _numeric_metrics(metrics),
        "numeric_metrics_by_node": node_metrics,
        "roi_rect_source": [float(v) for v in getattr(request, "roi_rect", ())],
        "geometry_space": "cv_result_current; inspect recipe spatial transforms before mapping to source",
        "source_revision": _source_revision(request),
        "recipe_hash": str(getattr(request, "execution_recipe_hash", "") or ""),
        "result_kind": ("live_preview" if getattr(request, "live_preview", False) else
                        "apply" if getattr(request, "force_save", False) else "explicit_transient"),
        "save_requested": bool(getattr(request, "force_save", False)),
    }
    layout = dict(getattr(frame, "data", {}) or {}).get("layout_regions")
    if isinstance(layout, Mapping):
        evidence["layout_regions"] = {
            "rules_sha256": str(layout.get("rules_sha256") or "")[:64],
            "regions": [{"name": str(row.get("name") or "")[:160], "status": str(row.get("status") or "")[:32],
                         "issues": _bounded(row.get("issues", [])),
                         "boundaries": [{"side": side, "coordinate": detail.get("coordinate"),
                                         "kind": detail.get("kind"),
                                         "candidate_ids": list(detail.get("candidate_ids", []))[:16],
                                         "candidate_count": detail.get("candidate_count", 0),
                                         "anchor_ids": list(detail.get("anchor_ids", []))[:16]}
                                        for side, detail in dict(row.get("boundaries", {})).items()
                                        if side in {"left", "right", "top", "bottom"} and isinstance(detail, Mapping)]}
                        for row in list(layout.get("regions", []))[:16] if isinstance(row, Mapping)]}
    return evidence




def _source_revision(request: object) -> int | None:
    try:
        recipe = request.execution_recipe()
        return int(recipe.lineage.source_revision)
    except (AttributeError, TypeError, ValueError):
        return None
