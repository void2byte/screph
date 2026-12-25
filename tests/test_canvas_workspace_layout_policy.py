from __future__ import annotations

import pytest

from screen_selector.selector.domain.canvas_workspace_layout import (
    CanvasWorkspaceLayoutPolicy,
)


def test_layout_policy_is_the_single_capacity_owner() -> None:
    assert CanvasWorkspaceLayoutPolicy.layout_ids() == (
        "single",
        "split_vertical",
        "split_horizontal",
        "three_pane",
        "grid_2x2",
    )
    assert {
        layout: CanvasWorkspaceLayoutPolicy.capacity(layout)
        for layout in CanvasWorkspaceLayoutPolicy.layout_ids()
    } == {
        "single": 1,
        "split_vertical": 2,
        "split_horizontal": 2,
        "three_pane": 3,
        "grid_2x2": 4,
    }


def test_layout_for_count_preserves_only_the_two_pane_orientation_choice() -> None:
    assert CanvasWorkspaceLayoutPolicy.layout_for_count(1) == "single"
    assert CanvasWorkspaceLayoutPolicy.layout_for_count(2) == "split_vertical"
    assert (
        CanvasWorkspaceLayoutPolicy.layout_for_count(
            2,
            preferred="split_horizontal",
        )
        == "split_horizontal"
    )
    assert CanvasWorkspaceLayoutPolicy.layout_for_count(3) == "three_pane"
    assert CanvasWorkspaceLayoutPolicy.layout_for_count(4) == "grid_2x2"
    with pytest.raises(ValueError, match="between one and four"):
        CanvasWorkspaceLayoutPolicy.layout_for_count(0)


def test_fill_pane_order_preserves_stable_secondary_ids_and_fills_first_gap() -> None:
    assert CanvasWorkspaceLayoutPolicy.fill_pane_order(
        ("primary", "view_d"),
        3,
    ) == ("primary", "view_d", "view_b")
    assert CanvasWorkspaceLayoutPolicy.fill_pane_order(
        ("primary", "view_d", "view_b"),
        4,
    ) == ("primary", "view_d", "view_b", "view_c")
    with pytest.raises(ValueError, match="cannot contain"):
        CanvasWorkspaceLayoutPolicy.fill_pane_order(
            ("primary", "view_b", "view_d"),
            2,
        )


@pytest.mark.parametrize(
    "pane_ids",
    (
        (),
        ("view_b", "primary"),
        ("primary", "view_b", "view_b"),
        ("primary", "unknown"),
    ),
)
def test_pane_order_rejects_missing_anchor_duplicates_and_unknown_ids(
    pane_ids,
) -> None:
    with pytest.raises(ValueError, match="unique supported ids"):
        CanvasWorkspaceLayoutPolicy.validate_pane_order(pane_ids)
