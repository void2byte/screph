"""Visible action scope and source admission after a dataset restore."""
from dataclasses import asdict

import pytest

from PySide6.QtCore import Qt

from camera_calibration.ui.dialog import CalibrationDialog
from tests.test_camera_calibration_core import synthetic


def test_context_actions_and_manual_locks_keep_the_same_draft(qtbot, tmp_path):
    dialog = CalibrationDialog()
    qtbot.addWidget(dialog)
    dialog.show()
    extension = dialog.extensions
    session = dialog.session
    assert extension.buttons["target"][0].isVisible()
    assert not extension.buttons["compare"][0].isVisible()
    assert not extension.buttons["recipe"][0].isVisible()
    qtbot.mouseClick(dialog.details, Qt.MouseButton.LeftButton)
    assert extension.buttons["compare"][0].isVisible()
    extension.lock("model", dialog.model.currentData())
    extension.lock("camera_name", "manual camera")
    assert "Модель объектива" in dialog.lock_hint.text()
    dialog.lock_field.setCurrentIndex(dialog.lock_field.findData("model"))
    model = dialog.model.currentData()
    qtbot.mouseClick(dialog.unlock_field, Qt.MouseButton.LeftButton)
    assert "model" not in extension.locks and "camera_name" in extension.locks
    assert dialog.model.currentData() == model and dialog.session is session
    dialog.tabs.setCurrentIndex(1)
    qtbot.waitUntil(lambda: dialog.result_summary.height() < 120)
    dialog.grab().save(str(tmp_path / "result.png"))
    assert extension.buttons["recipe"][0].isVisible()
    assert not extension.buttons["target"][0].isVisible() and not dialog.solve.isVisible()
    dialog.tabs.setCurrentWidget(extension.advanced.parentWidget().parentWidget())
    assert not extension.buttons["publish_geometry"][0].isVisible()
    assert not extension.buttons["publish_geometry"][0].isEnabled()


def test_restored_dataset_does_not_silently_rebind_to_live_camera(qtbot):
    frames = []
    dialog = CalibrationDialog(frame_provider=lambda: frames.append("unexpected frame"))
    qtbot.addWidget(dialog)
    observation = synthetic()[0][0]
    manifest = {"target": asdict(dialog.session.target), "model": dialog.session.model,
        "items": [{"uid": observation.uid, "name": "original camera", "path": "", "role": "training",
                   "observation": asdict(observation)}]}
    dialog._restore_manifest(manifest)
    dialog.raw_confirmed.setChecked(True)
    assert not dialog.add_frame.isEnabled() and not dialog.auto_capture.isEnabled()
    dialog._take_frame()
    dialog.auto_capture.setChecked(True)
    assert not frames and not dialog.is_busy and not dialog.auto_capture.isChecked()
    assert dialog.add_files.isEnabled()  # Explicit operator confirmation still permits same-camera files.


@pytest.mark.parametrize("detailed", [False, True])
def test_minimum_view_keeps_primary_controls_reachable(qtbot, interface_font, tmp_path, detailed):
    from PySide6.QtCore import QPoint
    dialog = CalibrationDialog()
    qtbot.addWidget(dialog)
    dialog.details.setChecked(detailed)
    dialog.show()
    dialog.resize(760, 560)
    qtbot.waitExposed(dialog)
    assert dialog.width() <= 760
    for control in (dialog.raw_confirmed, dialog.add_files, dialog.solve, dialog.close_button):
        rect = control.rect().translated(control.mapTo(dialog, QPoint()))
        assert control.isVisible() and dialog.rect().contains(rect)
    assert dialog.preview.width() >= 150 and dialog.preview.height() >= 100
    for control in (dialog.camera_name, dialog.model, dialog.columns, dialog.blur if detailed else dialog.rows):
        assert control.height() >= control.minimumSizeHint().height(), (control.objectName(), control.height(), control.minimumSizeHint(), dialog.parameters.minimumSizeHint(), dialog.parameters.layout().minimumSize())
    dialog.grab().save(str(tmp_path / ("detailed.png" if detailed else "simple.png")))
