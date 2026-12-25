"""Public controls, policy admission and the actual bounded worker transport."""
from dataclasses import asdict
from pathlib import Path

import pytest
from PySide6.QtCore import QEvent, QCoreApplication, Qt

from camera_calibration.application.advanced import INPUT_SCHEMA
from camera_calibration.ui.advanced import AdvancedCalibrationWidget
from tests.test_camera_calibration_advanced import board, plane_fixture


def plane_document():
    _, camera, pose, controls, independent = plane_fixture()
    objects = board()[[0, 5, 29, 24]]
    return {"schema": INPUT_SCHEMA, "version": 1, "task": "plane", "units": "mm", "image_size": [640, 480],
            "camera": asdict(camera), "image_points": camera.project(objects, pose).tolist(),
            "plane_points_mm": objects[:, :2].tolist(), "validation_image_points": independent.tolist(),
            "validation_plane_points_mm": controls[:, :2].tolist()}


def test_advanced_direct_and_visible_actions_obey_owner_policy(qtbot, tmp_path):
    widget = AdvancedCalibrationWidget(workspace=tmp_path)
    qtbot.addWidget(widget)
    widget.set_action_admission(False)
    assert not widget.solve_plane.isEnabled() and not widget.load_input.isEnabled()
    assert not widget.width.isEnabled() and not widget.frame.isEnabled() and not widget.measure_height.isEnabled()
    with pytest.raises(RuntimeError, match="недоступны"):
        widget.submit(plane_document())
    with pytest.raises(RuntimeError, match="недоступны"):
        widget.add_plane_point()
    widget.set_action_admission(True)
    assert widget.solve_plane.isEnabled() and widget.load_input.isEnabled()
    widget.add_plane_point(True, (300, 200, 10, 20))
    assert widget.points.rowCount() == 1 and widget.points.cellWidget(0, 4).currentData() is True
    QCoreApplication.sendEvent(widget, QEvent(QEvent.Type.LanguageChange))
    assert widget.calculate.accessibleName() and widget.points.horizontalHeaderItem(0).text()
    widget.jobs.close()


def test_advanced_public_submit_solves_in_worker_and_preserves_exact_result(qtbot, tmp_path):
    widget = AdvancedCalibrationWidget(workspace=tmp_path)
    qtbot.addWidget(widget)
    with qtbot.waitSignal(widget.result_ready, timeout=30000) as signal:
        job_id = widget.submit(plane_document())
        assert widget.is_busy and widget.job_status(job_id)["status"] == "accepted"
        assert not widget.width.isEnabled() and not widget.pair_id.isEnabled()
    artifact = signal.args[0]
    assert artifact["task"] == "plane" and artifact["result"]["qualified"]
    assert not widget.is_busy and widget.job_status(job_id)["status"] == "completed"
    assert widget.result_path and widget.save.isEnabled()
    assert widget.job_status(job_id)["result_path"] == widget.result_path
    widget.jobs.close()


def test_advanced_context_change_prevents_late_publication(qtbot, tmp_path):
    widget = AdvancedCalibrationWidget(workspace=tmp_path)
    qtbot.addWidget(widget)
    observed = []
    widget.result_ready.connect(observed.append)
    job_id = widget.submit(plane_document())
    widget.set_action_admission(False)
    qtbot.waitUntil(lambda: not widget.is_busy, timeout=30000)
    assert not observed and widget.job_status(job_id)["status"] == "stale"
    assert not widget.save.isEnabled()
    widget.jobs.close()


def test_manual_plane_table_button_and_measurement_controls_are_executable(qtbot, tmp_path):
    widget = AdvancedCalibrationWidget(workspace=tmp_path)
    qtbot.addWidget(widget)
    widget.show()
    qtbot.waitExposed(widget)
    document = plane_document()
    # Raw plane controls independently qualify their fixed working region.
    for pixels, objects in zip(document["image_points"], document["plane_points_mm"]):
        widget.add_plane_point(False, (*pixels, *objects))
    for pixels, objects in zip(document["validation_image_points"], document["validation_plane_points_mm"]):
        widget.add_plane_point(True, (*pixels, *objects))
    with qtbot.waitSignal(widget.result_ready, timeout=30000):
        qtbot.mouseClick(widget.solve_plane, Qt.MouseButton.LeftButton)
    assert widget.measure.isEnabled()
    for control, value in zip(widget.measure_points, sum(document["validation_image_points"][:2], [])):
        control.setValue(value)
    qtbot.mouseClick(widget.measure, Qt.MouseButton.LeftButton)
    assert "Измеренное расстояние" in widget.status.text()
    widget.jobs.close()


