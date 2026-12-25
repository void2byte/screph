from collections import OrderedDict
from pathlib import Path

import pytest

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QPoint, QPointF, QTranslator, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QImage,
    QKeySequence,
    QMouseEvent,
    QPixmap,
    QPolygonF,
    QWheelEvent,
)
from PySide6.QtWidgets import QApplication

from screen_selector.capture.model import ScreenCaptureModel
from screen_selector.cv.timeline.navigation_strip import TimelineNavigationStrip
from screen_selector.cv.timeline.selection.models import (
    TimelineInterval,
    TimelineIntervalSelection,
    TimelineSelectionSnapshot,
)
from screen_selector.cv.timeline.selection_toolbar import TimelineSelectionToolbar
from screen_selector.cv.timeline.settings import TimelineModuleSettings
from screen_selector.cv.timeline.tracks import (
    TimelineTrackDescriptor,
    TimelineTrackItem,
    TimelineTrackSlice,
)
from screen_selector.cv.timeline.widget import CVAdvancedTimelineWidget

_APP = QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def isolated_selection_state(monkeypatch, tmp_path):
    monkeypatch.setattr(
        "screen_selector.cv.timeline.selection.persistence.timeline_selection_state_path",
        lambda: tmp_path / "timeline_selection_state.json",
    )


@pytest.fixture(autouse=True)
def cleanup_created_timeline_widgets():
    # Most cases exercise the widget without qtbot ownership. Stop its timers
    # before a later test processes Qt events or changes application translators.
    existing = {id(widget) for widget in QApplication.topLevelWidgets()}
    yield
    for widget in QApplication.topLevelWidgets():
        if isinstance(widget, CVAdvancedTimelineWidget) and id(widget) not in existing:
            if not widget._cleanup_started:
                widget.cleanup()
            widget.close()
            widget.deleteLater()
            QCoreApplication.sendPostedEvents(widget, QEvent.Type.DeferredDelete)
    _APP.processEvents()


class _FrameSource:
    def __init__(self, frame_count: int = 12) -> None:
        self._frames = [self._build_frame(index) for index in range(frame_count)]
        self.calls: list[int] = []

    def get_frame(self, index: int) -> QPixmap | None:
        self.calls.append(index)
        if 0 <= index < len(self._frames):
            return self._frames[index]
        return None

    def _build_frame(self, index: int) -> QPixmap:
        image = QImage(32, 18, QImage.Format.Format_RGB32)
        image.fill(QColor(30 + index * 5, 80, 140))
        return QPixmap.fromImage(image)


class _ActionFrameSource(_FrameSource):
    def __init__(self) -> None:
        super().__init__(frame_count=12)
        self._action_records = (
            {
                "frame_index": 2,
                "action_id": "act_000001",
                "event_id": "evt_000001",
                "phase": "action",
                "event_type": "key_down",
            },
            {
                "frame_index": 3,
                "action_id": "act_000001",
                "event_id": "evt_000001",
                "phase": "after",
                "event_type": "key_down",
            },
        )

    def get_action_frame_records(self, frame_index: int | None = None):
        if frame_index is None:
            return self._action_records
        return tuple(
            record
            for record in self._action_records
            if int(record["frame_index"]) == int(frame_index)
        )


class _ActionCvFrameSource(_ActionFrameSource):
    def get_action_cv_timeline_statuses(self):
        return {
            "act_000001": {
                "action_id": "act_000001",
                "status": "needs_review",
                "label": "Needs review",
                "color_token": "accent",
                "primary_candidate_id": "cand_000001",
                "candidates_total": 2,
                "metadata": {
                    "primary_candidate_frame_phase": "action",
                    "primary_candidate_bbox": {
                        "x": 5,
                        "y": 3,
                        "width": 12,
                        "height": 7,
                        "space": "capture_frame_px",
                    },
                },
            }
        }

    def get_action_cv_frame_highlights(self):
        return {
            2: {
                "kind": "action_cv",
                "action_id": "act_000001",
                "frame_index": 2,
                "phase": "action",
                "color_token": "accent",
                "color": "#a855f7",
                "candidate_id": "cand_000001",
                "candidates_total": 2,
                "primary_candidate_bbox": {
                    "x": 5,
                    "y": 3,
                    "width": 12,
                    "height": 7,
                    "space": "capture_frame_px",
                },
            }
        }


class _MediaClipFrameSource(_FrameSource):
    def __init__(self) -> None:
        super().__init__(frame_count=6)

    def get_timeline_media_clips(self):
        return [
            {
                "clip_id": "media_clip_000000",
                "asset_id": "media_asset:image_file:single.png",
                "source_index": 0,
                "source_kind": "image_file",
                "source_path": "single.png",
                "start_frame": 0,
                "end_frame": 0,
                "frame_count": 1,
                "label": "single.png",
            },
            {
                "clip_id": "media_clip_000001",
                "asset_id": "media_asset:image_folder:frames",
                "source_index": 1,
                "source_kind": "image_folder",
                "source_path": "frames",
                "start_frame": 1,
                "end_frame": 5,
                "frame_count": 5,
                "label": "frames",
            },
        ]


class _VideoFrameSource(_FrameSource):
    def __init__(self) -> None:
        super().__init__(frame_count=12)
        self.requests: list[int] = []

    def has_video_external_source(self) -> bool:
        return True

    def request_external_frame(self, index: int) -> bool:
        self.requests.append(int(index))
        return True


class _CachedVideoFrameSource(_VideoFrameSource):
    def __init__(self) -> None:
        super().__init__()
        self.cached_frames: dict[int, QPixmap] = {}
        self.cached_images: dict[int, QImage] = {}
        self.image_cache_lookups: list[int] = []
        self.pixmap_cache_lookups: list[int] = []
        self.states: dict[int, dict[str, object]] = {}

    def get_cached_external_frame_image(self, index: int) -> QImage | None:
        normalized = int(index)
        self.image_cache_lookups.append(normalized)
        return self.cached_images.get(normalized)

    def get_cached_external_frame(self, index: int) -> QPixmap | None:
        normalized = int(index)
        self.pixmap_cache_lookups.append(normalized)
        return self.cached_frames.get(normalized)

    def get_frame(self, index: int) -> QPixmap | None:
        self.calls.append(int(index))
        return self.cached_frames.get(int(index))

    def request_timeline_thumbnail_frame(self, index: int) -> bool:
        normalized = int(index)
        self.requests.append(normalized)
        self.states[normalized] = {
            "frame_index": normalized,
            "state": "queued",
            "error": "",
        }
        return True

    def get_external_frame_state(self, index: int) -> dict[str, object]:
        normalized = int(index)
        return dict(
            self.states.get(
                normalized,
                {
                    "frame_index": normalized,
                    "state": "unknown",
                    "error": "",
                },
            )
        )


class _FrameStates(QObject):
    changed = Signal(object)


class _MixedFrameSource(_CachedVideoFrameSource):
    """Pictures 0-3 stand beside a video; its decoder answers at once from its memory."""

    def __init__(self) -> None:
        super().__init__()
        self._frame_states = _FrameStates()
        self.external_frame_state_changed = self._frame_states.changed

    def is_video_frame(self, index: int) -> bool:
        return int(index) >= 4

    def get_frame(self, index: int) -> QPixmap | None:
        self.calls.append(int(index))
        pixmap = QPixmap(64, 36)
        pixmap.fill(QColor("#336699"))
        return pixmap

    def request_timeline_thumbnail_frame(self, index: int) -> bool:
        self.requests.append(int(index))
        if not self.is_video_frame(index):
            return False
        self.cached_frames[int(index)] = _FrameSource.get_frame(self, int(index))
        self.states[int(index)] = {"frame_index": int(index), "state": "ready", "error": ""}
        self.external_frame_state_changed.emit(self.states[int(index)])
        return True


