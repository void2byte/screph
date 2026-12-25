from __future__ import annotations

import pytest

from screen_selector.selector.persistence.serializers import (
    screen_element_from_dict,
    screen_element_to_dict,
)


def _canonical_polygon_payload() -> dict:
    return {
        "id": "1",
        "uuid_val": "element-polygon-1",
        "name": "Polygon",
        "bounding_box": {"x1": 0, "y1": 0, "width": 20, "height": 10},
        "description_human": "",
        "parent_id": None,
        "children_ids": [],
        "image_series": [],
        "geometry": {
            "schema_version": "screph.geometry.v1",
            "type": "polygon",
            "space": "screenshot_raw_px",
            "units": "px",
            "origin": "top_left",
            "bbox": {"x": 0, "y": 0, "w": 20, "h": 10},
            "closed": True,
            "geometry_revision": 0,
            "source": {"revision": "source-a"},
            "points": [[0, 0], [20, 0], [20, 10]],
            "winding": "clockwise_screen",
        },
    }


def test_canonical_polygon_round_trips_as_geometry_v1() -> None:
    element = screen_element_from_dict(_canonical_polygon_payload())

    serialized = screen_element_to_dict(element)

    assert serialized["geometry"]["schema_version"] == "screph.geometry.v1"
    assert serialized["geometry"]["type"] == "polygon"
    assert serialized["geometry"]["points"] == [
        [0, 0],
        [20, 0],
        [20, 10],
    ]
    assert "geometry_type" not in serialized
    assert "geometry_data" not in serialized


@pytest.mark.parametrize(
    "legacy_geometry",
    [
        {
            "geometry_type": "polygon",
            "geometry_data": [[0, 0], [20, 0], [20, 10]],
        },
        {
            "geometry_type": "polygon",
            "geometry_data": {"points": [[0, 0], [20, 0], [20, 10]]},
        },
    ],
)
def test_legacy_element_geometry_readers_are_removed(legacy_geometry) -> None:
    payload = _canonical_polygon_payload()
    payload.pop("geometry")
    payload.update(legacy_geometry)

    with pytest.raises(ValueError, match="Geometry V1 payload is required"):
        screen_element_from_dict(payload)
