"""Calibration draft, pixel provenance, GUI lifecycle and whole-mode admission."""
from dataclasses import asdict
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
import zipfile

import cv2
import numpy as np
import pytest
from PIL import Image
from PySide6.QtCore import Qt, QEvent, QCoreApplication
from PySide6.QtGui import QImage, QPixmap
from shiboken6 import delete, isValid

from camera_calibration.application.datasets import load_dataset, save_dataset
from camera_calibration.application.exports import RECIPE_KEY, export_image
from camera_calibration.application.session import CalibrationSession
from camera_calibration.application.worker import load_image, _undistort
from camera_calibration.domain import create_profile
from camera_calibration.persistence import save_profile
from camera_calibration.ui.dialog import CalibrationDialog
from vision.calibration import TargetSpec, detect_target, solve_calibration
from tests.test_camera_calibration_core import synthetic
from tests.test_camera_calibration_jobs import _board


def detected_item(tmp_path, uid="one"):
    image = _board()
    path = tmp_path / (uid + ".png")
    assert cv2.imwrite(str(path), image)
    detected = detect_target(image, TargetSpec(), uid)
    assert detected.observation is not None
    return {"uid": uid, "name": uid, "path": str(path), "preview_path": str(path),
            "observation": asdict(detected.observation), "reason": detected.reason,
            "role": "training"}


def dataset(tmp_path):
    root = tmp_path / "write"
    root.mkdir()
    manifest = {"target": asdict(TargetSpec()), "model": "pinhole_brown5", "camera_label": "A",
                "items": [detected_item(tmp_path)]}
    path = tmp_path / "set.zip"
    save_dataset({"path": str(path), "manifest": manifest}, root)
    return path


def mutate_archive(source, action):
    with zipfile.ZipFile(source) as archive:
        content = {name: archive.read(name) for name in archive.namelist()}
    manifest = json.loads(content["manifest.json"])
    action(manifest, content)
    content["manifest.json"] = json.dumps(manifest).encode()
    with zipfile.ZipFile(source, "w") as archive:
        for name, data in content.items():
            archive.writestr(name, data)


def test_dataset_roundtrip_has_exact_pixels_roles_and_no_live_binding(tmp_path):
    path = dataset(tmp_path)
    result = load_dataset({"path": path}, tmp_path / "read")["manifest"]
    item = result["items"][0]
    assert item["role"] == "training" and item["observation"]["uid"] == "one"
    assert np.array_equal(load_image(item["path"]), _board())
    assert "source_key" not in result


@pytest.mark.parametrize("bad", ["pixels", "preview_size", "name", "path"])
def test_dataset_rejects_rehashed_wrong_pixels_oversized_preview_and_invalid_fields(tmp_path, bad):
    path = dataset(tmp_path)
    def mutation(manifest, content):
        item = manifest["items"][0]
        if bad == "name":
            item["name"] = {}
        elif bad == "path":
            item["path"] = "../outside.png"
        else:
            key = "preview_path" if bad == "preview_size" else "path"
            image = np.zeros((420, 1200 if bad == "preview_size" else 600, 3), dtype=np.uint8)
            raw = cv2.imencode(".png", image)[1].tobytes()
            content[item[key]] = raw
            item[key + "_sha256"] = hashlib.sha256(raw).hexdigest()
    mutate_archive(path, mutation)
    with pytest.raises(ValueError):
        load_dataset({"path": path}, tmp_path / "read")
    assert not (tmp_path / "outside.png").exists()


def test_draft_rejects_duplicate_and_dimension_override_but_allows_heuristic_override(tmp_path):
    session = CalibrationSession()
    item = detected_item(tmp_path)
    session.add([item], min_blur=1e9)
    assert session.samples[0].reason == "low_sharpness" and not session.observations
    session.set_role(0, "training")
    duplicate = dict(item, uid="duplicate", observation=dict(item["observation"], uid="duplicate"))
    session.add([duplicate], automatic=False)
    assert session.samples[1].reason == "duplicate_image"
    with pytest.raises(ValueError, match="duplicate"):
        session.set_role(1, "validation")
    assert session.training_count == 1 and not session.ready


@pytest.fixture
def calibration_profile():
    observations, _, _ = synthetic()
    result = solve_calibration(observations, validation_ids=tuple(o.uid for o in observations[-3:]))
    return create_profile(result, TargetSpec(), "Test lens")


