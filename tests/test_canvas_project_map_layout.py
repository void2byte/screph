"""Canvas map presentation that needs no window: layout, presets and the layout worker."""

from dataclasses import replace
from math import hypot

import pytest

from screen_selector.selector.application.canvas.project_map.model import NODE_KINDS, Ref, View
from screen_selector.selector.ui.canvas.project_map.layout import (
    BANDS, FRAME_STEP, STRATEGIES, Item, Request, columns, compress, displacement, layout, metrics,
)
from screen_selector.selector.ui.canvas.project_map.layout_jobs import LayoutJobs
from screen_selector.selector.ui.canvas.project_map.presets import PRESETS, active_preset, preset_view


def _scene(first, count):
    items, edges, index = [], [], {}

    def add(key, kind, **options):
        index[key] = len(items)
        items.append(Item(key, kind, **options))
        return index[key]

    previous = None
    for n in range(first, first + count):
        frame = add(("frame", n), "frame", size=(1.0, 0.56), order=n)
        if previous is not None:
            edges.append((previous, frame))
        previous = frame
        element = add(("element", n), "element", host=frame, anchor=(0.25, 0.75))
        edges.append((element, frame))
    for n in range(first, first + count - 1):
        edges.append((index[("element", n)], index[("element", n + 1)]))
    clip = add(("clip", 0), "clip")
    dataset = add(("dataset", 0), "dataset")
    model = add(("model", 0), "trained_model")
    for n in range(first, first + count):
        edges.append((index[("frame", n)], clip))
        edges.append((index[("element", n)], dataset))
    edges.append((model, dataset))
    return tuple(items), tuple(edges), index


def test_strata_orders_frames_bands_and_hosts_markup_without_overlaps():
    items, edges, index = _scene(10, 12)
    request = Request(items, edges, index[("frame", 15)], strategy="strata")
    positions = layout(request)
    xs = [positions[("frame", n)][0] for n in range(10, 22)]
    assert xs == sorted(xs) and positions[("frame", 15)] == (0.0, 0.0)
    assert xs[6] - xs[5] == pytest.approx(FRAME_STEP)
    assert positions[("clip", 0)][1] < 0 < positions[("dataset", 0)][1] < positions[("model", 0)][1]
    assert BANDS["clip"] < BANDS["frame"] < BANDS["dataset"] < BANDS["trained_model"]
    # Markup sits inside its own frame at its authored place.
    frame, element = positions[("frame", 12)], positions[("element", 12)]
    assert element == pytest.approx((frame[0] - 0.25, frame[1] + 0.25 * 0.56))
    assert metrics(request, positions)["overlaps"] == 0


def test_remembered_positions_survive_a_new_focus_and_new_neighbours():
    items, edges, index = _scene(10, 12)
    first = layout(Request(items, edges, index[("frame", 15)], strategy="strata"))
    memory = {key: value for key, value in first.items() if key[0] != "element"}
    items, edges, index = _scene(16, 12)
    second = layout(Request(items, edges, index[("frame", 20)], memory, "strata"))
    assert displacement(first, second) == 0.0
    # New frames continue the remembered row instead of starting a new origin.
    assert second[("frame", 22)][0] > second[("frame", 21)][0] == first[("frame", 21)][0]
    assert metrics(Request(items, edges), second)["overlaps"] == 0


@pytest.mark.parametrize("strategy", STRATEGIES)
def test_every_strategy_places_every_node(strategy):
    items, edges, index = _scene(0, 8)
    positions = layout(Request(items, edges, index[("frame", 3)], strategy=strategy))
    assert set(positions) == {item.key for item in items}


def test_far_frames_are_compressed_but_keep_their_order():
    offsets = [compress(n) for n in range(-40, 41)]
    assert offsets == sorted(offsets)
    assert compress(2) == 2 * FRAME_STEP and compress(1000) < 20 * FRAME_STEP


def _row(*orders, memory=None):
    items = tuple(Item(key, "frame", size=(1, 0.6), order=n) for key, n in orders)
    return layout(Request(items, (), centre=0, memory=memory or {}, strategy="strata"))


