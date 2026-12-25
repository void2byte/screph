from __future__ import annotations

import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from automation_runtime import ProjectCVError, evaluate_project_cv
from schemas.project_validation import validate_canonical_project_schema


def _project(tmp_path, *, full_image=True, source_size=True, binding=True):
    configured = {
        "format": "screph.cv-compute-binding.v1", "mode": "Text Anchor Region",
        "ui_mode": "single_method", "cv_mode": "general",
        "params": {"left_anchor": "Start", "right_anchor": "End",
                   "read_region_text": False, "min_confidence": 40},
        "pipeline": {}, "graph": {}, "full_image": full_image,
        "source_ref": "source.png", "source_sha256": "a" * 64,
        "presentation_id": "", "presentation_recipe_hash": "",
    }
    source = {"revision": "a" * 64}
    if source_size:
        source["size_px"] = {"w": 100, "h": 80}
    element = {
        "id": "area-1", "uuid_val": "stable-area-uuid", "name": "Area",
        "bounding_box": {"x1": 10, "y1": 10, "width": 30, "height": 20},
        "geometry": {"schema_version": "screph.geometry.v1", "type": "rect",
                     "space": "screenshot_raw_px", "units": "px", "origin": "top_left",
                     "bbox": {"x": 10, "y": 10, "w": 30, "h": 20},
                     "closed": True, "geometry_revision": 0, "source": source},
        "image_series": [],
    }
    if binding:
        element["properties"] = {"cv_compute_binding": configured}
    payload = {
        "$schema": "https://screph.local/schemas/screph-project-0.3.0.schema.json",
        "json_role": "canonical_project", "schema_version": "0.3.0",
        "project_info": {"project_id": str(uuid.uuid4()), "name": "Runtime CV",
                         "version": "3.0.0", "annotation_timestamp": "2026-09-29T00:00:00"},
        "artifact_root": "runtime_cv_artifacts",
        "coordinate_contract": {"space": "screenshot_raw_px", "units": "px",
                                "origin": "top_left", "raw_size_px": {"w": 100, "h": 80},
                                "source_image_sha256": "a" * 64},
        "canvas_object_state": {"hidden_ids": {"element": [], "feature": [], "edge": []},
                                "locked_objects": []},
        "canvas_layer_state": {"layers": [
            {"id": key, "visible": True, "opacity": 1.0}
            for key in ("base", "cv", "annotations", "features", "agent", "measurements")
        ]},
        "gui_elements": [element], "image_features": [], "edges": [],
    }
    assert not validate_canonical_project_schema(payload)
    path = tmp_path / "project.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _fake_ocr(image, _params, *, panel=None):
    height, width = image.shape[:2]
    words = [
        {"text": "Start", "box": (max(1, width // 10), 5, 10, 10), "conf": 99},
        {"text": "End", "box": (width - 20, 5, 10, 10), "conf": 98},
    ]
    return None, None, {"ocr_data": words}, None


@pytest.mark.parametrize("application_kind", ["none", "core", "gui"])
def test_public_ocr_repeats_without_requiring_a_gui_application(tmp_path, application_kind):
    path = _project(tmp_path)
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["gui_elements"][0]["properties"]["cv_compute_binding"].update(
        mode="Text / OCR", params={"backend": "tesseract", "scale": 1, "preprocess": "none", "language": "eng"})
    path.write_text(json.dumps(payload), encoding="utf-8")
    script = r'''
import json, sys
import numpy as np
from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QGuiApplication
from automation_runtime import evaluate_project_cv
from screen_selector.cv.methods.text_ocr import runner
from screen_selector.cv.methods.text_ocr.gui import TextOCRParams
from screen_selector.cv.methods.text_ocr.settings_access import TextOCRSettings
from vision import text_recognition

kind = sys.argv[2]
application = (QGuiApplication([]) if kind == "gui" else
               QCoreApplication([]) if kind == "core" else None)
class Recognizer:
    engine_version = "fixture"
    def __init__(self, _path): pass
    def is_available(self): return True
    def get_data(self, _image, **kwargs):
        return {"text": ["Itamo"], "conf": [99], "left": [10], "top": [20],
                "width": [20], "height": [10], "block_num": [1],
                "page_num": [1], "par_num": [1], "line_num": [1], "word_num": [1]}
text_recognition.TextRecognizer = Recognizer
runner.text_ocr_settings_for_panel = lambda _panel: TextOCRSettings(tesseract_path="fixture")
frame = np.zeros((80, 100, 3), dtype=np.uint8)
mask, contours, metrics, preview = runner.run_text_ocr(
    frame, TextOCRParams(backend="tesseract", scale=1, preprocess="none", language="eng"))
assert metrics["ocr_data"] == [{"text": "Itamo", "box": [10, 20, 20, 10], "conf": 99.0,
                               "page_num": 1, "block_num": 1, "par_num": 1, "line_num": 1, "word_num": 1}]
assert mask[20:31, 10:31].all() and len(contours) == 1 and not preview.isNull()
results = []
for _ in range(4):
    observation = evaluate_project_cv(sys.argv[1], "area-1", frame)
    assert observation.status == "ok" and observation.text == "Itamo"
    assert observation.metrics["words_count"] == 1 and observation.metrics["avg_conf"] == 99.0
    assert observation.source_regions
    line = next(row for row in observation.source_regions if row["origin"] == "ocr_line")
    assert line["text"] == "Itamo" and line["bbox_xyxy"] == [10, 20, 30, 30]
    assert line["confidence"] == 99.0 and line["score"] == 0.99
    results.append((observation.text, observation.source_regions))
assert all(result == results[0] for result in results)
assert QCoreApplication.instance() is application
print(json.dumps({"completed": len(results), "application_kind": kind}))
'''
    completed = subprocess.run(
        [sys.executable, "-X", "faulthandler", "-c", script, str(path), application_kind],
        cwd=Path(__file__).resolve().parents[1],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "SCREPH_CONFIG_DIR": str(tmp_path / "config")},
        capture_output=True, text=True, timeout=60, check=False,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert json.loads(completed.stdout) == {"completed": 4, "application_kind": application_kind}


def test_public_runtime_runs_saved_anchor_binding_on_larger_frame(tmp_path, monkeypatch):
    monkeypatch.setattr("screen_selector.cv.methods.text_anchor_region.method.run_text_ocr", _fake_ocr)
    path = _project(tmp_path)
    frame = np.zeros((160, 200, 3), dtype=np.uint8)
    observation = evaluate_project_cv(path, "stable-area-uuid", frame)
    assert observation.status == "ok"
    assert observation.subject_id == "area-1"
    assert observation.subject_uuid == "stable-area-uuid"
    assert observation.frame_size_px == (200, 160)
    assert observation.input_roi_xyxy == (0, 0, 200, 160)
    assert observation.target_bbox_xyxy == (20, 0, 190, 160)
    assert observation.detections[0]["bbox"] == [20, 0, 190, 160]
    assert observation.to_dict()["project_sha256"] == observation.project_sha256
    image_path = tmp_path / "new-frame.png"
    Image.fromarray(frame[:, :, ::-1]).save(image_path)
    from_file = evaluate_project_cv(path, "area-1", image_path)
    assert from_file.target_bbox_xyxy == observation.target_bbox_xyxy
    assert from_file.frame_sha256 == observation.frame_sha256


def test_projected_roi_uses_saved_source_size_and_maps_target_to_new_frame(tmp_path, monkeypatch):
    monkeypatch.setattr("screen_selector.cv.methods.text_anchor_region.method.run_text_ocr", _fake_ocr)
    path = _project(tmp_path, full_image=False)
    observation = evaluate_project_cv(path, "area-1", np.zeros((160, 200), dtype=np.uint8))
    assert observation.input_roi_xyxy == (20, 20, 80, 60)
    assert observation.target_bbox_xyxy == (26, 20, 70, 60)
    assert observation.coordinate_mapping == "identity"
    assert observation.source_regions[0]["bbox_xyxy"] == [26, 20, 70, 60]
    assert observation.input_scope == "projected_authoring_roi"


def test_runtime_requires_persisted_binding_and_explicit_roi_scale(tmp_path):
    image = np.zeros((160, 200), dtype=np.uint8)
    with pytest.raises(ProjectCVError, match="subject_has_no_saved_cv_binding"):
        evaluate_project_cv(_project(tmp_path, binding=False), "area-1", image)
    with pytest.raises(ProjectCVError, match="subject_roi_requires_raw_pixel_source_size"):
        evaluate_project_cv(_project(tmp_path, full_image=False, source_size=False), "area-1", image)


def test_runtime_rejects_unbounded_or_non_uint8_frame_before_execution(tmp_path):
    path = _project(tmp_path)
    with pytest.raises(ProjectCVError, match="frame_requires_bgr_or_gray_uint8"):
        evaluate_project_cv(path, "area-1", np.zeros((80, 100), dtype=np.float32))
    with pytest.raises(ProjectCVError, match="frame_requires_bgr_or_gray_uint8"):
        evaluate_project_cv(path, "area-1", np.zeros((4097, 4097), dtype=np.uint8))


@pytest.mark.parametrize("runtime", ["pipeline_linear", "pipeline_graph"])
def test_saved_pipeline_binding_uses_owner_runtime(tmp_path, monkeypatch, runtime):
    from screen_selector.cv.pipeline.models import PipelineSpec, new_step, serialize_pipeline_spec
    from screen_selector.cv.pipeline.method_graph_ui.adapters import pipeline_spec_to_graph_spec
    from screen_selector.cv.pipeline.method_graph_ui.models import serialize_graph_spec

    monkeypatch.setattr("screen_selector.cv.methods.text_anchor_region.method.run_text_ocr", _fake_ocr)
    path = _project(tmp_path)
    payload = json.loads(path.read_text(encoding="utf-8"))
    binding = payload["gui_elements"][0]["properties"]["cv_compute_binding"]
    spec = PipelineSpec(steps=[new_step("text_anchor_region", binding["params"])])
    binding.update(mode="Pipeline", ui_mode=runtime,
                   pipeline=serialize_pipeline_spec(spec),
                   graph=(serialize_graph_spec(pipeline_spec_to_graph_spec(spec))
                          if runtime == "pipeline_graph" else {}))
    path.write_text(json.dumps(payload), encoding="utf-8")
    observation = evaluate_project_cv(path, "area-1", np.zeros((160, 200, 3), dtype=np.uint8))
    assert observation.status == "ok"
    assert observation.detections
    assert observation.coordinate_mapping == "identity"
    assert observation.target_bbox_xyxy == (20, 0, 190, 160)
    assert any(row["origin"] == "detection" for row in observation.source_regions)


def test_identity_edge_pipeline_exposes_source_frame_mask_extent(tmp_path):
    from screen_selector.cv.pipeline.models import PipelineSpec, new_step, serialize_pipeline_spec

    path = _project(tmp_path)
    payload = json.loads(path.read_text(encoding="utf-8"))
    binding = payload["gui_elements"][0]["properties"]["cv_compute_binding"]
    binding.update(mode="Pipeline", ui_mode="pipeline_linear",
                   pipeline=serialize_pipeline_spec(PipelineSpec(steps=[new_step(
                       "canny", {"threshold1": 20, "threshold2": 60, "blur": 3})])))
    path.write_text(json.dumps(payload), encoding="utf-8")
    frame = np.zeros((160, 200, 3), dtype=np.uint8)
    frame[35:105, 40:150] = 255
    observation = evaluate_project_cv(path, "area-1", frame)
    assert observation.status == "ok"
    assert observation.coordinate_mapping == "identity"
    assert any(row["origin"] == "mask_extent" for row in observation.source_regions)


@pytest.mark.parametrize("method", ["Line-Rect-Layout", "UI-Layout-Local"])
@pytest.mark.parametrize("runtime", ["single_method", "pipeline_linear", "pipeline_graph"])
def test_saved_layout_detects_moved_blocks_at_different_image_sizes(tmp_path, method, runtime):
    import cv2

    path = _project(tmp_path)
    payload = json.loads(path.read_text(encoding="utf-8"))
    binding = payload["gui_elements"][0]["properties"]["cv_compute_binding"]
    binding.update(mode=method, params={"include_ocr_data": False})
    if runtime != "single_method":
        from screen_selector.cv.pipeline.models import PipelineSpec, new_step, serialize_pipeline_spec
        from screen_selector.cv.pipeline.method_graph_ui.adapters import pipeline_spec_to_graph_spec
        from screen_selector.cv.pipeline.method_graph_ui.models import serialize_graph_spec

        step = "line_rect_layout" if method == "Line-Rect-Layout" else "ui_layout_parser_local"
        spec = PipelineSpec(steps=[new_step(step, binding["params"])])
        binding.update(mode="Pipeline", ui_mode=runtime,
                       pipeline=serialize_pipeline_spec(spec),
                       graph=(serialize_graph_spec(pipeline_spec_to_graph_spec(spec))
                              if runtime == "pipeline_graph" else {}))
    path.write_text(json.dumps(payload), encoding="utf-8")
    observations = []
    scenes = [
        ((220, 300), (20, 20, 130, 44), (150, 90, 210, 150), 240),
        ((340, 480), (90, 55, 220, 85), (320, 190, 390, 260), 270),
    ]
    for (height, width), input_box, square, divider in scenes:
        frame = np.full((height, width, 3), 255, dtype=np.uint8)
        for x1, y1, x2, y2 in (input_box, square):
            cv2.rectangle(frame, (x1, y1), (x2 - 1, y2 - 1), (0, 0, 0), 2)
        cv2.line(frame, (divider, 10), (divider, height - 15), (0, 0, 0), 2)
        observation = evaluate_project_cv(path, "area-1", frame)
        observations.append(observation)
        assert observation.status == "ok"
        assert observation.coordinate_mapping == "identity"
        assert observation.input_scope == "full_frame"
        candidates = [row for row in observation.source_regions if row["origin"] == "element"]
        assert candidates
        for role, expected in (("input_box", input_box), ("rect_region", square)):
            matches = [row for row in candidates if row.get("role") == role]
            # Edge-based boxes may include one outer border pixel.
            assert any(all(abs(a - b) <= 3 for a, b in zip(row["bbox_xyxy"], expected))
                       for row in matches)
        assert any(row.get("role") == "separator"
                   and abs(row["bbox_xyxy"][0] - divider) <= 3
                   and row.get("orientation") == "vertical" for row in candidates)
        for row in candidates:
            assert row["id"] and row["label"] == row["role"]
            assert 0 <= row["score"] <= 1
            assert row["source"]
            assert row["coordinate_space"] == "screenshot_raw_px"
            assert row["provenance"] == {
                "runtime_frame_sha256": observation.frame_sha256,
                "project_id": observation.project_id, "subject_id": observation.subject_id,
                "input_roi_xyxy": [0, 0, width, height],
            }
    assert observations[0].binding_sha256 == observations[1].binding_sha256
    assert observations[0].project_sha256 == observations[1].project_sha256
    assert observations[0].frame_sha256 != observations[1].frame_sha256


def _identity_result():
    from screen_selector.cv.methods.core.types import CVFrame

    frame = CVFrame.from_roi_image(np.zeros((40, 60), dtype=np.uint8), source_identity={
        "runtime_frame_sha256": "frame-digest", "project_id": "project", "subject_id": "subject",
    })
    frame.elements = [{"bbox": [1.2, 2.5, 30.1, 35.1], "bbox_format": "xyxy",
                       "id": "stable-1", "name": "Block", "label": "rect_region",
                       "role": "rect_region", "source": "line_rect_layout", "score": 0.75}]
    return frame


def _regions(frame):
    from automation_runtime.project_cv import _source_regions

    return _source_regions(frame, (20, 10, 80, 50), "frame-digest", "project", "subject")


def test_element_projection_preserves_owner_index_metadata_and_offsets():
    frame = _identity_result()
    frame.elements.insert(0, {"bbox": [0, 0, 2, 2], "bbox_format": "xywh"})
    frame.elements.append({"bbox": [-1, 0, 2, 2], "role": "invalid"})
    rows, mapping = _regions(frame)
    assert mapping == "identity"
    assert len(rows) == 1
    assert rows[0]["bbox_xyxy"] == [21, 12, 51, 46]
    assert rows[0]["element_index"] == 1
    assert {key: rows[0][key] for key in ("id", "name", "label", "role", "source", "score")} == {
        key: frame.elements[1][key] for key in ("id", "name", "label", "role", "source", "score")}


@pytest.mark.parametrize("fault", ["missing", "missing_matrix", "malformed", "transformed", "stale", "shape"])
def test_source_regions_fail_closed_for_unproven_coordinate_lineage(fault):
    frame = _identity_result()
    frame.metrics["ocr_line_data"] = [{"text": "Itamo", "box": [1, 2, 20, 10], "conf": 90,
        "page_num": 1, "block_num": 1, "par_num": 1, "line_num": 1}]
    if fault == "missing":
        frame.data.pop("spatial")
    elif fault == "missing_matrix":
        frame.data["spatial"].pop("current_to_base")
    elif fault == "malformed":
        frame.data["spatial"]["base_to_current"] = [[1, 0]]
    elif fault == "transformed":
        frame.data["spatial"]["base_to_current"][0][2] = 1
    elif fault == "stale":
        frame.data["source_identity"]["runtime_frame_sha256"] = "old-frame"
    else:
        frame.data["spatial"]["current_shape"] = [80, 120]
    rows, mapping = _regions(frame)
    assert not rows
    assert mapping.startswith("unavailable")


def test_source_regions_reject_unknown_item_space_and_bound_candidate_payload():
    from automation_runtime.project_cv import MAX_REGION_CANDIDATES

    frame = _identity_result()
    frame.elements[0]["coordinate_space"] = "screen_px"
    assert not _regions(frame)[0]
    frame.elements[0].pop("coordinate_space")
    frame.elements[0]["id"] = "x" * 161
    assert not _regions(frame)[0]
    frame.elements[0]["id"] = "stable-1"
    frame.elements = [dict(frame.elements[0], id=str(index))
                      for index in range(MAX_REGION_CANDIDATES + 1)]
    rows, _ = _regions(frame)
    assert len(rows) == MAX_REGION_CANDIDATES
    assert rows[-1]["element_index"] == MAX_REGION_CANDIDATES - 1


def test_dense_mask_extent_avoids_per_pixel_coordinate_arrays(monkeypatch):
    frame = _identity_result()
    frame.elements = []
    frame.mask = np.full((40, 60), 255, dtype=np.uint8)
    original = np.nonzero

    def bounded_nonzero(value):
        assert value.ndim == 1, "Mask projection allocated per-pixel coordinate arrays"
        return original(value)

    monkeypatch.setattr(np, "nonzero", bounded_nonzero)
    rows, mapping = _regions(frame)
    assert mapping == "identity"
    assert rows[0]["origin"] == "mask_extent"
    assert rows[0]["bbox_xyxy"] == [20, 10, 80, 50]


def test_runtime_checks_requested_project_links_before_resolution(tmp_path, monkeypatch):
    path = _project(tmp_path)
    linked_path = path.parent / "linked-project.json"
    original = Path.is_symlink
    monkeypatch.setattr(Path, "is_symlink", lambda self: self == linked_path or original(self))
    with pytest.raises(ValueError, match="Project path traverses a link"):
        evaluate_project_cv(linked_path, "area-1", np.zeros((80, 100), dtype=np.uint8))


def test_prepared_project_reads_canonical_once_and_uses_each_new_frame_from_ram(tmp_path, monkeypatch):
    from automation_runtime import project_cv as owner
    monkeypatch.setattr("screen_selector.cv.methods.text_anchor_region.method.run_text_ocr", _fake_ocr)
    path = _project(tmp_path)
    prepared = owner.prepare_project_cv(path, ("area-1",))
    original = Path.read_bytes
    monkeypatch.setattr(Path, "read_bytes", lambda self:
                        pytest.fail("Prepared project reread canonical content") if self == path else original(self))
    first = prepared.evaluate("area-1", np.zeros((80, 100, 3), dtype=np.uint8))
    second = prepared.evaluate("area-1", np.ones((80, 100, 3), dtype=np.uint8))
    assert first.project_sha256 == second.project_sha256 == prepared.project_sha256
    assert first.frame_sha256 != second.frame_sha256
    with pytest.raises(owner.ProjectCVError, match="subject_not_prepared"):
        prepared.evaluate("another", np.zeros((80, 100, 3), dtype=np.uint8))


def test_prepared_project_rejects_revision_before_execution_and_changes_during_execution(tmp_path, monkeypatch):
    from automation_runtime import project_cv as owner
    path = _project(tmp_path)
    prepared = owner.prepare_project_cv(path)
    def changed(image, params, **kwargs):
        path.write_bytes(path.read_bytes() + b" ")
        return _fake_ocr(image, params, **kwargs)
    monkeypatch.setattr("screen_selector.cv.methods.text_anchor_region.method.run_text_ocr", changed)
    with pytest.raises(owner.ProjectCVError, match="prepared_project_revision_changed"):
        prepared.evaluate("area-1", np.zeros((80, 100, 3), dtype=np.uint8))
    monkeypatch.setattr("screen_selector.cv.processing.algorithms_runner.run_explicit_mode_frame",
                        lambda **kwargs: pytest.fail("Changed prepared revision executed"))
    with pytest.raises(owner.ProjectCVError, match="prepared_project_revision_changed"):
        prepared.evaluate("area-1", np.zeros((80, 100, 3), dtype=np.uint8))


def test_prepared_revision_change_does_not_replace_primary_cancellation(tmp_path, monkeypatch):
    from automation_runtime import project_cv as owner
    from runtime.qt_jobs import JobCancelled
    path = _project(tmp_path)
    prepared = owner.prepare_project_cv(path)
    original = JobCancelled("caller cancelled")
    def cancelled(**kwargs):
        path.write_bytes(path.read_bytes() + b" ")
        raise original
    monkeypatch.setattr("screen_selector.cv.processing.algorithms_runner.run_explicit_mode_frame", cancelled)
    with pytest.raises(JobCancelled) as outcome:
        prepared.evaluate("area-1", np.zeros((80, 100, 3), dtype=np.uint8))
    assert outcome.value is original


def test_prepared_reference_uses_frozen_pixels_after_external_asset_changes(tmp_path, monkeypatch):
    import hashlib
    import io
    from automation_runtime.project_cv import prepare_project_cv
    from project_core.storage import ArtifactStore
    from screen_selector.cv.methods.core.types import CVFrame
    from screen_selector.cv.reference_assets import PREFIX, PIXELS_KEY, artifact_ref
    path = _project(tmp_path)
    buffer = io.BytesIO()
    Image.new("RGB", (10, 10), (20, 30, 40)).save(buffer, format="PNG")
    raw = buffer.getvalue()
    uri = PREFIX + hashlib.sha256(raw).hexdigest()
    root = tmp_path / "runtime_cv_artifacts"
    root.mkdir()
    ArtifactStore(root).write_bytes(artifact_ref(uri), raw)
    project = json.loads(path.read_bytes())
    binding = project["gui_elements"][0]["properties"]["cv_compute_binding"]
    binding.update(mode="Template-Match", params={"template_path":uri})
    path.write_text(json.dumps(project), encoding="utf-8")
    prepared = prepare_project_cv(path)
    (root / artifact_ref(uri)).write_bytes(b"external asset changed")
    def run(**kwargs):
        pixels = kwargs["params"][PIXELS_KEY][uri]
        assert pixels[0, 0].tolist() == [40, 30, 20]
        return CVFrame.from_roi_image(kwargs["roi_img"])
    monkeypatch.setattr("screen_selector.cv.processing.algorithms_runner.run_explicit_mode_frame", run)
    prepared.evaluate("area-1", np.zeros((80, 100, 3), dtype=np.uint8))


def test_ocr_source_regions_keep_exact_text_confidence_native_ids_and_roi_offset():
    frame = _identity_result()
    word = {"text": "Itamo", "box": [3, 4, 20, 10], "conf": 86.5,
            "page_num": 1, "block_num": 2, "par_num": 3, "line_num": 4, "word_num": 5}
    frame.metrics.update(ocr_data=[word], ocr_line_data=[word])
    rows, mapping = _regions(frame)
    assert mapping == "identity"
    for origin in ("ocr_word", "ocr_line"):
        region = next(row for row in rows if row["origin"] == origin)
        assert region["text"] == "Itamo" and region["bbox_xyxy"] == [23, 14, 43, 24]
        assert region["confidence"] == 86.5 and region["score"] == 0.865
        assert region["page_num"] == 1 and region["line_num"] == 4
        assert region["provenance"]["runtime_frame_sha256"] == "frame-digest"
        assert region["provenance"]["input_roi_xyxy"] == [20, 10, 80, 50]


@pytest.mark.parametrize("fault", ["nan", "negative", "outside", "huge_integer", "zero_width",
    "bad_confidence", "nonfinite_confidence", "long_text", "missing_group", "invented_group"])
def test_ocr_line_projection_rejects_invalid_or_truncated_target_metadata(fault):
    frame = _identity_result()
    line = {"text": "Itamo", "box": [3, 4, 20, 10], "conf": 90,
            "page_num": 1, "block_num": 2, "par_num": 3, "line_num": 4}
    if fault == "nan": line["box"][0] = float("nan")
    elif fault == "negative": line["box"][0] = -1
    elif fault == "outside": line["box"][2] = 100
    elif fault == "huge_integer": line["box"][0] = 10**1000
    elif fault == "zero_width": line["box"][2] = 0
    elif fault == "bad_confidence": line["conf"] = 101
    elif fault == "nonfinite_confidence": line["conf"] = float("inf")
    elif fault == "long_text": line["text"] = "Itamo" + "x" * 4096
    elif fault == "missing_group": line.pop("line_num")
    else: line["line_num"] = 0
    frame.metrics["ocr_line_data"] = [line]
    assert not any(row["origin"] == "ocr_line" for row in _regions(frame)[0])


def test_ocr_projection_bounds_each_record_collection_and_total_regions():
    from automation_runtime.project_cv import MAX_REGION_CANDIDATES, MAX_SOURCE_REGIONS
    frame = _identity_result()
    line = {"text": "Itamo", "box": [3, 4, 20, 10], "conf": 90,
            "page_num": 1, "block_num": 2, "par_num": 3, "line_num": 4}
    frame.metrics.update(ocr_line_data=[line] * (MAX_REGION_CANDIDATES + 1),
                         ocr_data=[line] * (MAX_REGION_CANDIDATES + 1))
    rows, _ = _regions(frame)
    assert len(rows) == MAX_SOURCE_REGIONS
    assert sum(row["origin"] == "ocr_line" for row in rows) == MAX_REGION_CANDIDATES
    assert all(row["text"] == "Itamo" for row in rows if row["origin"].startswith("ocr_"))
