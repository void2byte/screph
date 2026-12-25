"""A clip keeps its full-timeline colour across slices, filters and map views."""

from types import SimpleNamespace

import pytest
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QImage, QPainter

from screen_selector.cv.timeline.clip_colors import clip_color
from screen_selector.cv.timeline.frame_projection import TimelineFrameProjection
from screen_selector.cv.timeline.navigation_strip import TimelineNavigationStrip
from screen_selector.cv.timeline.tracks.builtin.media_clip_track import MediaClipTrack
from screen_selector.cv.timeline.tracks.models import TimelineTrackContext
from screen_selector.selector.ui.canvas.project_map.layer import CanvasMapLayer


def _items(start=0, end=11):
    rows = [dict(clip_id=str(i), source_kind="video_file", start_frame=i * 3, end_frame=i * 3 + 2,
                 label="same.mp4", frame_count=3) for i in reversed(range(4))]
    source = SimpleNamespace(get_timeline_media_clips=lambda: rows)
    return MediaClipTrack(source).build_slice(TimelineTrackContext(12, 30, 0, 0, start, end, 1)).items


def test_adjacent_clip_hues_are_separated_and_track_text_stays_legible():
    def luminance(color):
        linear = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in color.getRgbF()[:3]]
        return sum(c * weight for c, weight in zip(linear, (.2126, .7152, .0722)))

    colors = [QColor(clip_color(i)) for i in range(1000)]
    foreground = luminance(QColor("#eff6ff"))
    for i, color in enumerate(colors):
        assert (foreground + .05) / (luminance(color) + .05) >= 4.5
        for distance, minimum in ((1, 135), (2, 80), (3, 48)):
            if i >= distance:
                delta = abs(color.hslHue() - colors[i - distance].hslHue())
                assert min(delta, 360 - delta) >= minimum


def test_media_track_colors_follow_time_before_viewport_clipping():
    whole, cropped = _items(), _items(4, 7)
    assert [item.metadata["clip_id"] for item in whole] == ["0", "1", "2", "3"]
    assert [item.color for item in whole] == [clip_color(i) for i in range(4)]
    assert [(item.start_frame, item.end_frame, item.color) for item in cropped] == [
        (4, 5, whole[1].color), (6, 7, whole[2].color)]


@pytest.mark.parametrize("collapsed", [True, False])
def test_clip_rail_uses_projected_intervals_and_clears_with_the_track(qtbot, collapsed):
    strip = TimelineNavigationStrip()
    qtbot.addWidget(strip)
    strip.resize(800, 70)
    strip.set_collapsed(collapsed)
    strip.set_frame_projection(TimelineFrameProjection(12, (0, 2, 7, 11)))
    strip.set_visible_range(0, 11)
    strip.set_clip_spans(_items())
    rect = strip._timeline_rect()
    y = round(rect.bottom() - 2 if collapsed else rect.top() + strip._ruler_height() + 2)

    def rail():
        image = QImage(strip.size(), QImage.Format.Format_ARGB32)
        image.fill(Qt.GlobalColor.transparent)
        with QPainter(image) as painter:
            strip._draw_clip_spans(painter, rect)
        return [image.pixelColor(round(strip._x_from_frame(frame)), y) for frame in (0, 2, 7, 11)]

    assert rail() == [QColor(clip_color(i)) for i in (0, 0, 2, 3)]
    strip.set_clip_spans(())
    assert all(c.alpha() == 0 for c in rail())


def test_glow_uses_the_track_rgb_and_fades_to_transparent_without_changing_the_swatch():
    image = QImage(200, 200, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    color = QColor(_items()[1].color)
    with QPainter(image) as painter:
        painter.setPen(Qt.PenStyle.NoPen)
        CanvasMapLayer._clip_glow(painter, QPointF(100, 100), 80, 60, color, 1.0)
    centre, edge, outside = (image.pixelColor(x, 100) for x in (100, 150, 190))
    assert color.alpha() == 255 and 255 > centre.alpha() > edge.alpha() > outside.alpha() == 0
    assert centre.getRgb()[:3] == pytest.approx(color.getRgb()[:3], abs=1)