def test_filling_a_compressed_gap_keeps_both_visible_frames_fixed():
    first = _row(("left", 0), ("right", 1000))
    filled = _row(("left", 0), ("right", 1000), ("a", 998), ("b", 999), memory=first)
    assert filled["left"] == first["left"] and filled["right"] == first["right"]
    xs = [filled[key][0] for key in ("left", "a", "b", "right")]
    assert all(b - a >= FRAME_STEP - 1e-8 for a, b in zip(xs, xs[1:]))


def test_timeline_order_wins_over_stale_positions_and_too_narrow_gaps():
    first = _row(("a", 0), ("b", 1))
    inserted = _row(("a", 0), ("c", 1), ("b", 2), memory=first)
    assert inserted["a"] == first["a"]
    assert inserted["c"][0] - inserted["a"][0] == pytest.approx(FRAME_STEP)
    assert inserted["b"][0] - inserted["c"][0] == pytest.approx(FRAME_STEP)
    reversed_row = _row(("b", 0), ("c", 1), ("a", 2), memory=inserted)
    assert reversed_row["b"][0] < reversed_row["c"][0] < reversed_row["a"][0]


def _with_cv(first, count):
    """``_scene`` where every frame has a processing with a saved result, all by one method."""
    items, edges, index = _scene(first, count)
    items, edges = list(items), list(edges)

    def add(key, kind, *sources):
        index[key] = len(items)
        items.append(Item(key, kind))
        edges.extend((index[source], index[key]) for source in sources)

    for n in range(first, first + count):
        add(("cv", n), "cv_binding", ("frame", n), ("element", n))
        add(("result", n), "cv_result", ("cv", n))
    add(("method", 0), "method", *(("cv", n) for n in range(first, first + count)))
    return tuple(items), tuple(edges), index


@pytest.mark.parametrize("centre", ["frame", "element"])
def test_cv_stands_in_a_list_under_its_own_frame(centre):
    items, edges, index = _with_cv(10, 12)
    request = Request(items, edges, index[(centre, 15)])
    positions = layout(request)
    assert positions[("frame", 15)] == pytest.approx((0.0, 0.0), abs=0.01)
    for n in range(10, 22):
        x, y = positions[("frame", n)]
        own, result = positions[("cv", n)], positions[("result", n)]
        assert own[0] == result[0] == pytest.approx(x)
        assert y + 0.28 < own[1] < result[1] < y + 1.2
    # The method serves all of them and goes with the frame in the centre, the clip is on the other side.
    assert positions[("method", 0)][0] == pytest.approx(0.0, abs=0.01)
    assert positions[("clip", 0)][1] < -0.28 and positions[("method", 0)][1] > 0.28
    assert metrics(request, positions)["overlaps"] == 0
    assert displacement(positions, layout(replace(request, memory=positions))) < 0.05


def _remembered(positions):
    """What the map remembers in clouds: CV goes by its frame, markup by its place in it."""
    return {key: point for key, point in positions.items() if key[0] in {"frame", "clip"}}


def test_a_clip_stays_among_its_frames_whichever_of_them_is_opened():
    items, edges, index = _with_cv(10, 24)
    request = Request(items, edges, index[("frame", 20)])
    clip, first = ("clip", 0), layout(request)
    for n in range(10, 34):
        positions = layout(replace(request, centre=index[("frame", n)], memory=_remembered(first)))
        assert hypot(positions[clip][0] - first[clip][0], positions[clip][1] - first[clip][1]) < 1.0
        # Its name does not lie on the CV of the frame in the centre.
        assert all(abs(positions[clip][0] - positions[key][0]) > 0.6 or abs(positions[clip][1] - positions[key][1]) > 0.2
                   for key in (("cv", n), ("result", n), ("method", 0)))


