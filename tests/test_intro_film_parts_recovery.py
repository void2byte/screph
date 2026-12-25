"""Experimental route reuses the real cooperative demo notice and cleanup."""
from types import SimpleNamespace as NS

import pytest
from PySide6.QtCore import QObject, Signal, Qt
from PySide6.QtWidgets import QApplication, QPushButton, QVBoxLayout, QWidget

from application_test_lab import demo_errors
from application_test_lab.demo_errors import DemonstrationErrorDialog
from application_test_lab.demo_scenes import scene
from application_test_lab.guided_tour.clock import ActiveClock
from application_test_lab.intro_film.execution import IntroFilmPartsExecution, present_parts_scenes
from application_test_lab.journeys.agent_demo_presentation import DemoPresentation


class Recording:
    current = None
    def __init__(self):
        self.segments = []
    def start_step(self, step, *_args, **_kwargs):
        self.current = dict(step)
    def end_step(self):
        if self.current is not None:
            self.segments.append(self.current)
            self.current = None
    def close(self):
        self.end_step()


def execution(qtbot, tmp_path, monkeypatch):
    host = QWidget()
    host.resize(700, 420)
    button = QPushButton("Still interactive", host)
    QVBoxLayout(host).addWidget(button)
    qtbot.addWidget(host)
    host.show()
    context = NS(workspace_root=tmp_path, session_tainted=False)
    monkeypatch.setattr(IntroFilmPartsExecution, "_report", lambda *_: None)
    ex = IntroFilmPartsExecution(context, parameters={"screenshots": False, "narration_enabled": False,
        "show_hints": False, "record_video": False})
    ex.read_only, ex.manage_canvas = True, False
    ex.output.mkdir(parents=True)
    ex.selector = ex.host = host
    ex.resources_before = {}
    ex.clock, ex.recording = ActiveClock(), Recording()
    ex.presentation = NS(present=lambda *_: None)
    ex.recovery = []
    ex.navigation = NS(recover_scene=lambda key, error: ex.recovery.append((key, str(error))))
    ex.final_evidence.update(overview_scenes=[], qualification={"native_canvas_capture_cv_save_batch": "pending"})
    return ex, host, button


def test_failed_parts_scene_continues_without_outputs_or_success_claim(qtbot, tmp_path, monkeypatch):
    now = [10.0]
    monkeypatch.setattr(demo_errors, "monotonic", lambda: now[0])
    ex, host, button = execution(qtbot, tmp_path, monkeypatch)
    events, failures = [], []
    ex.failed.connect(lambda message, _: failures.append(message))
    def first():
        events.append("first")
        raise ValueError("Save descriptor requires canonical resolution")
        yield
    def second():
        events.append("second")
        yield None
        return [{"observed": True}]
    ex.flow = present_parts_scenes(ex, (scene("parts-save", "Save", "Save"),
        scene("parts-batch", "Batch", "Batch")), (first, second))
    try:
        ex._advance()
        notice = host.findChild(DemonstrationErrorDialog)
        assert notice.isVisible() and not notice.isModal()
        assert QApplication.activeModalWidget() is None
        assert ex.recovery == [("parts-save", "Save descriptor requires canonical resolution")]
        qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
        now[0] += 3.001
        ex._advance()
        assert events == ["first", "second"]
        failed = ex.final_evidence["overview_scenes"][0]
        assert failed["status"] == "failed" and "actions" not in failed and "screenshot" not in failed
        ex._advance()
        assert ex.done and len(failures) == 1
        assert ex.final_evidence["qualification"]["native_canvas_capture_cv_save_batch"] == "partial"
        assert ex.final_evidence["overview_scenes"][1]["actions"] == [{"observed": True}]
        assert ex.final_evidence["demonstration_completed_with_errors"]
        assert not ex.context.session_tainted
    finally:
        if not ex.done:
            ex.cancel()
        ex.deleteLater()


def test_cancel_parts_notice_closes_segment_and_stops_next_scene(qtbot, tmp_path, monkeypatch):
    ex, host, _ = execution(qtbot, tmp_path, monkeypatch)
    events = []
    def failed():
        raise RuntimeError("Missing source")
        yield
    def later():
        events.append("must not execute")
        yield None
    ex.flow = present_parts_scenes(ex, (scene("parts-source", "Source", "Source"),
        scene("parts-region", "ROI", "ROI")), (failed, later))
    ex._advance()
    notice = host.findChild(DemonstrationErrorDialog)
    assert notice.isVisible()
    ex.cancel()
    assert ex.done and not notice.isVisible() and events == []
    assert ex.recording.current is None
    assert ex.final_evidence["qualification"]["native_canvas_capture_cv_save_batch"] == "cancelled"
    assert not ex.final_evidence["demo_scene_errors"][0]["continued"]
    ex.deleteLater()


@pytest.mark.parametrize("original_image", [False, True])
def test_experimental_start_preserves_magnifier_before_canvas_fixture(qtbot, tmp_path, original_image):
    host = QWidget()
    qtbot.addWidget(host)
    class Canvas(QObject):
        source_image_changed = Signal()
    class Manager:
        image_available = original_image
        enabled = original_image
        def is_magnifier_visible(self):
            return self.enabled
        def toggle_magnifier(self, checked, *, persist=True):
            assert not persist
            self.enabled = bool(checked and self.image_available)
    manager = Manager()
    host.ui_manager, host.canvas_controller, host.cv_panel_widget = manager, Canvas(host), NS()
    context = NS(workspace_root=tmp_path, ensure_selector=lambda: host)
    ex = IntroFilmPartsExecution(context, parameters={"reduced_motion": True, "show_hints": False,
                                                  "narration_enabled": False})
    try:
        ex.start()
        ex.timer.stop()
        manager.image_available = manager.enabled = True
        DemoPresentation(ex, host)
        assert not manager.enabled
        manager.image_available = original_image
        ex.cleanup.close()
        assert manager.enabled is original_image
        assert all(row["passed"] for row in ex.audit.verify())
    finally:
        ex.timer.stop()
        ex.deleteLater()
