"""Real child execution, frozen inputs, terminal admission and owner teardown."""
from dataclasses import asdict
import hashlib
from pathlib import Path

import cv2
import numpy as np
import pytest
from PySide6.QtCore import QObject
from PIL import Image, PngImagePlugin
from shiboken6 import delete, isValid

from camera_calibration.application import jobs as jobs_module
from camera_calibration.application.job_protocol import REQUEST_SCHEMA, read_json, write_json
from camera_calibration.application.jobs import CalibrationJobs, worker_command
from camera_calibration.application.worker import load_image
from runtime.process_host import ControlledProcessHost, ProcessLaunchSpec, ProcessSubjectRef, ProcessTerminalState
from vision.calibration import TargetSpec


def _board():
    image = np.full((420, 600, 3), 200, dtype=np.uint8)
    for row in range(7):
        for column in range(10):
            image[35 + row * 48:35 + (row + 1) * 48,
                  60 + column * 48:60 + (column + 1) * 48] = 255 if (row + column) % 2 else 0
    return image


def _payload(image):
    return {"target": asdict(TargetSpec()), "items": [{"uid": "../outside", "name": "board", "image": image}]}


def test_real_detection_freezes_snapshot_and_preserves_rejected_rows(qtbot, tmp_path):
    service = CalibrationJobs()
    image = cv2.resize(_board(), (1200, 840))
    expected = image.copy()
    payload = _payload(image)
    payload["items"].append({"uid": "missing", "name": "missing", "path": str(tmp_path / "missing.png")})
    with qtbot.waitSignal(service.completed, timeout=30000) as signal:
        job_id = service.start("detect", payload, tmp_path)
        image[:] = 0
        payload["items"][0]["name"] = "changed"
    assert signal.args[0] == job_id
    result = signal.args[1]
    row, missing = result["items"]
    assert not service.is_running
    assert row["name"] == "board" and row["uid"] == "../outside"
    assert row["observation"] is not None
    assert np.array_equal(cv2.imread(row["path"]), expected)
    assert Path(row["path"]).parent == tmp_path / job_id
    assert max(cv2.imread(row["preview_path"]).shape[:2]) <= 960
    assert missing["observation"] is None and missing["reason"].startswith("image_error:")
    assert not (tmp_path.parent / "outside.png").exists()
    service.close()


def _long_payload(tmp_path):
    path = tmp_path / "input.png"
    assert cv2.imwrite(str(path), _board())
    return {"target": asdict(TargetSpec()), "items": [
        {"uid": f"view-{index}", "name": "board", "path": str(path)} for index in range(200)]}


def test_cancel_real_child_drains_before_terminal_and_allows_next_job(qtbot, tmp_path):
    service = CalibrationJobs()
    successes, failures = [], []
    service.completed.connect(lambda *args: successes.append(args))
    service.failed.connect(lambda *args: failures.append(args))
    job_id = service.start("detect", _long_payload(tmp_path), tmp_path)
    run = service._run
    qtbot.waitUntil(lambda: run.process is not None, timeout=10000)
    with pytest.raises(RuntimeError, match="already running"):
        service.start("detect", _payload(_board()), tmp_path)
    with qtbot.waitSignal(service.cancelled, timeout=15000) as signal:
        service.cancel()
    assert signal.args == [job_id]
    assert not service.is_running and not successes and not failures
    receipt = run.process.wait(timeout=0)
    assert receipt.state is ProcessTerminalState.CANCELLED
    assert not receipt.process_tree_cleanup_error
    assert (tmp_path / job_id / "request.json").exists()
    with qtbot.waitSignal(service.completed, timeout=30000):
        service.start("detect", _payload(_board()), tmp_path)
    service.close()


