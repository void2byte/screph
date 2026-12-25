"""Compact control storyboards: visible stages, a click variant and an exact return."""

import pytest
from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

from ui_common import icon_artwork as art
from ui_common.compact_icon_artwork import COMPACT_GLYPHS
from ui_common.compact_icon_sequences import COMPACT_SEQUENCES
from ui_common.icon_sequence_motion import sequence_spec, sequence_svg_bytes


def _pixels(svg, size):
    renderer = QSvgRenderer(QByteArray(svg))
    assert renderer.isValid()
    image = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    try:
        renderer.render(painter, QRectF(0, 0, size, size))
    finally:
        painter.end()
    assert any(image.constBits()), "Empty animation frame"
    return image.constBits().tobytes()


@pytest.mark.parametrize("glyph", COMPACT_SEQUENCES)
@pytest.mark.parametrize("size", [16, 32])
def test_compact_storyboards_have_visible_stages_and_restore(glyph, size):
    assert glyph in COMPACT_GLYPHS
    duration = sequence_spec(glyph).duration_ms
    colors = ("#202020", "#1877d2")
    base = art.svg_bytes(glyph, *colors, size)
    phases = (.15, .35, .55, .75)
    hover = [_pixels(sequence_svg_bytes(glyph, *colors, size, duration*p), size) for p in phases]
    click = [_pixels(sequence_svg_bytes(glyph, *colors, size, duration*p, clicked=True), size)
             for p in phases]
    assert len(set(hover)) >= 3, glyph
    assert len(set(click)) >= 3, glyph
    assert hover != click, glyph
    assert _pixels(base, size) not in hover, glyph
    for clicked in (False, True):
        for elapsed in (0, duration, duration+500):
            assert sequence_svg_bytes(glyph, *colors, size, elapsed, clicked=clicked) == base


def test_timeline_glyphs_keep_one_meaning_each():
    """An end of the timeline, a frame step and a track marker never share artwork."""
    names = ("first-frame", "frame-prev", "frame-next", "last-frame",
             "marker-prev", "marker-next", "play", "stop", "tracks", "storage", "layers")
    bodies = [COMPACT_GLYPHS["compact-" + name] for name in names]
    assert len(set(bodies)) == len(names)