def test_folder_stereo_requires_declared_static_protocol_and_runs_real_worker(qtbot, tmp_path):
    from application_test_lab.journeys.camera_calibration_advanced import stereo_pixels
    from camera_calibration.domain.profile import create_external_profile
    from vision.calibration.contracts import CalibrationError
    left, right, fixture = stereo_pixels(tmp_path / "pixels")
    profiles = [create_external_profile(name=side, model="pinhole_brown5", image_size=fixture["image_size"], K=fixture["K"], D=fixture["D"],
                                       format_name="test-fixture", format_version="1", source_sha256="a" * 64) for side in ("left", "right")]
    workspace = tmp_path / "jobs"
    workspace.mkdir()
    widget = AdvancedCalibrationWidget(workspace=workspace)
    qtbot.addWidget(widget)
    widget.set_profiles(profiles)
    setup = widget.stereo_setup
    setup.left_folder.setText(str(left))
    setup.right_folder.setText(str(right))
    with qtbot.waitSignal(widget.jobs.completed, timeout=30000):
        setup.match_folders()
    assert setup.table.rowCount() == 10
    setup.kind.setCurrentIndex(setup.kind.findData("checkerboard"))
    setup.columns.setValue(9)
    setup.rows.setValue(6)
    setup.square.setValue(40)
    setup.raw_confirmed.setChecked(True)
    setup.metric_confirmed.setChecked(True)
    with pytest.raises(CalibrationError, match="неподвижность"):
        setup.build_document()
    setup.static_confirmed.setChecked(True)
    with pytest.raises(CalibrationError, match="фиксации"):
        setup.build_document()
    setup.protocol.setText("Synthetic fixed pose per paired image; changed between pairs")
    with qtbot.waitSignal(widget.result_ready, timeout=60000):
        setup.solve.click()
    artifact = widget._artifact
    assert artifact["task"] == "stereo" and artifact["result"]["qualified"], widget.status.text()
    assert artifact["result"]["baseline_mm"] == pytest.approx(110, abs=2)
    assert widget._input_path and widget.rectify.isEnabled()
    widget.pair_id.setText("pair-009")
    with qtbot.waitSignal(widget.jobs.completed, timeout=30000) as signal:
        widget.rectify.click()
    assert signal.args[1]["valid_overlap_fraction"] > .5
    assert widget.preview.pixmap() is not None and not widget.preview.pixmap().isNull()
    widget.set_action_admission(False)
    assert not setup.solve.isEnabled() and not setup.match.isEnabled()
    with pytest.raises(RuntimeError, match="недоступны"):
        setup.match_folders()
    widget.jobs.close()


@pytest.mark.parametrize("running", [False, True])
def test_destroying_advanced_owner_cancels_real_process_and_retires_workspace(qtbot, running):
    widget = AdvancedCalibrationWidget()
    workspace, jobs = widget.workspace, widget.jobs
    terminal = []
    jobs.completed.connect(lambda *_: terminal.append("completed"))
    jobs.cancelled.connect(lambda *_: terminal.append("cancelled"))
    if running:
        widget.submit(plane_document())
        qtbot.waitUntil(lambda: jobs._run is not None and jobs._run.process is not None, timeout=10000)
    assert workspace.is_dir() and jobs.is_running == running
    widget.deleteLater()
    qtbot.waitUntil(lambda: not workspace.exists(), timeout=30000)
    assert not jobs.is_running and not terminal


