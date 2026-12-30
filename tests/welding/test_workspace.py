import threading
import os
from pathlib import Path

import numpy as np
import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import QScrollArea, QVBoxLayout, QWidget
from PySide6.QtTest import QTest

from mode_plugins.api import ImageSnapshot
from mode_plugins.welding.plugin import install, plugin
from mode_plugins.welding.widgets import WeldingWorkspace


@pytest.fixture
def ui_font(qt_application):
    # The Windows offscreen plugin does not discover system fonts itself.
    # Load the same installed UI font explicitly for meaningful layout evidence.
    previous = qt_application.font()
    font = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / "segoeui.ttf"
    if font.exists():
        QFontDatabase.addApplicationFont(str(font))
        qt_application.setFont(QFont("Segoe UI", 9))
    yield
    qt_application.setFont(previous)


class Host:
    def __init__(self):
        self.parent = QWidget()
        self.layout = QVBoxLayout(self.parent)
        image = np.full((120, 160, 3), 180, np.uint8)
        image[:, 70:78] = 20
        self.snapshot = ImageSnapshot(image, "fixture:plates", 4, (0., 0., 160., 120.))
        self.widgets = []
        self.actions = []

    def image_snapshot(self):
        return self.snapshot

    def add_widget(self, widget, *, slot):
        self.widgets.append((widget, slot))
        self.layout.addWidget(widget)

    def add_action(self, action, *, slot):
        self.actions.append((action, slot))

    def own_lifecycle(self, handle):
        self.handle = handle

    def service(self, name):
        assert name == "project.target"
        return self

    def current(self):
        return {"platform_id": "ros2", "custom_name": "", "custom_instructions": ""}

    def location(self):
        return ("industrial", "welding")

    def project_identity(self):
        return "fixture:project"

    def describe(self):
        from mode_plugins.project_target import describe_target
        return describe_target(*self.location(), self.current())


def test_ui_review_edit_save_load_and_stale_source(qt_application, qtbot, tmp_path, ui_font):
    host = Host()
    qtbot.addWidget(host.parent)
    handle = install(host)
    workspace, slot = host.widgets[0]
    assert slot == "cv.workspace"
    assert len(host.actions) == 2
    assert all(slot == "shell.file" for _, slot in host.actions)
    host.parent.resize(360, 640)
    host.parent.show()
    QTest.mouseClick(workspace.capture, Qt.MouseButton.LeftButton)
    QTest.mouseClick(workspace.run, Qt.MouseButton.LeftButton)
    assert handle.transition_blocker()
    qtbot.waitUntil(lambda: not workspace.jobs.is_running, timeout=5000)
    assert workspace.candidates.count() == 1
    assert not workspace.preview.pixmap().isNull()
    scroll = workspace.findChild(QScrollArea)
    workspace.settings_group.setChecked(True)
    qtbot.waitUntil(lambda: scroll.verticalScrollBar().maximum() > 0)
    scroll.ensureWidgetVisible(workspace.save_button)
    assert scroll.viewport().height() > 40
    assert scroll.horizontalScrollBar().maximum() == 0
    workspace.settings_group.setChecked(False)
    qtbot.waitUntil(lambda: workspace.settings_group.height() < 60)
    scroll.verticalScrollBar().setValue(0)
    assert workspace.preview.width() >= 180
    assert workspace.grab().save(str(tmp_path / "welding-workspace.png"))
    QTest.mouseClick(workspace.accept, Qt.MouseButton.LeftButton)
    assert workspace.review.candidates[0].status == "accepted"
    QTest.mouseClick(workspace.reverse, Qt.MouseButton.LeftButton)
    assert workspace.review.candidates[0].status == "review"
    assert workspace.review.candidates[0].start[1] > workspace.review.candidates[0].end[1]
    QTest.mouseClick(workspace.accept, Qt.MouseButton.LeftButton)
    path = tmp_path / "review.json"
    workspace.save_path(path)
    qtbot.waitUntil(lambda: not workspace.jobs.is_running, timeout=5000)
    assert path.exists()
    workspace.load_path(path)
    qtbot.waitUntil(lambda: not workspace.jobs.is_running, timeout=5000)
    assert workspace.review.candidates[0].status == "accepted"
    before = workspace.review
    qt_application.sendEvent(workspace, QEvent(QEvent.Type.LanguageChange))
    assert workspace.review == before
    host.snapshot.image[0, 0] = 0
    handle.refresh()
    assert not workspace.accept.isEnabled()
    assert workspace.review.source.digest == before.source.digest
    assert "Источник изменился" in workspace.status.text()
    handle.shutdown()


def test_invalid_endpoint_never_remains_accepted_after_refresh(qt_application, qtbot):
    host = Host()
    qtbot.addWidget(host.parent)
    workspace = WeldingWorkspace(host)
    workspace.use_current()
    workspace.add_manual()
    workspace.decide("accepted")
    workspace.endpoint_fields[0].setValue(-1)
    assert workspace.review.candidates[0].status == "review"
    workspace.refresh()
    assert not workspace.accept.isEnabled()
    workspace.endpoint_fields[0].setValue(80)
    assert workspace.accept.isEnabled()
    workspace.shutdown()


def test_worker_source_change_and_shutdown_do_not_publish(qt_application, qtbot, monkeypatch):
    import mode_plugins.welding.widgets as module
    from runtime.qt_jobs import JobStatus
    entered = threading.Event()
    release = threading.Event()
    original = module.extract
    def delayed(image, source, roi, params, checkpoint):
        entered.set()
        assert release.wait(3)
        return original(image, source, roi, params, checkpoint)
    monkeypatch.setattr(module, "extract", delayed)
    host = Host()
    qtbot.addWidget(host.parent)
    workspace = WeldingWorkspace(host)
    workspace.use_current()
    before = workspace.review
    workspace.run_extraction()
    qtbot.waitUntil(entered.is_set, timeout=3000)
    host.snapshot = ImageSnapshot(host.snapshot.image.copy(), "fixture:other", 5, (0., 0., 160., 120.))
    with qtbot.waitSignal(workspace.jobs.finished, timeout=5000) as completed:
        release.set()
    assert completed.args[0].status == JobStatus.STALE
    assert workspace.review == before
    assert not workspace.accept.isEnabled()
    entered.clear()
    release.clear()
    workspace.run_extraction()
    qtbot.waitUntil(entered.is_set, timeout=3000)
    workspace.shutdown()
    release.set()
    qtbot.waitUntil(lambda: not workspace.jobs.is_running, timeout=5000)
    assert workspace.review == before
    assert workspace.jobs.cleanup_complete


def test_policy_excludes_unrelated_operations():
    spec = plugin()
    assert spec.key == ("industrial", "welding")
    assert spec.experimental
    for operation in ("ocr", "python", "python_code", "click", "robot"):
        assert not spec.policy.allows(operation)
    for operation in ("canny", "hough_lines", "threshold_mask", "measure_angle",
                      "camera_undistort", "calibrated_plane_measure"):
        assert spec.policy.allows(operation)
    assert not spec.policy.allow_temporal_structure
    assert {"industrial.workspace", "video.workspace", "gui_automation.workspace"} <= spec.policy.hidden_surfaces
