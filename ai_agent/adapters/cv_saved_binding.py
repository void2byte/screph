"""Explicit inspection and reviewed restoration of an element's saved CV intent."""

from copy import deepcopy
from hashlib import sha256

from PySide6.QtCore import QCoreApplication

from ..contracts import ActionResult, ActionStatus
from .cv_payloads import canonical_json
from .cv_result_regions import _canvas_for_panel

INSPECT_BOUND_WORKFLOW = "cv.inspect_bound_workflow"
RESTORE_BOUND_WORKFLOW = "cv.restore_bound_workflow"
SET_BOUND_TEMPLATE_THRESHOLD = "cv.set_bound_template_threshold"



def binding_digest(binding):
    return sha256(canonical_json(binding).encode("utf-8")).hexdigest()


def recipe_projection(binding):
    """Describe published code identity without delivering its source or pixels."""
    from screen_selector.cv.programmable.contracts import validate_published_source
    result, blocks = deepcopy(binding), []
    operations = [*result["pipeline"].get("steps", []), *result["graph"].get("nodes", [])]
    if "source_digest" in result["params"]:
        operations.append({"id": "single_method", "type": "python_code", "params": result["params"]})
    for row in operations:
        params = row.get("params") or {}
        if (row.get("type") != "python_code" and row.get("node_type") != "python_code"
                and "source_digest" not in params):
            continue
        source = params.pop("source", "")
        published = False
        if source:
            validate_published_source({**params, "source": source})
            published = True
        blocks.append({"step_id": row.get("id", row.get("node_id", "")),
            "revision": params.get("revision"), "source_digest": params.get("source_digest", ""),
            "source_contract_digest": params.get("source_contract_digest", ""),
            "trusted_code": params.get("trusted_code") is True,
            "source_bytes": len(source.encode("utf-8")), "published": published})
    return result, blocks


def panel_configuration(panel):
    """Read exact authored controls independently of the saved element binding."""
    from screen_selector.cv.panel.constants import get_current_algo_mode_key, get_current_algo_ui_mode
    from screen_selector.cv.pipeline.models import serialize_pipeline_spec
    from screen_selector.cv.pipeline.method_graph_ui.models import serialize_graph_spec
    workspace = panel.pipeline_editor
    pipeline, graph = workspace.get_spec(), workspace.get_graph_spec()
    return {"mode": get_current_algo_mode_key(panel), "ui_mode": get_current_algo_ui_mode(panel),
        "params": deepcopy(panel.method_params_editor.get_params()),
        "pipeline": serialize_pipeline_spec(pipeline) if pipeline is not None else {},
        "graph": serialize_graph_spec(graph) if graph is not None else {},
        "runtime_mode": workspace.get_runtime_mode_key(),
        "full_image": panel.apply_to_full_image_chk.isChecked()}


def verify_restored(panel, binding):
    configured = panel_configuration(panel)
    if (configured["mode"] != binding["mode"] or configured["ui_mode"] != binding["ui_mode"]
            or configured["full_image"] != binding["full_image"]):
        raise RuntimeError(QCoreApplication.translate('AgentCVSavedBinding', "CV owner did not restore the exact saved mode and scope."))
    if binding["mode"] == "Pipeline":
        key = "graph" if binding["ui_mode"] == "pipeline_graph" else "pipeline"
        if configured[key] != binding[key] or configured["runtime_mode"] != binding["ui_mode"]:
            raise RuntimeError(QCoreApplication.translate('AgentCVSavedBinding', "CV owner did not restore the exact saved processing recipe."))
    elif configured["params"] != binding["params"]:
        raise RuntimeError(QCoreApplication.translate('AgentCVSavedBinding', "CV owner did not restore the exact saved operation parameters."))


