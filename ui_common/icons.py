"""Palette-aware vector icons shared by desktop controls and item delegates."""

from __future__ import annotations

import sys

from PySide6.QtCore import QRect, QRectF, QSize, Qt
from PySide6.QtGui import QIcon, QIconEngine, QPainter, QPalette, QPixmap, QColor
from PySide6.QtWidgets import QApplication, QProxyStyle, QStyle, QWidget
from shiboken6 import isValid

from .icon_artwork import GLYPHS, paint as paint_artwork
from .icon_catalog import STANDARD_GLYPHS, TEXT_GLYPHS


# Qt copies QIcon values into controls without retaining the original Python
# icon wrapper. Keep Python virtual implementations alive for both those shared
# copies and QIcon.detach() clones. Qt still owns engine destruction; prune only
# wrappers whose native engine has been deleted (never evict a live engine).
_live_engines = []


def _retain_engine(engine):
    _live_engines[:] = [item for item in _live_engines if isValid(item)]
    _live_engines.append(engine)
    return engine


class VectorIconEngine(QIconEngine):
    """Resolve colors at paint time so retained QIcons survive a theme switch."""

    def __init__(self, glyph: str, semantic: str = "", *, backing: str = "",
                 surface: str = "", max_size: int = 0):
        super().__init__()
        if glyph not in GLYPHS:
            raise KeyError(glyph)
        self.glyph = glyph
        self.semantic = semantic
        self.backing = backing
        self.surface = surface
        self.max_size = max_size

    def clone(self):
        engine = VectorIconEngine(self.glyph, self.semantic, backing=self.backing,
                                  surface=self.surface, max_size=self.max_size)
        return _retain_engine(engine)

    def key(self):
        return "ScrephVectorIcon"

    def iconName(self):
        return self.glyph

    def isNull(self):
        return False

    def actualSize(self, size, mode, state):
        extent = min(size.width(), size.height())
        if self.max_size:
            extent = min(extent, self.max_size)
        return QSize(extent, extent)

    def paint(self, painter, rect, mode, state):
        size = self.actualSize(rect.size(), mode, state)
        box = QRectF(0, 0, size.width(), size.height())
        box.moveCenter(QRectF(rect).center())
        device = painter.device()
        palette = QPalette(device.palette() if isinstance(device, QWidget) else QApplication.palette())
        if self.surface == "timeline":
            # Timeline events keep their own dark surface in both app themes.
            palette.setColor(QPalette.ColorRole.Button, QColor("#111827"))
            palette.setColor(QPalette.ColorRole.ButtonText, QColor("#f8fafc"))
        paint_artwork(painter, box, self.glyph, palette, mode, self.semantic, self.backing)

    def pixmap(self, size, mode, state):
        return self.scaledPixmap(size, mode, state, 1.0)

    def scaledPixmap(self, size, mode, state, scale):
        # Pinned Qt 6.6 passes physical pixels here (Qt 6.8 changed this API).
        # Keep the requested canvas: QIcon 6.6 rewrites DPR for smaller pixmaps.
        # actualSize()/paint() limit the marker itself to its 12/14 px extent.
        logical = QSize(round(size.width() / scale), round(size.height() / scale))
        if logical.isEmpty():
            return QPixmap()
        result = QPixmap(size)
        result.setDevicePixelRatio(scale)
        result.fill(Qt.GlobalColor.transparent)
        painter = QPainter(result)
        try:
            self.paint(painter, QRect(0, 0, logical.width(), logical.height()), mode, state)
        finally:
            painter.end()
        return result


def themed_icon(glyph: str, semantic: str = "", *, backing: str = "",
                surface: str = "", max_size: int = 0) -> QIcon:
    engine = VectorIconEngine(glyph, semantic, backing=backing,
                              surface=surface, max_size=max_size)
    icon = QIcon(engine)
    _retain_engine(engine)
    return icon


def icon_label(text: str) -> str:
    """Remove one decorative prefix while retaining arrows inside the label."""
    label = text.lstrip()
    return label[1:].lstrip("\ufe0f ") if label[:1] in TEXT_GLYPHS else label


def set_icon_text(control, text: str, *, glyph: str, semantic: str = "") -> None:
    """Opt a button/action into vector decoration, preserving translated labels.

    Existing translation sources keep their decorative prefix; it is removed
    from the rendered label only on explicitly selected controls. Calling this
    again updates both icon and accessible text for transient or toggled states.
    """
    from .icon_motion import register_icon_motion

    label = icon_label(text)
    control.setText(label)
    control.setIcon(
        register_icon_motion(
            themed_icon(glyph, semantic),
            glyph,
            glyph=glyph,
            semantic=semantic,
        )
    )
    if isinstance(control, QWidget):
        control.setAccessibleName(label or control.toolTip())


class ScrephIconStyle(QProxyStyle):
    """Keep Fusion geometry, including the approved 32 px dialog artwork size."""

    def __init__(self):
        super().__init__("Fusion")
        self.setObjectName("fusion")

    if sys.platform == "linux":
        def polish(self, target):
            result = super().polish(target)
            if isinstance(target, QWidget):
                from .qt_application import register_polished_widget

                register_polished_widget(target)
            return result

    def pixelMetric(self, metric, option=None, widget=None):
        if metric == QStyle.PixelMetric.PM_MessageBoxIconSize:
            return 32
        # PySide can supply a retired or non-widget wrapper while a native
        # widget is being constructed. Never dereference that wrapper; Fusion
        # supports measuring without the optional widget context.
        if widget is not None and (not isinstance(widget, QWidget) or not isValid(widget)):
            widget = None
        return super().pixelMetric(metric, option, widget)

    def standardIcon(self, standardIcon, option=None, widget=None):
        spec = STANDARD_GLYPHS.get(standardIcon.name)
        if spec is not None:
            from .icon_motion import register_icon_motion

            maximum = 32 if standardIcon.name.startswith("SP_MessageBox") else 0
            return register_icon_motion(
                themed_icon(*spec, max_size=maximum),
                standardIcon.name,
                glyph=spec[0],
                semantic=spec[1],
            )
        return super().standardIcon(standardIcon, option, widget)

    def standardPixmap(self, standardPixmap, option=None, widget=None):
        if standardPixmap.name in STANDARD_GLYPHS:
            extent = 32 if standardPixmap.name.startswith("SP_MessageBox") else self.pixelMetric(QStyle.PixelMetric.PM_SmallIconSize, option, widget)
            dpr = widget.devicePixelRatioF() if widget is not None else QApplication.primaryScreen().devicePixelRatio()
            return self.standardIcon(standardPixmap, option, widget).pixmap(QSize(extent, extent), dpr)
        return super().standardPixmap(standardPixmap, option, widget)


def install_icon_style(app: QApplication) -> ScrephIconStyle:
    from .icon_motion import ensure_icon_motion_installed

    style = getattr(app, "_screph_icon_style", None)
    current = app.style()
    # A global stylesheet wraps the installed style in QStyleSheetStyle.
    # Replacing that base style restyles every widget in the application.
    if not (
        style is not None
        and isValid(style)
        and (
            current is style
            or current.metaObject().className() == "QStyleSheetStyle"
        )
    ):
        style = ScrephIconStyle()
        app.setStyle(style)
        # Qt owns destruction; retain the Python overrides for its lifetime.
        app._screph_icon_style = style
    ensure_icon_motion_installed(app)
    return style
