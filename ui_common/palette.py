from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication, QLabel, QWidget

# Stands for the muted color inside a sheet of ``set_secondary_style_sheet``.
SECONDARY_TEXT = "@secondary-text"


def mix_color(left: QColor, right: QColor, amount: float) -> QColor:
    """Blend two opaque UI colors without assuming a light or dark theme."""

    ratio = max(0.0, min(1.0, float(amount)))
    return QColor(
        round(left.red() * (1.0 - ratio) + right.red() * ratio),
        round(left.green() * (1.0 - ratio) + right.green() * ratio),
        round(left.blue() * (1.0 - ratio) + right.blue() * ratio),
    )


def html_palette_tokens(palette: QPalette) -> dict[str, str]:
    """Return concrete colors for rich text, where Qt palette() QSS is unavailable."""

    base = QColor(palette.color(QPalette.ColorRole.Base))
    text = QColor(palette.color(QPalette.ColorRole.Text))
    alternate = QColor(palette.color(QPalette.ColorRole.AlternateBase))
    muted = QColor(palette.color(QPalette.ColorRole.PlaceholderText))
    link = QColor(palette.color(QPalette.ColorRole.Link))
    is_dark = base.lightnessF() < 0.5
    return {
        "base": base.name(),
        "text": text.name(),
        "muted": muted.name(),
        "link": link.name(),
        "alternate": mix_color(base, alternate, 0.65).name(),
        "chip": mix_color(base, text, 0.12 if is_dark else 0.07).name(),
        "border": mix_color(base, text, 0.22 if is_dark else 0.15).name(),
    }


def semantic_html_colors(palette: QPalette, accent: str) -> tuple[str, str, str]:
    """Return accent, readable tinted surface, and title colors for rich-text cards."""

    base = QColor(palette.color(QPalette.ColorRole.Base))
    text = QColor(palette.color(QPalette.ColorRole.Text))
    accent_color = QColor(accent)
    is_dark = base.lightnessF() < 0.5
    surface = mix_color(base, accent_color, 0.16 if is_dark else 0.09)
    title = mix_color(text, accent_color, 0.30 if is_dark else 0.22)
    return accent_color.name(), surface.name(), title.name()


class _SecondaryStyleSheet(QObject):
    """Keeps the muted color in one widget's style sheet equal to the theme's."""

    def __init__(self, widget: QWidget) -> None:
        super().__init__(widget)
        self._sheet = ""
        self._applied = None
        widget.installEventFilter(self)

    def set_sheet(self, sheet: str) -> None:
        self._sheet = sheet
        self._apply()

    def _apply(self) -> None:
        widget = self.parent()
        # The widget's own palette is not a source: a ``color`` rule rewrites
        # its placeholder color.
        owner = widget.parentWidget()
        palette = QApplication.palette() if owner is None else owner.palette()
        color = palette.color(QPalette.ColorRole.PlaceholderText)
        self._applied = self._sheet.replace(
            SECONDARY_TEXT, color.name(QColor.NameFormat.HexArgb)
        )
        if widget.styleSheet() != self._applied:
            widget.setStyleSheet(self._applied)

    def eventFilter(self, watched, event) -> bool:
        if event.type() in (QEvent.Type.PaletteChange, QEvent.Type.ParentChange):
            # A sheet set by the owner since then, such as a status color, stays.
            if self.parent().styleSheet() == self._applied:
                self._apply()
        return False


def set_secondary_style_sheet(widget: QWidget, sheet: str) -> None:
    """Set a style sheet that may use ``SECONDARY_TEXT`` as a color.

    Style sheets of Qt 6.6 do not know the placeholder-text palette role: they
    ignore it without a warning and keep the main text color. The real color
    is written instead and follows theme changes until the widget gets another
    style sheet.
    """
    binding = widget.findChild(
        _SecondaryStyleSheet, options=Qt.FindChildOption.FindDirectChildrenOnly
    )
    if binding is None:
        binding = _SecondaryStyleSheet(widget)
    binding.set_sheet(sheet)


def make_secondary(label: QLabel, style: str = "") -> None:
    """Show a hint, an explanation or a neutral status in the theme's muted color.

    ``style`` holds the other rules of the label, such as font size or padding.
    A status color is set over it with a plain ``setStyleSheet`` and removed by
    calling this function again. ``setForegroundRole(PlaceholderText)`` would
    not allow that: Qt draws a style sheet color at half opacity in that role.
    """
    # The selector keeps the color out of the label's tooltip.
    set_secondary_style_sheet(label, f"QLabel {{ color: {SECONDARY_TEXT}; {style} }}")


__all__ = [
    "SECONDARY_TEXT",
    "html_palette_tokens",
    "make_secondary",
    "mix_color",
    "semantic_html_colors",
    "set_secondary_style_sheet",
]
