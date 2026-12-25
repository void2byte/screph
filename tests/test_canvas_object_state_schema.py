from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from schemas.project_validation import canonical_project_schema_validator

from screen_selector.selector.persistence.project_package_reader import (
    ProjectPackageReader,
)
from screen_selector.selector.domain.models import EdgeType, ElementType


SCHEMA_PATH = Path("schemas/screph-project-0.3.0.schema.json")
SCHEMA_URI = "https://screph.local/schemas/screph-project-0.3.0.schema.json"


def _element_geometry() -> dict:
    return {
        "bounding_box": {"x1": 0, "y1": 0, "width": 10, "height": 10},
        "geometry": {
            "schema_version": "screph.geometry.v1",
            "type": "rect",
            "space": "screenshot_raw_px",
            "units": "px",
            "origin": "top_left",
            "bbox": {"x": 0, "y": 0, "w": 10, "h": 10},
            "closed": True,
            "geometry_revision": 0,
            "source": {"revision": "fixture:canvas-state@1"},
        },
    }


def _minimal_project_payload() -> dict:
    return {
        "$schema": SCHEMA_URI,
        "json_role": "canonical_project",
        "schema_version": "0.3.0",
        "project_info": {
            "project_id": "00000000-0000-4000-8000-000000000203",
            "name": "canvas-state-test",
            "version": "0.1.0",
            "annotation_timestamp": "2026-06-27T00:00:00",
        },
        "artifact_root": "canvas-state-test_artifacts",
        "coordinate_contract": {
            "space": "screenshot_raw_px",
            "units": "px",
            "origin": "top_left",
        },
        "canvas_object_state": {
            "hidden_ids": {
                "element": ["element-1"],
                "feature": ["feature-1"],
                "edge": ["edge-1"],
            },
            "locked_objects": [
                {"kind": "element", "id": "element-2"},
                {"kind": "feature", "id": "feature-2"},
                {"kind": "edge", "id": "edge-2"},
            ],
            "last_roi_element_id": "element-2",
        },
        "canvas_layer_state": {
            "layers": [
                {"id": "base", "visible": True, "opacity": 1.0},
                {"id": "cv", "visible": True, "opacity": 1.0},
                {"id": "annotations", "visible": True, "opacity": 1.0},
                {"id": "features", "visible": True, "opacity": 1.0},
                {"id": "agent", "visible": True, "opacity": 1.0},
                {"id": "measurements", "visible": True, "opacity": 1.0},
            ]
        },
    }


def _write_project(tmp_path: Path, payload: dict) -> Path:
    project_path = tmp_path / "project.json"
    project_path.write_text(
        json.dumps(payload, ensure_ascii=False),
        encoding="utf-8",
    )
    return project_path


def test_canvas_object_state_schema_is_valid_and_reader_accepts_payload(
    tmp_path,
):
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    canonical_project_schema_validator().validate(_minimal_project_payload())

    result = ProjectPackageReader().read(
        str(_write_project(tmp_path, _minimal_project_payload()))
    )

    assert result.ok is True
    assert result.payload["canvas_object_state"] == (
        _minimal_project_payload()["canvas_object_state"]
    )


def test_project_reader_rejects_invalid_project_uuid(tmp_path):
    payload = _minimal_project_payload()
    payload["project_info"]["project_id"] = "not-a-uuid"

    result = ProjectPackageReader().read(str(_write_project(tmp_path, payload)))

    assert result.ok is False
    assert result.error == "project_schema_validation_error"
    assert result.error_detail.startswith("$.project_info.project_id:")


def test_project_reader_rejects_missing_project_uuid(tmp_path):
    payload = _minimal_project_payload()
    payload["project_info"].pop("project_id")

    result = ProjectPackageReader().read(str(_write_project(tmp_path, payload)))

    assert result.ok is False
    assert result.error == "project_schema_validation_error"
    assert result.error_detail.startswith("$.project_info:")


