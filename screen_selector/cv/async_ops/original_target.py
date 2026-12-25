"""GUI admission and freshness for an ordinary apply's original Canvas owner."""

from dataclasses import replace
from uuid import uuid4

from PySide6.QtCore import QObject
from PySide6.QtGui import QImage

from screen_selector.cv.auto_tune.background_contracts import BackgroundCVTarget, canonical_json
from screen_selector.cv.results.persistence_inputs import CVApplyPersistenceAdmission
from screen_selector.selector.application.background_cv_target import (
    element_processing_identity, element_source_identity, project_identity,
    validate_background_target,
)


def editor_identity(panel):
    from screen_selector.cv.panel.apply_handler import _capture_pipeline_payloads
    from screen_selector.cv.panel.constants import get_current_algo_mode_key, get_current_algo_ui_mode
    mode, ui_mode = get_current_algo_mode_key(panel), get_current_algo_ui_mode(panel)
    pipeline, graph = _capture_pipeline_payloads(panel, mode=mode, ui_mode=ui_mode)
    return canonical_json({"mode": mode, "ui_mode": ui_mode,
                           "params": {} if mode == "Pipeline" else panel.method_params_editor.get_params(),
                           "pipeline": pipeline, "graph": graph})


def capture_apply_persistence(panel, request, input_snapshot):
    """Capture values only; ordinary methods/pipelines never resolve a model."""
    if (not request.force_save or not request.auto_save_on_apply
            or request.live_preview):
        return request
    from screen_selector.cv.panel.roles import CVPanelRole
    if getattr(getattr(panel, "execution_context", None), "role", None) is CVPanelRole.PRESENTATION_FULL_IMAGE:
        return request
    if request.is_full_image and request.mode == "Text / OCR":
        return request
    context = panel.current_selection_context_token()
    if not getattr(context, "element_id", ""):
        return request
    mw = panel.mw
    element = mw.selection_manager.get_element_by_id(context.element_id)
    if element is None:
        raise ValueError("CV target no longer exists")
    generation, project_ref, session = project_identity(mw)
    if not session:
        raise ValueError("CV result session is unavailable")
    canonical = mw.canvas_controller.image_source.image
    if not isinstance(canonical, QImage) or canonical.isNull():
        raise ValueError("Canonical source pixels are unavailable")
    if canonical.sizeInBytes() + request.image.nbytes > 128 * 1024 * 1024:
        raise ValueError("CV input exceeds 128 MiB")
    target = BackgroundCVTarget(
        uuid4().hex, element.id, element.uuid_val, generation, project_ref, session,
        canonical_json(context.to_dict()), canonical_json(element.geometry_v1.to_payload()),
        element_source_identity(element), element_processing_identity(element), editor_identity(panel),
    )
    validate_background_target(mw, target)
    replace_path = request.series_replace_image_path
    kind = "cv_mask" if request.save_mask_as_new else "cv_result"
    if not request.series_target_element_id and not request.save_mask_as_new and not replace_path:
        replace_path = next((entry.image_path for entry in reversed(element.image_series)
                             if str(entry.annotation or "").startswith("cv_result")), "")
    admission = CVApplyPersistenceAdmission(
        target, replace(input_snapshot, image=request.image, roi_shape_mask=request.roi_shape_mask),
        canonical.copy(), request.owner_id, replace_path, kind,
    )
    request = replace(request, persistence_admission=admission)
    guard = OriginalTargetGuard(panel, request)
    guards = getattr(panel, "_cv_original_target_guards", None)
    if guards is None:
        guards = panel._cv_original_target_guards = {}
    guards[target.request_id] = guard
    return request


