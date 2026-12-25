from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QImage, QMouseEvent
from PySide6.QtWidgets import QApplication

from screen_selector.cv.timeline.track_layer import (
    _ACTION_ICON_ASSETS,
    TimelineTrackLayer,
)
from screen_selector.cv.timeline.metrics_history import TimelineMetricsHistory
from screen_selector.cv.timeline.tracks.builtin.detection_track import DetectionTrack
from screen_selector.cv.timeline.tracks.models import (
    TimelineTrackContext,
    TimelineTrackDescriptor,
    TimelineTrackItem,
    TimelineTrackSlice,
)


_APP = QApplication.instance() or QApplication([])


def test_track_layer_size_hint_contains_all_track_rows(qtbot):
    layer = TimelineTrackLayer()
    qtbot.addWidget(layer)
    layer.set_header_offset(18)
    layer.set_visible_range(0, 9)
    slices = [
        TimelineTrackSlice(
            descriptor=TimelineTrackDescriptor(
                track_id=f"test.track-{index}", title=f"Track {index}", height=height,
            ),
            items=(TimelineTrackItem(0, 9, "#22c55e", anchor_frame=9),),
        )
        for index, height in enumerate((34, 44, 54, 30))
    ]
    layer.set_track_slices(slices)
    layer.resize(layer.sizeHint())

    layouts = layer.track_layouts()
    for _track, row_rect, content_rect in layouts:
        assert row_rect.bottom() <= layer.height()
        assert content_rect.bottom() <= layer.height()
    last_track, _last_row, last_content = layouts[-1]
    hit = layer._hit_test_item(QPointF(last_content.center().x(), last_content.bottom() - 1))
    assert hit is not None
    assert hit.track_id == last_track.descriptor.track_id


def _mouse_press(position: QPointF) -> QMouseEvent:
    return QMouseEvent(
        QEvent.Type.MouseButtonPress,
        position,
        position,
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )


def _right_mouse_press(position: QPointF) -> QMouseEvent:
    return QMouseEvent(
        QEvent.Type.MouseButtonPress,
        position,
        position,
        Qt.MouseButton.RightButton,
        Qt.MouseButton.RightButton,
        Qt.KeyboardModifier.NoModifier,
    )


def _mouse_move(position: QPointF) -> QMouseEvent:
    return QMouseEvent(
        QEvent.Type.MouseMove,
        position,
        position,
        Qt.MouseButton.NoButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )


def _mouse_release(position: QPointF) -> QMouseEvent:
    return QMouseEvent(
        QEvent.Type.MouseButtonRelease,
        position,
        position,
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
    )


def _build_layer(*items: TimelineTrackItem) -> TimelineTrackLayer:
    layer = TimelineTrackLayer()
    layer.resize(320, 64)
    layer.set_visible_range(0, 9)
    layer.set_track_slices(
        [
            TimelineTrackSlice(
                descriptor=TimelineTrackDescriptor(
                    track_id="builtin.action_sequence",
                    title="Actions",
                    height=54,
                ),
                items=items,
            )
        ]
    )
    return layer


def test_track_layer_clicking_action_item_requests_anchor_frame():
    item = TimelineTrackItem(
        start_frame=3,
        end_frame=3,
        color="#22c55e",
        tooltip="key down",
        anchor_frame=3,
        icon_name="keyboard",
        metadata={"kind": "action_cv", "action_id": "act_000001"},
    )
    layer = _build_layer(item)
    _track_slice, _row_rect, content_rect = layer._iter_track_layouts()[0]
    click_position = layer._build_interval_item_rect(item, content_rect).center()
    requested_frames: list[int] = []
    clicked_items: list[tuple[str, object]] = []
    layer.go_to_frame_requested.connect(requested_frames.append)
    layer.track_item_clicked.connect(
        lambda track_id, payload: clicked_items.append((track_id, payload))
    )

    layer.mousePressEvent(_mouse_press(click_position))

    assert requested_frames == [3]
    assert clicked_items == [
        (
            "builtin.action_sequence",
            {"kind": "action_cv", "action_id": "act_000001"},
        )
    ]


