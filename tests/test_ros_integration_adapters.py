"""ROS adapters use real Capture storage and saved CV execution owners."""

from dataclasses import replace
import json
import hashlib
from types import SimpleNamespace
import uuid

import numpy as np
import pytest
from PySide6.QtGui import QColor, QPixmap

from ros_integration.adapters.capture import deliver_frame
from ros_integration.adapters.cv import evaluate_frame, saved_project_sha256
from ros_integration.frames import RosFrame


def ros_frame():
    image = np.zeros((24, 32, 3), dtype=np.uint8)
    image[:, :] = (17, 43, 91)
    return RosFrame(image=image, header={"sec": 41, "nanosec": 123, "frame_id": "camera_optical"},
                    metadata={"topic": "/camera/image_raw", "encoding": "bgr8",
                              "clock": {"kind": "ros", "epoch": "run-1"}})


@pytest.fixture
def capture(qtbot, tmp_path, monkeypatch):
    from screen_selector.capture import controller as capture_controller
    from screen_selector.capture.application import export_controller
    from screen_selector.capture.widget import ScreenCaptureWidget
    from settings_modules.settings_manager import SettingsManager
    from i18n.translation_manager import TranslationManager

    monkeypatch.setattr(capture_controller, "get_runtime_file", lambda *_: tmp_path / "autosave")
    monkeypatch.setattr(export_controller, "get_runtime_file", lambda *_: tmp_path / "autosave")
    settings = SettingsManager(settings_file=str(tmp_path / "settings.json"))
    translations = TranslationManager(settings)
    widget = ScreenCaptureWidget(translations, settings_manager=settings)
    qtbot.addWidget(widget)
    widget.controller.model.frame_manager.configure_storage(output_dir=tmp_path / "frames")
    yield widget
    widget.cleanup()
    translations.cleanup()


def selector_for(capture):
    calls = []
    return SimpleNamespace(screen_capture_widget=capture,
                           ensure_capture_ui=lambda **kw: calls.append(kw)), calls


def test_management_window_routes_snapshot_to_real_capture_with_ros_metadata(capture):
    selector, calls = selector_for(capture)
    opening = []
    root = SimpleNamespace(active_element_selector_provider=lambda: None,
                           tray_app=SimpleNamespace(show_selector_window=lambda: opening.append(True) or selector))
    selected = []
    capture.frame_selected.connect(selected.append)
    frame = ros_frame()
    assert deliver_frame(root, frame)
    assert opening == [True]
    assert calls == [{"show": False}]
    assert selected == [0]
    assert capture.get_frame_count() == 1
    assert capture.get_current_frame().toImage().pixelColor(0, 0) == QColor(91, 43, 17)
    frame.metadata["clock"]["epoch"] = "caller-changed"
    metadata = capture.get_current_frame_metadata()
    assert metadata["capture_origin"] == {"x": 0, "y": 0}
    assert metadata["device_pixel_ratio"] == 1.0
    assert metadata["live_source"]["ros_header"] == frame.header
    assert metadata["live_source"]["clock"]["epoch"] == "run-1"
    snapshot, _retained = capture.controller.model.frame_manager.recorded_timeline_snapshot()
    assert snapshot["frames"][0]["metadata"] == metadata
    assert snapshot["frames"][0]["source_frame_ref"]["asset_id"]


def test_existing_selector_provider_and_direct_selector_share_capture_owner(capture):
    selector, _ = selector_for(capture)
    root = SimpleNamespace(active_element_selector_provider=lambda: selector)
    assert deliver_frame(root, ros_frame())
    assert deliver_frame(selector, ros_frame())
    assert capture.get_frame_count() == 2


