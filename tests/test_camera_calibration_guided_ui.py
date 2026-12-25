"""Public guided controls use the bounded worker and preserve reviewed roles."""
from pathlib import Path
import json

import numpy as np
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QFileDialog
import pytest

from camera_calibration.domain.profile import create_external_profile
from camera_calibration.ui.advanced import AdvancedCalibrationWidget
from tests.test_camera_calibration_guided import robot_csvs, sensor_csvs


def test_guided_forms_reserve_wrapped_label_height_and_keep_checks_compact(qtbot, interface_font, tmp_path):
    from PySide6.QtWidgets import QFormLayout, QScrollArea
    scroll = QScrollArea()
    qtbot.addWidget(scroll)
    scroll.setWidgetResizable(True)
    widget = AdvancedCalibrationWidget(workspace=tmp_path)
    from tests.test_camera_calibration_advanced import lens
    camera = lens()
    profile = create_external_profile(name="Камера: точная версия", model=camera.model, image_size=camera.image_size,
                                      K=camera.K, D=camera.D, format_name="fixture", format_version="1", source_sha256="a" * 64)
    widget.set_profiles([profile])
    scroll.setWidget(widget)
    scroll.resize(740, 620)
    scroll.show()
    qtbot.waitExposed(scroll)
    snapshots = tmp_path / "snapshots"
    snapshots.mkdir()
    for index, page, name in ((4, widget.guided_robot, "robot"), (3, widget.guided_rig, "rig"),
                              (5, widget.guided_imu.preparation, "imu")):
        widget.tabs.setCurrentIndex(index)
        qtbot.waitUntil(lambda: page.form.rowWrapPolicy() == QFormLayout.RowWrapPolicy.WrapAllRows)
        qtbot.waitUntil(lambda: scroll.horizontalScrollBar().maximum() == 0)
        def label_heights_ready():
            items = [page.form.itemAt(row, QFormLayout.ItemRole.LabelRole) for row in range(page.form.rowCount())]
            return all(item.widget().height() >= item.widget().heightForWidth(item.widget().width())
                       and item.widget().width() >= page.form.contentsRect().width() - page.form.spacing()
                       for item in items if item is not None)
        qtbot.waitUntil(label_heights_ready)
        for row in range(page.form.rowCount()):
            item = page.form.itemAt(row, QFormLayout.ItemRole.LabelRole)
            if item is None:
                continue
            label = item.widget()
            assert label.height() >= label.heightForWidth(label.width()), label.text()
            assert label.width() >= page.form.contentsRect().width() - page.form.spacing(), label.text()
        for checkbox, caption, _ in page._checks:
            gap = caption.geometry().left() - checkbox.geometry().right() - 1
            assert 0 <= gap <= 2 * caption.fontMetrics().height()
            assert caption.height() >= caption.heightForWidth(caption.width()), caption.text()
        if name == "rig":
            qtbot.waitUntil(lambda: page.cameras.height() == page.cameras.horizontalHeader().height()
                           + page.cameras.rowHeight(0) + 2 * page.cameras.frameWidth())
        scroll.verticalScrollBar().setValue(0)
        assert scroll.grab().save(str(snapshots / (name + "-narrow.png")))
        if name == "rig":
            height_one = page.cameras.height()
            for _ in range(6):
                page.add_camera.click()
            qtbot.waitUntil(lambda: page.cameras.verticalScrollBar().maximum() > 0)
            qtbot.waitUntil(lambda: page.add_camera.geometry().top() > page.cameras.geometry().bottom())
            assert height_one < page.cameras.height() < height_one * 4
            assert page.cameras.height() == page.cameras.horizontalHeader().height() + sum(page.cameras.rowHeight(i) for i in range(4)) + 2 * page.cameras.frameWidth()
            assert scroll.grab().save(str(snapshots / "rig-seven-cameras-narrow.png"))
            page.cameras.setCurrentCell(6, 0)
            page.remove_camera.click()
            assert page.cameras.rowCount() == 6
    widget.tabs.setCurrentIndex(5)
    scroll.resize(1300, 620)
    qtbot.waitUntil(lambda: widget.guided_imu.preparation.form.rowWrapPolicy() == QFormLayout.RowWrapPolicy.WrapLongRows)
    widget.jobs.close()


