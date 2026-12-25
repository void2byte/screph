"""Numeric frame sizing must survive canonical pixel-bound publication."""
import pytest
from visual_authoring import GeometryBounds
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.ui.authoring.frames.geometry import resize_plan, union_bounds


@pytest.mark.parametrize("delta", [1, 7, 19, 100, 499])
def test_exact_target_survives_element_roundtrip(delta):
    element = ScreenElement(160, 145, 1500+delta, 800+delta, id="roi")
    target = GeometryBounds.from_xywh(166, 149, 1379, 660)
    plan = resize_plan({("element", element.id): element.geometry_v1}, target)
    element.geometry_v1 = plan[("element", element.id)]
    assert element.geometry_v1.bounds == target
    assert (element.x1, element.y1, element.x2, element.y2) == (166, 149, 1545, 809)


def test_group_resize_keeps_outer_edges_and_proportional_internal_layout():
    a = ScreenElement(160, 145, 800, 400, id="a")
    b = ScreenElement(900, 420, 1507, 807, id="b")
    target = GeometryBounds.from_xywh(166, 149, 1379, 660)
    plan = resize_plan({("element", e.id): e.geometry_v1 for e in (a, b)}, target)
    assert union_bounds(plan) == target
    assert plan[("element", "a")].bounds.right == pytest.approx(166 + 640 * 1379 / 1347)
    assert plan[("element", "b")].bounds.left == pytest.approx(166 + 740 * 1379 / 1347)