def test_snapshot_refuses_imported_source_without_replacing_it(capture, qtbot, tmp_path):
    selector, _ = selector_for(capture)
    original = QPixmap(10, 8)
    original.fill(QColor("red"))
    path = tmp_path / "external.png"
    assert original.save(str(path))
    assert capture.import_media_sources([str(path)])
    qtbot.waitUntil(lambda: not capture.is_media_import_pending())
    manager = capture.controller.model.frame_manager
    identity = (manager.timeline_id, manager.timeline_revision)
    assert not deliver_frame(selector, ros_frame())
    assert manager.has_external_source()
    assert identity == (manager.timeline_id, manager.timeline_revision)
    assert capture.get_current_frame().toImage().pixelColor(0, 0) == QColor("red")


def test_snapshot_refuses_busy_capture_and_missing_workspace(capture, monkeypatch):
    selector, _ = selector_for(capture)
    monkeypatch.setattr(capture.controller, "is_recording", lambda: True)
    assert not deliver_frame(selector, ros_frame())
    assert capture.get_frame_count() == 0
    with pytest.raises(ValueError, match="^ros.capture_selector_unavailable$"):
        deliver_frame(SimpleNamespace(), ros_frame())


@pytest.fixture
def saved_project(tmp_path):
    from screen_selector.cv.pipeline.models import PipelineSpec, new_step, serialize_pipeline_spec
    from schemas.project_validation import validate_canonical_project_schema

    binding = {
        "format": "screph.cv-compute-binding.v1", "mode": "Pipeline",
        "ui_mode": "pipeline_linear", "cv_mode": "general", "params": {},
        "pipeline": serialize_pipeline_spec(PipelineSpec(steps=[new_step(
            "canny", {"threshold1": 20, "threshold2": 60, "blur": 3})])),
        "graph": {}, "full_image": True, "source_ref": "source.png", "source_sha256": "a" * 64,
        "presentation_id": "", "presentation_recipe_hash": "",
    }
    element = {
        "id": "area-1", "uuid_val": "stable-area-uuid", "name": "Area",
        "bounding_box": {"x1": 0, "y1": 0, "width": 32, "height": 24},
        "geometry": {"schema_version": "screph.geometry.v1", "type": "rect",
                     "space": "screenshot_raw_px", "units": "px", "origin": "top_left",
                     "bbox": {"x": 0, "y": 0, "w": 32, "h": 24}, "closed": True,
                     "geometry_revision": 0,
                     "source": {"revision": "a" * 64, "size_px": {"w": 32, "h": 24}}},
        "properties": {"cv_compute_binding": binding}, "image_series": [],
    }
    payload = {
        "$schema": "https://screph.local/schemas/screph-project-0.3.0.schema.json",
        "json_role": "canonical_project", "schema_version": "0.3.0",
        "project_info": {"project_id": str(uuid.uuid4()), "name": "ROS fixture",
                         "version": "3.0.0", "annotation_timestamp": "2026-10-11T00:00:00"},
        "artifact_root": "ros_fixture_artifacts",
        "coordinate_contract": {"space": "screenshot_raw_px", "units": "px", "origin": "top_left",
                                "raw_size_px": {"w": 32, "h": 24}, "source_image_sha256": "a" * 64},
        "canvas_object_state": {"hidden_ids": {"element": [], "feature": [], "edge": []}, "locked_objects": []},
        "canvas_layer_state": {"layers": [{"id": key, "visible": True, "opacity": 1.0}
            for key in ("base", "cv", "annotations", "features", "agent", "measurements")]},
        "gui_elements": [element], "image_features": [], "edges": [],
    }
    assert not validate_canonical_project_schema(payload)
    path = tmp_path / "project.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_saved_cv_runs_real_owner_pipeline_without_project_mutation(saved_project):
    frame = ros_frame()
    pixels = frame.image.copy()
    pixels[6:18, 8:24] = 255
    frame = replace(frame, image=pixels)
    before = saved_project.read_bytes()
    result = evaluate_frame(saved_project, "stable-area-uuid", frame,
                            expected_sha256=hashlib.sha256(before).hexdigest())
    assert saved_project.read_bytes() == before
    assert result["schema"] == "screph.ros.observation.v1"
    assert result["header"] == frame.header
    observation = result["observation"]
    assert observation["status"] == "ok"
    assert observation["coordinate_mapping"] == "identity"
    assert observation["source_regions"]
    assert "project_path" not in observation
    assert "authored_source_ref" not in observation
    assert result["project"]["sha256"] == observation["project_sha256"]
    assert result["project"]["subject_id"] == "area-1"
    assert str(saved_project) not in json.dumps(result, allow_nan=False)