class _RejectingVideoFrameSource(_CachedVideoFrameSource):
    def request_timeline_thumbnail_frame(self, index: int) -> bool:
        self.requests.append(int(index))
        return False


def _single_selection_snapshot() -> TimelineSelectionSnapshot:
    selection = TimelineIntervalSelection(
        interval=TimelineInterval(2, 6),
        is_draft=False,
        source="timeline",
        selection_id="sel_001",
        label="Segment",
    )
    return TimelineSelectionSnapshot(
        selections=(selection,),
        active=selection,
    )


def _emit_selection_shortcut(
    widget: CVAdvancedTimelineWidget,
    sequence: str,
) -> None:
    expected = QKeySequence(sequence)
    for shortcut in widget._selection_shortcuts:
        if shortcut.key().matches(expected) == QKeySequence.SequenceMatch.ExactMatch:
            shortcut.activated.emit()
            _APP.processEvents()
            return
    raise AssertionError(f"Shortcut {sequence!r} not found")


def _track_mouse_press(position: QPointF) -> QMouseEvent:
    return QMouseEvent(
        QEvent.Type.MouseButtonPress,
        position,
        position,
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )


def _timeline_wheel(position: QPointF, modifiers, delta: int = 120) -> QWheelEvent:
    return QWheelEvent(
        position,
        position,
        QPoint(0, 0),
        QPoint(0, delta),
        Qt.MouseButton.NoButton,
        modifiers,
        Qt.ScrollPhase.ScrollUpdate,
        False,
    )


def test_selection_toolbar_exposes_manifest_and_otio_like_actions(qtbot):
    toolbar = TimelineSelectionToolbar()
    qtbot.addWidget(toolbar)

    exported = []
    imported = []
    toolbar.export_requested.connect(lambda: exported.append("manifest"))
    toolbar.export_otio_like_requested.connect(lambda: exported.append("otio"))
    toolbar.import_requested.connect(lambda: imported.append("manifest"))
    toolbar.import_otio_like_requested.connect(lambda: imported.append("otio"))

    toolbar.set_snapshot(_single_selection_snapshot())
    export_actions = toolbar.export_menu.actions()
    import_actions = toolbar.import_menu.actions()

    assert [action.text() for action in export_actions] == [
        "Экспорт manifest",
        "Экспорт OTIO-like",
    ]
    assert [action.text() for action in import_actions] == [
        "Импорт manifest",
        "Импорт OTIO-like",
    ]

    export_actions[0].trigger()
    export_actions[1].trigger()
    import_actions[0].trigger()
    import_actions[1].trigger()

    assert exported == ["manifest", "otio"]
    assert imported == ["manifest", "otio"]


def test_interval_selection_context_menu_contains_moved_actions(qtbot):
    widget = CVAdvancedTimelineWidget()
    qtbot.addWidget(widget)

    menu, actions = widget._build_interval_selection_context_menu("selection-1")
    action_texts = {key: action.text() for key, action in actions.items()}

    assert action_texts["focus"] == "Фокус на выделении"
    assert action_texts["export_manifest"] == "Экспорт manifest"
    assert action_texts["details"] == "Показать детали выделения"
    assert action_texts["duplicate"] == "Дублировать интервал"
    assert action_texts["split_train"] == "Train"
    assert action_texts["clear_selection"] == "Очистить всё выделение"
    assert action_texts["delete_frames"] == "Удалить выделенное с таймлайна"
    assert "remove_interval" not in actions
    assert "Удалить интервал выделения" not in action_texts.values()
    assert actions["delete_frames"].objectName() == "deleteSelectedTimelineRangeAction"
    menu.deleteLater()


def test_advanced_timeline_hides_selection_details_until_expanded():
    widget = CVAdvancedTimelineWidget()
    widget.apply_interval_selection_snapshot(None)

    assert widget.selection_summary.isHidden()
    assert widget.selection_list_editor.isHidden()

    snapshot = _single_selection_snapshot()
    widget.apply_interval_selection_snapshot(snapshot)

    assert widget.selection_summary.isHidden()
    assert widget.selection_list_editor.isHidden()
    details = widget.selection_toolbar.details_action
    assert details.isEnabled() and details.isVisible() and not details.isChecked()
    assert details in widget.selection_toolbar.actions_button.menu().actions()

    details.trigger()

    assert details.isChecked()
    assert not widget.selection_summary.isHidden()
    assert not widget.selection_list_editor.isHidden()

    details.trigger()

    assert widget.selection_summary.isHidden()
    assert widget.selection_list_editor.isHidden()


def test_advanced_timeline_keeps_empty_track_explanation_in_tooltip():
    widget = CVAdvancedTimelineWidget()
    widget.set_frame_count(12)
    widget.set_current_frame(3)

    assert widget.track_empty_state_label.isHidden()
    assert widget.track_empty_state_label.text() == (
        "CV-треки появятся здесь после получения результатов анализа."
    )
    assert widget.track_layer._track_slices == []
    # The explanation is added to the navigation help, never replaces it.
    assert widget.timeline_canvas.toolTip().endswith(widget.track_empty_state_label.text())
    assert "Home/End" in widget.timeline_canvas.toolTip()


def test_advanced_timeline_public_plugin_seam_adds_and_removes_provider_lanes():
    class _Provider:
        descriptor = TimelineTrackDescriptor(
            track_id="test.sequence.presentation",
            title="Sequence presentation",
            order=1,
            height=32,
        )

        def build_slice(self, _context):
            return TimelineTrackSlice(
                self.descriptor,
                (TimelineTrackItem(2, 2, "#38bdf8"),),
            )

    class _Plugin:
        plugin_id = "test.sequence.plugin"

        def __init__(self):
            self.provider = _Provider()

        def register(self, registry):
            registry.register(self.provider)

        def unregister(self, registry):
            registry.unregister(self.provider.descriptor.track_id)

    widget = CVAdvancedTimelineWidget()
    widget.set_frame_count(12)
    plugin = _Plugin()

    widget.register_timeline_plugin(plugin)
    assert "test.sequence.presentation" in {
        item.descriptor.track_id for item in widget.track_layer._track_slices
    }

    widget.unregister_timeline_plugin(plugin.plugin_id)
    assert "test.sequence.presentation" not in {
        item.descriptor.track_id for item in widget.track_layer._track_slices
    }


def test_advanced_timeline_shows_navigation_strip_when_frame_source_is_available():
    widget = CVAdvancedTimelineWidget(frame_source=_FrameSource())
    widget.set_frame_count(12)
    widget.set_current_frame(3)
    rect = widget.timeline_canvas._timeline_rect()
    tiles = widget.timeline_canvas._tile_frames(rect)

    assert isinstance(widget.timeline_canvas, TimelineNavigationStrip)
    assert widget.track_layer._track_slices == []
    assert tiles
    assert any(frame_index >= 0 for _tile_rect, frame_index in tiles)
    assert widget.track_empty_state_label.isHidden()
    assert widget.timeline_canvas.toolTip().endswith(widget.track_empty_state_label.text())
    assert widget.track_empty_state_label.text() == (
        "CV-треки появятся здесь после получения результатов анализа."
    )


def test_advanced_timeline_shows_action_sequence_track_when_metadata_exists():
    widget = CVAdvancedTimelineWidget(frame_source=_ActionFrameSource())
    widget.set_frame_count(12)
    widget.set_current_frame(2)

    track_ids = [
        track_slice.descriptor.track_id
        for track_slice in widget.track_layer._track_slices
    ]

    assert "builtin.action_sequence" in track_ids
    assert widget.track_empty_state_label.isHidden()


