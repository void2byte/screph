"""A small canonical saved recipe and an independent expected pixel image."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np

SUBJECT_ID = "dds-rectangle"
SUBJECT_UUID = "dds-qualification-rectangle"
PROJECT_ID = "dd2dd2dd-2432-4242-8232-123456789abc"


def authored_pixels() -> np.ndarray:
    """Saved authoring source is blank, deliberately unlike every ROS frame."""
    image = np.empty((24, 32, 3), dtype=np.uint8)
    image[:] = (17, 43, 91)
    return image


def expected_pixels(encoding: str) -> np.ndarray:
    """Expected owned BGR/mono pixels, independently of the ROS peer encoder."""
    if encoding == "mono8":
        image = np.full((24, 32), 17, dtype=np.uint8)
    else:
        image = np.empty((24, 32, 3), dtype=np.uint8)
        image[:] = (17, 43, 91)
    image[6:18, 8:24] = 255
    return image


def read_authored_pixels(project: Path) -> np.ndarray:
    """Read the actual saved PNG for the negative-control CV execution."""
    import cv2

    pixels = cv2.imdecode(np.frombuffer(project.with_name("source.png").read_bytes(), dtype=np.uint8),
                          cv2.IMREAD_COLOR)
    if pixels is None or not np.array_equal(pixels, authored_pixels()):
        raise RuntimeError("qualification_saved_source_mismatch")
    return pixels


def create_saved_project(directory: Path) -> Path:
    """Create an exact schema-validated fixture, using the CV recipe serializer."""
    import cv2
    from schemas.project_validation import validate_canonical_project_schema
    from screen_selector.cv.pipeline.models import PipelineSpec, StepSpec, serialize_pipeline_spec

    directory.mkdir(parents=True, exist_ok=False)
    ok, encoded = cv2.imencode(".png", authored_pixels())
    if not ok:
        raise RuntimeError("qualification_source_png_failed")
    source = encoded.tobytes()
    source_hash = hashlib.sha256(source).hexdigest()
    (directory / "source.png").write_bytes(source)
    binding = {
        "format": "screph.cv-compute-binding.v1", "mode": "Pipeline",
        "ui_mode": "pipeline_linear", "cv_mode": "general", "params": {},
        "pipeline": serialize_pipeline_spec(PipelineSpec(
            spec_id="dds-qualification-canny",
            steps=[StepSpec(id="canny-1", type="canny",
                            params={"threshold1": 20, "threshold2": 60, "blur": 3})])),
        "graph": {}, "full_image": True, "source_ref": "source.png",
        "source_sha256": source_hash, "presentation_id": "", "presentation_recipe_hash": "",
    }
    payload = {
        "$schema": "https://screph.local/schemas/screph-project-0.3.0.schema.json",
        "json_role": "canonical_project", "schema_version": "0.3.0",
        "project_info": {"project_id": PROJECT_ID, "name": "ROS DDS qualification",
                         "version": "3.0.0", "annotation_timestamp": "2026-10-11T00:00:00"},
        "artifact_root": "qualification_artifacts",
        "coordinate_contract": {"space": "screenshot_raw_px", "units": "px", "origin": "top_left",
                                "raw_size_px": {"w": 32, "h": 24}, "source_image_sha256": source_hash},
        "canvas_object_state": {"hidden_ids": {"element": [], "feature": [], "edge": []}, "locked_objects": []},
        "canvas_layer_state": {"layers": [{"id": key, "visible": True, "opacity": 1.0}
            for key in ("base", "cv", "annotations", "features", "agent", "measurements")]},
        "gui_elements": [{
            "id": SUBJECT_ID, "uuid_val": SUBJECT_UUID, "name": "Rectangle",
            "bounding_box": {"x1": 0, "y1": 0, "width": 32, "height": 24},
            "geometry": {"schema_version": "screph.geometry.v1", "type": "rect",
                         "space": "screenshot_raw_px", "units": "px", "origin": "top_left",
                         "bbox": {"x": 0, "y": 0, "w": 32, "h": 24}, "closed": True,
                         "geometry_revision": 0,
                         "source": {"revision": source_hash, "size_px": {"w": 32, "h": 24}}},
            "properties": {"cv_compute_binding": binding}, "image_series": [],
        }],
        "image_features": [], "edges": [],
    }
    if validate_canonical_project_schema(payload):
        raise RuntimeError("qualification_fixture_schema_invalid")
    path = directory / "project.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path
