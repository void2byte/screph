from __future__ import annotations

import pytest

from learning_data import (
    BinaryInstanceMask,
    brush_disk_indices,
    edit_instance_mask,
    rasterize_simple_polygon,
)


def test_rectangle_polygon_rasterizes_source_pixel_centers() -> None:
    mask = rasterize_simple_polygon(
        width=6,
        height=5,
        points=((1, 1), (4, 1), (4, 3), (1, 3)),
    )

    assert mask.foreground_indices() == (7, 8, 9, 13, 14, 15)
    assert mask.area == 6
    assert mask.bounds.as_tuple() == (1.0, 1.0, 4.0, 3.0)


def test_polygon_accepts_one_explicit_closing_point() -> None:
    open_mask = rasterize_simple_polygon(
        width=4,
        height=4,
        points=((0, 0), (3, 0), (3, 2), (0, 2)),
    )
    closed_mask = rasterize_simple_polygon(
        width=4,
        height=4,
        points=((0, 0), (3, 0), (3, 2), (0, 2), (0, 0)),
    )

    assert closed_mask == open_mask


def test_triangle_rasterization_is_orientation_independent() -> None:
    clockwise = rasterize_simple_polygon(
        width=5,
        height=5,
        points=((1, 1), (2.5, 4), (4, 1)),
    )
    counter_clockwise = rasterize_simple_polygon(
        width=5,
        height=5,
        points=((4, 1), (2.5, 4), (1, 1)),
    )

    assert clockwise == counter_clockwise
    assert clockwise.area > 0
    assert clockwise.bounds.as_tuple() == (1.0, 1.0, 4.0, 4.0)


@pytest.mark.parametrize(
    "points, message",
    [
        (((0, 0), (1, 1)), "at least three"),
        (((0, 0), (2, 0), (2, 0), (0, 2)), "unique"),
        (((0, 0), (2, 0), (4, 0)), "non-zero area"),
        (((0, 0), (4, 4), (0, 4), (4, 0)), "intersects itself"),
        (((0, 0), (5, 0), (1, 1)), "outside"),
    ],
)
def test_invalid_polygon_boundaries_are_rejected(points, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        rasterize_simple_polygon(width=4, height=4, points=points)


def test_subpixel_polygon_without_a_covered_center_is_rejected() -> None:
    with pytest.raises(ValueError, match="does not cover"):
        rasterize_simple_polygon(
            width=3,
            height=3,
            points=((0.05, 0.05), (0.4, 0.05), (0.05, 0.4)),
        )


def test_brush_disk_uses_pixel_centers_and_clips_at_image_edge() -> None:
    assert brush_disk_indices(width=5, height=4, center=(2, 2), radius=1) == (
        6,
        7,
        11,
        12,
    )
    assert brush_disk_indices(width=5, height=4, center=(0, 0), radius=1) == (0,)


def test_brush_edit_adds_erases_and_removes_empty_instance() -> None:
    mask = edit_instance_mask(
        None,
        width=4,
        height=3,
        pixel_indices=(0, 1, 1, 5),
        foreground=True,
    )

    assert isinstance(mask, BinaryInstanceMask)
    assert mask.foreground_indices() == (0, 1, 5)

    reduced = edit_instance_mask(
        mask,
        width=4,
        height=3,
        pixel_indices=(1,),
        foreground=False,
    )
    assert reduced is not None
    assert reduced.foreground_indices() == (0, 5)

    assert (
        edit_instance_mask(
            reduced,
            width=4,
            height=3,
            pixel_indices=(0, 5),
            foreground=False,
        )
        is None
    )


def test_mask_edit_rejects_ambiguous_or_foreign_surface_input() -> None:
    mask = BinaryInstanceMask.from_foreground_indices(
        width=2,
        height=2,
        indices=(0,),
    )

    with pytest.raises(ValueError, match="dimensions"):
        edit_instance_mask(
            mask,
            width=3,
            height=2,
            pixel_indices=(),
            foreground=True,
        )
    with pytest.raises(ValueError, match="outside"):
        edit_instance_mask(
            None,
            width=2,
            height=2,
            pixel_indices=(4,),
            foreground=True,
        )
    with pytest.raises(TypeError, match="integers"):
        edit_instance_mask(
            None,
            width=2,
            height=2,
            pixel_indices=(True,),
            foreground=True,
        )
    with pytest.raises(TypeError, match="boolean"):
        edit_instance_mask(
            None,
            width=2,
            height=2,
            pixel_indices=(0,),
            foreground=1,
        )


@pytest.mark.parametrize("radius", (0, -1, float("nan"), float("inf")))
def test_brush_rejects_invalid_radius(radius: float) -> None:
    with pytest.raises((TypeError, ValueError)):
        brush_disk_indices(width=3, height=3, center=(1, 1), radius=radius)
