"""One real CV response through the shared managed native journey."""
from time import monotonic

from PySide6.QtCore import QTimer
from application_test_lab.program_overview.execution import ProgramOverviewExecution
from . import AUTHORING_ID


class AutoTuneAuthoringExecution(ProgramOverviewExecution):
    def __init__(self, context, *, scenario_id, parameters, parent=None):
        super().__init__(context, scenario_id=scenario_id, parameters=parameters,
                         parent=parent, journey=authoring_journey)

    def start(self):
        super().start()
        manager = self.selector.ui_manager
        self._owns_demonstration_magnifier = True
        self.audit.watch("demonstration_magnifier", manager.is_magnifier_visible)
        self.defer(manager.toggle_magnifier, manager.is_magnifier_visible(), persist=False)

    def _finish(self, error="", details="", *, blocked=False):
        if self.done:
            return
        scope = getattr(self, "cv_delegation", None)
        if scope is not None and not scope.cleanup_ready():
            if not hasattr(self, "_cv_drain"):
                self._cv_drain = monotonic() + 25
                self.timer.stop()
                scope.request_close()
            if monotonic() < self._cv_drain:
                QTimer.singleShot(50, lambda: self._finish(error, details, blocked=blocked))
                return
            self.context.session_tainted = True
            error = (error + "; CV delegation cleanup timed out").lstrip("; ")
        from application_test_lab.applied_cv_demo.capture_scope import photo_capture_cleanup_result
        outcome = photo_capture_cleanup_result(self, error, details, blocked=blocked)
        if outcome is not None:
            super()._finish(outcome[0], outcome[1], blocked=outcome[2])


def authoring_journey(ex):
    from application_test_lab.guided_tour.clock import ActiveClock
    from application_test_lab.guided_tour.recording import TourRecording
    from application_test_lab.journeys.agent_demo_presentation import DemoPresentation
    from application_test_lab.journeys.explorer_items_runtime import prepare_cv_runtime
    from application_test_lab.intro_film.navigation import PartsNavigation
    from application_test_lab.intro_film.presentation_scope import FilmPresentationScope
    from .auto_tune_demo import CVDelegationDemo
    ex.clock, ex.host = ActiveClock(), ex.selector
    ex.presentation = DemoPresentation(ex, ex.host)
    ex.cursor, ex.overlay = ex.presentation.cursor, ex.presentation.overlay
    ex.defer(ex.selector.restoreGeometry, ex.selector.saveGeometry())
    ex.selector.showMaximized()
    yield ex.wait(ex.selector.isMaximized, "Selector развёрнут для записи подбора", 10)
    ex.recording = TourRecording(ex, video=False, viewport=(1920, 1080), fps=24)
    ex.defer(ex.recording.close)
    ex.navigation = PartsNavigation(ex)
    ex.film_presentation_scope = FilmPresentationScope(ex)
    from .automatic_region_scope import AutomaticRegionScope
    ex.automatic_region_scope = AutomaticRegionScope(ex).install()
    yield from prepare_cv_runtime(ex)
    yield from ex.navigation.prepare()
    yield from ex.navigation.source(preview_frames=False)
    ex.final_evidence["authoring_roi"] = yield from ex.navigation.region()
    mode = ("resume" if ex.parameters.get("auto_tune_resume_prefix_directory") else
            "record" if ex.scenario_id == AUTHORING_ID else
            "recover" if ex.parameters.get("auto_tune_recover_capture") else "replay")
    from .auto_tune_asset import align_parts_roi
    yield from align_parts_roi(ex)
    ex.cv_delegation = CVDelegationDemo(ex, mode=mode,
        manifest_sha256=ex.parameters.get("auto_tune_manifest_sha256") or None)
    yield from ex.cv_delegation.configure()
    ex.screenshot("vlm-request-configured")
    if ex.parameters.get("auto_tune_prepare_only"):
        ex.screenshot("roi-agent-prepared")
        from .agent_recording_session import AgentRecordingSession
        session = AgentRecordingSession(ex.cv_delegation.window, ex.panel,
            ex.parameters["auto_tune_recording_directory"], mode="record").install()
        ex.final_evidence["prepared_roi_agent_binding"] = session.binding
        session.close()
        ex.final_evidence.update(qualification="native_agent_prepared_without_inference", model_invocations=0)
        ex.cv_delegation.close()
        ex.recording.close()
        return
    navigation_check = None
    if ex.parameters.get("auto_tune_background_navigation"):
        if mode != "replay":
            raise ValueError("Background navigation qualification requires offline replay")
        from .background_qualification import BackgroundNavigationQualification
        navigation_check = BackgroundNavigationQualification(ex)
        # The check isolates agent A's result; B must remain manually editable.
        if ex.panel.auto_apply_future_chk.isChecked():
            from PySide6.QtCore import QPoint
            control = ex.panel.auto_apply_future_chk
            yield from ex.presentation.click(control, position=lambda: QPoint(8, control.height() // 2))
    yield from ex.cv_delegation.invoke(navigation_check=navigation_check)
    ex.final_evidence["result_screenshot"] = ex.screenshot("vlm-result-applied")
    ex.final_evidence["qualification"] = "native_text_response_applied"
    ex.cv_delegation.close()
    ex.recording.close()
