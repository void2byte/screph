"""Original vector proposals, drawn for a 24-unit grid (no external icon pack).

Shared production artwork; generated resources and the review use this source.
Semantic colors have light/dark variants; selected/disabled use palette roles.
"""

from __future__ import annotations

from functools import lru_cache

from PySide6.QtCore import QByteArray, QRectF
from PySide6.QtGui import QColor, QIcon, QPalette
from PySide6.QtSvg import QSvgRenderer

from ui_common.dataset_colors import dataset_color
from .compact_icon_artwork import COMPACT_GLYPHS


def path(d: str, **attributes) -> str:
    attrs = " ".join(f'{k.replace("_", "-")}="{v}"' for k, v in attributes.items())
    return f'<path d="{d}" {attrs}/>'


def rect(x, y, w, h, radius=1.5) -> str:
    return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{radius}"/>'


def circle(x, y, r) -> str:
    return f'<circle cx="{x}" cy="{y}" r="{r}"/>'


MIC = rect(9, 3, 6, 11, 3) + path(
    "M6 10v1a6 6 0 0 0 12 0v-1M12 17v4M9 21h6"
)
GEAR = path("M9 3h6l.5 3 2.5 1 2.5-1 2 5-2.5 1.5v2L22 16l-2.5 4-2.5-1-2 1-.5 2h-5L9 20l-2-1-2.5 1L2 16l2.5-1.5v-2L2 11l2-5 3 1 2-1Z") + circle(12, 12.5, 3)
IMAGE = rect(3, 4, 18, 16) + circle(8, 9, 1.2) + path("M4 18l5-5 4 3 4-6 4 6")
KEYBOARD = rect(2, 5, 20, 14, 2) + path("M6 9h.01M10 9h.01M14 9h.01M18 9h.01M6 12h.01M10 12h.01M14 12h.01M18 12h.01M7 16h10")
FOLDER = path("M3 7V5h7l2 3h9v12H3ZM3 8h8")
MONITOR = rect(3, 3, 18, 14, 2) + path("M12 17v4M8 21h8")
EYE = path("M2 12s3-7 10-7 10 7 10 7-3 7-10 7S2 12 2 12Z") + circle(12, 12, 3)
MOUSE = rect(6, 2, 12, 20, 6) + path("M12 3v7M7 10h10")
DOC = path("M5 2h9l5 5v15H5ZM14 2v6h5")
NODES = path("M12 8v5M5 16v-3h14v3") + rect(9, 2, 6, 6) + rect(2, 16, 6, 6) + rect(16, 16, 6, 6)

