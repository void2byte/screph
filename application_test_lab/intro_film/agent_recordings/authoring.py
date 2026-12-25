"""Explicit production request; never imported by the offline player."""
from application_test_lab.journeys.agent_annotation_execution import AgentAnnotationExecution
from application_test_lab.recorded_agent_demo.authoring import capture_agent_reply, export_result
from . import AUTHORING_ID
from .inputs import IDS, prepare_inputs


def authoring_journey(ex):
    from application_test_lab.journeys.agent_demo_presentation import DemoPresentation
    from application_test_lab.guided_tour.clock import ActiveClock
    from application_test_lab.demo_errors import attempt_scene, SceneFailure
    ex.clock, ex.host = ActiveClock(), ex.selector
    ex.presentation = DemoPresentation(ex, ex.host)
    ex.cursor, ex.overlay = ex.presentation.cursor, ex.presentation.overlay
    ex.defer(ex.selector.restoreGeometry, ex.selector.saveGeometry())
    ex.selector.showMaximized()
    yield ex.wait(ex.selector.isMaximized, "Selector развёрнут для фильма", 10)
    from types import SimpleNamespace
    from application_test_lab.applied_cv_demo.capture_scope import OwnedPhotoCaptureScope
    from application_test_lab.journeys.save_context import preserve_save_context
    preserve_save_context(ex)
    def record():
        scope = OwnedPhotoCaptureScope(ex, audit_name="film_recording_capture")
        ex.navigation = SimpleNamespace(capture_scope=scope)
        scene_id = ex.parameters["scene_id"]
        output = ex.output / "recorded-agent"
        entry, receipt = prepare_inputs(scene_id, output=output,
            report_path=ex.parameters["native_run_report"])
        ex.final_evidence["recording_input_receipt"] = receipt
        result, entry, window, submitted_frame = yield from capture_agent_reply(ex, entry=entry, fixtures_root=output,
            capture_scope=scope, annotation_proposal=scene_id == "16")
        if ex.cancel_requested:
            return
        if scene_id == "16":
            from .annotation import apply_and_publish_annotation
            evidence = yield from apply_and_publish_annotation(ex, result, entry, window, output,
                                                               frame=submitted_frame)
        else:
            evidence = export_result(result, recording_id=IDS[scene_id], entry=entry,
                                     output=output, backend=ex.parameters["backend"])
            if scene_id == "14":
                from .code import publish_code_for_review
                evidence["code_review"] = publish_code_for_review(result.answer, output)
        ex.final_evidence["recording_result"] = {**evidence, "published": True,
                                               "model_budget": ex.context.model_budget.snapshot()}
        return evidence
    outcome = yield from attempt_scene(ex, "film-agent-" + ex.parameters["scene_id"], "Запись ответа агента", record,
        recover=lambda _: getattr(ex, "annotation_window", None) and ex.annotation_window.stop_task())
    ex.final_evidence["qualification"] = "failed" if isinstance(outcome, SceneFailure) else "recorded"


class FilmRecordingAuthoringExecution(AgentAnnotationExecution):
    def __init__(self, context, *, parameters, parent=None):
        super().__init__(context, scenario_id=AUTHORING_ID, parameters=parameters,
                         journey=authoring_journey, parent=parent)

    def set_host(self, host):
        self.host = host
        self.presentation.set_host(host)

    def start(self):
        super().start()
        manager = self.selector.ui_manager
        self._owns_demonstration_magnifier = True
        self.audit.watch("demonstration_magnifier", manager.is_magnifier_visible)
        self.defer(manager.toggle_magnifier, manager.is_magnifier_visible(), persist=False)

    def _finish(self, error="", details="", *, blocked=False):
        if self.done:
            return
        if self.cancel_requested:
            self.final_evidence["qualification"] = "cancelled"
        window = getattr(self, "annotation_window", None)
        if window is not None and window.is_chat_busy():
            # Existing AgentAnnotationExecution stops/drains the actual owner;
            # its scheduled retry enters here before Capture is released.
            return super()._finish(error, details, blocked=blocked)
        from application_test_lab.applied_cv_demo.capture_scope import photo_capture_cleanup_result
        outcome = photo_capture_cleanup_result(self, error, details, blocked=blocked)
        if outcome is not None:
            super()._finish(outcome[0], outcome[1], blocked=outcome[2])