def test_track_layer_clicking_generated_detection_bucket_emits_result_binding():
    source = type("TrackSource", (), {})()
    source.timeline_metrics_history = TimelineMetricsHistory()
    source.timeline_metrics_source = None
    source.timeline_metrics_history.record_payload(
        {"metrics": {"detections": {"objects": 1, "class_names": ["dialog"]}}},
        frame_index=3,
        timestamp_ms=100,
    )
    track_slice = DetectionTrack(source).build_slice(
        TimelineTrackContext(
            frame_count=10,
            frame_rate=30.0,
            current_frame=3,
            current_timestamp_ms=100,
            visible_start_frame=0,
            visible_end_frame=9,
            zoom_level=1.0,
            viewport_width=320,
        )
    )
    item = track_slice.items[0]
    layer = TimelineTrackLayer()
    layer.resize(320, 64)
    layer.set_visible_range(0, 9)
    layer.set_track_slices([track_slice])
    _track_slice, _row_rect, content_rect = layer._iter_track_layouts()[0]
    click_position = layer._build_interval_item_rect(item, content_rect).center()
    clicked_items: list[tuple[str, object]] = []
    layer.track_item_clicked.connect(
        lambda track_id, payload: clicked_items.append((track_id, payload))
    )

    layer.mousePressEvent(_mouse_press(click_position))

    assert item.anchor_frame == 3
    assert item.metadata["record_id"] == item.item_id
    assert clicked_items == [("builtin.detections", dict(item.metadata))]


def test_track_layer_right_click_requests_context_menu_for_clip_item():
    item = TimelineTrackItem(
        start_frame=1,
        end_frame=4,
        color="#2563eb",
        label="clip",
        tooltip="clip",
        anchor_frame=1,
        metadata={"kind": "media_clip", "clip_id": "media_clip_000000"},
    )
    layer = TimelineTrackLayer()
    layer.resize(320, 64)
    layer.set_visible_range(0, 9)
    layer.set_track_slices(
        [
            TimelineTrackSlice(
                descriptor=TimelineTrackDescriptor(
                    track_id="builtin.media_clips",
                    title="Клипы",
                    height=44,
                ),
                items=(item,),
            )
        ]
    )
    _track_slice, _row_rect, content_rect = layer._iter_track_layouts()[0]
    click_position = layer._build_interval_item_rect(item, content_rect).center()
    requested_frames: list[int] = []
    clicked_items: list[tuple[str, object]] = []
    context_requests: list[tuple[str, object, object]] = []
    layer.go_to_frame_requested.connect(requested_frames.append)
    layer.track_item_clicked.connect(
        lambda track_id, payload: clicked_items.append((track_id, payload))
    )
    layer.track_item_context_menu_requested.connect(
        lambda track_id, payload, pos: context_requests.append(
            (track_id, payload, pos)
        )
    )

    layer.mousePressEvent(_right_mouse_press(click_position))

    assert requested_frames == [1]
    assert clicked_items == [
        (
            "builtin.media_clips",
            {"kind": "media_clip", "clip_id": "media_clip_000000"},
        )
    ]
    assert context_requests
    assert context_requests[0][0] == "builtin.media_clips"
    assert context_requests[0][1] == {
        "kind": "media_clip",
        "clip_id": "media_clip_000000",
    }