def test_robot_controls_pair_csv_import_review_and_solve_actual_worker(qtbot, tmp_path, monkeypatch):
    expected, payload = robot_csvs(tmp_path)
    workspace = tmp_path / "jobs"
    workspace.mkdir()
    widget = AdvancedCalibrationWidget(workspace=workspace)
    qtbot.addWidget(widget)
    page = widget.guided_robot
    widget.tabs.setCurrentIndex(4)
    page.robot_path.setText(payload["robot_path"])
    page.camera_path.setText(payload["camera_path"])
    page.clock.setText("mapped-exposure")
    with qtbot.waitSignal(widget.jobs.completed, timeout=30000):
        page.import_button.click()
        assert widget.is_busy and not page.robot_path.isEnabled()
    assert page.review.rowCount() == 12 and page.run.isEnabled()
    assert page.review.cellWidget(10, 2).currentData() == "validation"
    assert "Сопоставлено поз: 12" in page.summary.text()
    with qtbot.waitSignal(widget.result_ready, timeout=30000):
        page.run.click()
    assert widget._artifact["result"]["qualified"]
    assert "Независимых поз: 2" in widget.result_summary.text()
    assert not widget.tabs.isTabVisible(1) and widget.report.isHidden()
    widget.set_detailed(True)
    assert widget.tabs.isTabVisible(1) and not widget.report.isHidden()
    widget.set_detailed(False)
    assert np.allclose(widget._artifact["result"]["T_gripper_from_camera"], expected, atol=1e-6)
    page.review.cellWidget(10, 2).setCurrentIndex(0)
    with pytest.raises(ValueError, match="Недостаточно"):
        page.reviewed_document()
    page.clock.setText("another-clock")
    assert not page.run.isEnabled() and page.review.rowCount() == 0
    template = tmp_path / "template.csv"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: (str(template), "CSV"))
    with qtbot.waitSignal(widget.jobs.completed, timeout=30000):
        page.robot_template.click()
    assert template.read_text().startswith("sample_id,timestamp,rx")
    widget.set_action_admission(False)
    assert not page.import_button.isEnabled() and not page.robot_path.isEnabled()
    with pytest.raises(RuntimeError, match="недоступны"):
        page.start_import()
    QCoreApplication.sendEvent(widget, QEvent(QEvent.Type.LanguageChange))
    assert page.robot_direction.accessibleName() and page.review.horizontalHeaderItem(2).text()
    widget.jobs.close()


def test_plane_picks_source_coordinates_and_declared_metric_axes(qtbot, interface_font, tmp_path, monkeypatch):
    import cv2
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtWidgets import QScrollArea
    raw = tmp_path / "plane.png"
    assert cv2.imwrite(str(raw), np.full((480, 640, 3), 160, np.uint8))
    workspace = tmp_path / "jobs"
    workspace.mkdir()
    widget = AdvancedCalibrationWidget(workspace=workspace)
    scroll = QScrollArea()
    qtbot.addWidget(scroll)
    scroll.setWidgetResizable(True)
    scroll.setWidget(widget)
    scroll.resize(720, 680)
    scroll.show()
    qtbot.waitExposed(scroll)
    picker = widget.plane_picker
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(raw), "PNG"))
    with qtbot.waitSignal(widget.jobs.completed, timeout=30000):
        picker.open.click()
    assert picker.image.image_size == (640, 480) and picker.source_path and not picker.image.pixmap.isNull()
    scroll.ensureWidgetVisible(picker.image)
    qtbot.waitUntil(lambda: picker.image.width() > 200)
    picker.x_length.setValue(75)
    picker.y_length.setValue(55)
    rect = picker.image.image_rect()
    def click(nx, ny):
        point = QPoint(round(rect.left() + rect.width() * nx), round(rect.top() + rect.height() * ny))
        qtbot.mouseClick(picker.image, Qt.MouseButton.LeftButton, pos=point)
    click(.25, .25)
    assert widget.points.rowCount() == 1 and picker.mode.currentData() == "x"
    assert float(widget.points.item(0, 0).text()) == pytest.approx(160, abs=2)
    assert float(widget.points.item(0, 1).text()) == pytest.approx(120, abs=2)
    click(.75, .25)
    click(.25, .75)
    assert widget.points.rowCount() == 3 and set(picker.image.anchors) == {"origin", "x", "y"}
    assert widget.points.item(1, 2).text() == "75.0" and widget.points.item(2, 3).text() == "55.0"
    picker.mode.setCurrentIndex(picker.mode.findData("validation"))
    click(.5, .5)
    assert widget.points.rowCount() == 4 and widget.points.cellWidget(3, 4).currentData()
    assert scroll.horizontalScrollBar().maximum() == 0
    widget.jobs.close()


