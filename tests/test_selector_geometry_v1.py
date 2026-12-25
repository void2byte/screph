import pytest

from screen_selector.selector.domain.geometry import (
    GEOMETRY_SCHEMA_VERSION,
    MAX_RASTER_PIXELS,
    GeometryBounds,
    GeometryKind,
    GeometryV1,
)


def test_canonical_polygon_has_one_versioned_wire_shape():
    geometry = GeometryV1(
        GeometryKind.POLYGON,
        points=((0, 0), (20, 0), (20, 10)),
        closed=True,
        source_size=(100, 80),
        source_revision="source-a",
    )

    payload = geometry.to_payload()

    assert geometry.kind == GeometryKind.POLYGON
    assert payload["schema_version"] == GEOMETRY_SCHEMA_VERSION
    assert payload["points"] == [[0, 0], [20, 0], [20, 10]]
    assert payload["bbox"] == {"x": 0, "y": 0, "w": 20, "h": 10}
    assert GeometryV1.from_payload(payload).content_hash == geometry.content_hash


def test_polygon_bounds_are_a_computed_projection_not_input_state():
    geometry = GeometryV1(
        GeometryKind.POLYGON,
        points=((5, 3), (15, 3), (10, 13)),
    )

    assert geometry.bounds == GeometryBounds(5, 3, 15, 13)
    assert geometry.to_payload()["bbox"] == {"x": 5, "y": 3, "w": 10, "h": 10}


def test_contains_and_intersects_share_exact_shape_predicates():
    ellipse = GeometryV1.ellipse(GeometryBounds(0, 0, 20, 20))
    inside = GeometryV1.rect(GeometryBounds(8, 8, 12, 12))
    bbox_corner = GeometryV1.rect(GeometryBounds(0, 0, 2, 2))

    assert ellipse.contains_geometry_exact(inside)
    assert not ellipse.intersects(bbox_corner)
    assert not ellipse.contains_point((0, 0))


def test_polyline_requires_explicit_stroke_for_point_hit():
    line = GeometryV1(GeometryKind.POLYLINE, points=((0, 0), (20, 0)))

    assert not line.contains_point((10, 1))
    assert line.contains_point((10, 1), stroke_width=3)


def test_transform_and_grow_policies_are_explicit():
    rect = GeometryV1.rect(GeometryBounds(10, 10, 20, 20))
    polygon = GeometryV1(GeometryKind.POLYGON, points=((0, 0), (10, 0), (0, 10)))

    assert rect.translated(5, -5).bounds == GeometryBounds(15, 5, 25, 15)
    assert rect.grown(2).bounds == GeometryBounds(8, 8, 22, 22)
    with pytest.raises(ValueError, match="rect and ellipse"):
        polygon.grown(2)


def test_rasterization_is_bounded_and_uses_pixel_centres():
    geometry = GeometryV1.rect(GeometryBounds(0, 0, 2, 1))

    assert geometry.rasterize(3, 1) == (bytes((1, 1, 0)),)
    with pytest.raises(ValueError, match="rasterization limit"):
        geometry.rasterize(MAX_RASTER_PIXELS + 1, 1)


def test_predicates_reject_different_source_revisions():
    first = GeometryV1.rect(GeometryBounds(0, 0, 10, 10), source_revision="a")
    second = GeometryV1.rect(GeometryBounds(0, 0, 10, 10), source_revision="b")

    with pytest.raises(ValueError, match="source revision"):
        first.intersects(second)
