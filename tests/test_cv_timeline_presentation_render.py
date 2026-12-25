"""Deterministic native Qt fixture: no media decode, capture or application launch."""
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QPoint, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QImage, QPainter
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget

from gui.theme import _dark_palette
from screen_selector.cv.timeline.header import TimelineHeader
from screen_selector.cv.timeline.navigation_strip import TimelineNavigationStrip
from screen_selector.cv.timeline.selection.models import TimelineInterval, TimelineIntervalSelection, TimelineSelectionSnapshot
from screen_selector.cv.timeline.selection.region_backend import build_timeline_selection_region_backend
from screen_selector.cv.timeline.track_layer import TimelineTrackLayer
from screen_selector.cv.timeline.widget import CVAdvancedTimelineWidget
from screen_selector.cv.timeline.settings import TimelineModuleSettings
from screen_selector.capture.domain.media_timing import MediaTimeMap, TimelineTimeMap
from screen_selector.cv.timeline.tracks.models import TimelineTrackDescriptor, TimelineTrackItem, TimelineTrackSlice


class _PreparedThumbnails:
    def __init__(self):
        self.images = []
        for index in range(3):
            image = QImage(160, 90, QImage.Format.Format_RGB32)
            image.fill(QColor("#343941"))
            painter = QPainter(image)
            painter.fillRect(QRectF(8, 8, 144, 10), QColor("#515965"))
            painter.fillRect(QRectF(8, 25, 45, 57), QColor("#444b55"))
            painter.fillRect(QRectF(60, 25, 92, 57), QColor("#24272c"))
            painter.fillRect(QRectF(65 + index * 18, 36, 18, 18), QColor("#3b82f6"))
            painter.end()
            self.images.append(image)

    def has_timeline_thumbnail_source(self):
        return True

    def has_timeline_filmstrip_enabled(self):
        return True

    def peek_timeline_thumbnail(self, frame, **_size):
        return self.images[min(2, frame // 40)]


@pytest.mark.parametrize("width", [1100, 640])
@pytest.mark.parametrize("details", [False, True])
def test_native_dark_presentation_alignment_and_capture(qtbot, width, details, tmp_path, monkeypatch):
    app = QApplication.instance()
    font_path = Path("C:/Windows/Fonts/segoeui.ttf")
    if font_path.exists():
        QFontDatabase.addApplicationFont(str(font_path))
    if not QFontDatabase.families():
        pytest.fail("A real font is required to verify the native presentation")
    original = app.palette()
    app.setPalette(_dark_palette(app.style().standardPalette()))
    monkeypatch.setattr("screen_selector.cv.timeline.selection.persistence.timeline_selection_state_path",
                        lambda: tmp_path / "selection.json")
    panel = CVAdvancedTimelineWidget(settings=TimelineModuleSettings(presentation_mode="expanded"))
    panel.setFont(QFont("Segoe UI", 9))
    qtbot.addWidget(panel)
    try:
        layout = panel._layout
        header = panel.header_bar
        source = _PreparedThumbnails()
        strip = panel.timeline_canvas
        strip._thumbnail_source = source
        tracks = panel.track_layer
        panel.set_frame_count(120)
        panel.set_current_frame(56)
        header.frame_badge.set_frame_count(120)
        header.frame_badge.set_current_frame(56)
        header.frame_badge.set_current_timestamp(1878)
        header.frame_badge.set_time_context(True, "exact_pts", 1878_000_000)
        header.set_compact_mode(False)
        header.status_bar.set_ready(True)
        header.status_bar.set_status_message("intro.mp4 · review.mp4 · end.mp4")
        header.presentation_toolbar.sync("expanded", "selection", True, True, "Действия")
        selected = TimelineIntervalSelection(TimelineInterval(42, 71), selection_id="review", label="Проверка")
        second = TimelineIntervalSelection(TimelineInterval(86, 100), selection_id="outro", label="Финал")
        snapshot = TimelineSelectionSnapshot((selected, second), selected)
        header.selection_toolbar.set_snapshot(snapshot)
        strip.set_frame_count(120)
        strip.set_current_frame(56)
        strip.set_visible_range(0, 119)
        pts = tuple(frame * 33_000_000 + (frame // 3) * 1_000_000 for frame in range(120))
        source_times = MediaTimeMap(pts, tuple(right - left for left, right in zip(pts, pts[1:])) + (33_000_000,))
        spec = SimpleNamespace(clip_id="review-source", asset_id="preview", asset_revision_id="fixture",
                               kind="video_file", fps=30, frame_timing=source_times)
        time_map = TimelineTimeMap([dict(clip_id=spec.clip_id, asset_id=spec.asset_id,
            asset_revision_id=spec.asset_revision_id, start_frame=0, end_frame=119)], [spec])
        strip.set_time_map(time_map)
        tracks.set_time_map(time_map)
        current_timestamp = time_map.frame_timing(56).timeline_timestamp_ns
        header.frame_badge.set_current_timestamp(current_timestamp // 1_000_000)
        header.frame_badge.set_time_context(True, "exact_pts", current_timestamp)
        strip.set_selection_region_backend(build_timeline_selection_region_backend())
        strip.set_interval_selection(snapshot)
        clips = tuple(TimelineTrackItem(start, end, color, label=title, anchor_frame=start,
            metadata={"kind": "media_clip", "clip_id": str(index), "source_index": index})
            for index, (start, end, color, title) in enumerate(((0, 39, "#7c63a1", "intro.mp4"),
                (40, 79, "#3b729c", "review.mp4"), (80, 119, "#527b67", "end.mp4"))))
        actions = tuple(TimelineTrackItem(frame, frame, "#4ba9df", anchor_frame=frame,
            icon_name=icon, metadata={"kind": "action_cv", "action_id": str(index)})
            for index, (frame, icon) in enumerate(((12, "mouse_click"), (31, "keyboard"),
                                                  (58, "mouse_click"), (89, "scroll"), (108, "keyboard"))))
        cv = tuple(TimelineTrackItem(start, end, "#bc8fd7", label=label, anchor_frame=start)
                   for start, end, label in ((18, 30, "Объект"), (44, 68, "Текст"), (92, 111, "Объект")))
        fixture_tracks = [
            TimelineTrackSlice(TimelineTrackDescriptor("builtin.media_clips", "Клипы", height=46), clips, "3 видео"),
            TimelineTrackSlice(TimelineTrackDescriptor("builtin.action_sequence", "Действия", height=48), actions, "5 отметок"),
            TimelineTrackSlice(TimelineTrackDescriptor("cv.results", "Обработка", height=46), cv, "3 результата"),
        ]
        monkeypatch.setattr(panel._plugin_host, "build_slices", lambda *_args, **_kwargs: fixture_tracks)
        panel.apply_backend_snapshot(dict(time_map=time_map, time_map_updated=True,
            frame_count=120, current_frame=56, playback_state="paused", status_message="intro.mp4 · review.mp4 · end.mp4"))
        panel._state.ready = True
        panel._invalidate_track_slice_cache("fixture")
        panel._refresh_ui()
        panel.apply_interval_selection_snapshot(snapshot)
        panel.selection_toolbar.details_action.setChecked(details)
        tracks.set_visible_range(0, 119)
        tracks.set_current_frame(56)
        tracks.set_selected_track("builtin.action_sequence")
        panel.resize(width, panel.sizeHint().height())
        panel.show()
        qtbot.waitExposed(panel)
        QApplication.processEvents()
        panel.resize(width, layout.totalHeightForWidth(width))
        QApplication.processEvents()
        assert panel.width() == width
        assert header.geometry().bottom() < strip.geometry().top()
        assert panel.selection_list_editor.isVisible() == details
        if details:
            assert panel.selection_list_editor.geometry().bottom() < strip.geometry().top()
            assert panel.selection_list_editor.list_widget.height() <= panel.fontMetrics().height() * 3 + 12
        assert panel.height() == layout.totalHeightForWidth(width)
        overlay = strip._native_selection_overlay
        assert overlay.isVisible()
        for frame in (42, 71):
            assert overlay.mask().contains(QPoint(round(overlay._frame_to_x(frame)), overlay.height() // 2))
        x = strip._x_from_frame(56)
        for _track, row, content in tracks.track_layouts():
            assert abs(tracks._frame_to_x(56, content) - x) < 0.1
            assert row.right() <= tracks.width()
        assert strip._timeline_rect().left() == tracks.track_header_width()
        assert all(a[2].right() < b[2].left() for a, b in zip(
            strip._visible_ruler_labels(strip._timeline_rect()), strip._visible_ruler_labels(strip._timeline_rect())[1:]))
        directory = Path(os.environ.get("SCREPH_TIMELINE_SCREENSHOT_DIR", str(tmp_path)))
        directory.mkdir(parents=True, exist_ok=True)
        assert panel.grab().save(str(directory / f"timeline-premiere-dark-{width}{'-details' if details else ''}.png"))
    finally:
        panel.cleanup()
        app.setPalette(original)