def test_sensor_guided_import_prepare_yaml_and_independent_validation(qtbot, tmp_path):
    result, camera, chain, imu_path, poses_path, frames_path = sensor_csvs(tmp_path)
    profile = create_external_profile(name="sensor lens", model=camera.model, image_size=camera.image_size, K=camera.K, D=camera.D,
                                      format_name="fixture", format_version="1", source_sha256="a" * 64)
    workspace = tmp_path / "jobs"
    workspace.mkdir()
    widget = AdvancedCalibrationWidget(workspace=workspace)
    qtbot.addWidget(widget)
    widget.set_profiles([profile])
    imu = widget.guided_imu
    page = imu.preparation
    page.frames_path.setText(frames_path)
    page.imu_path.setText(imu_path)
    page.camera_clock.setText("camera")
    page.imu_clock.setText("imu")
    page.target_columns.setValue(6)
    page.target_rows.setValue(5)
    page.target_square.setValue(20)
    page.noise_fields["update_rate"].setValue(100)
    for control in (page.raw_confirmed, page.metric_confirmed, page.units_confirmed, page.noise_confirmed):
        control.setChecked(True)
    with qtbot.waitSignal(widget.jobs.completed, timeout=30000):
        page.import_button.click()
    assert page.run.isEnabled() and page.review.rowCount() == 10
    with qtbot.waitSignal(widget.jobs.completed, timeout=30000):
        page.run.click()
    assert imu.external.execute.isEnabled() and Path(imu.package_path).is_file()
    yaml = tmp_path / "camchain.yaml"
    yaml.write_text(json.dumps(chain), encoding="utf-8")
    imu.external.chain.setText(str(yaml))
    imu.external.release.setText("fixture")
    with qtbot.waitSignal(widget.result_ready, timeout=30000):
        imu.external.import_button.click()
    assert imu.artifact is not None and not imu.artifact["result"]["qualified"]
    control = imu.validation
    control.camera_path.setText(poses_path)
    control.imu_path.setText(imu_path)
    control.session.setText("new-independent-session")
    control.independent.setChecked(True)
    with qtbot.waitSignal(widget.jobs.completed, timeout=30000):
        control.import_button.click()
    assert control.run.isEnabled()
    with qtbot.waitSignal(widget.result_ready, timeout=30000):
        control.run.click()
    assert widget._artifact["result"]["qualified"] and widget._artifact["result"]["validation"]["independent_session_id"] == "new-independent-session"
    widget.jobs.close()


def test_timed_stereo_csv_closes_raw_pair_solve_and_rectification(qtbot, tmp_path):
    from application_test_lab.journeys.camera_calibration_advanced import stereo_pixels
    from tests.test_camera_calibration_guided import write_csv
    left, right, fixture = stereo_pixels(tmp_path / "pixels")
    profiles = [create_external_profile(name=side, model="pinhole_brown5", image_size=fixture["image_size"], K=fixture["K"], D=fixture["D"],
                  format_name="fixture", format_version="1", source_sha256="a" * 64) for side in ("left", "right")]
    workspace = tmp_path / "jobs"
    workspace.mkdir()
    widget = AdvancedCalibrationWidget(workspace=workspace)
    qtbot.addWidget(widget)
    widget.set_profiles(profiles)
    page = widget.stereo_setup
    widget.tabs.setCurrentIndex(2)
    page.left_folder.setText(str(left))
    page.right_folder.setText(str(right))
    page.timing_mode.setCurrentIndex(page.timing_mode.findData("timed"))
    page.kind.setCurrentIndex(page.kind.findData("checkerboard"))
    page.columns.setValue(9)
    page.rows.setValue(6)
    page.square.setValue(40)
    page.raw_confirmed.setChecked(True)
    page.metric_confirmed.setChecked(True)
    page.clock.setText("sensor-exposure")
    with qtbot.waitSignal(widget.jobs.completed, timeout=30000):
        page.match.click()
    assert page.table.rowCount() == 10 and not page.solve.isEnabled()
    assert "pair-000" in page.table.item(0, 0).text()
    timing = write_csv(tmp_path / "timestamps.csv", ["pair_id", "left_timestamp", "right_timestamp"],
                       [[f"pair-{i:03d}", 1_000_000_000 + i * 100_000_000, 1_000_000_100 + i * 100_000_000] for i in range(10)])
    page.timing_csv.setText(timing)
    with qtbot.waitSignal(widget.jobs.completed, timeout=30000):
        page.match.click()
    assert page.solve.isEnabled() and not page.static_confirmed.isEnabled()
    document = page.build_document()
    assert document["pairs"][0]["clock_domain"] == "sensor-exposure" and "static_verified" not in document["pairs"][0]
    assert document["source_files"][0]["sha256"]
    with qtbot.waitSignal(widget.result_ready, timeout=60000):
        page.solve.click()
    artifact = widget._artifact
    assert artifact["result"]["qualified"]
    expected = np.linalg.norm(np.asarray(fixture["T_right_from_left"])[:3, 3])
    assert artifact["result"]["baseline_mm"] == pytest.approx(expected, abs=2)
    assert all(row["clock_domain"] == "sensor-exposure" for row in artifact["result"]["timing"])
    widget.pair_id.setText("pair-009")
    with qtbot.waitSignal(widget.jobs.completed, timeout=30000):
        widget.rectify.click()
    assert widget._preview_pixmap is not None and not widget._preview_pixmap.isNull()
    assert "База камер" in widget.result_summary.text() and widget.current_result_available
    widget.jobs.close()
