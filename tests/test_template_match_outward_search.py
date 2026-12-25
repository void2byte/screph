"""Template-Match searches outwards from an expected place and still covers the whole area."""
from __future__ import annotations

import numpy as np
import pytest

from automation_runtime import project_cv
from automation_runtime.project_cv import ProjectCVError
from vision.cv_algorithms import gui_features
from vision.cv_algorithms.gui_features import outward_search_tiles, template_match


def _scene(width=900, height=700, at=(600, 420)):
    random = np.random.default_rng(7)
    image = random.integers(0, 60, (height, width, 3), dtype=np.uint8)
    template = random.integers(100, 255, (14, 40, 3), dtype=np.uint8)
    x, y = at
    image[y:y + 14, x:x + 40] = template
    return image, template


@pytest.mark.parametrize("point", [(620, 427), (10, 10), (890, 690), (450, 10), (-500, 9000)])
@pytest.mark.parametrize("region", [None, (300, 200, 900, 700), (0, 0, 641, 435)])
def test_tiles_cover_every_template_position_exactly_once(point, region):
    width, height, tw, th = 900, 700, 40, 14
    covered = np.zeros((height, width), dtype=np.uint8)
    rings = outward_search_tiles(width, height, tw, th, point, region, tile=200)
    for ring in rings:
        for x1, y1, x2, y2 in ring:
            assert 0 <= x1 and 0 <= y1 and x2 <= width and y2 <= height and x2 - x1 >= tw and y2 - y1 >= th
            covered[y1:y2 - th + 1, x1:x2 - tw + 1] += 1
    left, top, right, bottom = region or (0, 0, width, height)
    expected = np.zeros_like(covered)
    expected[top:bottom - th + 1, left:right - tw + 1] = 1
    assert np.array_equal(covered, expected)
    # The first ring is the one tile that holds the expected place (clamped into the area).
    assert len(rings[0]) == 1


def test_a_region_smaller_than_the_template_has_no_tiles():
    assert outward_search_tiles(900, 700, 40, 14, (5, 5), (0, 0, 30, 10)) == []


def test_target_at_its_expected_place_costs_one_tile_and_matches_the_plain_search(monkeypatch):
    monkeypatch.setattr(gui_features, "SEARCH_TILE_PX", 200)
    image, template = _scene()
    plain, _, plain_metrics = template_match(image, template, threshold=.9)
    near, _, metrics = template_match(image, template, threshold=.9, search_point=(620, 427))
    assert [d["bbox"] for d in near] == [d["bbox"] for d in plain] == [[600, 420, 640, 434]]
    assert metrics["search"] == "outward_tiles" and metrics["search_tiles"] == 1
    assert "search" not in plain_metrics


def test_a_moved_target_is_found_in_a_farther_ring_and_an_absent_one_after_the_whole_area(monkeypatch):
    monkeypatch.setattr(gui_features, "SEARCH_TILE_PX", 200)
    image, template = _scene()
    moved, _, metrics = template_match(image, template, threshold=.9, search_point=(60, 60))
    assert [d["bbox"] for d in moved] == [[600, 420, 640, 434]] and 1 < metrics["search_tiles"]
    whole = sum(len(ring) for ring in outward_search_tiles(900, 700, 40, 14, (60, 60), tile=200))
    empty = np.random.default_rng(11).integers(0, 60, image.shape, dtype=np.uint8)  # the same noise, no target
    absent, _, metrics = template_match(empty, template, threshold=.9, search_point=(60, 60))
    assert absent == [] and metrics["search_tiles"] == whole


def test_only_the_nearest_ring_with_a_match_is_reported(monkeypatch):
    monkeypatch.setattr(gui_features, "SEARCH_TILE_PX", 200)
    image, template = _scene()
    image[50:64, 50:90] = template  # a second copy far from the expected place
    near, _, _ = template_match(image, template, threshold=.9, search_point=(620, 427))
    assert [d["bbox"] for d in near] == [[600, 420, 640, 434]]
    both, _, _ = template_match(image, template, threshold=.9)
    assert sorted(d["bbox"] for d in both) == [[50, 50, 90, 64], [600, 420, 640, 434]]


def test_a_region_limits_where_the_target_may_be_found():
    image, template = _scene()
    inside, _, metrics = template_match(image, template, threshold=.9, search_region=(500, 300, 900, 700))
    assert [d["bbox"] for d in inside] == [[600, 420, 640, 434]] and metrics["search"] == "region"
    outside, _, _ = template_match(image, template, threshold=.9, search_region=(0, 0, 500, 300))
    assert outside == []
    excluded, _, _ = template_match(image, template, threshold=.9, search_point=(620, 427),
                                    search_region=(0, 0, 500, 300))
    assert excluded == []


def test_search_hint_is_translated_into_the_binding_roi_and_validated():
    binding = {"mode": "Template-Match", "ui_mode": "single_method"}
    assert project_cv._search_params({"point": (120, 80)}, binding, 100, 50) == {"search_point": (20, 30)}
    assert project_cv._search_params({"point": [120, 80], "region": (100, 50, 400, 300)}, binding, 100, 50) == {
        "search_point": (20, 30), "search_region": (0, 0, 300, 250)}
    for bad in ({}, {"point": (1,)}, {"point": (1.0, 2)}, {"region": (1, 2, 3)}, {"other": (1, 2)}, {"point": (True, 1)}):
        with pytest.raises(ProjectCVError):
            project_cv._search_params(bad, binding, 0, 0)
    for other in ({"mode": "Pipeline", "ui_mode": "pipeline_linear"}, {"mode": "Template-Match", "ui_mode": "pipeline_graph"}):
        with pytest.raises(ProjectCVError, match="search_hint_unsupported"):
            project_cv._search_params({"point": (1, 2)}, other, 0, 0)