def test_a_node_steps_aside_for_the_cv_of_the_centre_unless_the_user_has_put_it_there():
    items, edges, index = _with_cv(10, 12)
    request = Request(items, edges, index[("frame", 15)])
    clip = ("clip", 0)
    memory = {**_remembered(layout(request)), clip: (0.1, 0.9)}
    aside = layout(replace(request, memory=memory))[clip]
    assert aside[0] > 0.62 and aside[1] == pytest.approx(0.9, abs=0.2)
    kept = layout(replace(request, memory=memory, placed=frozenset({clip})))
    assert kept[clip] == (0.1, 0.9)


def test_cv_the_user_has_put_apart_stays_there_and_its_frame_does_not_follow_it():
    items, edges, index = _with_cv(10, 12)
    request = Request(items, edges, index[("frame", 15)])
    first = layout(request)
    cv, frame = ("cv", 12), ("frame", 12)
    x, y = first[("frame", 17)]
    memory = {**_remembered(first), cv: (x + 0.1, y)}   # its name lies on a card
    again = layout(replace(request, memory=memory, placed=frozenset({cv})))
    assert again[cv] == memory[cv]
    assert hypot(again[frame][0] - first[frame][0], again[frame][1] - first[frame][1]) < 0.05


def test_markup_without_the_relation_to_its_frame_goes_round_the_frame_and_not_into_its_list():
    items, edges, index = _with_cv(10, 5)
    items = tuple(replace(item, host=-1, anchor=None) if item.kind == "element" else item for item in items)
    edges = tuple(edge for edge in edges if {items[i].kind for i in edge} != {"element", "frame"})
    request = Request(items, edges, index[("frame", 12)])
    assert {items[i].kind for nodes in columns(request).values() for i in nodes} == {"cv_binding", "cv_result", "method"}
    positions = layout(request)
    assert set(positions) == {item.key for item in items}
    assert metrics(request, positions)["overlaps"] == 0


@pytest.mark.parametrize("centre", ["cv", "result"])
def test_a_processing_in_the_centre_stays_under_its_frame(centre):
    items, edges, index = _with_cv(10, 12)
    frame = Request(items, edges, index[("frame", 15)])
    around = replace(frame, centre=index[(centre, 15)])
    assert columns(around) == columns(frame)
    assert layout(around) == layout(frame)


def test_presets_filter_kinds_and_keep_a_visible_focus():
    element = Ref("element", "1")
    view = View(focus=element)
    frames = preset_view(view, "frames")
    assert frames.hidden_nodes == NODE_KINDS - {"frame"} and frames.focus is None
    learning = preset_view(view, "learning")
    assert learning.focus == element and learning.hops >= 6
    # The reach belongs to the ready-made view, so one chosen before does not leak into the next.
    assert preset_view(replace(learning, limit=160), "all") == replace(view, limit=160)
    for name in PRESETS:
        assert active_preset(preset_view(View(), name)) == name
    assert active_preset(replace(View(), hidden_links=frozenset({"next_frame"}))) is None


def test_layout_jobs_publish_only_the_newest_request(qtbot):
    jobs = LayoutJobs(None)
    published = []
    jobs.ready.connect(lambda epoch, positions, elapsed: published.append((epoch, positions)))
    items, edges, index = _scene(0, 30)
    jobs.request(Request(items, edges, index[("frame", 3)], strategy="force"))
    newest = jobs.request(Request(items[:2], (), 0))
    qtbot.waitUntil(lambda: bool(published), timeout=10000)
    qtbot.wait(50)
    assert [epoch for epoch, _ in published] == [newest]
    assert set(published[0][1]) == {items[0].key, items[1].key}


