import json
from pathlib import Path

import cv2
import numpy as np
import pytest
from PySide6.QtGui import QColor, QImage

from screen_selector.cv.methods.core.output_modes import OUTPUT_SELECTION_METADATA_KEY
from screen_selector.cv.methods.core.types import CVFrame
from screen_selector.cv.result_store.store import save_result
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.shared.selection_context import SelectionContextToken


def _attach_cv_source_evidence(panel, *, source_ref: str) -> None:
    from types import SimpleNamespace

    canonical = QImage(12, 10, QImage.Format.Format_RGBA8888)
    canonical.fill(QColor(150, 90, 20))
    source = CanvasImageSource.from_qimage(canonical, source_ref=source_ref)
    context = panel.current_selection_context_token()
    panel._last_roi_input_token = {
        "canonical_source_ref": source_ref,
        "geometry": [12, 10],
        "roi_window_px": {"x": 2, "y": 1, "w": 8, "h": 6},
        "selection_context": context.to_dict(),
    }
    panel._last_roi_shape_mask = np.full((6, 8), 255, dtype=np.uint8)
    panel._last_result_frame = CVFrame(
        image=np.array(panel.last_roi, copy=True),
        base_image=np.array(panel.last_roi, copy=True),
        mask=(
            np.array(panel.last_mask, copy=True)
            if isinstance(panel.last_mask, np.ndarray)
            else None
        ),
    )
    panel.mw.canvas_controller = SimpleNamespace(
        image_source=source,
        selection_subject=SimpleNamespace(id="roi"),
    )


def test_save_result_writes_manifest_with_readable_bundle_layout(
    tmp_path,
    monkeypatch,
):
    monkeypatch.setattr(
        "screen_selector.cv.result_store.store.get_cv_session_dir",
        lambda session_id: tmp_path / session_id,
    )

    roi = {
        "x": 11,
        "y": 12,
        "w": 13,
        "h": 14,
        "source_image_id": "canvas",
    }
    algo = {
        "type": "edges",
        "mode_key": "Edges",
        "threshold1": 20,
        "threshold2": 60,
    }
    source_image = np.zeros((6, 8, 3), dtype=np.uint8)
    source_image[:, :] = (10, 80, 140)
    mask = np.zeros((6, 8), dtype=np.uint8)
    mask[1:5, 2:7] = 255
    contours = [
        np.array(
            [[[2, 1]], [[2, 4]], [[6, 4]], [[6, 1]]],
            dtype=np.int32,
        )
    ]

    saved = save_result(
        "demo_session",
        roi,
        algo,
        mask,
        contours,
        {"contours_count": 1},
        source_image=source_image,
    )

    manifest_path = tmp_path / "demo_session" / "manifests" / "result_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    run = manifest["cv_runs"][0]
    selection = manifest["selections"][0]
    run_record = json.loads(saved.meta_path.read_text(encoding="utf-8"))
    metrics_path = tmp_path / "demo_session" / run_record["artifacts"]["metrics_ref"]
    config_path = (
        tmp_path / "demo_session" / run_record["artifacts"]["config_snapshot_ref"]
    )
    metrics_payload = json.loads(
        metrics_path.read_text(encoding="utf-8")
    )
    config_payload = json.loads(config_path.read_text(encoding="utf-8"))

    assert saved.manifest_path == manifest_path
    assert manifest["json_role"] == "cv_result_manifest"
    assert run_record["json_role"] == "cv_run_record"
    assert run_record["write_report"]["status"] == "ok"
    assert metrics_payload["json_role"] == "cv_run_metrics"
    assert metrics_payload["schema_version_semver"] == "0.1.0"
    assert metrics_payload["contours_count"] == 1
    assert config_payload["json_role"] == "cv_config_snapshot"
    assert saved.meta_path.exists()
    assert saved.run_dir == saved.meta_path.parent
    assert saved.mask_path is not None and saved.mask_path.exists()
    assert saved.grayscale_path is not None and saved.grayscale_path.exists()
    assert saved.cutout_path is not None and saved.cutout_path.exists()
    assert saved.contours_path is not None and saved.contours_path.exists()
    cutout_img = cv2.imread(str(saved.cutout_path), cv2.IMREAD_UNCHANGED)
    grayscale_img = cv2.imread(str(saved.grayscale_path), cv2.IMREAD_UNCHANGED)
    assert cutout_img is not None
    assert grayscale_img is not None
    assert cutout_img.shape[:2] == (4, 5)
    assert grayscale_img.shape[:2] == (4, 5)
    assert selection["selection_id"].startswith("roi_11_12_13_14__")
    assert selection["bbox"] == {"x": 11, "y": 12, "w": 13, "h": 14}
    assert selection["coordinate_contract"]["space"] == "screenshot_raw_px"
    assert selection["coordinate_contract"]["origin"] == "top_left"
    assert (tmp_path / "demo_session" / selection["source_image_artifact_ref"]).is_file()
    assert run["run_id"].endswith("__edges")
    assert run["outputs"]["primary_output_kind"] == "mask"
    assert run["metadata"]["write_report"]["status"] == "ok"
    assert "standard" not in run["outputs"]
    assert "extra" not in run["outputs"]
    output_assets = run["outputs"]["assets"]
    assert {entry["kind"] for entry in output_assets} >= {
        "mask",
        "grayscale",
        "cutout",
        "contours_json",
    }
    mask_asset = next(entry for entry in output_assets if entry["kind"] == "mask")
    assert mask_asset["role"] == "standard_output"
    assert mask_asset["mime"] == "image/png"
    assert mask_asset["sha256"]
    assert mask_asset["size_px"] == {"w": 8, "h": 6}
    assert mask_asset["coordinate_contract"]["space"] == "cv_output_px"
    assert mask_asset["coordinate_contract"]["origin"] == "top_left"
    contours_asset = next(
        entry for entry in output_assets if entry["kind"] == "contours_json"
    )
    assert contours_asset["artifact_ref"].endswith(
        "/extra/contours_json.json"
    )
    assert contours_asset["ref"].endswith("/extra/contours_json.json")
    assert (tmp_path / "demo_session" / "11_12_13_14_edges.json").exists() is False