def test_project_change_during_actual_cv_is_rejected(saved_project, monkeypatch):
    from screen_selector.cv.processing import algorithms_runner

    numerical_call = algorithms_runner.run_explicit_mode_frame

    def compute_and_change(**kwargs):
        result = numerical_call(**kwargs)
        saved_project.write_bytes(saved_project.read_bytes() + b"\n")
        return result

    monkeypatch.setattr(algorithms_runner, "run_explicit_mode_frame", compute_and_change)
    with pytest.raises(ValueError, match="^ros.cv_saved_project_changed$"):
        evaluate_frame(saved_project, "area-1", ros_frame())


def test_pinned_saved_revision_rejects_changed_project_before_cv(saved_project, monkeypatch):
    from screen_selector.cv.processing import algorithms_runner

    pinned = hashlib.sha256(saved_project.read_bytes()).hexdigest()
    saved_project.write_bytes(saved_project.read_bytes() + b"\n")
    computed = []

    def unexpected_computation(**kwargs):
        computed.append(kwargs)
        raise AssertionError("CV must not execute a different saved revision")

    monkeypatch.setattr(algorithms_runner, "run_explicit_mode_frame", unexpected_computation)
    with pytest.raises(ValueError, match="^ros.cv_saved_project_changed$"):
        evaluate_frame(saved_project, "area-1", ros_frame(), expected_sha256=pinned)
    assert computed == []


def test_cv_failure_never_becomes_successful_empty_observation(saved_project, monkeypatch):
    from screen_selector.cv.methods.core.types import CVFrame
    from screen_selector.cv.processing import algorithms_runner

    monkeypatch.setattr(algorithms_runner, "run_explicit_mode_frame",
                        lambda **_: CVFrame(status="runtime_error", metrics={"error": "secret /host/path"}))
    with pytest.raises(ValueError, match="^ros.cv_observation_failed$"):
        evaluate_frame(saved_project, "area-1", ros_frame())


def test_project_alias_invalid_subject_and_wire_budget_are_explicit(saved_project, tmp_path, monkeypatch):
    from ros_integration.adapters import cv

    descriptor = tmp_path / "result.json"
    descriptor.write_text(json.dumps({"json_role": "result_project", "source_project_ref": "project.json"}))
    with pytest.raises(ValueError, match="^ros.cv_saved_project_invalid$"):
        evaluate_frame(descriptor, "area-1", ros_frame())
    with pytest.raises(ValueError, match="^ros.cv_execution_failed$"):
        evaluate_frame(saved_project, "unknown-subject", ros_frame())
    monkeypatch.setattr(cv, "MAX_OBSERVATION_BYTES", 20)
    with pytest.raises(ValueError, match="^ros.cv_observation_invalid$"):
        evaluate_frame(saved_project, "area-1", ros_frame())


def test_cv_checkpoint_cancels_before_computation(saved_project):
    def cancelled():
        raise InterruptedError("secret /local/path")

    with pytest.raises(ValueError, match="^ros.cv_cancelled$"):
        evaluate_frame(saved_project, "area-1", ros_frame(), checkpoint=cancelled)


def test_saved_revision_helper_reads_canonical_only(saved_project, tmp_path):
    assert saved_project_sha256(saved_project) == hashlib.sha256(saved_project.read_bytes()).hexdigest()
    descriptor = tmp_path / "result.json"
    descriptor.write_text(json.dumps({"json_role": "result_project", "source_project_ref": "project.json"}))
    with pytest.raises(ValueError, match="^ros.cv_saved_project_invalid$"):
        saved_project_sha256(descriptor)
