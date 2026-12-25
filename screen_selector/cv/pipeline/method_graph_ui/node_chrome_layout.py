from __future__ import annotations

from PySide6.QtCore import QRectF


NODE_RESIZE_FOOTER_HEIGHT = 18.0

_LEFT_MARGIN = 12.0
_RIGHT_MARGIN = 8.0
_CHROME_GAP = 6.0
_TITLE_MIN_WIDTH = 48.0
_SETTINGS_WIDTH = 32.0
_VALIDATION_WIDTH = 34.0
_BADGE_WIDTHS = (
    ("runtime", 72.0),
    ("locked", 62.0),
    ("disabled", 74.0),
)


def node_header_min_width(
    *,
    validation: bool,
    runtime: bool,
    locked: bool,
    disabled: bool,
    title_width: float = _TITLE_MIN_WIDTH,
) -> float:
    left = _LEFT_MARGIN + (_VALIDATION_WIDTH + _CHROME_GAP if validation else 0.0)
    badge_width = sum(
        width + _CHROME_GAP
        for (_name, width), visible in zip(
            _BADGE_WIDTHS,
            (runtime, locked, disabled),
        )
        if visible
    )
    right = _CHROME_GAP + _SETTINGS_WIDTH + _RIGHT_MARGIN
    return max(120.0, left + max(_TITLE_MIN_WIDTH, title_width) + badge_width + right)


def build_node_header_rects(
    width: float,
    *,
    validation: bool,
    runtime: bool,
    locked: bool,
    disabled: bool,
) -> dict[str, QRectF]:
    card_width = max(float(width), 0.0)
    settings = QRectF(
        card_width - _RIGHT_MARGIN - _SETTINGS_WIDTH,
        3.0,
        _SETTINGS_WIDTH,
        22.0,
    )
    rects = {"settings": settings}
    cursor = settings.left() - _CHROME_GAP
    for (name, badge_width), visible in zip(
        _BADGE_WIDTHS,
        (runtime, locked, disabled),
    ):
        if not visible:
            continue
        cursor -= badge_width
        rects[name] = QRectF(cursor, 6.0, badge_width, 18.0)
        cursor -= _CHROME_GAP

    title_left = _LEFT_MARGIN
    if validation:
        rects["validation"] = QRectF(_LEFT_MARGIN, 6.0, _VALIDATION_WIDTH, 18.0)
        title_left += _VALIDATION_WIDTH + _CHROME_GAP
    rects["title"] = QRectF(
        title_left,
        4.0,
        max(cursor - title_left, 0.0),
        20.0,
    )
    return rects