def test_advanced_timeline_shows_media_clip_track_for_imported_sources():
    widget = CVAdvancedTimelineWidget(frame_source=_MediaClipFrameSource())
    widget.set_frame_count(6)
    widget.set_visible_range(0, 5)
    widget.set_current_frame(1)

    clip_slice = next(
        track_slice
        for track_slice in widget.track_layer._track_slices
        if track_slice.descriptor.track_id == "builtin.media_clips"
    )

    assert [item.metadata["clip_id"] for item in clip_slice.items] == [
        "media_clip_000000",
        "media_clip_000001",
    ]
    assert clip_slice.items[1].metadata["kind"] == "media_clip"
    assert widget.timeline_canvas._clip_spans == tuple(
        (item.start_frame, item.end_frame, item.color) for item in clip_slice.items)
    assert clip_slice.items[0].color != clip_slice.items[1].color
    assert widget.track_empty_state_label.isHidden()
    widget.set_media_clip_lane_visible(False)
    assert not widget.timeline_canvas._clip_spans


def test_advanced_timeline_emits_remove_request_for_media_clip_payload():
    widget = CVAdvancedTimelineWidget(frame_source=_MediaClipFrameSource())
    widget.set_frame_count(6)
    clip_payload = {
        "kind": "media_clip",
        "clip_id": "media_clip_000001",
        "label": "frames",
    }
    requests: list[object] = []
    widget.timeline_clip_remove_requested.connect(requests.append)

    widget.request_timeline_clip_removal(clip_payload)

    assert requests == [clip_payload]
    assert widget._state.status_message == "Удаление клипа с таймлайна: frames"


def test_advanced_timeline_emits_clear_media_request():
    widget = CVAdvancedTimelineWidget(frame_source=_MediaClipFrameSource())
    widget.set_frame_count(6)
    requests: list[bool] = []
    widget.timeline_media_clear_requested.connect(lambda: requests.append(True))

    widget.request_timeline_media_clear()

    assert requests == [True]
    assert widget._state.status_message == "Очистка таймлайна от видео и изображений"


def test_advanced_timeline_emits_delete_selected_request():
    widget = CVAdvancedTimelineWidget(frame_source=_MediaClipFrameSource())
    widget.set_frame_count(6)
    requests: list[bool] = []
    widget.delete_selected_frames_requested.connect(lambda: requests.append(True))

    widget.request_selected_timeline_delete({"selection_id": "sel_001"})

    assert requests == [True]
    assert widget._state.status_message == "Удаление выделенного фрагмента"


def test_advanced_timeline_emits_reorder_request_for_media_clip_payload():
    widget = CVAdvancedTimelineWidget(frame_source=_MediaClipFrameSource())
    widget.set_frame_count(6)
    clip_payload = {
        "kind": "media_clip",
        "clip_id": "media_clip_000001",
        "label": "frames",
        "target_index": 0,
    }
    requests: list[object] = []
    widget.timeline_clip_reorder_requested.connect(requests.append)

    widget.request_timeline_clip_reorder(clip_payload)

    assert requests == [clip_payload]
    assert widget._state.status_message == "Перемещение клипа на таймлайне: frames"


def test_advanced_timeline_action_track_click_jumps_to_action_frame():
    widget = CVAdvancedTimelineWidget(frame_source=_ActionFrameSource())
    widget.resize(640, 240)
    widget.track_layer.resize(640, 64)
    widget.set_frame_count(12)
    widget.set_visible_range(0, 11)
    widget.set_current_frame(0)
    action_slice = next(
        track_slice
        for track_slice in widget.track_layer._track_slices
        if track_slice.descriptor.track_id == "builtin.action_sequence"
    )
    action_item = next(
        item
        for item in action_slice.items
        if item.anchor_frame == 2 and item.label == "action"
    )
    _track_slice, _row_rect, content_rect = widget.track_layer._iter_track_layouts()[0]
    click_position = widget.track_layer._build_interval_item_rect(
        action_item,
        content_rect,
    ).center()
    requested_frames: list[int] = []
    changed_frames: list[int] = []
    clicked_items: list[tuple[str, object]] = []
    widget.go_to_frame_requested.connect(requested_frames.append)
    widget.timeline_changed.connect(changed_frames.append)
    widget.track_item_clicked.connect(
        lambda track_id, payload: clicked_items.append((track_id, payload))
    )

    widget.track_layer.mousePressEvent(_track_mouse_press(click_position))

    assert widget._state.current_frame == 2
    assert requested_frames == [2]
    assert changed_frames == [2]
    assert clicked_items == [
        (
            "builtin.action_sequence",
            {
                "kind": "action_sequence",
                "action_id": "act_000001",
                "phase": "action",
                "start_frame": 2,
                "end_frame": 2,
            },
        )
    ]


def test_advanced_timeline_action_track_payload_includes_candidate_bbox():
    widget = CVAdvancedTimelineWidget(frame_source=_ActionCvFrameSource())
    widget.resize(640, 240)
    widget.track_layer.resize(640, 64)
    widget.set_frame_count(12)
    widget.set_visible_range(0, 11)
    widget.set_current_frame(0)
    action_slice = next(
        track_slice
        for track_slice in widget.track_layer._track_slices
        if track_slice.descriptor.track_id == "builtin.action_sequence"
    )
    action_item = next(
        item
        for item in action_slice.items
        if item.anchor_frame == 2 and item.label == "action"
    )

    payload = dict(action_item.metadata)

    assert payload["kind"] == "action_cv"
    assert payload["action_id"] == "act_000001"
    assert payload["candidate_id"] == "cand_000001"
    assert payload["candidates_total"] == 2
    assert payload["primary_candidate_bbox"] == {
        "x": 5,
        "y": 3,
        "width": 12,
        "height": 7,
        "space": "capture_frame_px",
    }


def test_advanced_timeline_navigation_strip_fills_visible_range_when_viewport_allows():
    widget = CVAdvancedTimelineWidget(frame_source=_FrameSource(frame_count=24))
    widget.resize(1800, 240)
    widget.timeline_canvas.resize(1800, 60)
    widget.set_frame_count(24)
    widget.set_current_frame(8)
    widget.set_zoom_level(1.0)
    widget.set_visible_range(0, 11)
    rect = widget.timeline_canvas._timeline_rect()
    tiles = widget.timeline_canvas._tile_frames(rect)

    assert len(tiles) >= 12


def test_advanced_timeline_navigation_strip_packs_without_gaps_when_filled():
    widget = CVAdvancedTimelineWidget(frame_source=_FrameSource(frame_count=60))
    widget.resize(640, 240)
    widget.timeline_canvas.resize(640, 60)
    widget.set_frame_count(24)
    widget.set_visible_range(0, 11)

    rects = [
        tile_rect
        for tile_rect, _frame_index in widget.timeline_canvas._tile_frames(
            widget.timeline_canvas._timeline_rect()
        )
    ]

    assert len(rects) >= 2
    assert abs(rects[1].left() - rects[0].right() - 1.0) < 0.01


def test_advanced_timeline_navigation_strip_density_respects_viewport_width():
    widget = CVAdvancedTimelineWidget(frame_source=_FrameSource(frame_count=24))
    widget.set_frame_count(24)
    widget.set_current_frame(8)
    widget.set_zoom_level(3.5)

    widget.resize(320, 240)
    widget.timeline_canvas.resize(320, 60)
    widget.set_visible_range(0, 11)
    narrow_tiles = widget.timeline_canvas._tile_frames(
        widget.timeline_canvas._timeline_rect()
    )

    widget.resize(1280, 240)
    widget.timeline_canvas.resize(1280, 60)
    widget.set_visible_range(0, 11)
    wide_tiles = widget.timeline_canvas._tile_frames(
        widget.timeline_canvas._timeline_rect()
    )

    assert len(narrow_tiles) < len(wide_tiles)