def test_owner_destruction_requests_cancel_without_waiting(qtbot, tmp_path):
    owner = QObject()
    service = CalibrationJobs(owner)
    service.start("detect", _long_payload(tmp_path), tmp_path)
    run = service._run
    qtbot.waitUntil(lambda: run.process is not None, timeout=10000)
    delete(owner)
    assert run.cancelled.is_set()
    assert isValid(service)
    qtbot.waitUntil(lambda: not isValid(service), timeout=15000)
    receipt = run.process.wait(timeout=0)
    assert receipt.state is ProcessTerminalState.CANCELLED
    assert not receipt.process_tree_cleanup_error


def test_timeout_real_child_is_failed_and_drained(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(jobs_module, "PROCESS_TIMEOUT_SECONDS", .2)
    service = CalibrationJobs()
    with qtbot.waitSignal(service.failed, timeout=15000) as signal:
        service.start("detect", _long_payload(tmp_path), tmp_path)
        run = service._run
    assert "time limit" in signal.args[1]
    assert not service.is_running
    receipt = run.process.wait(timeout=0)
    assert receipt.state is ProcessTerminalState.TIMED_OUT
    assert not receipt.process_tree_cleanup_error
    service.close()


def test_real_worker_rejects_invalid_request(tmp_path):
    request = tmp_path / "request.json"
    write_json(request, {"schema": REQUEST_SCHEMA, "kind": "execute_python", "payload": {}})
    digest = "sha256:" + hashlib.sha256(request.read_bytes()).hexdigest()
    spec = ProcessLaunchSpec(
        launch_id="invalid-calibration", executable=jobs_module.sys.executable,
        argv=worker_command(request, compiled=False),
        cwd=str(Path(jobs_module.__file__).resolve().parents[2]),
        subject=ProcessSubjectRef("camera-calibration", digest, str(request), digest, "application/json"),
        timeout_seconds=10, stop_grace_seconds=.1, stdout_limit_bytes=4096, stderr_limit_bytes=4096,
    )
    receipt = ControlledProcessHost().start(spec).wait(timeout=15)
    assert receipt.state is ProcessTerminalState.FAILED
    assert not receipt.process_tree_cleanup_error
    report = read_json(tmp_path / "report.json")
    assert report["status"] == "error" and "operation" in report["message"]


def test_invalid_geometry_snapshot_rejected_before_admission(qtbot, tmp_path):
    service = CalibrationJobs()
    with pytest.raises(ValueError, match="BGR"):
        service.start("detect", _payload(np.zeros((4, 4), np.uint8)), tmp_path)
    assert not service.is_running
    service.close()


def test_compiled_worker_command_uses_fixed_internal_dispatch(tmp_path):
    request = tmp_path / "request.json"
    assert worker_command(request, compiled=True) == ("--internal-camera-calibration-worker", str(request))


def test_corrected_png_is_rejected_by_raw_loader_and_real_detection(qtbot, tmp_path):
    source = tmp_path / "corrected.png"
    metadata = PngImagePlugin.PngInfo()
    metadata.add_text("screph.calibration.recipe", '{"output_space":"undistorted"}')
    Image.fromarray(cv2.cvtColor(_board(), cv2.COLOR_BGR2RGB)).save(source, pnginfo=metadata)
    # This loader is shared by both detect and undistort; rejection precedes
    # profile loading or image decoding in the undistort worker path.
    with pytest.raises(ValueError, match="Calibration-corrected"):
        load_image(source)
    service = CalibrationJobs()
    payload = {"target": asdict(TargetSpec()),
               "items": [{"uid": "corrected", "name": "corrected", "path": str(source)}]}
    with qtbot.waitSignal(service.completed, timeout=15000) as signal:
        service.start("detect", payload, tmp_path)
    row = signal.args[1]["items"][0]
    assert row["observation"] is None and not row["path"]
    assert "Calibration-corrected" in row["reason"]
    with qtbot.waitSignal(service.failed, timeout=15000) as signal:
        service.start("undistort", {"image_path": str(source),
                                    "profile_path": str(tmp_path / "unused-profile.json")}, tmp_path)
    assert "Calibration-corrected" in signal.args[1]
    assert not service.is_running
    service.close()
