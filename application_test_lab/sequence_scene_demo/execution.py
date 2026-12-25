"""Shared Lab lifecycle; drain the real Sequence worker before releasing input."""
from time import monotonic
from PySide6.QtCore import QTimer

from ..program_overview.execution import ProgramOverviewExecution, present_scenes
from .content import SCENARIO_ID, SCENES, TITLE


def scene_demonstration(ex):
    from .navigation import SequenceSceneNavigation
    yield from present_scenes(ex, SCENES, SequenceSceneNavigation, TITLE)
    if not ex.final_evidence.get("demo_scene_errors"):
        receipt = ex.final_evidence.get("sequence_experiment_roundtrip", {})
        request = receipt.get("read_request", {})
        if (not receipt.get("saved") or not receipt.get("reopened")
                or not receipt.get("dependencies_verified")
                or not request.get("request_id")
                or request.get("states") not in (["ready"], ["loading", "ready"])):
            raise AssertionError("The lesson requires a verified native Save/reopen receipt")


class SequenceSceneExecution(ProgramOverviewExecution):
    def __init__(self, context, *, parameters, parent=None):
        super().__init__(context, parameters=parameters, parent=parent,
                         scenario_id=SCENARIO_ID, journey=scene_demonstration)
        self._sequence_finish = None

    def _finish(self, error="", details="", *, blocked=False):
        if self.done:
            return
        nav = getattr(self, "navigation", None)
        if nav is not None:
            controller = nav.host.controller
            if controller.is_running:
                self.timer.stop()
                if self._sequence_finish is None:
                    self._sequence_finish = (error, details, blocked)
                    self._sequence_deadline = monotonic() + 8
                    voice = getattr(self, "demo_narration", None)
                    if voice is not None:
                        voice.stop()
                    nav.workspace.cancel_owned_execution(controller.active_run_id)
                if monotonic() < self._sequence_deadline:
                    QTimer.singleShot(50, lambda: self._finish(*self._sequence_finish[:2],
                                                              blocked=self._sequence_finish[2]))
                    return
                self.context.session_tainted = True
                if not getattr(self, "_sequence_cleanup_overdue", False):
                    self._sequence_cleanup_overdue = True
                    error, details, _ = self._sequence_finish
                    self._sequence_finish = (
                        (error + "; Sequence worker did not stop; its input is retained").lstrip("; "), details, False)
                    self.final_evidence["sequence_cleanup"] = dict(
                        status="waiting_for_native_owner", input_retained=True, parameters_retained=True)
                # The shared managed-process shutdown remains the final owner.
                # Never restore Canvas/Capture/parameters underneath a live worker.
                QTimer.singleShot(100, lambda: self._finish(*self._sequence_finish[:2],
                                                           blocked=self._sequence_finish[2]))
                return
            elif self._sequence_finish is not None:
                error, details, blocked = self._sequence_finish
            try:
                nav.dialogs.close()
                nav.capture_scope.close()
            except Exception as failure:
                self.context.session_tainted = True
                error = (error + "; Sequence source cleanup: " + str(failure)).lstrip("; ")
                blocked = False
        super()._finish(error, details, blocked=blocked)