def test_advanced_timeline_navigation_strip_keeps_images_on_their_frames_while_scrolling():
    strip = TimelineNavigationStrip(thumbnail_source=_FrameSource(frame_count=120))
    strip.resize(640, 60)
    strip.set_frame_count(120)
    strip.set_visible_range(0, 47)
    rect = strip._timeline_rect()
    pixels_per_frame = strip._pixels_per_frame(rect)
    assert pixels_per_frame < strip._individual_cell_width(rect)  # one image stands for a run of frames
    tiles = strip._tile_frames(rect)
    frames = [frame for _rect, frame in tiles]
    run = frames[1] - frames[0]
    assert run > 1 and frames == list(range(0, 48, run))
    # An image starts at the boundary of the frame it shows.
    assert all(abs(tile.left() - 0.5 - strip._edge_x(frame)) < 0.01 for tile, frame in tiles)

    strip.set_visible_range(1, 48)
    shifted = strip._tile_frames(strip._timeline_rect())
    # Scrolling by one frame moves the images with their frames instead of
    # choosing other frames for them.
    assert [frame for _rect, frame in shifted][:len(frames)] == frames
    assert all(abs(after.left() - (before.left() - pixels_per_frame)) < 0.01
               for (before, _a), (after, _b) in zip(tiles, shifted))


def test_advanced_timeline_navigation_strip_ruler_scales_with_zoom():
    widget = CVAdvancedTimelineWidget(frame_source=_FrameSource(frame_count=120))
    widget.resize(640, 240)
    widget.timeline_canvas.resize(640, 60)
    widget.set_frame_count(120)
    widget.set_visible_range(0, 59)
    low_zoom_ticks = widget.timeline_canvas._build_ruler_ticks(
        widget.timeline_canvas._timeline_rect()
    )

    widget.set_visible_range(0, 11)
    high_zoom_ticks = widget.timeline_canvas._build_ruler_ticks(
        widget.timeline_canvas._timeline_rect()
    )

    low_major = [frame for frame, _x, is_major, _label in low_zoom_ticks if is_major]
    high_major = [frame for frame, _x, is_major, _label in high_zoom_ticks if is_major]

    assert len(high_major) >= len(low_major)


def test_advanced_timeline_navigation_strip_hides_overlapping_ruler_labels():
    strip = TimelineNavigationStrip(thumbnail_source=_FrameSource(frame_count=240))
    strip.resize(320, 60)
    strip.set_frame_count(240)
    strip.set_visible_range(0, 59)

    visible_labels = strip._visible_ruler_labels(strip._timeline_rect())

    assert visible_labels
    for (_x1, _label1, rect1), (_x2, _label2, rect2) in zip(
        visible_labels,
        visible_labels[1:],
    ):
        assert rect1.right() + 4.0 < rect2.left()


def test_advanced_timeline_navigation_strip_uses_compact_ruler_labels():
    strip = TimelineNavigationStrip(thumbnail_source=_FrameSource(frame_count=240))
    strip.resize(640, 60)
    strip.set_frame_count(240)
    strip.set_visible_range(0, 59)

    visible_labels = strip._visible_ruler_labels(strip._timeline_rect())

    assert visible_labels
    assert all(label.isdigit() for _x, label, _rect in visible_labels)


def test_advanced_timeline_navigation_strip_keeps_ruler_labels_above_compact_thumbnails():
    strip = TimelineNavigationStrip(thumbnail_source=_FrameSource(frame_count=240))
    strip.resize(640, 44)
    strip.set_compact_mode(True)
    strip.set_frame_count(240)
    strip.set_visible_range(0, 59)

    assert strip._visible_ruler_labels(strip._timeline_rect())


def test_advanced_timeline_can_disable_filmstrip_via_widget_api():
    widget = CVAdvancedTimelineWidget(settings=TimelineModuleSettings(presentation_mode="expanded"), frame_source=_FrameSource())
    widget.set_frame_count(12)
    widget.set_current_frame(3)

    assert widget.timeline_canvas._thumbnail_source_ready() is True

    widget.set_filmstrip_enabled(False)

    assert widget.track_layer._track_slices == []
    assert widget.timeline_canvas._thumbnail_source_ready() is False


def test_advanced_timeline_can_disable_filmstrip_via_settings_snapshot():
    widget = CVAdvancedTimelineWidget(frame_source=_FrameSource())
    widget.apply_settings_snapshot(
        {
            "implementation": "advanced",
            "advanced_enabled": True,
            "show_filmstrip": False,
        }
    )
    widget.set_frame_count(12)
    widget.set_current_frame(3)

    assert widget.track_layer._track_slices == []
    assert widget.timeline_canvas._thumbnail_source_ready() is False


def test_advanced_timeline_video_filmstrip_prefetch_requests_async_frames_without_sync_get():
    frame_source = _VideoFrameSource()
    widget = CVAdvancedTimelineWidget(settings=TimelineModuleSettings(presentation_mode="expanded"), frame_source=frame_source)
    widget.set_frame_count(12)

    widget.prepare_timeline_thumbnails(0, 11, step=1)

    assert frame_source.calls == []
    assert frame_source.requests == []

    thumbnail = widget.get_timeline_thumbnail(
        5,
        thumbnail_width=64,
        thumbnail_height=24,
        allow_sync=False,
    )

    assert thumbnail is None
    assert frame_source.requests
    assert widget.is_timeline_frame_loading(frame_source.requests[0]) is True
    state = widget.get_external_frame_state(frame_source.requests[0])
    assert state["state"] == "queued"

    widget.prepare_timeline_thumbnails(0, 11, step=1)
    widget.get_timeline_thumbnail(
        6,
        thumbnail_width=64,
        thumbnail_height=24,
        allow_sync=False,
    )

    assert frame_source.requests == [5]
    assert widget.has_timeline_filmstrip_enabled() is True
    assert widget.timeline_canvas._thumbnail_source_ready() is True


def test_advanced_timeline_video_missing_thumbnail_is_not_cached_as_final_empty():
    frame_source = _CachedVideoFrameSource()
    widget = CVAdvancedTimelineWidget(frame_source=frame_source)
    widget.set_frame_count(12)
    frame_source.requests.clear()

    assert (
        widget.get_timeline_thumbnail(5, thumbnail_width=64, thumbnail_height=24)
        is None
    )

    assert frame_source.requests == [5]
    assert widget._frame_thumbnail_cache == OrderedDict()

    frame_source.cached_frames[5] = frame_source._build_frame(5)
    frame_source.states[5] = {
        "frame_index": 5,
        "state": "ready",
        "error": "",
    }
    widget._on_external_frame_ready(5)

    thumbnail = widget.get_timeline_thumbnail(
        5,
        thumbnail_width=64,
        thumbnail_height=24,
    )

    assert thumbnail is not None
    assert frame_source.requests == [5]


def test_advanced_timeline_uses_qimage_cache_before_pixmap_for_video_thumbnail():
    frame_source = _CachedVideoFrameSource()
    image = QImage(80, 45, QImage.Format.Format_RGB32)
    image.fill(QColor(35, 95, 145))
    frame_source.cached_images[5] = image
    widget = CVAdvancedTimelineWidget(frame_source=frame_source)
    widget.set_frame_count(12)
    frame_source.requests.clear()

    thumbnail = widget.get_timeline_thumbnail(
        5,
        thumbnail_width=64,
        thumbnail_height=24,
    )

    assert thumbnail is not None
    assert frame_source.image_cache_lookups == [5]
    assert frame_source.pixmap_cache_lookups == []
    assert frame_source.calls == []
    assert frame_source.requests == []


