"""Real Capture window and contained synthetic live worker, no devices or URLs."""
from __future__ import annotations

import json
import sys
import time
from PySide6.QtCore import QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from shiboken6 import isValid

from .base import LiveJourneyExecution, PrerequisiteUnavailable


def synthetic_command():
    return [sys.executable, "-u", "-m", "application_test_lab.fixtures.live_capture_worker"]


def click(window, button):
    window._scroll_area.ensureWidgetVisible(button)
    if not button.isVisible() or not button.isEnabled() or button.visibleRegion().isEmpty():
        raise AssertionError("Capture live control is not visibly available")
    QTest.mouseClick(button, Qt.MouseButton.LeftButton, pos=button.rect().center())


def screenshot(ex, name):
    ex.final_evidence.setdefault("states", []).append({
        "name": name, "stream_state": ex.source.stream_state,
        "host": ex.host.snapshot(), "heartbeat_count": len(ex.beats)})
    if ex.parameters.get("screenshots", True):
        path = ex.output / ("capture-live-" + name + ".png")
        if not ex.owner.grab().save(str(path)):
            raise AssertionError("Capture window screenshot failed")
        ex.final_evidence.setdefault("screenshots", []).append(str(path))


class CaptureLiveExecution(LiveJourneyExecution):
    def __init__(self, context, *, parameters, parent=None):
        super().__init__(context, scenario_id="capture.live-source", parameters=parameters,
                         journey=capture_live, parent=parent, prepare=False)
        self.owner = self.host = self.source = None
        self.beats = []
        self._terminal = None
        self._close_deadline = 0.0
        self._close_timer = QTimer(self)
        self._close_timer.setInterval(20)
        self._close_timer.timeout.connect(self._poll_close)
        self.defer(self._save_evidence)

    def _finish(self, error="", details="", *, blocked=False):
        if self.done:
            return
        self.timer.stop()
        if self._terminal is None:
            self._terminal = (error, details, blocked)
            self._close_deadline = time.monotonic() + 8
            if self.owner is not None and isValid(self.owner):
                self.owner.close()  # Actual ScreenCaptureWidget.closeEvent -> cleanup.
                self.owner.deleteLater()
        self._close_timer.start()
        self._poll_close()

    def _poll_close(self):
        active = self.host is not None and self.host.snapshot()["process_count"] != 0
        window_alive = self.owner is not None and isValid(self.owner)
        if (active or window_alive) and time.monotonic() < self._close_deadline:
            return
        self._close_timer.stop()
        error, details, blocked = self._terminal
        if active or window_alive:
            self.context.session_tainted = True
            error, blocked = "Capture lifecycle cleanup is not confirmed", False
        self.final_evidence.update(owned_window_destroyed=not window_alive,
                                  host_settled=not active,
                                  terminal_host=self.host.snapshot() if self.host is not None else None)
        super()._finish(error, details, blocked=blocked)

    def _save_evidence(self):
        settings = getattr(getattr(self, "selector", None), "settings_manager", None)
        self.final_evidence["settings_restored"] = all(
            settings.get_setting(key) == value for key, value in getattr(self, "settings_before", {}).items())
        path = self.output / "capture-live-evidence.json"
        self.final_evidence["evidence_path"] = str(path)
        path.write_text(json.dumps({**self.final_evidence, "steps": self.journal.steps},
                                  ensure_ascii=False, indent=2), encoding="utf-8")