def test_save_result_supports_maskless_runs_and_extra_outputs(
    tmp_path,
    monkeypatch,
):
    monkeypatch.setattr(
        "screen_selector.cv.result_store.store.get_cv_session_dir",
        lambda session_id: tmp_path / session_id,
    )

    roi = {
        "x": 1,
        "y": 2,
        "w": 3,
        "h": 4,
        "source_image_id": "canvas",
    }
    algo = {
        "type": "ocr",
        "mode_key": "Text / OCR",
        "lang": "eng",
    }
    source_image = np.zeros((4, 5, 3), dtype=np.uint8)
    source_image[:, :] = (220, 220, 220)

    saved = save_result(
        "ocr_session",
        roi,
        algo,
        None,
        None,
        {"ocr_text": "hello"},
        source_image=source_image,
        primary_output_kind="grayscale",
        extra_outputs=[
            {
                "kind": "debug_payload",
                "payload": {"tokens": ["hello"]},
                "role": "debug",
                "label": "OCR tokens",
            }
        ],
    )

    manifest_path = tmp_path / "ocr_session" / "manifests" / "result_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    run = manifest["cv_runs"][0]
    run_record = json.loads(saved.meta_path.read_text(encoding="utf-8"))

    assert saved.mask_path is None
    assert run_record["json_role"] == "cv_run_record"
    assert saved.grayscale_path is not None and saved.grayscale_path.exists()
    assert saved.cutout_path is not None and saved.cutout_path.exists()
    assert run["outputs"]["primary_output_kind"] == "grayscale"
    assert "standard" not in run["outputs"]
    assert "extra" not in run["outputs"]
    debug_asset = next(
        entry for entry in run["outputs"]["assets"] if entry["kind"] == "debug_payload"
    )
    assert debug_asset["artifact_ref"].endswith("/extra/debug_payload.json")
    assert debug_asset["role"] == "debug"
    assert debug_asset["mime"] == "application/json"
    assert debug_asset["sha256"]