def test_advanced_timeline_video_thumbnail_cache_survives_other_frame_ready():
    frame_source = _CachedVideoFrameSource()
    frame_source.cached_frames[2] = frame_source._build_frame(2)
    widget = CVAdvancedTimelineWidget(frame_source=frame_source)
    widget.set_frame_count(12)
    frame_source.requests.clear()

    first = widget.get_timeline_thumbnail(2, thumbnail_width=64, thumbnail_height=24)
    frame_source.cached_frames.clear()
    widget._on_external_frame_ready(4)
    second = widget.get_timeline_thumbnail(2, thumbnail_width=64, thumbnail_height=24)

    assert first is not None
    assert second is first
    assert 2 not in frame_source.requests


def test_advanced_timeline_external_frame_state_updates_loading_and_failed_tiles():
    frame_source = _VideoFrameSource()
    widget = CVAdvancedTimelineWidget(frame_source=frame_source)
    widget.set_frame_count(12)

    widget._on_external_frame_state_changed(
        {"frame_index": 4, "state": "decoding", "error": ""}
    )

    assert widget.is_timeline_frame_loading(4) is True

    widget._on_external_frame_state_changed(
        {"frame_index": 4, "state": "failed", "error": "decode failed"}
    )

    assert widget.is_timeline_frame_loading(4) is False
    assert widget.get_timeline_frame_error(4) == "decode failed"

    widget._on_external_frame_ready(4)

    assert widget.get_timeline_frame_error(4) == ""


def test_advanced_timeline_external_frame_state_repaints_without_full_refresh():
    frame_source = _VideoFrameSource()
    widget = CVAdvancedTimelineWidget(frame_source=frame_source)
    widget.set_frame_count(12)

    def fail_refresh() -> None:
        raise AssertionError("external frame state must not run full timeline refresh")

    widget._refresh_ui = fail_refresh

    widget._on_external_frame_state_changed(
        {"frame_index": 4, "state": "decoding", "error": ""}
    )

    assert widget.is_timeline_frame_loading(4) is True


def test_advanced_timeline_thumbnail_cache_reuses_existing_image_and_invalidates_on_source_change():
    frame_source = _FrameSource()
    widget = CVAdvancedTimelineWidget(frame_source=frame_source)
    widget.set_frame_count(12)
    initial_call_count = frame_source.calls.count(2)

    first = widget.get_timeline_thumbnail(2, thumbnail_width=64, thumbnail_height=24)
    second = widget.get_timeline_thumbnail(2, thumbnail_width=64, thumbnail_height=24)

    assert first is not None
    assert second is first
    assert frame_source.calls.count(2) == initial_call_count + 1

    widget.set_source_type("image_series")
    third = widget.get_timeline_thumbnail(2, thumbnail_width=64, thumbnail_height=24)

    assert third is not None
    assert frame_source.calls.count(2) >= initial_call_count + 2


def test_every_cell_of_a_mixed_timeline_gets_its_picture(qtbot):
    source = _MixedFrameSource()
    widget = CVAdvancedTimelineWidget(settings=TimelineModuleSettings(presentation_mode="expanded"), frame_source=source)
    qtbot.addWidget(widget)
    widget.resize(1500, 260)
    widget.set_frame_count(12)
    widget.show()
    strip = widget.timeline_canvas
    frames = [frame for _rect, frame in strip._tile_frames(strip._timeline_rect())]
    assert len(frames) == 12

    def filled():
        rect = strip._timeline_rect()
        return all(strip._get_thumbnail(frame, rect) is not None for frame in frames)

    qtbot.waitUntil(filled, timeout=4000)
    assert all(source.is_video_frame(frame) for frame in source.requests)  # Pictures never go to the decoder.
    assert not widget._pending_external_frames
    widget.cleanup()


def test_advanced_timeline_footer_keeps_frame_zoom_and_status_feedback():
    widget = CVAdvancedTimelineWidget(settings=TimelineModuleSettings(presentation_mode="compact"))
    widget.set_frame_count(120)
    widget.set_current_frame(17)
    widget.set_zoom_level(4.0)
    widget.set_ready(True)
    widget.set_status_message("Интервал сохранён")

    assert widget.frame_badge.frame_spin.value() == 18
    assert widget.frame_badge.total_label.text() == "/ 120"
    # The factor is read where the scale is set; a ready timeline adds no label.
    assert widget.zoom_controls.zoom_text() == "4.00×"
    assert widget.zoom_controls.zoom_slider.toolTip() == "Масштаб таймлайна: 4.00×"
    assert widget.status_bar.ready_label.isHidden()
    assert widget.status_bar.message_label.text() == "Интервал сохранён"
    # A compact strip has no room for a sentence: the message is behind an information mark.
    indicator = widget.status_bar.message_button
    assert not widget.status_bar.isHidden() and not indicator.isHidden()
    assert widget.status_bar.message_label.isHidden()
    assert "Интервал сохранён" in indicator.toolTip() and indicator.accessibleName()
    assert "Готов" in widget.status_bar.toolTip()
    widget.set_status_message("")
    assert widget.status_bar.isHidden()
    widget.set_ready(False)
    assert not widget.status_bar.isHidden() and widget.status_bar.ready_label.text() == "Запуск"


def test_advanced_timeline_zoom_slider_changes_zoom_without_moving_playhead():
    widget = CVAdvancedTimelineWidget(frame_source=_FrameSource(frame_count=120))
    widget.resize(640, 240)
    widget.timeline_canvas.resize(640, 60)
    widget.set_frame_count(120)
    widget.set_current_frame(60)
    original_frame = widget._state.current_frame
    original_zoom = widget._state.zoom_level

    widget.zoom_controls.zoom_slider.setValue(850)

    assert widget._state.current_frame == original_frame
    assert widget._state.zoom_level > original_zoom
    assert (
        widget._state.visible_start_frame
        <= original_frame
        <= widget._state.visible_end_frame
    )


def test_advanced_timeline_fit_button_returns_visible_range_to_window():
    widget = CVAdvancedTimelineWidget(frame_source=_FrameSource(frame_count=120))
    widget.set_frame_count(120)
    widget.set_current_frame(60)
    widget.set_zoom_level(6.0)

    widget.zoom_controls.fit_content_button.click()

    assert widget._state.visible_start_frame == 0
    assert widget._state.visible_end_frame == 119
    assert widget._state.current_frame == 60


def test_advanced_timeline_horizontal_range_slider_shows_only_when_overflowing():
    widget = CVAdvancedTimelineWidget(settings=TimelineModuleSettings(presentation_mode="expanded"), frame_source=_FrameSource(frame_count=120))
    widget.set_frame_count(120)
    widget.set_current_frame(60)

    assert widget.timeline_range_scrollbar.isHidden()

    widget.set_zoom_level(6.0)
    visible_span = (
        widget._state.visible_end_frame - widget._state.visible_start_frame + 1
    )

    assert not widget.timeline_range_scrollbar.isHidden()
    assert widget.timeline_range_scrollbar.pageStep() == visible_span
    assert widget.timeline_range_scrollbar.maximum() == 120 - visible_span
    assert widget.timeline_range_scrollbar.value() == widget._state.visible_start_frame

    widget.fit_to_content()

    assert widget.timeline_range_scrollbar.isHidden()


def test_advanced_timeline_horizontal_range_slider_pans_visible_window():
    widget = CVAdvancedTimelineWidget(frame_source=_FrameSource(frame_count=120))
    widget.set_frame_count(120)
    widget.set_current_frame(60)
    widget.set_zoom_level(6.0)
    original_frame = widget._state.current_frame
    visible_span = (
        widget._state.visible_end_frame - widget._state.visible_start_frame + 1
    )
    new_start = min(
        widget.timeline_range_scrollbar.maximum(),
        widget._state.visible_start_frame + 7,
    )

    widget.timeline_range_scrollbar.setValue(new_start)

    assert widget._state.current_frame == original_frame
    assert widget._state.visible_start_frame == new_start
    assert widget._state.visible_end_frame == new_start + visible_span - 1