def test_clouds_gather_followers_around_their_centre_and_keep_memory():
    items, edges, index = _scene(10, 12)
    request = Request(items, edges, index[("frame", 15)])
    assert request.strategy == "clouds"
    positions = layout(request)
    assert positions[("frame", 15)] == pytest.approx((0.0, 0.0), abs=0.01)
    assert metrics(request, positions)["overlaps"] == 0
    # Frames reached only through the clip form a cloud around it.
    clip = positions[("clip", 0)]
    around = [((x - clip[0]) ** 2 + (y - clip[1]) ** 2) ** 0.5
              for n in range(10, 22) for x, y in [positions[("frame", n)]]
              if n not in (14, 15, 16)]
    assert len(around) == 9 and sum(distance < 6 for distance in around) >= 6
    # Earlier neighbours to the left of the centre, later ones to the right.
    assert positions[("frame", 14)][0] < 0 < positions[("frame", 16)][0]
    memory = {key: value for key, value in positions.items() if key[0] != "element"}
    again = layout(Request(items, edges, index[("frame", 16)], memory))
    assert displacement(positions, again) < 0.05


def test_repeated_cloud_publication_does_not_accumulate_a_position_offset():
    items = tuple(Item(i, "frame", size=(1, 0.6), order=i) for i in range(3))
    scene = Request(items, ((0, 1), (1, 2)), centre=1)
    original = layout(scene)
    positions = original
    for _ in range(60):
        positions = layout(replace(scene, memory=positions))
    assert positions == original
    # A legitimate collision still has to separate in a deterministic direction.
    coincident = replace(scene, memory={i: (0.0, 0.0) for i in range(3)})
    separated = layout(coincident)
    assert metrics(coincident, separated)["overlaps"] == 0
    assert layout(coincident) == separated


def test_agent_labels_leave_adjacent_frame_captions_readable():
    from PySide6.QtCore import QRectF

    from screen_selector.selector.ui.canvas.project_map.style import proposal_label_rect

    area = QRectF(0, 0, 950, 600)
    host = QRectF(96, 342, 110, 62)
    neighbour = QRectF(276, 270, 96, 54)
    preferred = QRectF(76, 316, 232, 20)
    assert preferred.intersects(neighbour)
    first = proposal_label_rect(area, preferred, [host, neighbour])
    second = proposal_label_rect(area, preferred, [host, neighbour, first])
    assert not first.intersects(second)
    for label in (first, second):
        assert area.contains(label) and label.size() == preferred.size()
        assert not label.intersects(host) and not label.intersects(neighbour)
    narrow = QRectF(0, 0, 135, 80)
    assert narrow.contains(proposal_label_rect(narrow, preferred, []))


def test_folded_stack_never_covers_the_image(qtbot):
    from PySide6.QtCore import QRect
    from PySide6.QtWidgets import QWidget

    from screen_selector.selector.ui.canvas.project_map.stacks import FrameStack

    pane = QWidget()
    qtbot.addWidget(pane)
    pane.resize(800, 500)
    entries = [(("frame", n), f"Frame {n}") for n in range(5)]
    for side in ("before", "after", "other"):
        stack = FrameStack(pane, side, lambda ref: None)
        stack.set_entries(entries, 9 / 16)
        # Image touching the left and right pane edges, a free band at the bottom.
        image = QRect(0, 20, 800, 400)
        stack.dock(image, pane.rect())
        assert stack.placed and not stack.geometry().intersects(image)
        # No free margin at all: the stack stays hidden instead of covering the picture.
        stack.dock(QRect(-10, -10, 820, 520), pane.rect())
        assert not stack.placed