def test_export_embeds_exact_recipe_and_raw_reader_rejects_double_correction(tmp_path, calibration_profile):
    profile_path = tmp_path / "profile.json"
    save_profile(profile_path, calibration_profile)
    source = tmp_path / "corrected.png"
    assert cv2.imwrite(str(source), np.zeros((960, 1280, 3), np.uint8))
    destination = tmp_path / "export.png"
    worker_directory = tmp_path / "correction-job"
    worker_directory.mkdir()
    corrected = _undistort({"image_path": source, "profile_path": profile_path}, worker_directory)
    export_image({"image_path": corrected["image_path"], "path": destination, "profile_path": profile_path}, tmp_path)
    with Image.open(destination) as image:
        recipe = json.loads(image.info[RECIPE_KEY])
    assert recipe["optical_recipe"]["profile"]["digest"] == calibration_profile.digest
    assert recipe["output_space"] == "undistorted"
    with pytest.raises(ValueError, match="corrected"):
        load_image(destination)


def test_real_dialog_detection_and_detail_switch_keep_one_draft(qtbot, tmp_path):
    item = detected_item(tmp_path)
    dialog = CalibrationDialog()
    qtbot.addWidget(dialog)
    dialog.show()
    assert not dialog.add_files.isEnabled()
    assert not dialog.add_image_paths([item["path"]])
    qtbot.mouseClick(dialog.raw_confirmed, Qt.MouseButton.LeftButton)
    with qtbot.waitSignal(dialog.jobs.completed, timeout=30000):
        assert dialog.add_image_paths([item["path"]])
    assert dialog.session.training_count == 1
    session = dialog.session
    role = dialog.table.cellWidget(0, 1)
    assert not role.isEnabled()
    qtbot.mouseClick(dialog.details, Qt.MouseButton.LeftButton)
    assert dialog.session is session and role.isEnabled()
    role.setCurrentIndex(1)
    assert len(session.validation_ids) == 1 and session.training_count == 0
    dialog.close()
    dialog.show()
    assert dialog.session is session and len(session.samples) == 1
    assert dialog.has_unsaved_dataset
    with qtbot.waitSignal(dialog.jobs.completed, timeout=30000):
        assert dialog.save_dataset_path(tmp_path / "saved.zip")
    assert not dialog.has_unsaved_dataset
    QCoreApplication.sendEvent(dialog, QEvent(QEvent.Type.LanguageChange))
    assert dialog.session is session and len(session.validation_ids) == 1


def test_automatic_collection_uses_existing_source_and_stop_retains_sample(qtbot):
    calls = []
    def snapshot():
        calls.append(1)
        image = _board()
        image[0, 0] = len(calls) % 255
        return {"image": image, "source_key": "same-capture-session", "sequence": len(calls)}
    dialog = CalibrationDialog(frame_provider=snapshot)
    qtbot.addWidget(dialog)
    dialog.raw_confirmed.setChecked(True)
    dialog.auto_capture.setChecked(True)
    qtbot.waitUntil(lambda: bool(dialog.session.samples), timeout=30000)
    assert dialog._auto_timer.isActive() and dialog.is_busy
    dialog.cancel_work()
    qtbot.waitUntil(lambda: not dialog.jobs.is_running, timeout=15000)
    assert len(calls) >= 3 and len(dialog.session.samples) == 1
    assert dialog.session.samples[0].provenance["origin"] == "capture"
    assert not dialog._auto_timer.isActive() and not dialog.is_busy


def test_automatic_collection_stops_on_replaced_capture_session(qtbot):
    dialog = CalibrationDialog(frame_provider=lambda: {"source_key": "replacement", "sequence": 2})
    qtbot.addWidget(dialog)
    dialog.raw_confirmed.setChecked(True)
    dialog.session.source_key = "original"
    dialog.auto_capture.setChecked(True)
    assert not dialog.is_busy and not dialog.auto_capture.isChecked()
    assert not dialog.session.samples and "изменился" in dialog.status.text()


def test_discard_requires_confirmation_and_reclaims_only_owned_draft(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    item = detected_item(tmp_path)
    dialog = CalibrationDialog()
    qtbot.addWidget(dialog)
    dialog.raw_confirmed.setChecked(True)
    with qtbot.waitSignal(dialog.jobs.completed, timeout=30000):
        dialog.add_image_paths([item["path"]])
    retained = Path(dialog.session.samples[0].path)
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.No)
    dialog._new_set()
    assert retained.exists() and len(dialog.session.samples) == 1
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Yes)
    dialog._new_set()
    assert not retained.exists() and not dialog.session.samples
    assert not dialog.has_unsaved_dataset and not list(dialog.workspace.iterdir())
    assert Path(item["path"]).exists()