def capture_live(ex):
    from screen_selector.capture.widget import ScreenCaptureWidget
    from screen_selector.shared.translation import get_translation_manager
    if (QApplication.platformName() != "windows"
            or QApplication.instance().property("screph.test_mode") is not True):
        raise PrerequisiteUnavailable("capture.live-source requires a managed Windows Test Lab")
    registry = getattr(QApplication.instance(), "_capture_live_registry", None)
    if registry is not None and registry.hosts:
        raise PrerequisiteUnavailable("Another live source owns a process; not replacing foreign work")
    if getattr(sys, "frozen", False) or "__compiled__" in globals():
        raise PrerequisiteUnavailable("Synthetic live worker requires the source test runtime; packaged qualification is separate")
    settings = ex.selector.settings_manager
    replacements = {"capture.source.source_type": "screen", "capture.source.camera_index": 0,
                    "capture.source.stream_url": "", "capture.source.backend": "auto",
                    "capture.source.auto_start_stream": False, "capture.fps": 20,
                    "capture.user_actions.enabled": False}
    ex.settings_before = {key: settings.get_setting(key) for key in replacements}
    for key, value in replacements.items():
        ex.preserve_setting(key, value)
    ex.final_evidence["qualification"] = {
        "boundary": "real ScreenCaptureWidget -> SourceController -> contained live worker -> real preview",
        "native_port": "finite synthetic device, delayed/open/read/release; no OpenCV device",
        "camera_url_qualified": False, "model_dispatch": "not_requested",
        "kernel_driver_hang_qualified": False, "settings_scope": "managed disposable session"}
    ex.owner = ScreenCaptureWidget(get_translation_manager(), settings_manager=settings)
    ex.owner.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    ex.owner.setWindowTitle(ex.owner.tr("Capture — проверка live-источника без камеры"))
    ex.owner.resize(1180, 820)
    ex.owner.show()
    source = ex.source = ex.owner.controller.source_controller
    host = ex.host = source._live
    host._command_factory = synthetic_command
    source_panel = ex.owner.controller.view.ui_manager.source_panel
    index = source_panel.source_type_combo.findData("camera")
    if index < 0:
        raise AssertionError("Production camera source selection is unavailable")
    source_panel.source_type_combo.setCurrentIndex(index)
    beats = QTimer(ex)
    beats.setInterval(10)
    beats.timeout.connect(lambda: ex.beats.append(time.monotonic()))
    beats.start()
    ex.defer(beats.stop)
    previews = []
    source.preview_updated.connect(lambda _frame: previews.append(dict(source.last_live_frame_metadata)))
    yield ex.settle()

    # A hung open gives an unambiguous interval for GUI responsiveness and visible Stop.
    source_panel.camera_index_spin.setValue(4)
    click(ex.owner, source_panel.start_stream_btn)
    yield ex.wait(lambda: host.snapshot()["native_phase"] == "open", "Synthetic open entered", 35)
    before = len(ex.beats)
    yield ex.wait(lambda: len(ex.beats) >= before + 12, "GUI timer continues during native open", 2)
    ex.check("Open does not claim an available source", "starting", source.stream_state,
             matches=source.stream_state == "starting" and source_panel.stop_stream_btn.isEnabled())
    screenshot(ex, "opening")
    click(ex.owner, source_panel.stop_stream_btn)
    yield ex.wait(lambda: host.snapshot()["process_count"] == 0, "Stopped opening worker reaped", 6)
    ex.check("Cancelled open publishes no frame", 0, len(previews), matches=not previews)
    screenshot(ex, "stopped")

    # Replace a delayed read using the actual camera-index control.
    source_panel.camera_index_spin.setValue(10)
    click(ex.owner, source_panel.start_stream_btn)
    yield ex.wait(lambda: host.snapshot()["native_phase"] == "read", "Synthetic old read entered", 35)
    old_generation = source._live_request.generation
    source_panel.camera_index_spin.setValue(0)
    mark = len(previews)
    new_generation = source._live_request.generation
    yield ex.wait(lambda: source.stream_state == "playing", "Replacement frame accepted", 35)
    ex.check("Replacement does not accept an old source frame", new_generation, previews[mark:],
             matches=new_generation != old_generation and bool(previews[mark:])
             and all(item["generation"] == new_generation for item in previews[mark:]))
    screenshot(ex, "replacement-playing")

    # Release itself may hang. The production Stop remains nonblocking and contained.
    source_panel.camera_index_spin.setValue(6)
    yield ex.wait(lambda: source.stream_state == "playing", "Release fixture is playing", 35)
    click(ex.owner, source_panel.stop_stream_btn)
    yield ex.wait(lambda: host.snapshot()["native_phase"] == "release", "Synthetic release entered", 3)
    before = len(ex.beats)
    yield ex.wait(lambda: len(ex.beats) >= before + 10, "GUI timer continues during release", 2)
    screenshot(ex, "stopping-release")
    yield ex.wait(lambda: host.snapshot()["process_count"] == 0, "Release worker reaped", 6)

    # Owner close uses the real production closeEvent; it cannot destroy an active Qt thread.
    source_panel.camera_index_spin.setValue(5)
    click(ex.owner, source_panel.start_stream_btn)
    yield ex.wait(lambda: host.snapshot()["native_phase"] == "read", "Owner-close fixture entered read", 35)
    screenshot(ex, "before-close")
    count = len(previews)
    ex.owner.close()
    yield ex.wait(lambda: not isValid(ex.owner) and host.snapshot()["process_count"] == 0,
                  "Owned Capture window and worker closed", 6)
    ex.check("Close revokes subsequent previews", count, len(previews), matches=len(previews) == count)
    ex.final_evidence.update(heartbeat_count=len(ex.beats), preview_records=previews[-16:],
                             assertions_completed=True, model_dispatch="not_requested")
