from PySide6.QtCore import QEvent, QObject
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QComboBox, QListView, QMenu, QStyle

import gui.theme as theme
from screen_selector.capture.ui.capture_ui_tokens import (
    NAV_BUTTON_QSS,
    TIMELINE_SLIDER_QSS,
)
from screen_selector.selector.ui.styling.dock_panel_style import (
    get_dock_panel_style,
)


class _ThemeSettings:
    def __init__(self, mode: str):
        self.mode = mode

    def get_setting(self, key, default=None):
        assert key == "ui.theme"
        return self.mode


class _StyleChangeCounter(QObject):
    def __init__(self):
        super().__init__()
        self.count = 0

    def eventFilter(self, watched, event):
        if event.type() == QEvent.StyleChange:
            self.count += 1
        return False


def test_theme_changes_recolor_existing_widgets_without_restyling(qapp, qtbot):
    previous_style = qapp.style().objectName()
    previous_palette = QPalette(qapp.palette())
    previous_style_sheet = qapp.styleSheet()
    counter = _StyleChangeCounter()
    menu = QMenu()
    menu.addAction("Theme preview")
    menu.resize(200, 120)
    combo = QComboBox()
    combo.addItem("Existing control")
    styled_menu = QMenu()
    styled_menu.addAction("Local palette stylesheet")
    styled_menu.setStyleSheet("QMenu { background: palette(window); }")
    styled_menu.resize(200, 120)
    view = QListView()
    view.setStyleSheet("QListView { background: palette(base); }")
    qtbot.addWidget(menu)
    qtbot.addWidget(combo)
    qtbot.addWidget(styled_menu)
    qtbot.addWidget(view)
    try:
        theme.apply_global_theme(qapp, settings_manager=_ThemeSettings("light"))
        menu.ensurePolished()
        combo.ensurePolished()
        styled_menu.ensurePolished()
        view.ensurePolished()
        qapp.processEvents()
        menu.installEventFilter(counter)
        combo.installEventFilter(counter)
        styled_menu.installEventFilter(counter)
        light_color = qapp.palette().color(QPalette.Window)
        light_pixels = menu.grab().toImage()
        light_background = light_pixels.pixelColor(5, light_pixels.height() - 5)

        for mode, expected in (("dark", "#353535"), ("light", light_color.name())):
            theme.apply_global_theme(qapp, settings_manager=_ThemeSettings(mode))
            qapp.processEvents()
            pixels = menu.grab().toImage()
            background = pixels.pixelColor(5, pixels.height() - 5)
            assert menu.palette().color(QPalette.Window).name() == expected
            if mode == "dark":
                assert background.lightness() < light_background.lightness()
            else:
                assert background == light_background
            styled_pixels = styled_menu.grab().toImage()
            assert styled_pixels.pixelColor(5, styled_pixels.height() - 5).name() == expected
            assert view.palette().color(QPalette.Base) == qapp.palette().color(QPalette.Base)
            assert qapp.style().pixelMetric(QStyle.PM_MessageBoxIconSize) == 32
            assert combo.maximumWidth() == 300
        assert counter.count == 0
    finally:
        menu.removeEventFilter(counter)
        combo.removeEventFilter(counter)
        styled_menu.removeEventFilter(counter)
        qapp.setStyle(previous_style)
        qapp.setPalette(previous_palette)
        qapp.setStyleSheet(previous_style_sheet)


def test_light_theme_restores_standard_palette_after_dark_theme(qapp):
    previous_style = qapp.style().objectName()
    previous_palette = QPalette(qapp.palette())
    previous_style_sheet = qapp.styleSheet()

    try:
        theme.apply_global_theme(qapp, settings_manager=_ThemeSettings("dark"))
        assert qapp.palette().color(QPalette.Window).name() == "#353535"

        theme.apply_global_theme(qapp, settings_manager=_ThemeSettings("light"))

        # Fusion's own light palette, not standardPalette(): in Qt 6.6 that
        # follows the system scheme and is dark when Windows is dark.
        assert qapp.palette().color(QPalette.Window).name() == "#efefef"
        assert qapp.palette().color(QPalette.Base).name() == "#ffffff"
    finally:
        qapp.setStyle(previous_style)
        qapp.setPalette(previous_palette)
        qapp.setStyleSheet(previous_style_sheet)


def test_shared_surface_styles_follow_the_active_qt_palette():
    styles = "\n".join(
        (get_dock_panel_style(), TIMELINE_SLIDER_QSS, NAV_BUTTON_QSS)
    ).lower()

    assert "palette(window)" in styles
    assert "palette(text)" in styles or "palette(window-text)" in styles
    assert "palette(highlight)" in styles
    assert "rgba(" not in styles