def test_retained_session_budget_counts_previous_jobs(tmp_path, monkeypatch):
    from camera_calibration.application import job_protocol
    first = tmp_path / "earlier-job"
    first.mkdir()
    (first / "accepted.png").write_bytes(b"x" * 200)
    monkeypatch.setattr(job_protocol, "MAX_JOB_BYTES", 150)
    with pytest.raises(ValueError, match="session exceeds"):
        job_protocol.workspace_bytes(tmp_path)
    assert (first / "accepted.png").stat().st_size == 200


def test_new_solver_profile_cannot_relabel_previous_corrected_pixels(qtbot, tmp_path, calibration_profile):
    dialog = CalibrationDialog()
    qtbot.addWidget(dialog)
    path = tmp_path / "profile.json"
    save_profile(path, calibration_profile)
    dialog._profile = calibration_profile
    dialog._corrected_path = str(tmp_path / "old-correction.png")
    dialog._corrected_profile_digest = calibration_profile.digest
    dialog._job_id = "solve-1"
    dialog._job_kind = "solve"
    dialog._completed("solve-1", {"profile_path": str(path)})
    assert not dialog._corrected_path and not dialog.export_image.isEnabled()


def test_destroying_busy_dialog_removes_workspace_only_after_drain(qtbot, tmp_path):
    item = detected_item(tmp_path)
    dialog = CalibrationDialog()
    root, jobs = dialog.workspace, dialog.jobs
    dialog.raw_confirmed.setChecked(True)
    assert dialog.add_image_paths([item["path"]] * 150)
    run = jobs._run
    qtbot.waitUntil(lambda: run.process is not None, timeout=10000)
    delete(dialog)
    assert root.is_dir()
    qtbot.waitUntil(lambda: not isValid(jobs), timeout=15000)
    qtbot.waitUntil(lambda: not root.exists(), timeout=3000)
    assert not run.process.wait(timeout=0).process_tree_cleanup_error


def test_mode_preflight_blocks_calibration_before_mutating_settings(monkeypatch):
    from tests.test_program_mode_projection import composed
    settings, owner, service, calls = composed(monkeypatch)
    owner.camera_calibration_workspace = SimpleNamespace(
        program_mode_transition_blocker=lambda: "camera_calibration_operation_active")
    result = service.transition("gui_automation")
    assert not result.ok and result.status == "busy"
    assert "camera_calibration_operation_active" in result.error
    assert not settings.writes and not calls


def test_capture_snapshot_uses_current_live_pixels_and_rejects_stale_or_replaced_source(qapp):
    import time
    from screen_selector.capture.application.source_controller import SourceController
    from screph_capture.live_protocol import LiveSourceRequest
    request = LiveSourceRequest(2, "camera", 0, "auto")
    image = QImage(13, 11, QImage.Format.Format_RGB888)
    image.fill(Qt.GlobalColor.red)
    settings = SimpleNamespace(source_type="camera", camera_index=0, backend="auto")
    owner = SimpleNamespace(
        _calibration_source_authority="test-capture-authority",
        _stream_state="playing", _live_request=request,
        _live_is_current=lambda r: r == request,
        last_live_frame_metadata={"generation": 2, "source_identity": request.identity,
                                  "sequence": 13, "acquired_monotonic_ns": time.monotonic_ns()},
        capture_settings=SimpleNamespace(source_settings=settings), _last_preview=QPixmap.fromImage(image),
        tr=lambda text: text,
    )
    from types import MethodType
    owner.calibration_source_context = MethodType(SourceController.calibration_source_context, owner)
    owner._calibration_source_descriptor = MethodType(SourceController._calibration_source_descriptor, owner)
    owner.last_live_frame_metadata["calibration_source"] = owner._calibration_source_descriptor(request, 13, 11)
    result = SourceController.calibration_frame_snapshot(owner)
    assert result["image"].shape == (11, 13, 3)
    assert np.all(result["image"] == (0, 0, 255))
    owner.last_live_frame_metadata["acquired_monotonic_ns"] = 1
    with pytest.raises(ValueError, match="Свежего"):
        SourceController.calibration_frame_snapshot(owner)
    settings.camera_index = 1
    with pytest.raises(ValueError, match="Сначала"):
        SourceController.calibration_frame_snapshot(owner)