@pytest.mark.parametrize(
    "mutate",
    [
        lambda payload: payload.__setitem__(
            "feature_output_profile",
            {"format": "removed"},
        ),
        lambda payload: payload.__setitem__(
            "context",
            {"source_images": []},
        ),
        lambda payload: payload.__setitem__(
            "capture_context",
            {"source_images_write_report": {}},
        ),
        lambda payload: payload.__setitem__(
            "metadata",
            {"post_publish_artifact_validation_report": {}},
        ),
    ],
)
def test_project_reader_rejects_removed_redundant_sections_without_repair(
    tmp_path,
    mutate,
):
    payload = _minimal_project_payload()
    mutate(payload)

    result = ProjectPackageReader().read(str(_write_project(tmp_path, payload)))

    assert result.ok is False
    assert result.error == "project_schema_validation_error"


def test_project_reader_rejects_unknown_element_type_before_state_reset(tmp_path):
    payload = _minimal_project_payload()
    payload["gui_elements"] = [
        {
            "id": "future-element",
            "element_type": "future_widget",
            **_element_geometry(),
        }
    ]

    result = ProjectPackageReader().read(str(_write_project(tmp_path, payload)))

    assert result.ok is False
    assert result.error == "project_schema_validation_error"


def test_missing_element_type_remains_an_explicit_schema_default(tmp_path):
    payload = _minimal_project_payload()
    payload["gui_elements"] = [
        {"id": "without-type", **_element_geometry()}
    ]

    result = ProjectPackageReader().read(str(_write_project(tmp_path, payload)))

    assert result.ok is True


def test_selector_enums_reject_unknown_values_instead_of_coercing_to_generic():
    with pytest.raises(ValueError, match="future_widget"):
        ElementType.from_string("future_widget")
    with pytest.raises(ValueError, match="future_edge"):
        EdgeType.from_string("future_edge")


def test_canvas_layer_state_schema_requires_every_layer_once():
    validator = canonical_project_schema_validator()
    payload = _minimal_project_payload()
    payload["canvas_layer_state"]["layers"][-1] = {
        "id": "cv",
        "visible": True,
        "opacity": 1.0,
    }

    errors = list(validator.iter_errors(payload))

    assert errors
    assert any("canvas_layer_state" in list(error.absolute_path) for error in errors)


def _mutate(
    payload: dict,
    operation: str,
    path: tuple[str, ...],
    value,
) -> None:
    target = payload
    for key in path[:-1]:
        target = target[key]
    key = path[-1]
    if operation == "remove":
        target.pop(key)
    elif operation == "append":
        target[key].append(value)
    elif operation == "add":
        target[key] = value
    else:
        raise AssertionError(f"Unknown test mutation: {operation}")


@pytest.mark.parametrize(
    ("operation", "path", "value"),
    [
        ("remove", ("canvas_object_state",), None),
        ("remove", ("canvas_object_state", "hidden_ids"), None),
        ("remove", ("canvas_object_state", "locked_objects"), None),
        ("remove", ("canvas_object_state", "hidden_ids", "edge"), None),
        (
            "append",
            ("canvas_object_state", "hidden_ids", "element"),
            "element-1",
        ),
        ("append", ("canvas_object_state", "hidden_ids", "feature"), ""),
        (
            "add",
            ("canvas_object_state", "hidden_ids", "measurement"),
            [],
        ),
        (
            "append",
            ("canvas_object_state", "locked_objects"),
            {"kind": "measurement", "id": "measurement-1"},
        ),
        (
            "append",
            ("canvas_object_state", "locked_objects"),
            {"kind": "edge", "id": ""},
        ),
        (
            "append",
            ("canvas_object_state", "locked_objects"),
            {"kind": "edge", "id": "edge-3", "visible": False},
        ),
        (
            "append",
            ("canvas_object_state", "locked_objects"),
            {"kind": "edge", "id": "edge-2"},
        ),
        ("add", ("canvas_object_state", "selected_ids"), []),
        ("add", ("canvas_object_state", "last_roi_element_id"), ""),
    ],
)
def test_canvas_object_state_reader_rejects_missing_or_malformed_payload(
    tmp_path,
    operation,
    path,
    value,
):
    payload = copy.deepcopy(_minimal_project_payload())
    _mutate(payload, operation, path, value)

    result = ProjectPackageReader().read(
        str(_write_project(tmp_path, payload))
    )

    assert result.ok is False
    assert result.error == "project_schema_validation_error"