def test_archive_cv_results_uses_preview_for_maskless_pipeline_runs(
    tmp_path,
    monkeypatch,
):
    from types import SimpleNamespace

    from screen_selector.cv.results import cv_saver

    monkeypatch.setattr(
        "screen_selector.cv.result_store.store.get_cv_session_dir",
        lambda session_id: tmp_path / session_id,
    )
    monkeypatch.setattr(
        cv_saver,
        "get_current_algo_mode_key",
        lambda _panel: "Pipeline",
    )

    panel = SimpleNamespace()
    panel._allow_legacy_cv_recipe_adapter = True
    panel.last_roi = np.zeros((6, 8, 3), dtype=np.uint8)
    panel.last_roi[:, :] = (20, 90, 150)
    panel.last_mask = None
    panel.last_contours = []
    panel.last_metrics = {"runtime": "linear_pipeline"}
    panel.last_roi_rect = SimpleNamespace(
        x=lambda: 0,
        y=lambda: 0,
        width=lambda: 8,
        height=lambda: 6,
    )
    panel.last_preview_qimg = QImage(8, 6, QImage.Format.Format_RGB888)
    panel.last_preview_qimg.fill(QColor(250, 10, 20))
    panel._pipeline_frame = SimpleNamespace(
        data={
            OUTPUT_SELECTION_METADATA_KEY: {
                "selected_output_modes": ["cutout"],
                "source": "test_pipeline",
            }
        }
    )
    panel.current_selection_context_token = lambda: SelectionContextToken(
        source_ref="image_only_session",
        frame_ref="frame:0",
    )
    panel.mw = SimpleNamespace(
        screenshot_manager=SimpleNamespace(
            session_data_path=str(tmp_path / "project_session")
        ),
        selection_manager=SimpleNamespace(
            selected_element_id=None,
            get_element_by_id=lambda _element_id: None,
        ),
    )
    _attach_cv_source_evidence(panel, source_ref="image_only_session")

    meta_path = cv_saver.archive_cv_results(panel, "image_only_session")

    assert meta_path
    project_artifact_root = tmp_path / "project_session" / "cv_artifacts"
    project_cutouts = list(project_artifact_root.rglob("cutout.png"))
    assert project_cutouts
    project_output_img = cv2.imread(str(project_cutouts[0]), cv2.IMREAD_UNCHANGED)
    assert project_output_img is not None
    assert tuple(int(v) for v in project_output_img[0, 0, :3]) == (20, 10, 250)

    run_record = json.loads(Path(meta_path).read_text(encoding="utf-8"))
    cutout_asset = next(
        item for item in run_record["artifacts"]["assets"] if item["kind"] == "cutout"
    )
    cutout_ref = cutout_asset["artifact_ref"]
    cutout_path = tmp_path / "image_only_session" / cutout_ref
    output_img = cv2.imread(str(cutout_path), cv2.IMREAD_UNCHANGED)
    assert output_img is not None
    assert tuple(int(v) for v in output_img[0, 0, :3]) == (20, 10, 250)
    assert tuple(int(v) for v in output_img[0, 0, :3]) != (20, 90, 150)


def test_export_legacy_archive_from_cv_run_uses_cv_artifacts_primary_output(
    tmp_path,
    monkeypatch,
):
    from types import SimpleNamespace

    from screen_selector.cv.results import cv_saver

    monkeypatch.setattr(
        "screen_selector.cv.result_store.store.get_cv_session_dir",
        lambda session_id: tmp_path / session_id,
    )

    artifact_dir = tmp_path / "canonical_artifacts"
    artifact_dir.mkdir()
    primary_path = artifact_dir / "primary.png"
    canonical_image = np.zeros((6, 8, 3), dtype=np.uint8)
    canonical_image[:, :] = (40, 170, 230)
    assert cv2.imwrite(str(primary_path), canonical_image)

    panel = SimpleNamespace()
    panel.last_roi = np.zeros((6, 8, 3), dtype=np.uint8)
    panel.last_roi[:, :] = (20, 90, 150)
    panel.last_preview_qimg = QImage(8, 6, QImage.Format.Format_RGB888)
    panel.last_preview_qimg.fill(QColor(250, 10, 20))
    panel.last_roi_rect = SimpleNamespace(
        x=lambda: 0,
        y=lambda: 0,
        width=lambda: 8,
        height=lambda: 6,
    )
    cv_metadata = {
        "mode": "Pipeline",
        "primary_output_kind": "cutout",
        "primary_output_path": str(primary_path),
        "assets": [
            {
                "kind": "cutout",
                "role": "preview_primary_output",
                "path": str(primary_path),
                "artifact_ref": "runs/demo/outputs/cutout.png",
            }
        ],
        "metrics": {"runtime": "linear_pipeline"},
    }

    meta_path = cv_saver.export_legacy_archive_from_cv_run(
        panel,
        "projected_session",
        cv_metadata,
    )

    assert meta_path
    run_record = json.loads(Path(meta_path).read_text(encoding="utf-8"))
    cutout_asset = next(
        item for item in run_record["artifacts"]["assets"] if item["kind"] == "cutout"
    )
    output_img = cv2.imread(
        str(tmp_path / "projected_session" / cutout_asset["artifact_ref"]),
        cv2.IMREAD_UNCHANGED,
    )
    assert output_img is not None
    assert tuple(int(v) for v in output_img[0, 0, :3]) == (40, 170, 230)
    assert tuple(int(v) for v in output_img[0, 0, :3]) != (20, 90, 150)
    assert tuple(int(v) for v in output_img[0, 0, :3]) != (20, 10, 250)


