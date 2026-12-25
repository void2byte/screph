"""Secondary text has one muted color that follows the theme."""

import re
import subprocess
from collections import Counter
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import (
    QFrame,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

import gui.theme as theme
from ui_common.palette import (
    SECONDARY_TEXT,
    make_secondary,
    set_secondary_style_sheet,
)

ROOT = Path(__file__).resolve().parents[1]
# Solid blocks: the most frequent pixel is the text color, not its antialiasing.
TEXT = "\u2588" * 8


class _ThemeSettings:
    def __init__(self, mode: str):
        self.mode = mode

    def get_setting(self, key, default=None):
        return self.mode


@pytest.fixture
def set_theme(qapp):
    style, sheet = qapp.style().objectName(), qapp.styleSheet()
    palette = QPalette(qapp.palette())

    def apply(mode: str) -> None:
        theme.apply_global_theme(qapp, settings_manager=_ThemeSettings(mode))
        qapp.processEvents()

    yield apply
    qapp.setStyle(style)
    qapp.setPalette(palette)
    qapp.setStyleSheet(sheet)


@pytest.fixture
def host(qtbot):
    widget = QWidget()
    qtbot.addWidget(widget)
    QVBoxLayout(widget)
    widget.resize(160, 60)
    return widget


def _add(host: QWidget, widget: QWidget) -> QWidget:
    host.layout().addWidget(widget)
    return widget


def _text_color(host: QWidget, widget: QWidget) -> str:
    area = QRect(widget.mapTo(host, QPoint(0, 0)), widget.size())
    image = host.grab().toImage().copy(area)
    pixels = Counter(
        image.pixelColor(x, y).name()
        for x in range(image.width())
        for y in range(image.height())
    )
    pixels.pop(image.pixelColor(image.width() - 2, image.height() - 2).name())
    return pixels.most_common(1)[0][0]


def test_secondary_text_is_muted_in_both_themes_and_follows_the_change(
    qapp, host, set_theme
):
    main = _add(host, QLabel(TEXT))
    hint = _add(host, QLabel(TEXT))
    make_secondary(hint, "font-size: 11px;")
    link = _add(host, QLabel(f"<p>{TEXT}</p>"))
    link.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
    make_secondary(link)
    button = _add(host, QPushButton(TEXT))
    set_secondary_style_sheet(
        button, f"text-align: left; border: none; color: {SECONDARY_TEXT};"
    )
    items = _add(host, QListWidget())
    items.setFrameShape(QFrame.Shape.NoFrame)  # A frame has more pixels than the text.
    items.setFixedHeight(30)
    header = QListWidgetItem(TEXT)
    header.setFlags(Qt.ItemFlag.NoItemFlags)
    items.addItem(header)
    set_secondary_style_sheet(
        items, f"QListWidget::item:disabled {{ color: {SECONDARY_TEXT}; }}"
    )
    set_theme("light")
    host.show()

    for mode, main_color, muted in (
        ("light", "#000000", "#777777"),
        ("dark", "#ffffff", "#b4b4b4"),
        ("light", "#000000", "#777777"),
    ):
        set_theme(mode)
        assert _text_color(host, main) == main_color
        for widget in (hint, link, button):
            assert _text_color(host, widget) == muted, (mode, widget)
        # The list has its own, lighter background under the same color.
        assert _text_color(host, items) == ("#7f7f7f" if mode == "light" else muted)


def test_status_color_replaces_the_muted_color_until_the_status_is_neutral(
    qapp, host, set_theme
):
    status = _add(host, QLabel(TEXT))
    make_secondary(status)
    set_theme("light")
    host.show()

    # The exact color: a placeholder foreground role would draw it half transparent.
    status.setStyleSheet("color: #c62828;")
    assert _text_color(host, status) == "#c62828"
    set_theme("dark")
    assert _text_color(host, status) == "#c62828"

    make_secondary(status)
    assert _text_color(host, status) == "#b4b4b4"
    set_theme("light")
    assert _text_color(host, status) == "#777777"


def test_secondary_text_takes_the_palette_of_the_window_it_is_moved_to(
    qapp, host, set_theme
):
    set_theme("light")
    hint = QLabel(TEXT)
    make_secondary(hint)
    frame = _add(host, QFrame())
    palette = QPalette(frame.palette())
    palette.setColor(QPalette.ColorRole.PlaceholderText, Qt.GlobalColor.blue)
    frame.setPalette(palette)
    QVBoxLayout(frame).addWidget(hint)
    host.show()

    assert _text_color(host, hint) == "#0000ff"


def test_style_sheets_do_not_use_the_role_this_qt_ignores():
    # Qt 6.6 keeps the main text color for it and prints no warning.
    role = re.compile(r"palette\(\s*placeholder-text\s*\)")
    listed = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard",
         "--", "*.py", "*.qss", "*.ui"],
        cwd=ROOT, capture_output=True, check=True,
    ).stdout.decode("utf-8")
    found = [
        name for name in listed.split("\0")
        if name and (ROOT / name).is_file()
        and role.search((ROOT / name).read_text(encoding="utf-8", errors="replace"))
    ]
    assert not found, "Use ui_common.palette.make_secondary instead"
