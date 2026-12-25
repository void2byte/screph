from types import SimpleNamespace
import json

import numpy as np
import pytest
from PySide6.QtWidgets import QApplication, QWidget
from PySide6.QtGui import QImage

from vision.depth import DepthMap
from screen_selector.cv.app_mode import AppMode
from screen_selector.cv.methods.composition import build_default_method_registry
from screen_selector.cv.methods.depth.method import DepthCVMethod
from screen_selector.cv.methods.core.types import CVExecutionContext, CVFrame, CVResultStatus
from screen_selector.cv.panel import depth_result
from screen_selector.cv.results.cv_saver import _build_result_payloads
from screen_selector.cv.result_store.store import save_result


_APP = QApplication.instance() or QApplication([])


def _run_import(tmp_path, shape=(3, 4)):
    path = tmp_path / "depth.npy"
    values = np.arange(1, 13, dtype=np.float32).reshape(3, 4)
    values[0, 0] = np.nan
    np.save(path, values)
    image = np.zeros((*shape, 3), np.uint8)
    frame = CVFrame.from_roi_image(image, source_identity={"source_ref": "test", "revision": "r1"})
    return DepthCVMethod().run_node(frame, {"source": "file", "depth_path": str(path)})


def test_depth_mode_scope_and_single_operation():
    registry = build_default_method_registry()
    for mode in AppMode:
        method = registry.get_method("Depth", cv_mode=mode)
        assert (method is not None) == (mode is not AppMode.GUI_AUTOMATION)
    descriptor = registry.get_method("Depth").get_descriptor()
    assert descriptor.supports_ui
    assert not descriptor.supports_pipeline  # no fake image/mask depth ports


def test_depth_import_keeps_numeric_artifact_source_mapping_and_preview(tmp_path):
    frame = _run_import(tmp_path)
    assert frame.normalized_status() == CVResultStatus.OK
    assert frame.preview_qimg.size().width() == 4
    assert frame.mask is None
    depth = DepthMap.from_payload(frame.artifacts["depth_map"])
    assert not depth.valid_mask[0, 0]
    assert depth.values[1, 1] == 6
    assert depth.units == "m"
    assert depth.provenance["source_identity"]["revision"] == "r1"
    assert depth.provenance["coordinate_space"] == "current_roi"
    assert depth.provenance["spatial_state"]["current_shape"][:2] == [3, 4]
    assert np.count_nonzero(frame.image) == 0  # preview does not replace input


def test_depth_bad_shape_and_missing_model_fail_explicitly(tmp_path):
    mismatch = _run_import(tmp_path, shape=(4, 3))
    assert mismatch.normalized_status() == CVResultStatus.USER_CONFIG_ERROR
    assert "depth_map" not in mismatch.artifacts
    result = DepthCVMethod().run(None, np.zeros((3, 4, 3), np.uint8), {"model_path": str(tmp_path / "missing")})
    assert result.normalized_status() == CVResultStatus.USER_CONFIG_ERROR
    assert result.preview_qimg is None


def test_depth_npz_reassociation_retains_original_source(tmp_path):
    from vision.depth import export_depth
    original = DepthMap(np.ones((3, 4), np.float32), np.ones((3, 4), bool),
                        "metric_depth", "m", {"source_image_sha256": "original-image",
                        "source_identity": {"source_ref": "original-source"}})
    path = export_depth(tmp_path / "original.npz", original)
    frame = CVFrame.from_roi_image(np.zeros((3, 4, 3), np.uint8), source_identity={"source_ref": "current-source"})
    result = DepthCVMethod().run_node(frame, {"source": "file", "depth_path": str(path)})
    provenance = result.artifacts["depth_map"]["provenance"]
    assert provenance["source_identity"]["source_ref"] == "current-source"
    assert provenance["origin_provenance"]["source_identity"]["source_ref"] == "original-source"
    assert provenance["origin_provenance"]["source_image_sha256"] == "original-image"


def test_depth_cancel_does_not_publish(tmp_path):
    def cancel():
        raise InterruptedError("cancelled")
    with pytest.raises(InterruptedError):
        DepthCVMethod().run_node_result(CVFrame.from_roi_image(np.zeros((2, 2, 3), np.uint8)), {}, context=CVExecutionContext(checkpoint=cancel))
    with pytest.raises(InterruptedError):
        DepthCVMethod().run_node_result(CVFrame.from_roi_image(np.zeros((2, 2, 3), np.uint8)), {}, context=CVExecutionContext(checkpoint=lambda: False))


