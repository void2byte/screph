"""Check actual SVG pixels at production sizes, including finite click playback."""

import pytest
from PySide6.QtCore import QByteArray, QRectF, QSize, QEvent, QPointF, Qt
from PySide6.QtGui import QImage, QPainter, QEnterEvent
from PySide6.QtSvg import QSvgRenderer

from ui_common import icon_artwork as art
from ui_common.icon_action_sequences import ACTION_SEQUENCES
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


@pytest.mark.parametrize("glyph", ACTION_SEQUENCES)
@pytest.mark.parametrize("size", [16, 24])
def test_action_storyboards_have_visible_stages_and_restore(glyph, size):
    duration = sequence_spec(glyph).duration_ms
    colors = ("#202020", "#1877d2")
    base = art.svg_bytes(glyph, *colors, size)
    phases = (.15, .35, .55, .75)
    hover = [sequence_svg_bytes(glyph, *colors, size, duration*p) for p in phases]
    click = [sequence_svg_bytes(glyph, *colors, size, duration*p, clicked=True) for p in phases]
    hover_pixels = [_pixels(frame, size) for frame in hover]
    click_pixels = [_pixels(frame, size) for frame in click]
    assert len(set(hover_pixels)) >= 3, glyph
    assert len(set(click_pixels)) >= 3, glyph
    assert hover_pixels != click_pixels, glyph
    assert _pixels(base, size) not in hover_pixels, glyph
    for clicked in (False, True):
        for elapsed in (0, duration, duration+500):
            assert sequence_svg_bytes(glyph, *colors, size, elapsed, clicked=clicked) == base


def test_review_uses_action_sequence_on_hover_and_click(qapp, qtbot):
    review = pytest.importorskip("tools.ui_asset_review.animation_grid",
                                 reason="the icon review tool is not part of this copy")
    button = review.SequenceIconButton("polygon")
    qtbot.addWidget(button)
    button.setIconSize(QSize(24, 24))
    button.show()
    qtbot.waitExposed(button)
    qapp.sendEvent(button, QEnterEvent(QPointF(8, 8), QPointF(8, 8), QPointF(8, 8)))
    qtbot.waitUntil(lambda: button.property("sequenceTime") > 50)
    qapp.sendEvent(button, QEvent(QEvent.Type.Leave))
    assert button.property("sequenceTime") == 0
    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: button.property("sequenceTime") > 50)
    assert button.iconSize() == QSize(24, 24)
    qtbot.waitUntil(lambda: button.property("sequenceTime") == 0, timeout=2000)