def test_sensor_tool_entrypoints_prepare_import_and_independently_validate_in_worker(qtbot, tmp_path):
    import cv2
    import json
    import numpy as np
    from tests.test_camera_calibration_advanced import imu_fixture
    from vision.calibration.sensors import OFFSET_CONVENTION
    _, camera, chain, imu, poses = imu_fixture()
    raw = tmp_path / "raw.png"
    assert cv2.imwrite(str(raw), np.full((480, 640, 3), 100, np.uint8))
    document = {"task": "camera_imu", "units": "mm", "camera": asdict(camera), "imu_samples": imu,
                "frames": [{"timestamp_ns": row["timestamp_ns"], "path": str(raw)} for row in poses[:10]],
                "camera_clock_domain": "camera", "imu_clock_domain": "imu", "offset_convention": OFFSET_CONVENTION,
                "initial_timeshift_cam_imu_seconds": 0., "angular_velocity_units": "rad/s", "acceleration_units": "m/s^2",
                "target": {"kind": "checkerboard", "columns": 6, "rows": 5, "square_size": 20., "metric": True},
                "noise_model": {"accelerometer_noise_density": .001, "accelerometer_random_walk": .0001,
                                "gyroscope_noise_density": .001, "gyroscope_random_walk": .0001, "update_rate": 100.}}
    workspace = tmp_path / "jobs"
    workspace.mkdir()
    widget = AdvancedCalibrationWidget(workspace=workspace)
    qtbot.addWidget(widget)
    widget.tabs.setCurrentIndex(5)
    with qtbot.waitSignal(widget.jobs.completed, timeout=30000):
        job_id = widget.submit_sensor("prepare", document=document)
    assert widget.job_status(job_id)["status"] == "completed"
    assert Path(widget.job_status(job_id)["package_path"]).is_file() and widget.export_package.isEnabled()
    assert widget._input_path and widget.import_sensor.isEnabled()
    assert not widget.calculate.isEnabled()
    assert not widget.current_result_available and not widget.result_summary.isHidden()
    assert widget._package_path in widget.result_summary.text() and "подготовлен" in widget.status.text()
    widget.tabs.setCurrentIndex(3)
    assert widget.result_summary.isHidden() and "подготовлен" not in widget.status.text()
    widget.tabs.setCurrentIndex(5)
    assert widget._package_path in widget.result_summary.text()
    yaml_path = tmp_path / "chain.yaml"
    yaml_path.write_text(json.dumps(chain), encoding="utf-8")
    with qtbot.waitSignal(widget.result_ready, timeout=30000):
        widget.submit_sensor("import", document=document, path=str(yaml_path), solver_release="synthetic-fixture")
    assert widget._artifact["task"] == "camera_imu" and not widget._artifact["result"]["qualified"]
    validation = {"schema": INPUT_SCHEMA, "version": 1, "task": "camera_imu", "units": "mm",
                  "imported_result": widget._artifact["result"], "camera_poses": poses, "imu_samples": imu,
                  "options": {"independent_session_id": "new-physical-session"}}
    with qtbot.waitSignal(widget.result_ready, timeout=30000):
        widget.submit(validation)
    assert widget._artifact["result"]["qualified"]
    widget.set_action_admission(False)
    with pytest.raises(RuntimeError, match="недоступны"):
        widget.submit_sensor("prepare", document=document)
    widget.jobs.close()


def test_template_and_expert_input_receipts_survive_task_navigation(qtbot, tmp_path, monkeypatch):
    import json
    from PySide6.QtWidgets import QFileDialog
    widget = AdvancedCalibrationWidget(workspace=tmp_path)
    qtbot.addWidget(widget)
    widget.set_detailed(True)
    widget.tabs.setCurrentIndex(4)
    output = tmp_path / "robot-template.csv"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: (str(output), "CSV"))
    with qtbot.waitSignal(widget.jobs.completed, timeout=30000):
        widget.guided_robot.export_template("robot")
    assert output.is_file() and not widget.current_result_available and widget.save.isHidden()
    assert str(output) in widget.result_summary.text() and str(output) in widget.status.text()
    assert not widget.result_summary.isHidden() and not widget.report.isHidden()
    widget.tabs.setCurrentIndex(3)
    assert widget.result_summary.isHidden() and widget.report.isHidden()
    assert str(output) not in widget.status.text()
    widget.tabs.setCurrentIndex(4)
    assert str(output) in widget.result_summary.text() and not widget.report.isHidden()
    source = tmp_path / "plane-input.json"
    source.write_text(json.dumps(plane_document()), encoding="utf-8")
    widget.tabs.setCurrentIndex(1)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(source), "JSON"))
    with qtbot.waitSignal(widget.jobs.completed, timeout=30000):
        widget.load_input.click()
    assert not widget.current_result_available and not widget.report.isHidden()
    assert "input_path" in widget.report.toPlainText() and "frozen_offline_input" in widget.report.toPlainText()
    assert widget._input_path in widget.result_summary.text() and widget._input_path in widget.status.text()
    widget.tabs.setCurrentIndex(3)
    assert widget.report.isHidden() and widget.result_summary.isHidden()
    widget.tabs.setCurrentIndex(1)
    assert not widget.report.isHidden() and widget._input_path in widget.result_summary.text()
    widget.jobs.close()