# Purposefully finite: an unknown proposal is a catalog error, never a random icon.
GLYPHS = {
    "account": circle(12, 7, 4) + path("M4 21v-2a8 8 0 0 1 16 0v2"),
    "support": path("M4 13v-1a8 8 0 0 1 16 0v1")
    + rect(3, 12, 4, 7, 2)
    + rect(17, 12, 4, 7, 2)
    + path("M17 19c0 2-2 3-5 3h-1")
    + '<circle cx="10" cy="22" r="1" fill="{ink}" stroke="none"/>',
    "settings": GEAR,
    "hand": path(
        "M7 11V5a1.5 1.5 0 0 1 3 0v5V4a1.5 1.5 0 0 1 3 0v6V5a1.5 1.5 0 0 1 3 0v7l1-2a1.5 1.5 0 0 1 2.8 1l-1.8 6a5 5 0 0 1-4.8 3.5h-1.1a5 5 0 0 1-4-2L4.5 14a1.5 1.5 0 0 1 2.5-1.7L9 14"
    ),
    "dependencies": rect(7, 3, 10, 8, 2)
    + path("M10 7h4M12 11v3M5 14h14M5 14v3M19 14v3")
    + rect(2, 17, 6, 4, 1)
    + rect(16, 17, 6, 4, 1),
    "sliders": path("M3 6h7M14 6h7M3 12h11M18 12h3M3 18h3M10 18h11") + circle(12, 6, 2) + circle(16, 12, 2) + circle(8, 18, 2),
    "monitor": MONITOR,
    "assistant": rect(3, 5, 18, 14, 3) + path("M8 19l-3 3v-3M9 11h.01M15 11h.01M9 15h6"),
    "llm_settings": path("M4 7l5 5-5 5M4 7v10M9 12h4M14 7h7M14 12h7M14 17h7")
    + circle(4, 7, 1.4)
    + circle(4, 17, 1.4)
    + circle(9, 12, 1.6)
    + circle(17, 7, 1.5)
    + circle(19, 12, 1.5)
    + circle(16, 17, 1.5),
    "ai_agent": rect(4, 7, 16, 12, 3)
    + path("M12 7V4M9 4h6M8 12h.01M16 12h.01M9 16h6")
    + path("M20 2v4M18 4h4", stroke="{ink}"),
    "vision": EYE + path("M3 5V2h3M18 2h3v3M3 19v3h3M18 22h3v-3"),
    "training": path(
        "M5 6.5l5.2-1.2M5 7.5l5.2 9.2M5 16.5l5.2-9.2M5 17.5l5.2 1.2"
        "M13.8 5.8l5.4 5M13.8 18.2l5.4-5"
    )
    + '<circle cx="3" cy="7" r="1.65" fill="{ink}" stroke="none"/>'
    + '<circle cx="3" cy="17" r="1.65" fill="{ink}" stroke="none"/>'
    + '<circle cx="12" cy="5" r="1.65" fill="{ink}" stroke="none"/>'
    + '<circle cx="12" cy="19" r="1.65" fill="{ink}" stroke="none"/>'
    + '<circle cx="21" cy="12" r="1.65" fill="{ink}" stroke="none"/>',
    "detect": path("M3 8V3h5M16 3h5v5M3 16v5h5M16 21h5v-5") + rect(8, 8, 8, 8),
    "selector": path("M3 8V3h5M16 3h5v5M3 16v5h5M16 21h5v-5M12 7v10M7 12h10"),
    "keyboard": KEYBOARD,
    "hotkeys": rect(2, 5, 20, 14, 2)
    + rect(4, 8, 4, 4, .7) + rect(10, 8, 4, 4, .7) + rect(16, 8, 4, 4, .7)
    + path("M7 16h10"),
    "code": rect(2, 3, 20, 18, 2) + path("M2 7h20M9 11l-3 3 3 3M15 11l3 3-3 3"),
    "mic": MIC,
    "log": rect(4, 3, 16, 18) + path("M8 7h8M8 12h8M8 17h5"),
    "book": path("M12 5C9 3 5 3 2 4v16c3-1 7-1 10 1 3-2 7-2 10-1V4c-3-1-7-1-10 1Zm0 0v16"),
    "check": path("M4 12l5 5L20 6"),
    "link": path("M9 15l6-6M8 16l-1 1a4 4 0 0 1-6-6l5-5a4 4 0 0 1 6 0M16 8l1-1a4 4 0 0 1 6 6l-5 5a4 4 0 0 1-6 0"),
    "unlink": path("M7 14l-1 1a3 3 0 0 1-4-4l4-4a3 3 0 0 1 4 0M17 10l1-1a3 3 0 0 1 4 4l-4 4a3 3 0 0 1-4 0M3 3l18 18"),
    "activate": rect(3, 3, 18, 18) + path("M12 7v10M7 12h10") + circle(12, 12, 3),
    "grid": rect(3, 3, 18, 18) + path("M9 3v18M15 3v18M3 9h18M3 15h18"),
    "copy": rect(8, 8, 13, 13) + path("M16 4V3H3v13h1"),
    "refresh": path("M21 5v6h-6M3 19v-6h6M4 9a8 8 0 0 1 13-5l4 4M3 16l4 4a8 8 0 0 0 13-5"),
    "compare": rect(3, 4, 18, 16) + path("M12 2v20M7 9l-2 3 2 3M17 9l2 3-2 3"),
    "line": path("M6 18L18 6") + circle(4, 20, 2) + circle(20, 4, 2),
    "undo": path("M8 4L3 9l5 5M3 9h10a7 7 0 0 1 7 7v4"),
    "redo": path("M16 4l5 5-5 5M21 9H11a7 7 0 0 0-7 7v4"),
    "export": path("M12 3v12M8 11l4 4 4-4M3 16v5h18v-5"),
    "lock": rect(4, 11, 16, 11, 2) + path("M7 11V7a5 5 0 0 1 10 0v4M12 15v3"),
    "unlock": rect(4, 11, 16, 11, 2) + path("M7 11V7a5 5 0 0 1 10 0M12 15v3"),
    "up": path("M5 15l7-7 7 7"),
    "down": path("M5 9l7 7 7-7"),
    "event": circle(12, 12, 8) + circle(12, 12, 2),
    "key": rect(3, 6, 14, 14, 3) + path("M7 13h6M20 2v6M17 5h6"),
    "text": path("M4 6V3h16v3M12 3v18M8 21h8"),
    "mouse": MOUSE,
    "click": path("M12 3a6 6 0 0 0-6 6v7a6 6 0 0 0 12 0v-4M12 3v8M6 11h6M17 3l2-2M19 7h3M17 10l3 2"),
    "pointer_move": path("M3 3l6 16 3-6 6-3ZM15 3h6v6M21 3l-6 6"),
    "scroll": path("M7 3v18M3 7l4-4 4 4M3 17l4 4 4-4M17 7v10M14 10l3-3 3 3"),
    "first": path("M5 4v16M19 4l-11 8 11 8Z"),
    "last": path("M19 4v16M5 4l11 8-11 8Z"),
    "boundary_start": path("M5 4v16M9 4l11 8-11 8Z"),
    "boundary_end": path("M19 4v16M15 4L4 12l11 8Z"),
    "play": path("M7 3l14 9-14 9Z", fill="{ink}", stroke="none"),
    "stop": rect(5, 5, 14, 14, 2).replace("/>", ' fill="{ink}" stroke="none"/>'),
    "pause": path("M7 4v16M17 4v16", stroke_width="4"),
    "record": '<circle cx="12" cy="12" r="7" fill="{ink}" stroke="none"/>',
    "state": path("M12 2l10 10-10 10L2 12Z") + circle(12, 12, 2),
    "release": path("M4 16l8-5 8 5M4 21h16M12 3v5M8 7l4 4 4-4"),
    "gallery": IMAGE + path("M1 7v15h17"),
    "image": IMAGE,
    "add_image": rect(3, 3, 15, 15) + path("M4 15l5-5 5 5M18 14v8M14 18h8"),
    "clear_key": path("M8 4h14v16H8l-7-8ZM12 8l6 8M18 8l-6 8"),
    "rectangle": rect(3, 5, 18, 14) + path("M8 2v6M5 5h6"),
    "trash": path("M3 6h18M9 3h6M5 6l1 15h12l1-15M10 10v7M14 10v7"),
    "remove": rect(3, 3, 18, 18) + path("M7 12h10"),
    "edit": path("M4 16L16 4l4 4L8 20l-5 1ZM13 7l4 4"),
    "ellipse": '<ellipse cx="12" cy="12" rx="9" ry="7"/>',
    "fullscreen": path("M3 8V3h5M16 3h5v5M3 16v5h5M16 21h5v-5"),
    "hierarchy": NODES,
    "folder": FOLDER,
    "lasso": path("M17 16c7-2 6-12-5-12C0 4 0 14 9 17c5 2 11 1 10 4-1 2-5 1-4-2l1-3"),
    "magnifier": circle(10, 10, 7) + path("M15 15l6 6"),
    "move": path("M12 2v20M2 12h20M8 6l4-4 4 4M8 18l4 4 4-4M6 8l-4 4 4 4M18 8l4 4-4 4"),
    "new_file": DOC + path("M12 11v7M8.5 14.5h7"),
    "open_image": FOLDER + circle(8, 12, 1) + path("M5 18l4-3 3 2 3-4 4 5"),
    "next": path("M18 4v16M5 4l10 8-10 8Z"),
    "previous": path("M6 4v16M19 4L9 12l10 8Z"),
    "seek_back": path("M11 5L2 12l9 7ZM22 5l-9 7 9 7Z"),
    "seek_forward": path("M2 5l9 7-9 7ZM13 5l9 7-9 7Z"),
    "polygon": path("M4 6l11-3 6 10-8 8-11-7Z") + circle(4, 6, 1) + circle(15, 3, 1) + circle(21, 13, 1),
    "resize": rect(3, 3, 18, 18) + path("M8 16l8-8M11 8h5v5M8 11v5h5"),
    "save": path("M3 3h15l3 3v15H3ZM7 3v6h10V3M7 21v-8h10v8M14 5v2"),
    "cursor": path("M4 2l16 11-8 1-4 7Z", fill="{ink}", stroke="none"),
    "universal": path("M3 2l12 8-6 1-3 5Z", fill="{ink}", stroke="none") + path("M16 14h6M19 11v6M12 20h8M16 16v7"),
    "bell": path("M4 17h16l-2-4V9a6 6 0 0 0-12 0v4ZM9 21h6"),
    "appearance": rect(3, 3, 18, 18) + path("M3 8h18M9 8v13M5 5.5h.01"),
    "voice_settings": path("M3 5v14M8 8v8M13 3v18M18 8v8M22 5v14"),
    "close": path("M5 5l14 14M19 5L5 19"),
    "broadcast": circle(12, 18, 1.5) + path("M6 14a7 7 0 0 1 12 0M2 10a12 12 0 0 1 20 0"),
    "stream": circle(12, 12, 9) + path("M10 7l7 5-7 5Z", fill="{ink}", stroke="none"),
    "panel_right": rect(3, 3, 18, 18) + path("M15 3v18M18 8h.01M18 12h.01M18 16h.01"),
    "panel_left": rect(3, 3, 18, 18) + path("M9 3v18M6 8h.01M6 12h.01M6 16h.01"),
    "panel_bottom": rect(3, 3, 18, 18) + path("M3 15h18M8 18h.01M12 18h.01M16 18h.01"),
    "panel_top": rect(3, 3, 18, 18) + path("M3 9h18M8 6h.01M12 6h.01M16 6h.01"),
    "update_image": IMAGE + path("M15 1h7v7M22 1l-6 6", stroke="{accent}"),
    "fit": path("M3 8V3h5M16 3h5v5M3 16v5h5M16 21h5v-5") + rect(7, 7, 10, 10),
    "layout": rect(3, 3, 18, 18) + path("M12 3v18M12 12h9"),
    "reset": path("M3 3v6h6M3 9a9 9 0 1 1 1 10M12 7v6h5"),
    "minimap": IMAGE + rect(12, 5, 8, 7),
    "eye": EYE,
    "eye_off": path("M3 3l18 18M9 5a14 14 0 0 1 13 7s-1 3-4 5M6 6a21 21 0 0 0-4 6s3 7 10 7c1 0 3 0 4-1"),
    "module_ok": rect(3, 3, 18, 18) + path("M7 12l3 3 7-7"),
    "module_stale": rect(3, 3, 18, 18) + path("M12 7v5l4 3"),
    "module_error": rect(3, 3, 18, 18) + path("M12 7v6M12 17h.01"),
    "module": rect(3, 3, 18, 18) + path("M7 16V8l5 5 5-5v8"),
    "dataset": rect(3, 3, 18, 18) + path("M7 8h10M7 12h10M7 16h6"),
    "question": circle(12, 12, 9) + path("M9 8a3 3 0 0 1 6 0c0 3-3 2-3 5M12 17h.01"),
    "information": circle(12, 12, 9) + path("M12 6h.01M12 11v7"),
    "error": circle(12, 12, 9) + path("M8 8l8 8M16 8l-8 8"),
    "volume": path("M3 9h4l6-5v16l-6-5H3ZM17 8a6 6 0 0 1 0 8M20 5a10 10 0 0 1 0 14"),
    "attach": path("M8 12l7-7a4 4 0 0 1 6 6L10 22a6 6 0 0 1-8-8L13 3M6 16l10-10"),
    "send": path("M2 3l20 9L2 21l4-9ZM6 12h16"),
    "warning": path("M12 2l10 19H2ZM12 8v6M12 18h.01"),
    "wait": path("M5 3h14M5 21h14M7 3v4l10 10v4M17 3v4L7 17v4"),
    "plus": path("M12 3v18M3 12h18"),
    "more": circle(5, 12, 1) + circle(12, 12, 1) + circle(19, 12, 1),
    "shield": path("M12 2l8 3v6c0 5-4 8-8 11-4-3-8-6-8-11V5Z"),
    "new_chat": path("M11 4H4v16h16v-7M10 14l1-4 8-8 3 3-8 8ZM17 4l3 3"),
    "compact_chat": rect(3, 4, 18, 16, 2) + rect(12, 12, 7, 6, 1)
    + path("M6 7l4 4M7 11h3V8"),
    "usage": path("M4 20V10M12 20V4M20 20v-7"),
    "arrow_right": path("M3 12h18M14 5l7 7-7 7"),
    "external": path("M14 3h7v7M21 3L10 14M10 4H3v17h17v-7"),
    "timer": circle(12, 14, 8) + path("M9 2h6M12 2v4M12 10v5l3 2M19 6l2-2"),
    "star": path("M12 2l3 6 7 1-5 5 1 8-6-4-6 4 1-8-5-5 7-1Z"),
    "magnet": path("M4 3v10a8 8 0 0 0 16 0V3h-5v10a3 3 0 0 1-6 0V3ZM4 7h5M15 7h5"),
}

