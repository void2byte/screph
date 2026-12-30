"""Whole-map method placement respects existing groups and spatial memory."""

from dataclasses import replace
from math import dist

import pytest

from screen_selector.selector.ui.canvas.project_map.layout import Item, Request, layout, metrics


def test_method_position_shortens_links_without_repacking_or_merging_clouds():
    items = tuple(item for n in range(18) for item in (
        Item(("frame", n), "frame", size=(1, 0.6), order=n),
        Item(("binding", n), "cv_binding"),
    )) + (Item("method", "method"), Item("unused", "method"))
    bindings = range(1, 36, 2)
    request = Request(items, tuple((b - 1, b) for b in bindings), parts=True)
    before = layout(request)
    linked = replace(request, uses=tuple((b, 36) for b in bindings))
    after = layout(linked)

    def length(positions):
        return sum(dist(positions["method"], positions[items[b].key]) for b in bindings)

    assert length(after) < length(before)
    assert {key for key in after if after[key] != before[key]} == {"method"}
    assert metrics(linked, after)["overlaps"] == 0
    assert layout(replace(linked, memory=after, centre=12, uses=((1, 36),))) == after


def test_methods_share_a_crowded_median_without_overlapping_cards_or_each_other():
    items = (Item("left", "frame"), Item("right", "frame"),
             Item("tall", "frame", size=(2, 6)), Item("pinned", "method"),
             Item("a", "method"), Item("b", "method"))
    memory = {"left": (11, 0), "right": (19, 0), "tall": (15, 0), "pinned": (13, 0)}
    uses = tuple((source, method) for source in (0, 1) for method in (3, 4, 5))
    request = Request(items, (), memory=memory, placed=frozenset({"pinned"}), uses=uses, parts=True)
    positions = layout(request)
    assert {key: positions[key] for key in memory} == memory
    assert positions == layout(replace(request, uses=uses[::-1]))
    for method in ("a", "b"):
        x, y = positions[method]
        assert 11 < x < 19 and abs(y) <= 1
        for item in items:
            if item.key != method:
                px, py = positions[item.key]
                assert (abs(x - px) >= (item.size[0] + items[-1].size[0]) / 2 + 0.45 - 1e-8
                        or abs(y - py) >= (item.size[1] + items[-1].size[1]) / 2 + 0.45 - 1e-8)


def test_median_resists_a_distant_user_and_duplicate_links_from_inside_its_frame():
    items = (Item("a", "frame"), Item("b", "frame"), Item("far", "frame"), Item("method", "method"),
             Item("box", "element", host=2, anchor=(0.2, 0.2)))
    memory = {"a": (10, 0), "b": (12, 0), "far": (100, 0)}
    request = Request(items, (), memory=memory, parts=True, uses=((0, 3), (1, 3), (2, 3)))
    positions = layout(request)
    assert positions["method"][0] < 15
    assert layout(replace(request, uses=request.uses + ((4, 3),) * 10)) == positions


def test_method_keeps_its_free_place_when_search_area_is_full():
    items = (Item("left", "frame"), Item("right", "frame"),
             Item("occupied", "frame", size=(40, 40)), Item("method", "method"))
    request = Request(items, (), parts=True, memory={"left": (-22, 0), "right": (22, 0), "occupied": (0, 0)})
    before = layout(request)
    assert layout(replace(request, uses=((0, 3), (1, 3)))) == before
    assert metrics(request, before)["overlaps"] == 0


@pytest.mark.parametrize("options", [dict(parts=False), dict(parts=True, page=True),
                                     dict(parts=True, strategy="strata")])
def test_method_search_is_confined_to_whole_map_clouds(options):
    items = (Item("frame", "frame"), Item("method", "method"))
    request = Request(items, (), **options)
    assert layout(replace(request, uses=((0, 1),))) == layout(request)