class OriginalTargetGuard(QObject):
    def __init__(self, panel, request):
        super().__init__(panel)
        self.panel, self.request, self.invalidated = panel, request, False
        self._connections = []
        for name, signal_name in (("method_params_editor", "params_changed"),
                                  ("pipeline_editor", "changed"),
                                  ("method_flow_editor", "changed"),
                                  ("mode_box", "currentIndexChanged"),
                                  ("single_method_box", "currentIndexChanged")):
            signal = getattr(getattr(panel, name, None), signal_name, None)
            if signal is not None:
                signal.connect(self._editor_changed)
                self._connections.append(signal)

    def _editor_changed(self, *_):
        if getattr(self.panel, "_restoring_selection_analysis_state", False):
            return
        target = self.request.persistence_admission.target
        context = self.panel.current_selection_context_token()
        # Navigation can hydrate another editor. Only changes to our original
        # owner revoke its admission; remember that revocation after navigation.
        if context.element_id == target.element_id:
            if editor_identity(self.panel) != target.editor_before_json:
                self.invalidated = True

    def validate(self):
        if self.invalidated or getattr(self.panel, "_cv_shutdown", False):
            raise ValueError("original_editor_or_owner_changed")
        target = self.request.persistence_admission.target
        element = validate_background_target(self.panel.mw, target)
        if self.panel.current_selection_context_token().element_id == target.element_id:
            self._editor_changed()
            if self.invalidated:
                raise ValueError("original_editor_changed")
            from screen_selector.cv.panel.result_observation import input_matches_current
            if not input_matches_current(self.panel, self.request.roi_input_token()):
                raise ValueError("original_input_material_changed")
        return element

    def release(self):
        from shiboken6 import isValid
        if not isValid(self):
            return
        for signal in self._connections:
            signal.disconnect(self._editor_changed)
        self._connections.clear()
        self.deleteLater()


def request_guard(panel, request):
    admission = getattr(request, "persistence_admission", None)
    return (getattr(panel, "_cv_original_target_guards", {}).get(admission.target.request_id)
            if admission is not None else None)


def request_current_revision(panel, request):
    if callable(getattr(request, "revision_check", None)):
        return request.revision_check()
    guard = request_guard(panel, request)
    if guard is not None:
        try:
            guard.validate()
            return request.context_revision
        except (ValueError, RuntimeError):
            return ""
    getter = getattr(panel, "current_selection_context_token", None)
    return str(getattr(getter() if callable(getter) else None, "stable_key", "") or "")


def release_request_guard(panel, request):
    cleanup = getattr(request, "on_discard", None)
    if callable(cleanup):
        cleanup()
    admission = getattr(request, "persistence_admission", None)
    if admission is not None:
        guard = getattr(panel, "_cv_original_target_guards", {}).pop(admission.target.request_id, None)
        if guard is not None:
            guard.release()


def report_job_outcome(panel, result, *, element_id="", accepted=False):
    from PySide6.QtCore import QCoreApplication
    progress = getattr(panel, "_progress_widget", None)
    if progress is None or not hasattr(progress, "finish_outcome"):
        return
    labels = {
        "succeeded": QCoreApplication.translate("CVApplyJobCoordinator", "Обработка сохранена"),
        "failed": QCoreApplication.translate("CVApplyJobCoordinator", "Ошибка обработки"),
        "cancelled": QCoreApplication.translate("CVApplyJobCoordinator", "Обработка отменена"),
        "stale": QCoreApplication.translate("CVApplyJobCoordinator", "Результат устарел"),
    }
    key = result.status.value if not accepted else "succeeded"
    frame = getattr(getattr(result, "value", None), "frame", None)
    from screen_selector.cv.methods.core.types import is_problem_status
    frame_failed = frame is not None and is_problem_status(frame.normalized_status())
    if frame_failed and not accepted:
        key = "failed"
    if key == "succeeded" and not accepted:
        key = "stale"
    message = labels[key]
    if element_id:
        message += f" ({element_id})"
    if result.error is not None:
        message += ": " + result.error.message
    elif frame_failed:
        issues = frame.normalized_issues()
        detail = issues[0].message if issues else str(frame.metrics.get("error") or frame.normalized_status().value)
        message += ": " + detail
    progress.finish_outcome(message)