# The reviewed 16 px controls share palette rendering and engine ownership.
GLYPHS.update(COMPACT_GLYPHS)

SEMANTIC_COLORS = {
    "danger": ("#bb2336", "#ff8791"),
    "success": ("#187a4b", "#78d9a8"),
    "warning": ("#956400", "#edc76b"),
    "accent": ("#176e9c", "#7dccf1"),
    "brand": ("#5845bf", "#baafff"),
    "muted": ("#68707a", "#9aa4b2"),
}


def colors(palette: QPalette, mode: QIcon.Mode, semantic: str):
    dark = palette.color(QPalette.ColorRole.Button).lightness() < 128
    if mode == QIcon.Mode.Disabled:
        ink = palette.color(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText).name()
        return ink, ink
    if mode == QIcon.Mode.Selected:
        ink = palette.color(QPalette.ColorRole.HighlightedText).name()
        return ink, ink
    ink = palette.color(QPalette.ColorRole.ButtonText).name()
    if semantic in SEMANTIC_COLORS:
        ink = SEMANTIC_COLORS[semantic][dark]
    return ink, SEMANTIC_COLORS["brand"][dark]


def swatch_background(alias: str) -> str:
    if alias.startswith("dataset-"):
        return dataset_color(alias).name()
    if alias.startswith("class_"):
        return "#" + alias.removeprefix("class_")
    return ""