def test_track_layer_dragging_media_clip_emits_reorder_request():
    first = TimelineTrackItem(
        start_frame=0,
        end_frame=2,
        color="#2563eb",
        label="first",
        anchor_frame=0,
        metadata={
            "kind": "media_clip",
            "clip_id": "media_clip_000000",
            "source_index": 0,
        },
    )
    second = TimelineTrackItem(
        start_frame=3,
        end_frame=9,
        color="#14b8a6",
        label="second",
        anchor_frame=3,
        metadata={
            "kind": "media_clip",
            "clip_id": "media_clip_000001",
            "source_index": 1,
        },
    )
    layer = TimelineTrackLayer()
    layer.resize(320, 64)
    layer.set_visible_range(0, 9)
    layer.set_track_slices(
        [
            TimelineTrackSlice(
                descriptor=TimelineTrackDescriptor(
                    track_id="builtin.media_clips",
                    title="Клипы",
                    height=44,
                ),
                items=(first, second),
            )
        ]
    )
    _track_slice, _row_rect, content_rect = layer._iter_track_layouts()[0]
    first_rect = layer._build_interval_item_rect(first, content_rect)
    drop_position = QPointF(content_rect.right() - 1.0, first_rect.center().y())
    requests: list[object] = []
    layer.media_clip_reorder_requested.connect(requests.append)

    layer.mousePressEvent(_mouse_press(first_rect.center()))
    layer.mouseMoveEvent(_mouse_move(drop_position))
    layer.mouseReleaseEvent(_mouse_release(drop_position))

    assert requests == [
        {
            "kind": "media_clip",
            "clip_id": "media_clip_000000",
            "source_index": 0,
            "target_index": 2,
        }
    ]


def test_track_layer_click_prefers_topmost_phase_marker_over_group_bar():
    group_item = TimelineTrackItem(
        start_frame=2,
        end_frame=5,
        color="#334155",
        label="A1",
        anchor_frame=2,
        icon_name="mouse",
    )
    phase_item = TimelineTrackItem(
        start_frame=5,
        end_frame=5,
        color="#22c55e",
        anchor_frame=5,
        icon_name="keyboard",
    )
    layer = _build_layer(group_item, phase_item)
    _track_slice, _row_rect, content_rect = layer._iter_track_layouts()[0]
    click_position = layer._build_interval_item_rect(phase_item, content_rect).center()
    requested_frames: list[int] = []
    layer.go_to_frame_requested.connect(requested_frames.append)

    layer.mousePressEvent(_mouse_press(click_position))

    assert requested_frames == [5]


def test_track_layer_gives_same_frame_action_phases_separate_hit_targets():
    after_item = TimelineTrackItem(
        start_frame=2,
        end_frame=2,
        color="#a855f7",
        label="after",
        anchor_frame=2,
        icon_name="mouse_click",
        metadata={
            "kind": "action_sequence",
            "action_id": "act_000001",
            "phase": "after",
        },
        visual_metadata={"physical_capture": True},
    )
    before_item = TimelineTrackItem(
        start_frame=2,
        end_frame=2,
        color="#94a3b8",
        label="before",
        anchor_frame=2,
        icon_name="keyboard",
        metadata={
            "kind": "action_sequence",
            "action_id": "act_000002",
            "phase": "before",
        },
        visual_metadata={"physical_capture": False},
    )
    layer = _build_layer(after_item, before_item)
    track_slice, _row_rect, content_rect = layer._iter_track_layouts()[0]
    pairs = layer._action_sequence_pairs(track_slice, content_rect)
    after_rect = next(rect for item, rect in pairs if item is after_item)
    before_rect = next(rect for item, rect in pairs if item is before_item)

    assert after_rect != before_rect
    assert after_rect.intersected(before_rect).isEmpty()
    assert layer._hit_test_item(after_rect.center()).item is after_item
    assert layer._hit_test_item(before_rect.center()).item is before_item


def test_track_layer_renders_action_type_icons_without_paint_crash():
    items = tuple(
        TimelineTrackItem(
            start_frame=index,
            end_frame=index,
            color="#22c55e" if index % 2 else "#38bdf8",
            anchor_frame=index,
            icon_name=icon_name,
            badge_color="#a855f7",
        )
        for index, icon_name in enumerate(_ACTION_ICON_ASSETS)
    )
    layer = _build_layer(*items)
    image = QImage(320, 64, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)

    layer.render(image)

    assert not image.isNull()
    assert all(
        not layer._action_icon(icon_name).isNull()
        for icon_name in _ACTION_ICON_ASSETS
    )


