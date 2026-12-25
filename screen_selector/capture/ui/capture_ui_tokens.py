"""Centralised design tokens for Capture Panel UI components.

All size, spacing, and margin constants used across capture panel widgets
are defined here to ensure visual consistency and simplify compact-mode
toggling.
"""

from __future__ import annotations

# ---------------------------------------------------------------------------
# Button sizes
# ---------------------------------------------------------------------------
BUTTON_SIZE = 34
"""Side length for icon-only transport buttons (record, play, stop …)."""

BUTTON_SIZE_COMPACT = 28
"""Compact-mode icon button side length."""

BUTTON_MIN_WIDTH = 34
"""Minimum width for text+icon buttons to guarantee a comfortable hit area."""

# ---------------------------------------------------------------------------
# Control heights (combo-boxes, spin-boxes, text buttons)
# ---------------------------------------------------------------------------
CONTROL_HEIGHT = 28
CONTROL_HEIGHT_COMPACT = 24

# ---------------------------------------------------------------------------
# Group-box maximum heights
# ---------------------------------------------------------------------------
GROUP_MAX_HEIGHT = 82
"""Settings / recording controls group maximum height (normal mode)."""

GROUP_MAX_HEIGHT_COMPACT = 68

TIMELINE_GROUP_MAX_HEIGHT = 88
TIMELINE_GROUP_MAX_HEIGHT_COMPACT = 74

# ---------------------------------------------------------------------------
# Margins & spacing
# ---------------------------------------------------------------------------
MARGINS = (8, 8, 8, 8)
"""Standard (left, top, right, bottom) content margins inside groups."""

MARGINS_COMPACT = (6, 5, 6, 5)

SPACING = 6
"""Standard spacing between sibling widgets inside a group."""

SPACING_COMPACT = 4

SECTION_SPACING = 8
"""Spacing between top-level layout sections (rows / slots)."""

SECTION_SPACING_COMPACT = 4

# ---------------------------------------------------------------------------
# Specialised widgets
# ---------------------------------------------------------------------------
SPEED_SPIN_WIDTH = 82
SPEED_SPIN_WIDTH_COMPACT = 74

# ---------------------------------------------------------------------------
# QSS snippets
# ---------------------------------------------------------------------------

TIMELINE_SLIDER_QSS = """
QSlider::groove:horizontal {
    height: 6px;
    background: palette(mid);
    border-radius: 3px;
}
QSlider::sub-page:horizontal {
    background: palette(highlight);
    border-radius: 3px;
}
QSlider::handle:horizontal {
    width: 14px;
    height: 14px;
    margin: -4px 0;
    background: palette(highlight);
    border-radius: 7px;
}
QSlider::handle:horizontal:hover {
    background: palette(link);
}
QSlider::handle:horizontal:pressed {
    background: palette(dark);
}
"""

NAV_BUTTON_QSS = """
QPushButton {
    border: 1px solid palette(mid);
    border-radius: 4px;
    background: palette(button);
}
QPushButton:hover {
    background: palette(midlight);
    border-color: palette(dark);
}
QPushButton:pressed {
    background: palette(mid);
}
QPushButton:disabled {
    background: palette(window);
    border-color: palette(mid);
}
"""


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def margins(compact: bool) -> tuple[int, int, int, int]:
    """Return the appropriate (l, t, r, b) margins tuple."""
    return MARGINS_COMPACT if compact else MARGINS


def spacing(compact: bool) -> int:
    """Return the appropriate inter-widget spacing value."""
    return SPACING_COMPACT if compact else SPACING


def section_spacing(compact: bool) -> int:
    return SECTION_SPACING_COMPACT if compact else SECTION_SPACING


def button_size(compact: bool) -> int:
    return BUTTON_SIZE_COMPACT if compact else BUTTON_SIZE


def control_height(compact: bool) -> int:
    return CONTROL_HEIGHT_COMPACT if compact else CONTROL_HEIGHT


def group_max_height(compact: bool) -> int:
    return GROUP_MAX_HEIGHT_COMPACT if compact else GROUP_MAX_HEIGHT


def timeline_group_max_height(compact: bool) -> int:
    return TIMELINE_GROUP_MAX_HEIGHT_COMPACT if compact else TIMELINE_GROUP_MAX_HEIGHT


def speed_spin_width(compact: bool) -> int:
    return SPEED_SPIN_WIDTH_COMPACT if compact else SPEED_SPIN_WIDTH
