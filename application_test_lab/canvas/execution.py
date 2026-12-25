"""Timer-driven live gestures, evidence and guaranteed fixture cleanup."""
from application_test_lab.selector_readiness import selector_ready

from time import monotonic
import traceback
from uuid import uuid4

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from ..execution import ScenarioExecution
from ..reports import write_document
from .scene import CanvasScene
from .cv_fixture import CanvasCVFixture


class CanvasScenarioExecution(ScenarioExecution):
    def __init__(self, scenario_id, context, *, parameters, parent=None):
        super().__init__(parent)
        self.scenario_id, self.context, self.parameters = scenario_id, context, parameters
        self.timer = QTimer(self)
        self.timer.setInterval(parameters["step_delay_ms"])
        self.timer.timeout.connect(self._advance)
        self.scene = None
        self.cv_fixture = None
        self.selector = None
        self.steps = None
        self.done = False
        self.advancing = False
        self.cancel_requested = False
        self.records = []
        self.output = context.workspace_root / "canvas-tests" / f"{scenario_id}-{uuid4().hex[:10]}"

    def start(self):
        self.output.mkdir(parents=True)
        self.selector = self.context.ensure_selector()
        self.selector.resize(1600, 1000)
        self.selector.showNormal()
        self.selector.raise_()
        self.selector.activateWindow()
        self.ready_deadline = monotonic() + 20
        self.timer.start()

    def _advance(self):
        if self.done or self.advancing:
            return
        self.advancing = True
        try:
            if self.scene is None:
                if not selector_ready(self.selector):
                    if monotonic() > self.ready_deadline:
                        raise TimeoutError("Selector did not become ready for Canvas input")
                    return
                self.cv_fixture = CanvasCVFixture(self.selector.cv_panel_widget)
                self.cv_fixture.prepare()
                self.scene = CanvasScene(self.selector, self.context, performance=self.performance)
                self.scene.prepare()
                self.steps = self._journey()
                return
            label = next(self.steps)
            if self.cancel_requested:
                self._finish("Canvas scenario cancelled")
                return
            self.records.append(str(label))
            self.progress.emit(min(95, len(self.records) * 3), str(label))
        except StopIteration:
            self._finish()
        except Exception as error:
            self._finish(str(error), traceback.format_exc())
        finally:
            self.advancing = False

    def _journey(self):
        from .selection import frame_selection, context_menu
        from .geometry import move_undo, resize
        from .relations import relations
        from .visibility import visibility, dataset_panel
        from .creation import creation

        journey = {
            "canvas.frame-selection": frame_selection,
            "canvas.context-menu": context_menu,
            "canvas.move-undo": move_undo,
            "canvas.resize": resize,
            "canvas.relations": relations,
            "canvas.visibility": visibility,
            "canvas.dataset-panel": dataset_panel,
            "canvas.creation": creation,
        }[self.scenario_id]
        kinds = self.parameters.get("frame_kind", "all")
        return journey(self.scene, ("ordinary", "dataset", "feature") if kinds == "all" else (kinds,))

    def cancel(self):
        self.cancel_requested = True
        if self.advancing:
            # An explicit geometry/dataset decision can run a nested Qt loop.
            # Let its callback unwind before closing the executing generator.
            for widget in QApplication.topLevelWidgets():
                if widget.objectName() in {"canvasGeometryChangeDialog", "dataset_area_relation_warning"}:
                    widget.reject()
        else:
            self._finish("Canvas scenario cancelled")

    def _finish(self, error="", detail=""):
        if self.done:
            return
        self.done = True
        self.timer.stop()
        screenshot = ""
        if self.selector is not None and (error or self.parameters["screenshots"]):
            path = self.output / "selector.png"
            if self.selector.grab().save(str(path)):
                screenshot = str(path)
        try:
            if self.steps is not None:
                self.steps.close()
            try:
                if self.scene is not None:
                    self.scene.close()
            finally:
                if self.cv_fixture is not None:
                    self.cv_fixture.close()
        except Exception as cleanup_error:
            self.context.session_tainted = True
            error = f"{error}; cleanup failed: {cleanup_error}".lstrip("; ")
            detail += "\n" + traceback.format_exc()
        evidence = {"scenario_id": self.scenario_id, "parameters": self.parameters,
                    "status": "failed" if error else "passed", "error": error, "details": detail,
                    "steps": self.records, "screenshot": screenshot,
                    "qt_platform": QApplication.platformName()}
        path = self.output / "evidence.json"
        try:
            write_document(path, evidence)
        except OSError as write_error:
            error = f"{error}; evidence save failed: {write_error}".lstrip("; ")
        self.final_evidence = {"report": str(path), "screenshot": screenshot, "steps": list(self.records)}
        if error:
            self.failed.emit(error, detail + f"\nEvidence: {path}")
        else:
            self.completed.emit(self.final_evidence)