def test_archive_cv_results_projects_mask_run_from_structured_artifacts(
    tmp_path,
    monkeypatch,
):
    from types import SimpleNamespace

    from screen_selector.cv.results import cv_saver

    monkeypatch.setattr(
        "screen_selector.cv.result_store.store.get_cv_session_dir",
        lambda session_id: tmp_path / session_id,
    )
    monkeypatch.setattr(
        cv_saver,
        "get_current_algo_mode_key",
        lambda _panel: "Edges",
    )

    class _MethodParamsEditor:
        def set_mode(self, _mode):
            return None

        def get_params(self):
            return {
                "threshold1": 30,
                "threshold2": 90,
                "output_mode": ["binary", "cutout"],
            }

    panel = SimpleNamespace()
    panel._allow_legacy_cv_recipe_adapter = True
    panel.method_params_editor = _MethodParamsEditor()
    panel.last_roi = np.zeros((6, 8, 3), dtype=np.uint8)
    panel.last_roi[:, :] = (20, 90, 150)
    panel.last_mask = np.zeros((6, 8), dtype=np.uint8)
    panel.last_mask[1:5, 2:7] = 255
    panel.last_contours = [
        np.array([[[2, 1]], [[2, 4]], [[6, 4]], [[6, 1]]], dtype=np.int32)
    ]
    panel.last_metrics = {"contours_count": 1}
    panel.last_roi_rect = SimpleNamespace(
        x=lambda: 0,
        y=lambda: 0,
        width=lambda: 8,
        height=lambda: 6,
    )
    panel.current_selection_context_token = lambda: SelectionContextToken(
        source_ref="mask_projection_session",
        frame_ref="frame:0",
    )
    panel.mw = SimpleNamespace(
        screenshot_manager=SimpleNamespace(
            session_data_path=str(tmp_path / "project_session")
        ),
        selection_manager=SimpleNamespace(
            selected_element_id=None,
            get_element_by_id=lambda _element_id: None,
        ),
    )
    _attach_cv_source_evidence(panel, source_ref="mask_projection_session")

    meta_path = cv_saver.archive_cv_results(panel, "mask_projection_session")

    assert meta_path
    project_artifact_root = tmp_path / "project_session" / "cv_artifacts"
    assert list(project_artifact_root.rglob("mask.png"))
    assert list((project_artifact_root / "image_objects").glob("*.png"))
    canonical_contours = list(project_artifact_root.rglob("contours_json.json"))
    assert canonical_contours
    canonical_contours_payload = json.loads(
        canonical_contours[0].read_text(encoding="utf-8")
    )
    assert canonical_contours_payload["json_role"] == "cv_contours_json"
    assert canonical_contours_payload["contours"][0][0] == [2, 1]
    assert canonical_contours_payload["canonical_contours"][0][0] == [4.0, 2.0]
    assert (
        canonical_contours_payload["coordinate_contract"]["source_window_px"]
        == {"x": 2, "y": 1, "w": 8, "h": 6}
    )

    run_record = json.loads(Path(meta_path).read_text(encoding="utf-8"))
    asset_kinds = {item["kind"] for item in run_record["artifacts"]["assets"]}
    assert "mask" in asset_kinds
    assert "contours_json" in asset_kinds
    mask_asset = next(
        item for item in run_record["artifacts"]["assets"] if item["kind"] == "mask"
    )
    legacy_mask = cv2.imread(
        str(tmp_path / "mask_projection_session" / mask_asset["artifact_ref"]),
        cv2.IMREAD_UNCHANGED,
    )
    assert legacy_mask is not None
    assert legacy_mask.shape[:2] == (4, 5)
    contours_asset = next(
        item
        for item in run_record["artifacts"]["assets"]
        if item["kind"] == "contours_json"
    )
    legacy_contours_payload = json.loads(
        (tmp_path / "mask_projection_session" / contours_asset["artifact_ref"]).read_text(
            encoding="utf-8"
        )
    )
    assert legacy_contours_payload["contours"][0][0] == [2, 1]