def test_advanced_timeline_ctrl_wheel_zooms_around_cursor_anchor():
    widget = CVAdvancedTimelineWidget(frame_source=_FrameSource(frame_count=120))
    widget.resize(640, 240)
    widget.timeline_canvas.resize(640, 60)
    widget.set_frame_count(120)
    widget.set_current_frame(60)
    widget.set_zoom_level(6.0)
    rect = widget.timeline_canvas._timeline_rect()
    anchor_ratio = 0.25
    anchor_frame = widget.navigation.anchor_frame(anchor_ratio)
    old_visible_span = (
        widget._state.visible_end_frame - widget._state.visible_start_frame + 1
    )
    event = _timeline_wheel(
        QPointF(rect.left() + rect.width() * anchor_ratio, rect.center().y()),
        Qt.KeyboardModifier.ControlModifier,
        120,
    )

    QApplication.sendEvent(widget.timeline_canvas, event)
    assert event.isAccepted()

    new_visible_span = (
        widget._state.visible_end_frame - widget._state.visible_start_frame + 1
    )
    assert new_visible_span < old_visible_span
    assert abs(widget.navigation.anchor_frame(anchor_ratio) - anchor_frame) <= 1


def test_advanced_timeline_plain_wheel_pans_visible_range():
    widget = CVAdvancedTimelineWidget(frame_source=_FrameSource(frame_count=120))
    widget.resize(640, 240)
    widget.timeline_canvas.resize(640, 60)
    widget.set_frame_count(120)
    widget.set_current_frame(60)
    widget.set_zoom_level(6.0)
    start_before = widget._state.visible_start_frame
    event = _timeline_wheel(
        QPointF(widget.timeline_canvas.width() / 2.0, 20.0),
        Qt.KeyboardModifier.NoModifier,
        -120,
    )

    QApplication.sendEvent(widget.timeline_canvas, event)
    assert event.isAccepted()

    assert widget._state.visible_start_frame > start_before


def test_advanced_timeline_compact_mode_compresses_footer_presentation():
    widget = CVAdvancedTimelineWidget()
    widget.set_frame_count(12)
    widget.set_current_frame(3)
    widget.set_compact_mode(True)

    assert widget.frame_badge.frame_spin.value() == 4
    assert widget.frame_badge.total_label.text() == "/ 12"
    assert "Backend:" in widget.status_bar.toolTip()
    widget.set_status_message("Интервал сохранён")
    # Compact strips keep feedback in the tooltip instead of one more label.
    assert widget.status_bar.message_label.isHidden()
    assert not widget.status_bar.message_button.isHidden()
    assert "Интервал сохранён" in widget.status_bar.toolTip()
    widget.set_compact_mode(False)
    assert not widget.status_bar.message_label.isHidden()
    assert widget.status_bar.message_button.isHidden()
    assert widget.frame_badge.frame_spin.value() == 4


def test_advanced_timeline_compact_mode_reduces_filmstrip_height():
    widget = CVAdvancedTimelineWidget(settings=TimelineModuleSettings(presentation_mode="expanded"), frame_source=_FrameSource())
    widget.set_frame_count(12)
    widget.set_current_frame(3)

    regular_height = widget.timeline_canvas.sizeHint().height()
    widget.set_compact_mode(True)
    compact_height = widget.timeline_canvas.sizeHint().height()

    assert regular_height == 60
    assert compact_height == 44


def test_advanced_timeline_positions_filmstrip_thumbnails_without_stretching():
    widget = CVAdvancedTimelineWidget(frame_source=_FrameSource(frame_count=24))
    widget.resize(480, 240)
    widget.set_frame_count(24)
    widget.set_zoom_level(1.0)
    widget.timeline_canvas.resize(480, 60)
    widget.set_visible_range(0, 11)

    tiles = widget.timeline_canvas._tile_frames(widget.timeline_canvas._timeline_rect())
    rects = [tile_rect for tile_rect, _frame_index in tiles]
    first_rect = rects[0]
    second_rect = rects[1]

    assert abs(first_rect.width() - second_rect.width()) < 0.01
    assert second_rect.center().x() > first_rect.center().x()


def test_advanced_timeline_sparse_range_shows_each_frame_once_without_stretching():
    strip = TimelineNavigationStrip(thumbnail_source=_FrameSource(frame_count=3))
    strip.resize(1280, 60)
    strip.set_frame_count(3)
    strip.set_visible_range(0, 2)
    rect = strip._timeline_rect()

    tiles = strip._tile_frames(rect)
    frames = [frame_index for _tile_rect, frame_index in tiles]
    assert frames == [0, 1, 2]
    for tile, frame in tiles:
        assert strip.frame_marker_rect(frame).contains(tile.center())
    assert all(tile.width() <= strip._thumbnail_width(rect) for tile, _ in tiles)


def test_advanced_timeline_render_does_not_request_repeated_sparse_thumbnails():
    frame_source = _FrameSource(frame_count=3)
    widget = CVAdvancedTimelineWidget(settings=TimelineModuleSettings(presentation_mode="expanded"), frame_source=frame_source)
    widget.resize(1280, 240)
    widget.timeline_canvas.resize(1280, 60)
    widget.set_frame_count(3)
    widget.set_visible_range(0, 2)
    frame_source.calls.clear()
    image = QImage(1280, 60, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)

    widget.timeline_canvas.render(image)

    assert frame_source.calls == []
    assert len(widget._thumbnail_request_queue) == 0

    widget._prepare_scheduled_timeline_thumbnails()

    assert frame_source.calls == []
    assert len(widget._thumbnail_request_queue) == 3

    widget._pump_thumbnail_queue()

    assert frame_source.calls == [0, 1, 2]


def test_advanced_timeline_drops_stale_thumbnail_queue_after_visible_range_changes():
    frame_source = _FrameSource(frame_count=20)
    widget = CVAdvancedTimelineWidget(settings=TimelineModuleSettings(presentation_mode="expanded"), frame_source=frame_source)
    widget.resize(640, 240)
    widget.timeline_canvas.resize(640, 60)
    widget.set_frame_count(20)
    widget.set_visible_range(0, 4)
    widget._thumbnail_request_queue.clear()
    frame_source.calls.clear()

    widget._prepare_scheduled_timeline_thumbnails()

    assert widget._thumbnail_request_queue
    queued_generation = widget._thumbnail_visible_generation

    widget.set_visible_range(10, 14)

    assert widget._thumbnail_visible_generation > queued_generation
    widget._pump_thumbnail_queue()

    assert frame_source.calls == []
    assert len(widget._thumbnail_request_queue) == 0


def test_advanced_timeline_navigation_paint_does_not_request_video_thumbnails():
    frame_source = _VideoFrameSource()
    widget = CVAdvancedTimelineWidget(settings=TimelineModuleSettings(presentation_mode="expanded"), frame_source=frame_source)
    widget.resize(1280, 240)
    widget.timeline_canvas.resize(1280, 60)
    widget.set_frame_count(12)
    widget.set_visible_range(0, 11)
    frame_source.requests.clear()
    image = QImage(1280, 60, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)

    widget.timeline_canvas.render(image)

    assert frame_source.requests == []
    assert len(widget._thumbnail_request_queue) == 0

    widget._prepare_scheduled_timeline_thumbnails()

    assert frame_source.requests
    assert widget._state.current_frame not in frame_source.requests


