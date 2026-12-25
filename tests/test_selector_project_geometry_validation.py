from __future__ import annotations

import copy
import uuid

import pytest

from schemas.project_validation import validate_canonical_project_schema
from screen_selector.selector.persistence.feature_schema_validation import (
    feature_schema_validator,
)
from screen_selector.selector.persistence.project_geometry_validation import (
    validate_current_project_geometry_payloads,
)


def _project_0_3() -> dict:
    return {
        "$schema": "https://screph.local/schemas/screph-project-0.3.0.schema.json",
        "json_role": "canonical_project",
        "schema_version": "0.3.0",
        "project_info": {
            "project_id": str(uuid.uuid4()),
            "name": "Geometry V1",
            "version": "3.0.0",
            "annotation_timestamp": "2026-08-03T00:00:00",
        },
        "artifact_root": "geometry_v1_artifacts",
        "coordinate_contract": {
            "space": "screenshot_raw_px",
            "units": "px",
            "origin": "top_left",
            "raw_size_px": {"w": 100, "h": 80},
            "source_image_sha256": "a" * 64,
        },
        "canvas_object_state": {
            "hidden_ids": {"element": [], "feature": [], "edge": []},
            "locked_objects": [],
        },
        "canvas_layer_state": {
            "layers": [
                {"id": layer_id, "visible": True, "opacity": 1.0}
                for layer_id in (
                    "base",
                    "cv",
                    "annotations",
                    "features",
                    "agent",
                    "measurements",
                )
            ]
        },
        "gui_elements": [
            {
                "id": "1",
                "uuid_val": "element-1",
                "name": "Polygon",
                "bounding_box": {"x1": 0, "y1": 0, "width": 20, "height": 10},
                "geometry": {
                    "schema_version": "screph.geometry.v1",
                    "type": "polygon",
                    "space": "screenshot_raw_px",
                    "units": "px",
                    "origin": "top_left",
                    "bbox": {"x": 0, "y": 0, "w": 20, "h": 10},
                    "closed": True,
                    "geometry_revision": 0,
                    "source": {
                        "revision": "a" * 64,
                        "size_px": {"w": 100, "h": 80},
                    },
                    "points": [[0, 0], [20, 0], [20, 10]],
                    "winding": "clockwise_screen",
                },
                "image_series": [],
            }
        ],
        "image_features": [],
        "edges": [],
    }


def test_current_project_schema_and_geometry_validation_accept_canonical_v1():
    payload = _project_0_3()
    original = copy.deepcopy(payload)

    assert validate_canonical_project_schema(payload) == ()
    assert validate_current_project_geometry_payloads(payload) == ()
    assert payload == original


def test_old_project_schema_is_rejected_without_migration_reader():
    payload = _project_0_3()
    payload["schema_version"] = "0.2.0"
    payload["$schema"] = (
        "https://screph.local/schemas/screph-project-0.2.0.schema.json"
    )

    assert "unsupported canonical project schema" in validate_canonical_project_schema(
        payload
    )[0]


def test_old_feature_schema_reader_is_not_supported():
    with pytest.raises(ValueError, match="Unsupported feature schema_version"):
        feature_schema_validator("0.1.0")


def test_geometry_validation_rejects_independent_bbox_projection():
    payload = _project_0_3()
    payload["gui_elements"][0]["geometry"]["bbox"]["w"] = 999

    assert "computed shape projection" in validate_current_project_geometry_payloads(
        payload
    )[0]


def test_current_schema_rejects_legacy_element_geometry_fields():
    payload = _project_0_3()
    payload["gui_elements"][0]["geometry_type"] = "polygon"
    payload["gui_elements"][0]["geometry_data"] = [[0, 0], [20, 0], [20, 10]]

    errors = validate_canonical_project_schema(payload)

    assert errors
    assert "should not be valid" in errors[0]


def test_current_schema_requires_nonempty_geometry_source_revision():
    payload = _project_0_3()
    payload["gui_elements"][0]["geometry"]["source"]["revision"] = ""

    errors = validate_canonical_project_schema(payload)

    assert errors
    assert "non-empty" in errors[0]


def test_current_schema_rejects_removed_relation_types():
    payload = _project_0_3()
    payload["edges"] = [
        {
            "id": "legacy",
            "source": {"kind": "element", "id": "1"},
            "target": {"kind": "element", "id": "1"},
            "edge_type": "flow",
        }
    ]

    errors = validate_canonical_project_schema(payload)

    assert errors
    assert "hierarchy" in errors[0]
    assert "association" in errors[0]