def test_depth_artifact_survives_canonical_result_archive(tmp_path, monkeypatch):
    frame = _run_import(tmp_path)
    payloads = _build_result_payloads(SimpleNamespace(), frame)
    monkeypatch.setattr("screen_selector.cv.result_store.store.get_cv_session_dir", lambda session: tmp_path / session)
    saved = save_result("session", {"x": 0, "y": 0, "w": 4, "h": 3},
                        {"type": "Depth", "mode_key": "Depth", "cv_mode": "general"},
                        None, None, frame.metrics, source_image=frame.image,
                        result_payloads=payloads)
    manifest = json.loads(saved.manifest_path.read_text(encoding="utf-8"))
    records = manifest["cv_runs"][0]["metadata"]["structured_results"]
    record = next(item for item in records if item["kind"] == "returned_data")
    if record["storage"] == "inline":
        payload = record["value"]
    else:
        payload = json.loads((tmp_path / "session" / record["ref"]).read_text(encoding="utf-8"))["payload"]
    restored = DepthMap.from_payload(payload["artifacts"]["depth_map"])
    np.testing.assert_array_equal(restored.values, DepthMap.from_payload(frame.artifacts["depth_map"]).values)
    assert restored.provenance["source_identity"]["revision"] == "r1"


def test_depth_view_snapshot_remains_accessible_after_program_mode_switch(tmp_path):
    panel = QWidget()
    panel.mw = SimpleNamespace(settings_manager=SimpleNamespace(
        get_setting=lambda *_args, **_kwargs: "gui_automation",
    ))
    button = depth_result.create_depth_result_button(panel)
    panel._last_result_frame = _run_import(tmp_path)
    depth_result.refresh_depth_result(panel)
    assert not button.isHidden()
    button.click()
    assert panel._depth_result_dialog is not None
    dialog = panel._depth_result_dialog
    depth_result.refresh_depth_result(panel)
    assert not button.isHidden()
    assert panel._depth_result_dialog is dialog
    panel._last_result_frame = None
    depth_result.refresh_depth_result(panel)
    assert button.isHidden()
    assert panel._depth_result_dialog is None
    panel.close()
    panel.deleteLater()


def test_depth_panel_archive_keeps_numeric_values_and_canonical_mapping(tmp_path, monkeypatch):
    from screen_selector.cv.results import cv_saver
    from screen_selector.selector.domain.image_source import CanvasImageSource
    from screen_selector.shared.selection_context import SelectionContextToken

    frame = _run_import(tmp_path)
    canonical = QImage(8, 7, QImage.Format.Format_RGB888)
    canonical.fill(0)
    source = CanvasImageSource.from_qimage(canonical, source_ref="depth-source")
    context = SelectionContextToken(source_ref="depth-source", frame_ref="frame:0")
    panel = SimpleNamespace(
        _allow_legacy_cv_recipe_adapter=True,
        last_roi=frame.image, last_mask=None, last_contours=[], last_metrics=frame.metrics,
        last_roi_rect=SimpleNamespace(x=lambda: 2, y=lambda: 1, width=lambda: 4, height=lambda: 3),
        last_preview_qimg=frame.preview_qimg, _last_result_frame=frame,
        current_selection_context_token=lambda: context,
        _last_roi_input_token={"canonical_source_ref": "depth-source", "geometry": [8, 7],
                               "roi_window_px": {"x": 2, "y": 1, "w": 4, "h": 3},
                               "selection_context": context.to_dict()},
        _last_roi_shape_mask=np.full((3, 4), 255, np.uint8),
        mw=SimpleNamespace(
            screenshot_manager=SimpleNamespace(session_data_path=str(tmp_path / "project")),
            selection_manager=SimpleNamespace(selected_element_id=None, get_element_by_id=lambda _: None),
            canvas_controller=SimpleNamespace(image_source=source, selection_subject=SimpleNamespace(id="roi")),
        ),
    )
    monkeypatch.setattr("screen_selector.cv.result_store.store.get_cv_session_dir", lambda session: tmp_path / session)
    monkeypatch.setattr(cv_saver, "get_current_algo_mode_key", lambda _: "Depth")
    assert cv_saver.archive_cv_results(panel, "depth-session")
    returned = []
    for path in (tmp_path / "project" / "cv_artifacts").rglob("*.json"):
        record = json.loads(path.read_text(encoding="utf-8"))
        payload = record.get("payload", {})
        if isinstance(payload, dict) and "depth_map" in payload.get("artifacts", {}):
            returned.append(payload)
    assert returned, "canonical project archive must contain full numeric depth"
    restored = DepthMap.from_payload(returned[0]["artifacts"]["depth_map"])
    np.testing.assert_array_equal(restored.values, DepthMap.from_payload(frame.artifacts["depth_map"]).values)
    mapping = returned[0]["spatial_mapping"]
    transform = mapping["output_to_source_transform"]
    assert transform["source_size"] == [4, 3]
    assert transform["target_size"] == [8, 7]
    assert transform["matrix"] == [[1.0, 0.0, 2.0], [0.0, 1.0, 1.0], [0.0, 0.0, 1.0]]