def test_export_legacy_archive_from_cv_run_writes_partial_report_without_output(
    tmp_path,
    monkeypatch,
):
    from types import SimpleNamespace

    from screen_selector.cv.results import cv_saver

    monkeypatch.setattr(
        "screen_selector.cv.result_store.store.get_cv_session_dir",
        lambda session_id: tmp_path / session_id,
    )

    panel = SimpleNamespace(
        last_roi=np.zeros((6, 8, 3), dtype=np.uint8),
        last_roi_rect=SimpleNamespace(
            x=lambda: 0,
            y=lambda: 0,
            width=lambda: 8,
            height=lambda: 6,
        ),
    )
    cv_metadata = {
        "mode": "Pipeline",
        "primary_output_kind": "cutout",
        "primary_output_path": str(tmp_path / "missing.png"),
        "assets": [
            {
                "kind": "cutout",
                "path": str(tmp_path / "missing.png"),
                "artifact_ref": "runs/demo/outputs/cutout.png",
            }
        ],
    }

    meta_path = cv_saver.export_legacy_archive_from_cv_run(
        panel,
        "missing_projection_session",
        cv_metadata,
    )

    assert meta_path
    run_record = json.loads(Path(meta_path).read_text(encoding="utf-8"))
    asset_kinds = {item["kind"] for item in run_record["artifacts"]["assets"]}
    assert "legacy_export_report" in asset_kinds
    assert "cutout" not in asset_kinds
    assert "mask" not in asset_kinds

    report_asset = next(
        item
        for item in run_record["artifacts"]["assets"]
        if item["kind"] == "legacy_export_report"
    )
    report_payload = json.loads(
        (tmp_path / "missing_projection_session" / report_asset["artifact_ref"]).read_text(
            encoding="utf-8"
        )
    )
    assert report_payload["json_role"] == "cv_legacy_export_report"
    assert report_payload["report"]["status"] == "partial"
    messages = {
        item["message"]
        for item in report_payload["report"]["warnings"]
        if isinstance(item, dict)
    }
    assert "missing_image_artifact" in messages
    assert "missing_projected_output_image" in messages
    assert panel.last_legacy_archive_export_report["legacy_meta_path"] == meta_path