def test_a_picture_in_a_stack_is_not_stretched(qtbot):
    from PySide6.QtCore import QRect
    from PySide6.QtGui import QColor, QImage
    from PySide6.QtWidgets import QWidget

    from screen_selector.selector.ui.canvas.project_map.stacks import FrameStack

    pane = QWidget()
    qtbot.addWidget(pane)
    pane.resize(800, 500)
    wide = QImage(100, 25, QImage.Format.Format_RGB32)
    wide.fill(QColor("red"))
    stack = FrameStack(pane, "before", lambda ref: wide)
    stack.set_entries([(("frame", 0), "Frame 1")], 1.0)   # a square card
    stack.dock(QRect(200, 100, 400, 300), pane.rect())
    shot = stack.grab().toImage()
    x, y = shot.width() // 4, shot.height() // 2
    assert shot.pixelColor(x, y).green() < 60 < shot.pixelColor(x, y // 3).green()


@pytest.mark.parametrize("size", [(320, 6000), (6000, 320), (80, 60)])
def test_thumbnail_memory_is_bounded_for_both_orientations_without_losing_source_size(size):
    from types import SimpleNamespace

    from PySide6.QtGui import QImage

    from screen_selector.selector.ui.canvas.project_map.thumbnails import MapThumbnails

    image = QImage(*size, QImage.Format.Format_RGB32)
    image.fill(0xff8899aa)
    frame = Ref("frame", "a@1:0")
    thumbnails = MapThumbnails(SimpleNamespace(current=frame), SimpleNamespace(base_image=image), None)
    thumbnails.remember_current()
    small = thumbnails.image(frame)
    assert not small.isNull() and thumbnails.source_size(frame) == size
    assert small.width() * small.height() <= 320 * 180
    assert small.width() <= size[0] and small.height() <= size[1]
    assert max(small.width(), small.height()) <= 320


def _previews(pixels):
    """The pictures of a map without a timeline: the questions to it and a way to answer the last one."""
    from types import SimpleNamespace
    from PySide6.QtCore import QSize, Qt
    from PySide6.QtGui import QImage
    from screen_selector.selector.ui.canvas.project_map.thumbnails import MapThumbnails

    asked = []
    host = SimpleNamespace(peek_timeline_thumbnail=lambda *_args: None)
    thumbnails = MapThumbnails(SimpleNamespace(
        capture=SimpleNamespace(get_timeline_presentation_host=lambda: host),
        frames=SimpleNamespace(current_frame=0)), None, None)
    thumbnails._host = host
    thumbnails._source = SimpleNamespace(
        request=lambda index, box: asked.append((index, box)), cancel=lambda: None)

    def answer():
        index, box = asked[-1]
        size = QSize(*pixels[index]).scaled(box, Qt.AspectRatioMode.KeepAspectRatio)
        image = QImage(size, QImage.Format.Format_RGB32)
        image.fill(0)
        thumbnails._ready(index, image)

    return thumbnails, asked, answer


def test_a_tall_frame_is_asked_for_once_more_in_a_tall_box():
    # The second one is tall in the wide box, 143 x 144, and a square of 144 px in the tall one.
    thumbnails, asked, answer = _previews({3: (1080, 2400), 4: (600, 602), 5: (1920, 1080)})
    tall, near, wide = (Ref("frame", f"r{n}@1:0") for n in (3, 4, 5))
    rows = {tall: 3, near: 4, wide: 5}
    thumbnails.want(rows)
    for _ in range(5):
        answer()
    assert [(index, box.width(), box.height()) for index, box in asked] == [
        (3, 256, 144), (3, 144, 256), (4, 256, 144), (4, 144, 256), (5, 256, 144)]
    assert thumbnails.image(tall).height() == 256 and thumbnails.image(wide).width() == 256
    thumbnails.want(rows)
    assert len(asked) == 5   # all are loaded now


def test_prefetch_prioritizes_the_upcoming_sheet_without_cancelling_a_decode():
    from PySide6.QtCore import QRectF

    thumbnails, asked, answer = _previews(dict.fromkeys(range(4), (320, 180)))
    rows = {Ref("frame", f"r@1:{n}"): n for n in range(4)}
    thumbnails.want(rows)
    # The first instance of frame 2 is outside. A second one overlaps
    # the pane by just one pixel. Frame 3 is in the prefetch margin.
    refs = list(rows)
    placements = [(refs[n], QRectF(x, 100, 30, 50)) for n, x in
                  ((0, 700), (1, 600), (2, 900), (3, 315), (2, -29))]
    thumbnails.prioritize(placements, QRectF(0, 0, 300, 300), QRectF(-50, -50, 400, 400))
    assert [index for index, _ in asked] == [0]
    for _ in rows:
        answer()
    assert [index for index, _ in asked] == [0, 2, 3, 1]


def test_a_large_scene_keeps_all_of_its_pictures():
    count = 255   # a method in the centre of the largest view
    thumbnails, asked, answer = _previews(dict.fromkeys(range(2 * count), (320, 180)))
    scenes = [{Ref("frame", f"r@1:{n}"): n for n in range(first, first + count)} for first in (0, count)]
    for rows in scenes:
        thumbnails.want(rows)
        for _ in rows:
            answer()
        assert all(thumbnails.image(ref) is not None for ref in rows)
        questions = len(asked)
        thumbnails.want(rows)
        assert len(asked) == questions
    assert len(thumbnails._timeline) == count   # those of the first scene made room


def test_a_frame_without_a_picture_has_the_shape_of_another_one_of_its_recording():
    thumbnails, _, answer = _previews({7: (1080, 2400)})
    known, beside, elsewhere = Ref("frame", "phone@1:7"), Ref("frame", "phone@1:8"), Ref("frame", "screen@1:8")
    thumbnails.want({known: 7})
    answer()
    width, height = thumbnails.likely_shape(beside)
    assert height / width == pytest.approx(2400 / 1080, abs=0.05) and thumbnails.shape(beside) is None
    assert thumbnails.likely_shape(elsewhere) is None
    assert thumbnails.likely_shape(Ref("frame", "phone@1:7", "material")) is None   # an image of its own


def test_wheel_reverses_from_the_visible_scale_and_accepts_pixel_only_input(qtbot):
    from PySide6.QtCore import QPointF

    from screen_selector.selector.ui.zoom.smooth_wheel import SmoothWheelZoom

    zoom = SmoothWheelZoom(None, duration_ms=200)
    samples = []
    anchor = QPointF(14, 91)

    def show(scale, point):
        assert point == anchor
        samples.append(scale)

    zoom.turn(1.0, 360, anchor, show)
    zoom._animation.setCurrentTime(50)
    visible = samples[-1]
    assert 1 < visible < 8
    target = zoom.turn(visible, -120, anchor, show)
    assert target == pytest.approx(visible / 2)
    samples.clear()
    qtbot.waitUntil(lambda: not zoom.running, timeout=2000)
    assert all(a >= b for a, b in zip([visible, *samples], samples))
    assert samples[-1] == pytest.approx(target)
    assert zoom.turn(1, 0, anchor, show, pixel_delta=30) == pytest.approx(2 ** 0.25)


def test_wheel_notches_ease_one_level_each_and_touchpads_zoom_at_once(qtbot):
    from PySide6.QtCore import QPointF

    from screen_selector.selector.ui.zoom.smooth_wheel import SmoothWheelZoom

    applied = []
    zoom = SmoothWheelZoom(None, duration_ms=60)
    finished = []
    zoom.turn_finished.connect(lambda delta, anchor: finished.append((delta, anchor)))
    apply = lambda scale, anchor: applied.append((scale, anchor))  # noqa: E731
    assert zoom.turn(1.0, 120, QPointF(5, 6), apply) == pytest.approx(2.0)
    assert zoom.turn(1.0, 120, QPointF(5, 6), apply) == pytest.approx(4.0)  # a notch during the ease extends it
    qtbot.waitUntil(lambda: not zoom.running, timeout=2000)
    assert applied[-1][0] == pytest.approx(4.0) and applied[-1][1] == QPointF(5, 6)
    assert finished == [(120, QPointF(5, 6))]
    applied.clear()
    # A touchpad stream: proportional and immediate, no animation.
    assert zoom.turn(1.0, 30, QPointF(0, 0), apply, pixel_delta=12) == pytest.approx(2.0 ** 0.25)
    assert len(applied) == 1 and not zoom.running
    assert finished[-1] == (30, QPointF(0, 0))
    zoom.turn(1.0, -120, QPointF(1, 2), apply)
    zoom.go(1.0, 0.25, QPointF(2, 3), apply)
    qtbot.waitUntil(lambda: not zoom.running, timeout=2000)
    assert len(finished) == 2  # neither the interrupted turn nor a programmatic flight
