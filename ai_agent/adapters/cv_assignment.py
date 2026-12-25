"""Bind the current CV panel recipe to a selected Canvas element."""

from __future__ import annotations

import hashlib

from PySide6.QtCore import QCoreApplication

from ..contracts import ActionResult, ActionStatus
from .cv_payloads import canonical_json
from .cv_result_regions import _canvas_for_panel



def _binding_digest(binding: dict | None) -> str:
    return hashlib.sha256(canonical_json(binding).encode("utf-8")).hexdigest()


class CVAssignmentActions:
    def __init__(self, panel, previews, snapshot):
        self.panel = panel
        self.previews = previews
        self.snapshot = snapshot
        from .cv_saved_binding import CVSavedBindingActions
        self.saved_bindings = CVSavedBindingActions(panel, previews, snapshot)

    def _capture(self, snapshot):
        from screen_selector.cv.panel.apply_handler import capture_apply_request

        ports = self.panel.context_ports
        full = snapshot["scope"] == "full_image"
        input_snapshot = (ports.input.capture_full_image(self.panel) if full
                          else ports.input.capture_selected_roi(self.panel))
        if input_snapshot is None or input_snapshot.roi_input_token_payload() != snapshot["input_token"]:
            raise ValueError(QCoreApplication.translate('AgentCVAssignment', "CV input changed before assignment."))
        workspace = getattr(self.panel, "pipeline_editor", None)
        runtime_getter = getattr(workspace, "get_runtime_mode_key", None)
        pipeline_runtime = str(runtime_getter() or "") if callable(runtime_getter) else ""
        return capture_apply_request(
            self.panel, input_snapshot=input_snapshot, mode=snapshot["mode"],
            ui_mode=snapshot["ui_mode"], pipeline_runtime=pipeline_runtime,
            force_save=False, is_full_image=full, show_warning_dialogs=False,
        )

    def dispatch(self, request, spec, status):
        from screen_selector.cv.deferred_binding import element_binding
        from screen_selector.selector.application.canvas_object_inventory import ElementCommandError, resolve_object
        from screen_selector.selector.application.element_commands import ElementCommandService

        args = request.input_payload
        try:
            snapshot = self.snapshot()
            if args["expected_cv_revision"] != snapshot["revision"]:
                raise ValueError(QCoreApplication.translate('AgentCVAssignment', "CV source or recipe changed; inspect it again."))
            canvas = _canvas_for_panel(self.panel)
            if canvas._project_mutation_gateway() is None:
                raise ValueError(QCoreApplication.translate('AgentCVAssignment', "Canvas project history is unavailable."))
            revision = ElementCommandService(canvas).capture_turn_revision()
            if args["expected_canvas_revision"] != revision.digest:
                raise ValueError(QCoreApplication.translate('AgentCVAssignment', "Canvas changed; inspect objects again."))
            subject_id = resolve_object(canvas, "element", args["subject_id"])
            context = self.panel.current_selection_context_token()
            if str(context.element_id) != subject_id:
                raise ValueError(QCoreApplication.translate('AgentCVAssignment', "Activate the target Canvas element with canvas.activate_object, then read cv.inspect_workflow again before assignment. canvas.select_elements only changes the SelectionSet."))
            element = canvas.elements_cache[subject_id]
            if subject_id in canvas.hidden_element_ids:
                raise ValueError(QCoreApplication.translate('AgentCVAssignment', "The target Canvas element is unavailable."))
            from screen_selector.selector.domain.selection_subject import SelectionSubjectKind
            if canvas.is_object_locked(SelectionSubjectKind.ELEMENT, subject_id):
                raise ValueError(QCoreApplication.translate('AgentCVAssignment', "The target Canvas element is locked."))
            owner = getattr(getattr(self.panel, "mw", None), "deferred_cv_binding", None)
            if owner is None or getattr(owner, "panel", None) is not self.panel:
                raise ValueError(QCoreApplication.translate('AgentCVAssignment', "Canvas CV binding owner is unavailable."))
            captured = self._capture(snapshot)
            binding = owner.validate_assignment(captured, element_id=subject_id)
            if self.snapshot()["revision"] != snapshot["revision"]:
                raise ValueError(QCoreApplication.translate('AgentCVAssignment', "CV source or recipe changed during assignment capture."))
            prior = element_binding(element)
        except ElementCommandError as exc:
            from .selector_commands import element_command_refusal
            return element_command_refusal(spec, exc)
        except (AttributeError, KeyError, TypeError, ValueError, RuntimeError) as exc:
            return ActionResult.blocked(kind=spec.kind, competence=spec.competence,
                                        code="agent.cv.assignment_unavailable", message=str(exc))
        payload, error, token = self.previews.resolve(
            request, spec, status,
            lambda: ({"subject_id": subject_id, "cv_revision": snapshot["revision"],
                      "canvas_revision": revision.digest, "canvas_owner_id": id(canvas),
                      "context_key": context.stable_key, "binding_digest": _binding_digest(binding),
                      "previous_binding_digest": _binding_digest(prior),
                      "method": binding["mode"], "ui_mode": binding["ui_mode"],
                      "scope": "full_image" if binding["full_image"] else "selected_roi",
                      "undo_available": True}, None), owner=self.panel)
        if error is not None:
            return error
        assert payload is not None
        if status is ActionStatus.PREVIEW:
            return ActionResult(status=status, kind=spec.kind, competence=spec.competence,
                                message=QCoreApplication.translate('AgentCVAssignment', "Assign the current CV workflow to Canvas element {subject_id}.").format(subject_id=subject_id),
                                preview_payload=payload, preview_token=token,
                                requires_confirmation=True)
        if (payload["canvas_owner_id"] != id(canvas) or payload["canvas_revision"] != revision.digest
                or payload["cv_revision"] != snapshot["revision"] or payload["context_key"] != context.stable_key
                or payload["binding_digest"] != _binding_digest(binding)
                or payload["previous_binding_digest"] != _binding_digest(prior)):
            return ActionResult.blocked(kind=spec.kind, competence=spec.competence,
                                        code="agent.cv.assignment_stale",
                                        message=QCoreApplication.translate('AgentCVAssignment', "CV workflow or Canvas changed after preview."))
        try:
            saved = owner.assign_request(captured, element_id=subject_id)
            if _binding_digest(saved) != payload["binding_digest"]:
                raise RuntimeError(QCoreApplication.translate('AgentCVAssignment', "Canvas preserved a different CV workflow."))
        except (AttributeError, TypeError, ValueError, RuntimeError) as exc:
            return ActionResult.blocked(kind=spec.kind, competence=spec.competence,
                                        code="agent.cv.assignment_failed", message=str(exc))
        return ActionResult(status=ActionStatus.APPLIED, kind=spec.kind,
                            competence=spec.competence,
                            message=QCoreApplication.translate('AgentCVAssignment', "Current CV workflow assigned to the Canvas element."),
                            output_payload={"subject_id": subject_id,
                                            "binding_digest": payload["binding_digest"],
                                            "scope": payload["scope"], "undo_available": True})
