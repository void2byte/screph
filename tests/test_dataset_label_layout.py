from __future__ import annotations

from time import perf_counter

from screen_selector.selector.ui.canvas.rendering.dataset_label_layout import (LabelCandidate, place_labels)


def test_priority_labels_are_preferred_and_placements_do_not_overlap():
    labels = place_labels(
        (
            LabelCandidate("low", (20, 20, 30, 20), (90, 30), (45, 18), 0),
            LabelCandidate("active", (20, 20, 30, 20), (90, 30), (45, 18), 2),
        ),
        (0, 0, 140, 100),
    )
    assert labels[0].key == "active"
    assert labels[0].compact is False
    visible = [item for item in labels if item.visible]
    assert all(
        not (a.rect[0] < b.rect[0] + b.rect[2] and b.rect[0] < a.rect[0] + a.rect[2]
             and a.rect[1] < b.rect[1] + b.rect[3] and b.rect[1] < a.rect[1] + a.rect[3])
        for index, a in enumerate(visible)
        for b in visible[index + 1:]
    )


def test_dense_labels_compact_without_leaving_viewport():
    labels = place_labels(
        (
            LabelCandidate(str(index), (40, 40, 10, 10), (100, 30), (30, 14), 0)
            for index in range(100)
        ),
        (0, 0, 160, 100),
    )
    assert len(labels) == 100
    assert any(item.compact for item in labels)
    assert all(
        not item.visible or (0 <= x and 0 <= y and x + w <= 160 and y + h <= 100)
        for item in labels
        for x, y, w, h in (item.rect,)
    )


def test_offscreen_unselected_labels_are_hidden_and_sizes_are_clamped():
    labels = place_labels(
        (
            LabelCandidate("off", (500, 500, 10, 10), (500, 500), (300, 300), 0),
            LabelCandidate("active", (500, 500, 10, 10), (500, 500), (300, 300), 2),
        ),
        (0, 0, 100, 80),
    )
    by_key = {item.key: item for item in labels}
    assert by_key["off"].visible is False
    assert by_key["active"].visible is True
    assert by_key["active"].rect[2:] == (100.0, 80.0)


def test_large_label_sets_remain_bounded():
    timings = {}
    for count in (100, 1000, 10000):
        started = perf_counter()
        labels = place_labels(
            (LabelCandidate(str(index), (index % 100, index % 80, 8, 8), (80, 24), (24, 12), 0)
             for index in range(count)),
            (0, 0, 800, 600),
        )
        timings[count] = perf_counter() - started
        assert len(labels) == count
    print(f"dataset label layout timings: {timings}")


def test_priority_labels_survive_ordinary_label_budget():
    labels = place_labels(
        [
            *(
                LabelCandidate(str(index), (index % 100, index % 80, 8, 8), (20, 12), (12, 10), 0)
                for index in range(1000)
            ),
            LabelCandidate("hovered", (700, 500, 8, 8), (20, 12), (12, 10), 1),
        ],
        (0, 0, 800, 600),
        max_visible=8,
    )
    by_key = {item.key: item for item in labels}
    assert by_key["hovered"].visible is True
    assert sum(item.visible for item in labels if item.priority <= 0) <= 8
