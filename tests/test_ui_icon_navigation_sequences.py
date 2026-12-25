"""Regression coverage for semantic settings-navigation SVG animations."""

from __future__ import annotations

import pytest
from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

from ui_common import icon_artwork as art
from ui_common.icon_catalog import ASSET_GLYPHS
from ui_common.icon_navigation_sequences import NAVIGATION_SEQUENCES
from ui_common.icon_sequence_motion import sequence_spec, sequence_svg_bytes


_EXISTING_RICH_NAVIGATION = {
    "sliders",
    "dependencies",
    "vision",
    "training",
    "keyboard",
    "log",
}


def _pixels(svg: bytes, size: int) -> bytes:
    renderer = QSvgRenderer(QByteArray(svg))
    assert renderer.isValid()
    image = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    try:
        renderer.render(painter, QRectF(0, 0, size, size))
    finally:
        painter.end()
    pixels = image.constBits().tobytes()
    assert any(pixels)
    return pixels


def test_every_settings_navigation_icon_has_a_semantic_sequence():
    navigation_glyphs = {
        glyph
        for source, (glyph, _semantic) in ASSET_GLYPHS.items()
        if source.startswith("nav_")
    }
    assert navigation_glyphs <= set(NAVIGATION_SEQUENCES) | _EXISTING_RICH_NAVIGATION


@pytest.mark.parametrize("glyph", NAVIGATION_SEQUENCES)
@pytest.mark.parametrize("size", [16, 24])
def test_navigation_storyboards_redraw_parts_and_restore(glyph: str, size: int):
    spec = sequence_spec(glyph)
    assert spec is not None
    hover_duration = spec.duration_for(False)
    click_duration = spec.duration_for(True)
    colors = ("#202020", "#176e9c")
    base = art.svg_bytes(glyph, *colors, size)
    phases = (0.18, 0.38, 0.58, 0.78)
    hover = [
        sequence_svg_bytes(glyph, *colors, size, hover_duration * phase)
        for phase in phases
    ]
    click = [
        sequence_svg_bytes(
            glyph,
            *colors,
            size,
            click_duration * phase,
            clicked=True,
        )
        for phase in phases
    ]

    hover_pixels = [_pixels(frame, size) for frame in hover]
    click_pixels = [_pixels(frame, size) for frame in click]
    assert len(set(hover_pixels)) >= 3, glyph
    assert len(set(click_pixels)) >= 3, glyph
    assert hover_pixels != click_pixels, glyph

    assert all(colors[1].encode() not in frame for frame in hover + click), glyph

    # These storyboards rebuild individual SVG parts; no sequence wraps the
    # complete icon in a transform group.
    assert all(b"<g" not in frame for frame in hover + click), glyph

    for clicked in (False, True):
        duration = spec.duration_for(clicked)
        for elapsed in (0, duration, duration + 500):
            assert (
                sequence_svg_bytes(
                    glyph,
                    *colors,
                    size,
                    elapsed,
                    clicked=clicked,
                )
                == base
            )


def test_selected_llm_and_microphone_review_variants_are_production_sequences():
    llm = sequence_spec("llm_settings")
    mic = sequence_spec("mic")
    assert llm is not None and mic is not None
    assert (llm.duration_for(False), llm.duration_for(True)) == (600, 760)
    assert (mic.duration_for(False), mic.duration_for(True)) == (600, 760)
    assert mic.repository == "pqoqubbw/icons"
    assert "mic.tsx" in mic.source_file and "audio-lines.tsx" in mic.source_file