def test_save_result_spills_large_structured_cv_payloads_and_keeps_small_inline(
    tmp_path,
    monkeypatch,
):
    monkeypatch.setattr(
        "screen_selector.cv.result_store.store.get_cv_session_dir",
        lambda session_id: tmp_path / session_id,
    )

    roi = {"x": 1, "y": 2, "w": 3, "h": 4, "source_image_id": "canvas"}
    algo = {
        "type": "pipeline",
        "mode_key": "Pipeline",
        "cv_mode": "general",
        "linear_pipeline": {
            "version": 2,
            "steps": [{"id": "step-1", "type": "text_ocr", "params": {"language": "eng"}}],
        },
        "advanced_method_flow": {
            "version": 1,
            "nodes": [
                {
                    "id": "node-1",
                    "node_type": "text_ocr",
                    "title": "OCR",
                    "params": {"prompt": "x" * 260},
                }
            ],
            "edges": [],
        },
        "runtime": "advanced_method_flow",
    }

    saved = save_result(
        "structured_session",
        roi,
        algo,
        None,
        None,
        {
            "ocr_text": "hello " + ("world " * 60),
            "text": "stale metrics text",
            "detections": [{"id": "stale"}],
            "pipeline_steps": [{"id": "step-1", "type": "text_ocr"}],
        },
        structured_context={
            "runtime_trace": [{"id": "node-1", "type": "text_ocr"}],
            "method_flow_edge_payloads": [{"id": "edge-1", "summary": "ok"}],
        },
        result_payloads={
            "text": "canonical text",
            "detections": [{"id": "current"}],
            "elements": [],
            "data": {"source": "CVFrame.data"},
            "artifacts": {"result_ref": "artifact:current"},
            "issues": [{"code": "notice", "message": "kept"}],
        },
    )

    manifest = json.loads(saved.manifest_path.read_text(encoding="utf-8"))
    run = manifest["cv_runs"][0]
    structured = run["metadata"]["structured_results"]
    by_kind = {entry["kind"]: entry for entry in structured}

    assert by_kind["runtime_trace"]["storage"] == "inline"
    assert by_kind["runtime_trace"]["value"] == [{"id": "node-1", "type": "text_ocr"}]
    assert by_kind["method_catalog_snapshot"]["storage"] == "artifact"
    assert by_kind["advanced_method_flow_spec"]["storage"] == "artifact"
    assert by_kind["returned_data"]["storage"] == "artifact"

    catalog_path = (
        tmp_path
        / "structured_session"
        / by_kind["method_catalog_snapshot"]["ref"]
    )
    catalog_payload = json.loads(catalog_path.read_text(encoding="utf-8"))[
        "payload"
    ]
    assert catalog_payload["cv_mode"] == "general"
    assert catalog_payload["mode_source"] == "algorithm_payload"
    catalog_steps = {item["step_type"] for item in catalog_payload["methods"]}
    assert "canny" in catalog_steps
    assert "threshold_mask" in catalog_steps
    assert "emit_result" not in catalog_steps
    assert "gui_circular_progress" not in catalog_steps

    returned_path = tmp_path / "structured_session" / by_kind["returned_data"]["ref"]
    returned_payload = json.loads(returned_path.read_text(encoding="utf-8"))
    assert returned_payload["json_role"] == "cv_structured_result"
    assert returned_payload["kind"] == "returned_data"
    assert returned_payload["payload"]["ocr_text"].startswith("hello")
    assert returned_payload["payload"]["text"] == "canonical text"
    assert returned_payload["payload"]["detections"] == [{"id": "current"}]
    assert returned_payload["payload"]["elements"] == []
    assert returned_payload["payload"]["data"] == {
        "source": "CVFrame.data"
    }
    assert returned_payload["payload"]["artifacts"] == {
        "result_ref": "artifact:current"
    }
    assert returned_payload["payload"]["issues"] == [
        {"code": "notice", "message": "kept"}
    ]
    assert returned_payload["payload"]["canonical_payload_keys"] == [
        "artifacts",
        "data",
        "detections",
        "elements",
        "issues",
        "text",
    ]

    assert "extra" not in run["outputs"]
    assert any(
        entry["kind"] == "advanced_method_flow_spec"
        and entry["role"] == "structured_result"
        for entry in run["outputs"]["assets"]
    )


def test_save_result_cannot_publish_without_canonical_result_payloads(
    tmp_path,
    monkeypatch,
):
    def _fail_structured_writer(*args, **kwargs):
        raise OSError("structured writer failed")

    monkeypatch.setattr(
        "screen_selector.cv.result_store.store."
        "CvResultPackageWriter.write_structured_results",
        _fail_structured_writer,
    )

    with pytest.raises(OSError, match="structured writer failed"):
        save_result(
            "structured_failure",
            {"x": 0, "y": 0, "w": 2, "h": 2},
            {"type": "pipeline", "mode_key": "Pipeline"},
            np.ones((2, 2), dtype=np.uint8),
            None,
            {},
            result_payloads={"detections": [{"id": "det-1"}]},
            session_dir=tmp_path,
        )

    assert not (tmp_path / "manifests" / "result_manifest.json").exists()
    assert not list((tmp_path / "selections").iterdir())