def test_track_layer_groups_action_frame_items_inside_action_container():
    group_item = TimelineTrackItem(
        start_frame=2,
        end_frame=6,
        color="#334155",
        label="A7",
        anchor_frame=2,
        icon_name="mouse_click",
        metadata={
            "kind": "action_sequence",
            "action_id": "act_000007",
            "phase": "group",
        },
    )
    before_item = TimelineTrackItem(
        start_frame=2,
        end_frame=2,
        color="#64748b",
        anchor_frame=2,
        icon_name="mouse_click",
        metadata={
            "kind": "action_sequence",
            "action_id": "act_000007",
            "phase": "before",
        },
        visual_metadata={"physical_capture": False},
    )
    action_item = TimelineTrackItem(
        start_frame=4,
        end_frame=4,
        color="#22c55e",
        anchor_frame=4,
        icon_name="mouse_click",
        metadata={
            "kind": "action_sequence",
            "action_id": "act_000007",
            "phase": "action",
        },
        visual_metadata={"physical_capture": True},
    )
    after_item = TimelineTrackItem(
        start_frame=6,
        end_frame=6,
        color="#a855f7",
        anchor_frame=6,
        icon_name="mouse_click",
        metadata={
            "kind": "action_sequence",
            "action_id": "act_000007",
            "phase": "after",
        },
        visual_metadata={"physical_capture": True},
    )
    layer = _build_layer(group_item, before_item, action_item, after_item)
    grouped = layer._action_group_markers(layer._track_slices[0].items)
    image = QImage(320, 64, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)

    layer.render(image)

    assert layer._is_action_group_item(group_item)
    assert tuple(item.metadata["phase"] for item in grouped["act_000007"]) == (
        "before",
        "action",
        "after",
    )
    assert not layer._action_item_physical_capture(before_item)
    assert not image.isNull()


def test_track_layer_uses_svg_only_for_action_frame_markers(monkeypatch):
    group_item = TimelineTrackItem(
        start_frame=1,
        end_frame=3,
        color="#334155",
        label="A1",
        anchor_frame=1,
        icon_name="mouse_click",
        metadata={
            "kind": "action_sequence",
            "action_id": "act_000001",
            "phase": "group",
        },
    )
    phase_item = TimelineTrackItem(
        start_frame=2,
        end_frame=2,
        color="#22c55e",
        anchor_frame=2,
        icon_name="mouse_click",
        metadata={
            "kind": "action_sequence",
            "action_id": "act_000001",
            "phase": "action",
        },
        visual_metadata={"physical_capture": True},
    )
    layer = _build_layer(group_item, phase_item)
    calls: list[str] = []

    original = layer._draw_interval_item_icon

    def spy(painter, item, item_rect):
        calls.append(str(item.metadata.get("phase") or ""))
        original(painter, item, item_rect)

    monkeypatch.setattr(layer, "_draw_interval_item_icon", spy)
    image = QImage(320, 64, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)

    layer.render(image)

    assert calls == ["group"]


def test_track_layer_renders_session_boundaries_without_colored_interval_icon(monkeypatch):
    boundary_item = TimelineTrackItem(
        start_frame=0,
        end_frame=0,
        color="#38bdf8",
        anchor_frame=0,
        icon_name="session_start",
        metadata={
            "kind": "action_sequence",
            "action_id": "",
            "phase": "session_start",
        },
    )
    layer = _build_layer(boundary_item)
    interval_draws: list[str] = []
    interval_icon_draws: list[str] = []

    original_draw_interval = layer._draw_interval_item
    original_draw_interval_icon = layer._draw_interval_item_icon

    def spy_draw_interval(painter, item, item_rect):
        interval_draws.append(str(item.metadata.get("phase") or ""))
        original_draw_interval(painter, item, item_rect)

    def spy_draw_interval_icon(painter, item, item_rect):
        interval_icon_draws.append(str(item.metadata.get("phase") or ""))
        original_draw_interval_icon(painter, item, item_rect)

    monkeypatch.setattr(layer, "_draw_interval_item", spy_draw_interval)
    monkeypatch.setattr(layer, "_draw_interval_item_icon", spy_draw_interval_icon)
    image = QImage(320, 64, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)

    layer.render(image)

    assert interval_draws == []
    assert interval_icon_draws == []
    assert layer._is_action_boundary_item(boundary_item)
    assert not layer._action_icon("session_start").isNull()
    assert not layer._action_icon("session_stop").isNull()