def svg_bytes(glyph: str, ink: str, accent: str, size: int = 24, backing: str = "") -> bytes:
    if backing:
        # User colors can match either theme's foreground. Preserve the swatch
        # color while keeping its internal mark legible on that actual surface.
        ink = "#202020" if QColor(backing).lightness() >= 128 else "#ffffff"
    body = GLYPHS[glyph].replace("{ink}", ink).replace("{accent}", accent)
    if backing:
        body = f'<rect width="24" height="24" fill="{backing}" stroke="none"/>' + body
    stroke = 2 if size <= 18 else 1.8
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" '
        f'viewBox="0 0 24 24" fill="none" stroke="{ink}" stroke-width="{stroke}" '
        f'stroke-linecap="round" stroke-linejoin="round">{body}</svg>'
    ).encode("utf-8")


@lru_cache(maxsize=512)
def _renderer(glyph: str, ink: str, accent: str, size: int, backing: str):
    renderer = QSvgRenderer(QByteArray(svg_bytes(glyph, ink, accent, size, backing)))
    if not renderer.isValid():
        raise ValueError(f"Invalid UI artwork: {glyph}")
    return renderer


def paint(painter, box: QRectF, glyph: str, palette: QPalette, mode: QIcon.Mode, semantic="", backing=""):
    ink, accent = colors(palette, mode, semantic)
    _renderer(glyph, ink, accent, round(box.width()), backing).render(painter, box)