def test_advanced_timeline_retries_rejected_video_thumbnail_requests():
    frame_source = _RejectingVideoFrameSource()
    widget = CVAdvancedTimelineWidget(settings=TimelineModuleSettings(presentation_mode="expanded"), frame_source=frame_source)
    widget.resize(1280, 240)
    widget.timeline_canvas.resize(1280, 60)
    widget.set_frame_count(12)
    widget.set_visible_range(0, 11)
    frame_source.requests.clear()

    widget._prepare_scheduled_timeline_thumbnails()
    first_requests = list(frame_source.requests)

    assert first_requests
    assert widget._pending_external_frames == set()

    widget._prepare_scheduled_timeline_thumbnails()

    assert len(frame_source.requests) > len(first_requests)
    assert widget._pending_external_frames == set()


def test_advanced_timeline_navigation_strip_marks_action_cv_processed_frames():
    widget = CVAdvancedTimelineWidget(frame_source=_ActionCvFrameSource())
    widget.resize(640, 240)
    widget.timeline_canvas.resize(640, 60)
    widget.set_frame_count(12)
    widget.set_visible_range(0, 11)

    highlights = widget.timeline_canvas._action_cv_frame_highlights()

    assert highlights[2]["action_id"] == "act_000001"
    assert highlights[2]["candidate_id"] == "cand_000001"


def test_capture_model_maps_action_cv_status_projection_to_frame_overlay():
    model = ScreenCaptureModel()
    try:
        model.action_frame_index.append(
            {
                "frame_index": 2,
                "frame_id": "frm_000003",
                "action_id": "act_000001",
                "event_id": "evt_000001",
                "phase": "action",
                "event_type": "mouse_click",
            }
        )
        model.set_action_cv_status_projection(
            {
                "items": [
                    {
                        "action_id": "act_000001",
                        "status": "needs_review",
                        "label": "Needs review",
                        "color_token": "accent",
                        "primary_candidate_id": "cand_000001",
                        "candidates_total": 1,
                        "metadata": {
                            "primary_candidate_frame_phase": "action",
                            "primary_candidate_bbox": {
                                "x": 4,
                                "y": 5,
                                "width": 6,
                                "height": 7,
                            },
                        },
                    }
                ]
            }
        )

        overlay = model.get_action_cv_overlay_for_frame(2)
        highlights = model.get_action_cv_frame_highlights()
    finally:
        model.cleanup()

    assert overlay["action_id"] == "act_000001"
    assert overlay["candidate_id"] == "cand_000001"
    assert overlay["primary_candidate_bbox"]["width"] == 6
    assert highlights[2]["candidate_on_current_phase"] is True


def test_advanced_timeline_centers_navigation_tiles_on_represented_frames():
    widget = CVAdvancedTimelineWidget(frame_source=_FrameSource(frame_count=60))
    widget.resize(640, 240)
    widget.timeline_canvas.resize(640, 60)
    widget.set_frame_count(60)
    widget.set_visible_range(0, 11)
    tiles = widget.timeline_canvas._tile_frames(widget.timeline_canvas._timeline_rect())

    for tile_rect, frame_index in tiles:
        expected_frame = widget.timeline_canvas._frame_from_x(tile_rect.center().x())
        assert frame_index == expected_frame


def test_advanced_timeline_uses_navigation_strip_as_primary_surface():
    widget = CVAdvancedTimelineWidget(frame_source=_FrameSource(frame_count=24))
    widget.resize(640, 240)
    widget.set_frame_count(24)
    widget.set_visible_range(0, 11)

    assert isinstance(widget.timeline_canvas, TimelineNavigationStrip)
    assert widget.track_layer.isHidden()


def test_advanced_timeline_builds_navigation_strip_rect_inside_bounds():
    widget = CVAdvancedTimelineWidget(frame_source=_FrameSource())
    widget.timeline_canvas.resize(480, 60)

    content_rect = widget.timeline_canvas._timeline_rect()
    row_rect = widget.timeline_canvas.rect()

    assert content_rect.left() > row_rect.left()
    assert content_rect.right() < row_rect.right()
    assert content_rect.top() >= row_rect.top()
    assert content_rect.bottom() <= row_rect.bottom()


def test_advanced_timeline_builds_playhead_head_inside_navigation_strip():
    widget = CVAdvancedTimelineWidget(frame_source=_FrameSource())
    head = widget.timeline_canvas._build_playhead_head(120.0, 20.0)

    assert isinstance(head, QPolygonF)
    assert len(head) == 3
    assert head[0].x() == 120.0
    assert head[0].y() == 20.0
    assert head[1].y() > head[0].y()
    assert head[2].y() > head[0].y()


def test_advanced_timeline_renders_navigation_strip_without_paint_crash():
    widget = CVAdvancedTimelineWidget(settings=TimelineModuleSettings(presentation_mode="expanded"), frame_source=_FrameSource(frame_count=24))
    widget.resize(640, 240)
    widget.timeline_canvas.resize(640, 60)
    widget.set_frame_count(24)
    widget.set_visible_range(0, 11)
    widget.set_current_frame(5)
    _APP.processEvents()

    image = QImage(640, 60, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)

    widget.timeline_canvas.render(image)

    assert not image.isNull()
    assert widget.timeline_canvas._thumbnail_source_ready() is True


def test_advanced_timeline_builds_navigation_strip_tiles_for_visible_range():
    widget = CVAdvancedTimelineWidget(frame_source=_FrameSource(frame_count=24))
    widget.set_frame_count(24)
    widget.timeline_canvas.resize(640, 60)
    widget.set_visible_range(0, 11)

    tiles = widget.timeline_canvas._tile_frames(widget.timeline_canvas._timeline_rect())

    assert tiles
    assert 0 <= tiles[0][1] <= 11
    assert 0 <= tiles[-1][1] <= 11
    assert tiles[0][1] <= tiles[-1][1]


def test_advanced_timeline_uses_localized_transport_and_selection_texts():
    widget = CVAdvancedTimelineWidget()

    assert widget.transport_bar.record_button.accessibleName() == "Запись"
    assert widget.selection_toolbar.focus_action.text() == "Показать активный интервал целиком"
    assert widget.selection_toolbar.clear_action.text() == "Очистить выделение"
    assert widget.selection_toolbar.actions_button.accessibleName() == "Действия с интервалами"
    assert not widget.selection_toolbar.focus_action.isEnabled()
    assert not widget.selection_toolbar.actions_button.isHidden()
    assert (
        widget.selection_toolbar.clear_action
        in widget.selection_toolbar.actions_button.menu().actions()
    )
    assert not widget.selection_toolbar.clear_action.isEnabled()
    widget.apply_interval_selection_snapshot(_single_selection_snapshot())
    assert widget.selection_toolbar.focus_action.isEnabled()
    assert widget.selection_toolbar.clear_action.isEnabled()
    widget.selection_toolbar.clear_action.trigger()
    assert widget.get_interval_selection_snapshot().selections == ()

    assert widget.selection_list_editor.undo_button.text() == "Отменить"
    assert widget.selection_list_editor.redo_button.text() == "Повторить"
    assert widget.selection_list_editor.duplicate_button.text() == "Дублировать"
    assert widget.selection_list_editor.split_button.text() == "Разделить"
    assert widget.selection_list_editor.merge_button.text() == "Объединить"
    assert widget.selection_list_editor.undo_button.toolTip() == (
        "Отменить последнее изменение интервалов (Ctrl+Z)"
    )
    assert widget.selection_list_editor.redo_button.toolTip() == (
        "Повторить последнее изменение интервалов (Ctrl+Y, Ctrl+Shift+Z)"
    )
    assert widget.selection_list_editor.duplicate_button.toolTip() == (
        "Дублировать активный интервал (Ctrl+D)"
    )
    assert widget.selection_list_editor.split_button.toolTip() == (
        "Разделить активный интервал по текущему кадру (Ctrl+E)"
    )
    assert widget.selection_list_editor.merge_button.toolTip() == (
        "Объединить активный интервал с соседними (Ctrl+M)"
    )
    assert widget.selection_list_editor.remove_button.toolTip() == (
        "Удалить активный интервал (Del)"
    )
    assert widget.selection_list_editor.apply_button.text() == "Сохранить сейчас"
    assert widget.zoom_controls.fit_content_button.accessibleName() == "В окно"
    assert [action.text() for action in widget.zoom_controls.zoom_menu.actions()] == [
        "Вписать весь таймлайн в ширину окна",
        "Приблизить область вокруг текущего кадра",
        "Вернуть масштаб по умолчанию",
    ]
    assert widget.zoom_controls.zoom_slider.accessibleName() == "Масштаб таймлайна"
    assert widget.zoom_controls.zoom_slider.toolTip().startswith("Масштаб таймлайна: ")
    assert widget.timeline_range_scrollbar.toolTip() == (
        "Прокрутить видимый диапазон таймлайна"
    )