class CVSavedBindingActions:
    def __init__(self, panel, previews, snapshot):
        self.panel, self.previews, self.snapshot = panel, previews, snapshot

    def _capture(self, arguments, *, editing=False, restoring=False):
        from screen_selector.cv.deferred_binding import element_binding
        from screen_selector.selector.application.canvas_object_inventory import object_key, resolve_object
        from screen_selector.selector.application.element_commands import ElementCommandService
        from screen_selector.selector.domain.selection_subject import SelectionSubjectKind
        canvas = _canvas_for_panel(self.panel)
        revision = ElementCommandService(canvas).capture_turn_revision().digest
        if revision != arguments["expected_canvas_revision"]:
            raise ValueError(QCoreApplication.translate('AgentCVSavedBinding', "Canvas changed; inspect objects again."))
        subject_id = resolve_object(canvas, "element", arguments["subject_id"])
        element = canvas.elements_cache[subject_id]
        owner = getattr(getattr(self.panel, "mw", None), "deferred_cv_binding", None)
        if owner is None or getattr(owner, "panel", None) is not self.panel:
            raise ValueError(QCoreApplication.translate('AgentCVSavedBinding', "Canvas CV binding owner is unavailable."))
        binding = element_binding(element)
        if binding is None:
            raise ValueError(QCoreApplication.translate('AgentCVSavedBinding', "The target Canvas element has no saved CV workflow."))
        projected, blocks = recipe_projection(binding)
        availability = owner.availability_for(subject_id)
        snapshot = None
        if editing or restoring:
            if subject_id in canvas.hidden_element_ids or canvas.is_object_locked(SelectionSubjectKind.ELEMENT, subject_id):
                raise ValueError(QCoreApplication.translate('AgentCVSavedBinding', "The target Canvas element is hidden or locked."))
            context = self.panel.current_selection_context_token()
            if str(context.element_id) != subject_id:
                raise ValueError(QCoreApplication.translate('AgentCVSavedBinding', "Activate this element with canvas.activate_object before restoring its saved workflow."))
            coordinator = getattr(self.panel.mw, "selection_coordinator", None)
            if coordinator is None:
                raise ValueError(QCoreApplication.translate('AgentCVSavedBinding', "Canvas selection owner is unavailable."))
            reason = coordinator.draft_activation_block_reason()
            if reason:
                raise ValueError(reason)
            if restoring and not availability["available"]:
                raise ValueError(availability["reason"])
            snapshot = self.snapshot()
            if (snapshot["revision"] != arguments["expected_cv_revision"]
                    or binding_digest(binding) != arguments["expected_binding_digest"]):
                raise ValueError(QCoreApplication.translate('AgentCVSavedBinding', "CV workflow or saved binding changed; inspect them again."))
            if getattr(self.panel, "_history_manager", None) is None:
                raise ValueError(QCoreApplication.translate('AgentCVSavedBinding', "CV history owner is unavailable."))
        return canvas, element, owner, binding, {"subject_id": subject_id,
            "subject_key": object_key("element", element),
            "canvas_revision": revision, "binding_digest": binding_digest(binding),
            "method": binding["mode"], "ui_mode": binding["ui_mode"],
            "scope": "full_image" if binding["full_image"] else "selected_roi",
            "saved_recipe": projected, "code_blocks": blocks,
            "source_available": availability["available"], "source_unavailable_reason": availability["reason"],
            "restore_guidance": "Activate this element, read cv.inspect_workflow and restore with cv.restore_bound_workflow. Restoration does not execute code."}, snapshot

    def dispatch(self, request, spec, status):
        restoring = spec.kind == RESTORE_BOUND_WORKFLOW
        editing = spec.kind == SET_BOUND_TEMPLATE_THRESHOLD
        try:
            canvas, element, owner, binding, observation, snapshot = self._capture(request.input_payload, restoring=restoring, editing=editing)
            if not (restoring or editing):
                return ActionResult(status=ActionStatus.APPLIED, kind=spec.kind, competence=spec.competence,
                    message=QCoreApplication.translate('AgentCVSavedBinding', "Saved Canvas CV workflow inspected."), output_payload=observation)
            prepared = {"subject_id": observation["subject_id"], "canvas_revision": observation["canvas_revision"],
                "binding_digest": observation["binding_digest"], "cv_revision": snapshot["revision"],
                "context_key": self.panel.current_selection_context_token().stable_key,
                "canvas_owner_id": id(canvas), "binding_owner_id": id(owner), "element_owner_id": id(element),
                "draft_sha256": binding_digest(panel_configuration(self.panel)),
                "history_owner_id": id(self.panel._history_manager),
                "history_revision": binding_digest({"ids": [state.id for state in self.panel._history_manager.get_history()],
                    "index": self.panel._history_manager.current_index}),
                "method": observation["method"], "ui_mode": observation["ui_mode"], "scope": observation["scope"],
                "code_blocks": observation["code_blocks"], "undo_available": True, "executes_code": False}
            if editing:
                updated = owner.preview_template_threshold(observation["subject_id"], binding, request.input_payload["threshold"])
                prepared.update(previous_threshold=binding["params"]["threshold"],
                                threshold=updated["params"]["threshold"], updated_digest=binding_digest(updated))
            payload, error, token = self.previews.resolve(request, spec, status,
                lambda: (prepared, None), owner=self.panel)
            if error is not None:
                return error
            if status is ActionStatus.PREVIEW:
                return ActionResult(status=status, kind=spec.kind, competence=spec.competence,
                    message=(QCoreApplication.translate('AgentCVSavedBinding', "Change only the saved template threshold from {old} to {new}.").format(
                        old=prepared["previous_threshold"], new=prepared["threshold"]) if editing else
                        QCoreApplication.translate('AgentCVSavedBinding', "Restore this saved workflow into the CV panel; execution is a separate action.")),
                    preview_payload=payload, preview_token=token, requires_confirmation=True)
            if payload != prepared:
                raise ValueError(QCoreApplication.translate('AgentCVSavedBinding', "CV draft, Canvas or saved binding changed after preview."))
            if editing:
                owner.set_bound_template_threshold(observation["subject_id"], binding, prepared["threshold"])
                return ActionResult(status=ActionStatus.APPLIED, kind=spec.kind, competence=spec.competence,
                    message=QCoreApplication.translate('AgentCVSavedBinding', "Saved template threshold changed."),
                    output_payload={"subject_id": observation["subject_id"], "binding_digest": prepared["updated_digest"],
                                    "previous_threshold": prepared["previous_threshold"], "threshold": prepared["threshold"],
                                    "undo_available": True, "executes_code": False})
        except (AttributeError, KeyError, TypeError, ValueError, RuntimeError) as exc:
            if (restoring or editing) and status is not ActionStatus.PREVIEW:
                self.previews.discard_preview_token(request.preview_token)
            from screen_selector.selector.application.canvas_object_inventory import ElementCommandError
            if isinstance(exc, ElementCommandError):
                from .selector_commands import element_command_refusal
                return element_command_refusal(spec, exc)
            return ActionResult.blocked(kind=spec.kind, competence=spec.competence,
                code="agent.cv.saved_binding_unavailable", message=str(exc))
        from screen_selector.cv.history.integration import capture_history_state, _restore_state, sync_to_selected_element
        try:
            before_configuration = panel_configuration(self.panel)
            before = capture_history_state(self.panel, exact_draft=True)
            if (before.pipeline_spec != before_configuration["pipeline"]
                    or before.graph_spec != before_configuration["graph"]):
                raise ValueError(QCoreApplication.translate('AgentCVSavedBinding', "CV history could not capture the exact current processing draft."))
        except (AttributeError, TypeError, ValueError, RuntimeError) as exc:
            return ActionResult.blocked(kind=spec.kind, competence=spec.competence,
                code="agent.cv.saved_binding_capture_failed", message=str(exc))
        automatic = self.panel.automatic_compute
        previous = getattr(self.panel, "_restoring_selection_analysis_state", False)
        self.panel._restoring_selection_analysis_state = True
        automatic.invalidate()
        try:
            try:
                if not owner.restore(observation["subject_id"]):
                    raise RuntimeError(QCoreApplication.translate('AgentCVSavedBinding', "CV owner rejected restoration of the saved workflow."))
                sync_to_selected_element(self.panel, observation["subject_id"], preserve_cv_draft=True)
                verify_restored(self.panel, binding)
                from screen_selector.cv.deferred_binding import element_binding
                current_canvas, current_element, current_owner, _current_binding, current_observation, _ = self._capture(request.input_payload)
                if (element_binding(element) != binding or current_canvas is not canvas
                        or current_element is not element or current_owner is not owner
                        or current_observation["canvas_revision"] != prepared["canvas_revision"]
                        or not current_observation["source_available"]
                        or self.panel.current_selection_context_token().stable_key != prepared["context_key"]):
                    raise RuntimeError(QCoreApplication.translate('AgentCVSavedBinding', "Canvas binding changed during restoration."))
                after = capture_history_state(self.panel, exact_draft=True)
                after_snapshot = self.snapshot()
            except Exception as exc:
                _restore_state(self.panel, before)
                if panel_configuration(self.panel) != before_configuration:
                    raise RuntimeError(QCoreApplication.translate('AgentCVSavedBinding', "Saved workflow restoration failed and its prior draft could not be recovered.")) from exc
                return ActionResult.blocked(kind=spec.kind, competence=spec.competence,
                    code="agent.cv.saved_binding_restore_failed", message=str(exc),
                    details={"draft_restored": True, "history_changed": False})
            # History is mutated only after exact owner read-back succeeds.
            self.panel._history_manager.push(before)
            self.panel._history_manager.push(after)
        finally:
            automatic.invalidate()
            self.panel._restoring_selection_analysis_state = previous
        return ActionResult(status=ActionStatus.APPLIED, kind=spec.kind, competence=spec.competence,
            message=QCoreApplication.translate('AgentCVSavedBinding', "Saved workflow restored into the CV panel."), output_payload={
                "subject_id": observation["subject_id"], "binding_digest": observation["binding_digest"],
                "revision": after_snapshot["revision"], "code_blocks": observation["code_blocks"],
                "undo_available": True, "executes_code": False, "canonical_binding_changed": False})
