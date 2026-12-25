"""Run with pytest -s to measure the map worker and the seek path without rendering."""

from math import isfinite
from random import Random
from statistics import median
from time import perf_counter
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QTimer, Slot

from screen_selector.selector.application.canvas.project_map.build import with_frame_window
from screen_selector.selector.application.canvas.project_map.model import Ref, View
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.ui.canvas.project_map.indexing import IndexJobs, capture_rows
from screen_selector.selector.ui.canvas.project_map.layout import STRATEGIES, Item, Request, displacement, layout, metrics


def test_background_index_and_sixty_seeks_share_one_sparse_project(qtbot):
    clips = tuple(
        dict(clip_id=str(i), start_frame=i * 1000, end_frame=i * 1000 + 999, label=str(i),
             frame_count=1000, asset_id="a", asset_revision_id="r",
             source_start_frame=i * 1000, derived_from_clip_id="")
        for i in range(1000)
    )
    elements = {
        str(i): ScreenElement(0, 0, 10, 10, id=str(i),
                              properties={"geometry_source_frame_ref": f"a@r:{i * 100}"})
        for i in range(10_000)
    }
    canvas = SimpleNamespace(current_project_file_path="", elements_cache=elements,
                             features_cache={}, edges_map={}, markup_groups_cache={})
    frames = SimpleNamespace(timeline_id="bench", timeline_revision=1, get_frame_count=lambda: 1_000_000,
                             iter_placement_clips=lambda: iter(clips), iter_clip_groups=lambda: iter(()))
    slices, ticks = [], []

    class TimedIndexJobs(IndexJobs):
        @Slot()
        def _step(self):
            started = perf_counter()
            super()._step()
            slices.append(1000 * (perf_counter() - started))

    jobs = TimedIndexJobs(None)
    timer = QTimer()
    timer.timeout.connect(lambda: ticks.append(perf_counter()))
    started = perf_counter()
    timer.start(5)
    try:
        with qtbot.waitSignal(jobs.ready, timeout=30_000) as published:
            jobs.request(capture_rows(canvas, frames, None), {})
    finally:
        timer.stop()
        jobs.invalidate()
    elapsed = 1000 * (perf_counter() - started)
    _, result = published.args
    assert len(result.graph.nodes) == 21_000
    timings = []
    for i in range(60):
        playhead = i * 15413
        frame = Ref("frame", f"a@r:{playhead}")
        start = perf_counter()
        window = with_frame_window(result.graph, mapping=result.mapping, current=frame, focus=None,
                                   playhead=playhead, frame_count=1_000_000)
        scene = window.scene(View(), frame)
        timings.append(1000 * (perf_counter() - start))
        assert window._base is result.graph
        assert scene.focus == frame and 1 <= len(scene.nodes) <= 80
        assert any(edge.kind == "in_clip" and edge.index == playhead for edge in scene.links)
    # No wall-clock threshold in CI. The structural checks above are machine independent.
    print(f"Canvas map publication {elapsed:.1f} ms, {len(slices)} GUI slices, max {max(slices):.1f} ms, "
          f"{len(ticks)} timer events. Seek median {median(timings):.2f} ms, p95 {sorted(timings)[56]:.2f} ms.")


def _mixed_scene(first, strategy, memory):
    """Reproduce the 231-node comparison in CANVAS_PROJECT_MAP_GUI.md."""
    random = Random(1)
    items, edges, index = [], [], {}

    def add(kind, key, **options):
        i = len(items)
        index[kind, key] = i
        items.append(Item((kind, key), kind, **options))
        return i

    frames = range(first, first + 60)
    for n in frames:
        frame = add("frame", n, size=(1.0, 9 / 16), order=n)
        if n != first:
            edges.append((index["frame", n - 1], frame))
        for k in (0, 1):
            element = add("element", (n, k), host=frame, anchor=(0.2 + 0.5 * k, 0.4))
            edges.append((element, frame))
    for n in frames[:-1]:
        edges.append((index["element", (n, 0)], index["element", (n + 1, 0)]))
    track = add("track", 0)
    for n in frames[::3]:
        frame = index["frame", n]
        observation = add("observation", n, host=frame, anchor=(0.9, 0.1))
        edges.extend(((track, observation), (observation, frame)))
    clip = add("clip", first // 50)
    edges.extend((index["frame", n], clip) for n in frames)
    dataset = add("dataset", 0)
    classes = [add("class", k) for k in range(4)]
    edges.extend((cls, dataset) for cls in classes)
    for n in frames[::4]:
        sample = add("sample", n)
        element = index["element", (n, 0)]
        edges.extend(((element, sample), (sample, dataset), (element, random.choice(classes))))
    for v in range(3):
        version = add("dataset_version", v)
        run = add("training_run", v)
        model = add("trained_model", v)
        edges.extend(((version, dataset), (run, version), (run, model)))
    return Request(tuple(items), tuple(edges), index["frame", first + 30], memory, strategy)


@pytest.mark.parametrize("strategy", STRATEGIES)
def test_large_mixed_layout_before_and_after_a_twenty_frame_seek(strategy):
    scene = _mixed_scene(100, strategy, {})
    assert len(scene.items) == 231
    timings = []
    for _ in range(3):
        start = perf_counter()
        positions = layout(scene)
        timings.append(1000 * (perf_counter() - start))
    memory = {item.key: positions[item.key] for item in scene.items if item.host < 0}
    shifted = _mixed_scene(120, strategy, memory)
    after = layout(shifted)
    for request, points in ((scene, positions), (shifted, after)):
        assert set(points) == {item.key for item in request.items}
        assert all(isfinite(x) and isfinite(y) for x, y in points.values())
        for item in request.items:
            if item.host >= 0:
                host = request.items[item.host]
                assert points[item.key] == pytest.approx(tuple(
                    x + (a - 0.5) * size for x, a, size in zip(points[host.key], item.anchor, host.size)))
    stats = metrics(scene, positions)
    movement = displacement(positions, after)
    if strategy == "strata":
        assert stats["overlaps"] == 0
        assert movement == pytest.approx(0, abs=1e-8)
    elif strategy == "clouds":
        # Neighbours in time stay side by side: with samples at the frames 3533 links crossed.
        assert stats["crossings"] < 2000 and metrics(shifted, after)["crossings"] < 2200
        assert stats["overlaps"] == metrics(shifted, after)["overlaps"] == 0
    print(f"{strategy}, 231 nodes: {median(timings):.2f} ms, movement {movement:.2f}, "
          f"overlaps {stats['overlaps']:.0f}, crossings {stats['crossings']:.0f}.")