def test_reopening_native_library_artifact_retains_exact_result_without_source_images(qtbot, tmp_path):
    import json
    from camera_calibration.application.advanced import solve_advanced
    persisted = json.loads(json.dumps(solve_advanced(plane_document())))
    widget = AdvancedCalibrationWidget(workspace=tmp_path)
    qtbot.addWidget(widget)
    with qtbot.waitSignal(widget.result_ready, timeout=30000) as signal:
        job_id = widget.load_artifact(persisted)
    assert signal.args[0] == persisted and widget.job_status(job_id)["status"] == "completed"
    assert Path(widget.result_path).is_file() and widget.save.isEnabled() and widget.measure.isEnabled()
    assert not widget._input_path and not widget.rectify.isEnabled()
    widget.load_artifact(None)
    assert not widget.result_path and not widget.save.isEnabled()
    widget.jobs.close()


def test_advanced_tasks_and_rectified_preview_fit_narrow_owner_viewport(qtbot, interface_font, tmp_path):
    from PySide6.QtWidgets import QScrollArea
    from PySide6.QtGui import QPixmap
    scroll = QScrollArea()
    qtbot.addWidget(scroll)
    scroll.setWidgetResizable(True)
    widget = AdvancedCalibrationWidget(workspace=tmp_path)
    scroll.setWidget(widget)
    scroll.resize(720, 620)
    scroll.show()
    qtbot.waitExposed(scroll)
    for index in range(widget.tabs.count()):
        widget.tabs.setCurrentIndex(index)
        qtbot.waitUntil(lambda: scroll.horizontalScrollBar().maximum() == 0)
        assert widget.minimumSizeHint().width() <= scroll.viewport().width()
    widget._preview_pixmap = QPixmap(1440, 540)
    widget._preview_pixmap.fill(Qt.GlobalColor.black)
    widget._fit_preview()
    widget.preview.show()
    qtbot.waitUntil(lambda: scroll.horizontalScrollBar().maximum() == 0)
    assert widget.preview.pixmap().width() <= widget.rect().width() and widget.preview.accessibleName()
    widget.jobs.close()


def test_result_projection_follows_task_tab_and_reopened_artifact(qtbot, tmp_path):
    import json
    from PySide6.QtGui import QPixmap
    from camera_calibration.application.advanced import advanced_to_dict
    from tests.test_camera_calibration_advanced import stereo_fixture
    from vision.calibration.stereo import solve_stereo
    left, right, _, pairs = stereo_fixture()
    artifact = advanced_to_dict(solve_stereo(left, right, pairs, ["8", "9"]))
    widget = AdvancedCalibrationWidget(workspace=tmp_path)
    qtbot.addWidget(widget)
    widget.set_detailed(True)
    widget.tabs.setCurrentIndex(3)
    widget.show()
    document = {"schema": INPUT_SCHEMA, "version": 1, "task": "stereo", "units": "mm", "left_camera": asdict(left), "right_camera": asdict(right),
                "pairs": [asdict(pair) for pair in pairs], "validation_ids": ["8", "9"]}
    document = json.loads(json.dumps(document, default=lambda value: value.tolist()))
    with qtbot.waitSignal(widget.result_ready, timeout=30000):
        widget.submit(document)
    assert widget.tabs.currentIndex() == 3 and not widget.current_result_available
    assert widget.result_summary.isHidden() and widget.report.isHidden() and widget.save.isHidden()
    with qtbot.waitSignal(widget.result_ready, timeout=30000):
        widget.load_artifact(artifact)
    assert widget.tabs.currentIndex() == 2 and widget.current_result_available
    widget._preview_pixmap = QPixmap(960, 360)
    widget._preview_pixmap.fill(Qt.GlobalColor.black)
    widget._fit_preview()
    widget._refresh()
    result_path = widget.result_path
    assert widget.preview.isVisible() and widget.save.isVisible() and widget.result_summary.isVisible()
    assert widget.report.isVisible() and widget.rectify.isVisible()
    for index in (3, 4, 5):
        widget.tabs.setCurrentIndex(index)
        assert not widget.current_result_available
        assert widget.preview.isHidden() and widget.save.isHidden() and widget.result_summary.isHidden()
        assert widget.report.isHidden() and widget.rectify.isHidden() and widget.pair_id.isHidden()
        assert not widget.cancel.isHidden()
        assert "Завершено" not in widget.status.text() and "проверка пройдена" not in widget.status.text()
        assert widget._artifact == artifact and widget.result_path == result_path
    widget.tabs.setCurrentIndex(2)
    assert widget.current_result_available and widget.preview.isVisible() and widget.save.isVisible()
    assert widget.result_summary.isVisible() and "База камер" in widget.result_summary.text()
    assert widget._artifact == artifact and widget.result_path == result_path
    widget.tabs.setCurrentIndex(1)
    assert widget.current_result_available and widget.report.isVisible()
    widget.jobs.close()