def test_advanced_timeline_retranslates_existing_widget_to_english_and_chinese():
    widget = CVAdvancedTimelineWidget()
    widget.apply_interval_selection_snapshot(TimelineSelectionSnapshot())
    widget.set_ready(True)
    english = QTranslator()
    chinese = QTranslator()
    assert english.load(str(Path("i18n/en_US_auto.qm").resolve()))
    assert chinese.load(str(Path("i18n/zh_CN_auto.qm").resolve()))
    status_events = []
    widget.status_message_changed.connect(status_events.append)
    widget.set_status_message("already-rendered transient status")
    status_events.clear()

    try:
        _APP.installTranslator(english)
        widget.retranslate_ui()
        assert widget._state.status_message == ""
        assert status_events == []
        assert widget.selection_toolbar.summary_text() == "No selection"
        assert "No selection" in widget.selection_toolbar.actions_button.toolTip()
        assert widget.frame_badge.frame_label.text() == "Frame"
        assert widget.zoom_controls.fit_content_button.accessibleName() == "Fit"
        assert "Advanced timeline" in widget.status_bar.toolTip()
        assert "Ready" in widget.status_bar.toolTip()
        assert widget.transport_bar.record_button.accessibleName() == "Recording"
        assert widget.transport_bar.play_button.accessibleName() == "Play"

        _APP.removeTranslator(english)
        _APP.installTranslator(chinese)
        widget.retranslate_ui()
        assert widget.selection_toolbar.summary_text() == "无选择"
        assert "无选择" in widget.selection_toolbar.actions_button.toolTip()
        assert widget.frame_badge.frame_label.text() == "帧"
        assert "高级时间轴" in widget.status_bar.toolTip()
        assert "就绪" in widget.status_bar.toolTip()
        assert widget.transport_bar.record_button.accessibleName() == "正在录制"
        assert widget.transport_bar.play_button.accessibleName() == "播放"
    finally:
        _APP.removeTranslator(english)
        _APP.removeTranslator(chinese)
        widget.deleteLater()
        _APP.processEvents()


def test_advanced_timeline_shortcuts_trigger_duplicate_undo_and_redo():
    widget = CVAdvancedTimelineWidget()
    widget.apply_interval_selection_snapshot(_single_selection_snapshot())
    widget.set_selection_details_expanded(True)

    _emit_selection_shortcut(widget, "Ctrl+D")
    snapshot = widget.get_interval_selection_snapshot()
    assert len(snapshot.selections) == 2
    assert widget._state.status_message == "Интервал дублирован: 8-12"

    _emit_selection_shortcut(widget, "Ctrl+Z")
    snapshot = widget.get_interval_selection_snapshot()
    assert len(snapshot.selections) == 1
    assert widget._state.status_message == "Последнее изменение интервалов отменено."

    _emit_selection_shortcut(widget, "Ctrl+Y")
    snapshot = widget.get_interval_selection_snapshot()
    assert len(snapshot.selections) == 2
    assert widget._state.status_message == "Последнее изменение интервалов повторено."


def test_advanced_timeline_shortcuts_trigger_split_and_merge():
    widget = CVAdvancedTimelineWidget()
    widget.apply_interval_selection_snapshot(_single_selection_snapshot())
    widget.set_frame_count(12)
    widget.set_current_frame(4)
    widget.set_selection_details_expanded(True)

    _emit_selection_shortcut(widget, "Ctrl+E")
    snapshot = widget.get_interval_selection_snapshot()
    assert [
        (
            selection.interval.normalized_start_frame,
            selection.interval.normalized_end_frame,
        )
        for selection in snapshot.selections
    ] == [(2, 3), (4, 6)]
    assert widget._state.status_message == "Интервал разделён по кадру 5."

    _emit_selection_shortcut(widget, "Ctrl+M")
    snapshot = widget.get_interval_selection_snapshot()
    assert [
        (
            selection.interval.normalized_start_frame,
            selection.interval.normalized_end_frame,
        )
        for selection in snapshot.selections
    ] == [(2, 6)]
    assert widget._state.status_message == "Интервалы объединены: 3-7."


def test_advanced_timeline_does_not_hijack_undo_shortcut_while_editing_text(
    monkeypatch,
):
    widget = CVAdvancedTimelineWidget()
    widget.apply_interval_selection_snapshot(_single_selection_snapshot())
    widget.set_selection_details_expanded(True)
    monkeypatch.setattr(
        QApplication,
        "focusWidget",
        staticmethod(lambda: widget.selection_list_editor.label_edit),
    )

    _emit_selection_shortcut(widget, "Ctrl+Z")

    assert len(widget.get_interval_selection_snapshot().selections) == 1
    assert widget._state.status_message == ""


def test_advanced_timeline_delete_shortcut_removes_active_selection():
    widget = CVAdvancedTimelineWidget()
    widget.apply_interval_selection_snapshot(_single_selection_snapshot())
    widget.set_selection_details_expanded(True)

    _emit_selection_shortcut(widget, "Del")

    snapshot = widget.get_interval_selection_snapshot()
    assert snapshot.selections == ()
    assert snapshot.active is None
    assert widget._state.status_message == "Интервал удалён."


def test_advanced_timeline_restores_persisted_selection_snapshot_on_new_widget(
    monkeypatch,
    tmp_path,
):
    state_path = tmp_path / "timeline_selection_state.json"
    monkeypatch.setattr(
        "screen_selector.cv.timeline.selection.persistence.timeline_selection_state_path",
        lambda: state_path,
    )

    first_widget = CVAdvancedTimelineWidget()
    first_widget.apply_interval_selection_snapshot(_single_selection_snapshot())

    assert state_path.exists()

    second_widget = CVAdvancedTimelineWidget()
    restored = second_widget.get_interval_selection_snapshot()

    assert len(restored.selections) == 1
    assert restored.active is not None
    assert restored.active.selection_id == "sel_001"
    assert restored.active.interval.normalized_start_frame == 2
    assert restored.active.interval.normalized_end_frame == 6


def test_advanced_timeline_persists_cleared_selection_state_between_widgets(
    monkeypatch,
    tmp_path,
):
    state_path = tmp_path / "timeline_selection_state.json"
    monkeypatch.setattr(
        "screen_selector.cv.timeline.selection.persistence.timeline_selection_state_path",
        lambda: state_path,
    )

    first_widget = CVAdvancedTimelineWidget()
    first_widget.apply_interval_selection_snapshot(_single_selection_snapshot())
    first_widget.clear_interval_selection()

    second_widget = CVAdvancedTimelineWidget()
    restored = second_widget.get_interval_selection_snapshot()

    assert restored.selections == ()
    assert restored.active is None
