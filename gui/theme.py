import os
import logging
from ui_common.icons import install_icon_style

from PySide6.QtWidgets import (
    QApplication,
    QAbstractButton,
    QAbstractSpinBox,
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLayout,
    QMessageBox,
    QSizePolicy,
    QWidget,
)
from PySide6.QtCore import QObject, QEvent, QTimer
from PySide6.QtGui import QPalette, QColor, QGuiApplication
from PySide6.QtCore import Qt
import shiboken6

logger = logging.getLogger(__name__)

_CONTROL_WIDTH_GUARD = None
_COMBO_BOX_MAX_WIDTH = 300
_EXPANDING_WIDTH_OPT_OUT = "screph_allow_expanding_width"
_FULL_WIDTH = "screph_full_width"  # a list of names that takes the whole row; set before the widget is shown
_ACTION_ROW_OPT_OUT = "screph_keep_spread_row"
_ACTION_ROW_PACKED = "screph_action_row_packed"
_TITLEBAR_APPLY_PENDING = "screph_titlebar_apply_pending"
_THEME_MODE_BY_TEXT = {
    "system": "system",
    "light": "light",
    "dark": "dark",
    "системная": "system",
    "светлая": "light",
    "темная": "dark",
}


def attach_theme_settings_manager(app: QApplication, settings_manager) -> None:
    """Attach the host settings backend used by theme helpers."""
    try:
        setattr(app, "_screph_settings_manager", settings_manager)
    except Exception:
        logger.debug("Could not attach settings manager to QApplication", exc_info=True)


def _resolve_theme_settings_manager(app=None, settings_manager=None):
    if settings_manager is not None:
        return settings_manager

    if app is not None:
        manager = getattr(app, "_screph_settings_manager", None)
        if manager is not None:
            return manager
        controller = getattr(app, "_screph_controller", None)
        manager = getattr(controller, "settings_manager", None)
        if manager is not None:
            return manager

    return None


def resolve_theme_settings_manager(app=None, settings_manager=None):
    """Return the settings backend attached to the GUI host, if any."""
    return _resolve_theme_settings_manager(
        app=app,
        settings_manager=settings_manager,
    )


def _normalize_theme_mode(value) -> str:
    text = str(value or "system").strip().lower()
    return _THEME_MODE_BY_TEXT.get(text, "system")


def _resolve_theme_mode(app=None, settings_manager=None) -> str:
    manager = _resolve_theme_settings_manager(
        app=app,
        settings_manager=settings_manager,
    )
    if manager is None:
        return "system"
    try:
        return _normalize_theme_mode(manager.get_setting("ui.theme", "system"))
    except Exception:
        logger.error("Failed to read ui.theme from settings backend", exc_info=True)
        return "system"


class _ControlWidthGuard(QObject):
    """Prevents small controls from stretching across the whole window."""

    def widget_polished(self, widget):
        """Keep the initial sizing pass within Qt's style-polish phase."""
        try:
            _apply_control_width_rules(widget)
        except Exception:
            pass

    def eventFilter(self, watched, event):
        if not isinstance(event, QEvent) or not isinstance(watched, QObject):
            return False
        try:
            if event.type() in (QEvent.Type.Polish, QEvent.Type.Show):
                _apply_control_width_rules(watched)
        except Exception:
            pass
        return False


def _apply_control_width_rules(widget):
    _constrain_control_width(widget)
    _compact_action_rows(widget)


def _should_install_live_control_width_guard() -> bool:
    # On Windows, the app-wide Qt event filter has been observed to crash in
    # Qt6Core.dll during language changes. Keep the eager pass over existing
    # widgets, but avoid the long-lived filter there.
    return os.name != "nt"


def _should_install_live_titlebar_auto_apply() -> bool:
    # Same Windows crash class as the control-width guard: an app-wide Qt
    # event filter can be hit during translation-driven widget churn and crash
    # inside Qt before Python can raise an exception.
    return os.name != "nt"


def _is_titlebar_scheme_target(widget) -> bool:
    if widget is None:
        return False

    try:
        if not widget.isWindow():
            return False
    except Exception:
        return False

    try:
        if isinstance(widget, QLabel):
            return False
    except Exception:
        pass

    try:
        if not str(widget.windowTitle() or "").strip():
            return False
    except Exception:
        return False

    try:
        flags = widget.windowFlags()
        window_type = flags & Qt.WindowType.WindowType_Mask
        if window_type in (
            Qt.WindowType.Tool,
            Qt.WindowType.ToolTip,
            Qt.WindowType.Popup,
            Qt.WindowType.SplashScreen,
        ):
            return False
        if flags & Qt.WindowType.FramelessWindowHint:
            return False
    except Exception:
        return False

    try:
        if widget.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground):
            return False
    except Exception:
        pass

    return True


def _schedule_titlebar_scheme_apply(widget) -> None:
    if not _is_titlebar_scheme_target(widget):
        return

    try:
        if bool(widget.property(_TITLEBAR_APPLY_PENDING)):
            return
        widget.setProperty(_TITLEBAR_APPLY_PENDING, True)
    except Exception:
        pass

    def _apply_later():
        try:
            if not shiboken6.isValid(widget):
                return
            try:
                widget.setProperty(_TITLEBAR_APPLY_PENDING, False)
            except Exception:
                pass
            if _is_titlebar_scheme_target(widget):
                apply_titlebar_scheme_for_widget(widget)
        finally:
            try:
                if shiboken6.isValid(widget):
                    widget.setProperty(_TITLEBAR_APPLY_PENDING, False)
            except Exception:
                pass

    # Avoid calling DWM APIs from the synchronous Qt show path on Windows.
    QTimer.singleShot(0, _apply_later)


def _iter_titlebar_scheme_targets(app: QApplication):
    try:
        widgets = app.topLevelWidgets()
    except Exception:
        widgets = app.allWidgets()

    for widget in widgets:
        if _is_titlebar_scheme_target(widget):
            yield widget


def _is_width_guard_target(widget) -> bool:
    return isinstance(widget, (QAbstractButton, QComboBox))


def _copy_size_policy_with_max_width(policy: QSizePolicy) -> QSizePolicy:
    copied = QSizePolicy(QSizePolicy.Policy.Maximum, policy.verticalPolicy())
    try:
        copied.setHorizontalStretch(policy.horizontalStretch())
        copied.setVerticalStretch(policy.verticalStretch())
        copied.setHeightForWidth(policy.hasHeightForWidth())
        copied.setRetainSizeWhenHidden(policy.retainSizeWhenHidden())
    except Exception:
        pass
    return copied


def _constrain_control_width(widget):
    if not _is_width_guard_target(widget):
        return
    if bool(widget.property(_FULL_WIDTH)):
        return
    if isinstance(widget, QComboBox):
        widget.setMaximumWidth(min(widget.maximumWidth(), _COMBO_BOX_MAX_WIDTH))
    if bool(widget.property(_EXPANDING_WIDTH_OPT_OUT)):
        return
    if widget.maximumWidth() < 16777215:
        return

    policy = widget.sizePolicy()
    if policy.horizontalPolicy() in (
        QSizePolicy.Policy.Fixed,
        QSizePolicy.Policy.Maximum,
    ):
        return

    widget.setSizePolicy(_copy_size_policy_with_max_width(policy))


def _iter_layouts(layout):
    """The layout of one widget together with the layouts nested inside it.

    Child widgets are not followed: every widget is handled when it is
    polished or shown itself, and the initial pass visits all widgets.

    Only ``QLayout`` objects are touched here. Asking a layout for its items
    (``itemAt``, ``spacerItem``) makes PySide keep a Python wrapper of every
    ``QLayoutItem`` for as long as the layout lives. An item is not a QObject,
    so nothing tells PySide when Qt deletes it, and Qt replaces items on its
    own (``QDialogButtonBox`` on every style change, ``QFormLayout`` rows).
    The wrapper then stays registered at the freed address, and the next
    object allocated there is handed to Python with the item's type: an
    access violation inside this very walk.
    """
    if layout is None:
        return

    yield layout
    yield from layout.findChildren(QLayout)


def _row_widgets(layout) -> list | None:
    """Widgets placed directly in a row, found without wrapping its items."""
    parent = layout.parentWidget()
    if parent is None:
        return None
    return [
        child
        for child in parent.children()
        if isinstance(child, QWidget) and layout.indexOf(child) >= 0
    ]


def _is_compact_action_widget(widget) -> bool:
    # A wrapped label is text that wants the width of the row: packed beside
    # its buttons, it shrank to Qt's guess for wrapped text and broke a status
    # line into four short lines with the free space after the buttons.
    if isinstance(widget, QLabel):
        return not widget.wordWrap()
    return isinstance(
        widget,
        (
            QAbstractButton,
            QComboBox,
            QAbstractSpinBox,
        ),
    )


def _should_pack_action_row(layout) -> bool:
    if not isinstance(layout, QHBoxLayout):
        return False
    if bool(layout.property(_ACTION_ROW_OPT_OUT)):
        return False
    if bool(layout.property(_ACTION_ROW_PACKED)):
        return False
    count = layout.count()
    if count == 0:
        return False

    widgets = _row_widgets(layout)
    # A stretch, a spacer or a nested layout is an item that is not a widget.
    if widgets is None or len(widgets) != count:
        return False
    if not all(_is_compact_action_widget(widget) for widget in widgets):
        return False
    # A widget with its own stretch factor already arranges the row (a status
    # caption that pushes its button to the right edge); one more stretch
    # would split the free space and leave the button in the middle.
    if any(layout.stretch(layout.indexOf(widget)) > 0 for widget in widgets):
        return False
    return any(isinstance(widget, QAbstractButton) for widget in widgets)


def _pack_action_row(layout):
    if not _should_pack_action_row(layout):
        return

    layout.addStretch(1)
    if layout.spacing() < 0 or layout.spacing() > 8:
        layout.setSpacing(8)
    layout.setProperty(_ACTION_ROW_PACKED, True)


def _compact_action_rows(widget):
    if not isinstance(widget, QWidget):
        return

    try:
        # ``QWidget.layout`` explicitly: settings tabs derived from BaseTab
        # replace the ``layout`` method with an attribute of the same name.
        widget_layout = QWidget.layout(widget)
    except Exception:
        return

    if widget_layout is None:
        return

    for child_layout in _iter_layouts(widget_layout):
        _pack_action_row(child_layout)


def _install_control_width_guard(app: QApplication):
    global _CONTROL_WIDTH_GUARD
    if _CONTROL_WIDTH_GUARD is None and _should_install_live_control_width_guard():
        _CONTROL_WIDTH_GUARD = _ControlWidthGuard(app)
        app.installEventFilter(_CONTROL_WIDTH_GUARD)

    try:
        for widget in app.allWidgets():
            _apply_control_width_rules(widget)
    except Exception:
        pass


def configure_platform_darkmode():
    if os.name == "nt" and not os.environ.get("QT_QPA_PLATFORM"):
        os.environ["QT_QPA_PLATFORM"] = "windows:darkmode=2"


def detect_system_dark() -> bool:
    try:
        hints = QGuiApplication.styleHints()
        scheme = hints.colorScheme()
        return int(scheme) == int(Qt.ColorScheme.Dark)
    except Exception:
        return _detect_windows_apps_dark()


def _detect_windows_apps_dark() -> bool:
    if os.name != "nt":
        return False
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
        ) as key:
            value, _value_type = winreg.QueryValueEx(key, "AppsUseLightTheme")
        return int(value) == 0
    except Exception:
        return False


GLOBAL_THEME_RULES = (
    "QSpinBox, QDoubleSpinBox { max-width: 120px; }\n"
    "QComboBox { max-width: 300px; }\n"
    f'QComboBox[{_FULL_WIDTH}="true"] {{ max-width: 10000px; }}'
)

# Shared look of the settings window pages, applied to their common container.
# - A group title sits on the frame line in the group's own bold font (QSS
#   fonts do not propagate to the group's children); with Fusion it stood in
#   ordinary weight above a faint frame and read like one more field label.
# - A numeric field with a reset button keeps one width for usual values, so
#   the reset buttons of neighbouring rows line up; a longer value still
#   widens its own field.
# A group or page with its own style sheet keeps it: the nearer sheet wins.
_SETTINGS_PAGE_RULES = """
QGroupBox {
    font-weight: 600;
    border: 1px solid palette(mid);
    border-radius: 6px;
    margin-top: 0.8em;
    padding-top: 0.4em;
}
QGroupBox::title {
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 10px;
    padding: 0px 4px;
    background-color: palette(window);
}
QGroupBox[flat="true"] {
    border: none;
    border-radius: 0px;
}
NumericParamControl QAbstractSpinBox {
    min-width: 6em;
}
"""


def settings_page_style_sheet() -> str:
    """Style sheet for the container of the settings window pages."""
    return _SETTINGS_PAGE_RULES


def apply_settings_page_conventions(page) -> None:
    """Give a settings page the project's label alignment and control widths.

    Most settings forms align their labels to the right next to the field,
    the rest kept Fusion's left default, so neighbouring groups of one page
    started their labels at different edges. Only ``QFormLayout`` objects are
    visited: no layout item is wrapped (see ``_iter_layouts``).

    Buttons, check boxes and lists of the page get the theme's width rules:
    a button keeps its own width instead of spanning the window and a row of
    buttons is packed. Elsewhere these rules come from the live guard when a
    widget is polished, but Windows has no live guard (an app-wide event
    filter crashed there) and the pages are created lazily, after the
    startup pass. The rules are idempotent, so the window repeats this when a
    page is shown again and picks up controls a page created since.
    """
    if page is None or not shiboken6.isValid(page):
        return
    alignment = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
    for form in page.findChildren(QFormLayout):
        if form.labelAlignment() != alignment:
            form.setLabelAlignment(alignment)
    _apply_control_width_rules(page)
    for widget in page.findChildren(QWidget):
        _apply_control_width_rules(widget)


def _dark_palette(standard_palette: QPalette) -> QPalette:
    palette = QPalette(standard_palette)
    palette.setColor(QPalette.Window, QColor(53, 53, 53))
    palette.setColor(QPalette.WindowText, QColor(255, 255, 255))
    palette.setColor(QPalette.Base, QColor(35, 35, 35))
    palette.setColor(QPalette.AlternateBase, QColor(53, 53, 53))
    palette.setColor(QPalette.ToolTipBase, QColor(43, 43, 43))
    palette.setColor(QPalette.ToolTipText, QColor(255, 255, 255))
    palette.setColor(QPalette.Text, QColor(255, 255, 255))
    palette.setColor(QPalette.PlaceholderText, QColor(180, 180, 180))
    palette.setColor(QPalette.Button, QColor(53, 53, 53))
    palette.setColor(QPalette.ButtonText, QColor(255, 255, 255))
    palette.setColor(QPalette.BrightText, QColor(255, 0, 0))
    palette.setColor(QPalette.Link, QColor(42, 130, 218))
    palette.setColor(QPalette.Highlight, QColor(42, 130, 218))
    palette.setColor(QPalette.HighlightedText, QColor(0, 0, 0))
    palette.setColor(QPalette.Light, QColor(77, 77, 77))
    palette.setColor(QPalette.Mid, QColor(102, 102, 102))
    palette.setColor(QPalette.Dark, QColor(35, 35, 35))
    palette.setColor(QPalette.Shadow, QColor(20, 20, 20))
    palette.setColor(QPalette.Disabled, QPalette.WindowText, QColor(190, 190, 190))
    palette.setColor(QPalette.Disabled, QPalette.Text, QColor(190, 190, 190))
    palette.setColor(QPalette.Disabled, QPalette.ButtonText, QColor(190, 190, 190))
    palette.setColor(QPalette.Disabled, QPalette.Highlight, QColor(80, 80, 80))
    palette.setColor(QPalette.Disabled, QPalette.HighlightedText, QColor(220, 220, 220))
    return palette


def _light_palette() -> QPalette:
    """Fusion's light palette, independent of the system colour scheme.

    In Qt 6.6 ``QStyle.standardPalette()`` of Fusion follows the system
    scheme: with Windows in dark mode it is dark, and the "Light" theme
    showed a dark window. PySide 6.6 cannot override the scheme
    (``QStyleHints.setColorScheme`` arrived in Qt 6.8), so the colours of
    Qt's own light Fusion palette (``qt_fusionPalette``) are built here.
    """
    window_text = QColor(Qt.GlobalColor.black)
    background = QColor(239, 239, 239)
    light = background.lighter(150)
    mid = background.darker(130)
    mid_light = mid.lighter(110)
    base = QColor(Qt.GlobalColor.white)
    dark = background.darker(150)
    shadow = dark.darker(135)
    highlight = QColor(48, 140, 198)
    disabled_text = QColor(190, 190, 190)
    placeholder = QColor(window_text)
    placeholder.setAlpha(128)

    palette = QPalette(window_text, background, light, dark, mid, window_text, base)
    palette.setColor(QPalette.Midlight, mid_light)
    palette.setColor(QPalette.Button, background)
    palette.setColor(QPalette.Shadow, shadow)
    palette.setColor(QPalette.HighlightedText, QColor(Qt.GlobalColor.white))
    palette.setColor(QPalette.PlaceholderText, placeholder)
    palette.setColor(QPalette.Disabled, QPalette.Text, disabled_text)
    palette.setColor(QPalette.Disabled, QPalette.WindowText, disabled_text)
    palette.setColor(QPalette.Disabled, QPalette.ButtonText, disabled_text)
    palette.setColor(QPalette.Disabled, QPalette.Base, background)
    palette.setColor(QPalette.Disabled, QPalette.Dark, QColor(209, 209, 209).darker(110))
    palette.setColor(QPalette.Disabled, QPalette.Shadow, shadow.lighter(150))
    for group in (QPalette.Active, QPalette.Inactive):
        palette.setColor(group, QPalette.Highlight, highlight)
        palette.setColor(group, QPalette.Accent, highlight)
    palette.setColor(QPalette.Disabled, QPalette.Highlight, QColor(145, 145, 145))
    palette.setColor(QPalette.Disabled, QPalette.Accent, QColor(145, 145, 145))
    return palette


def _refresh_palette_styles(app: QApplication) -> None:
    # The application stylesheet also caches inherited palettes on ordinary
    # children, even when neither their own rules nor an ancestor's use
    # palette(...). Refresh parents before children without replacing the
    # stylesheet or broadcasting StyleChange through the widget tree.
    def depth(widget):
        result = 0
        parent = widget.parentWidget()
        while parent is not None:
            result += 1
            parent = parent.parentWidget()
        return result

    widgets = sorted(app.allWidgets(), key=depth)
    for widget in widgets:
        if shiboken6.isValid(widget):
            style = widget.style()
            style.unpolish(widget)
            style.polish(widget)
            # QSS polish reapplies content-box max-width (plus frame), so
            # restore only the outer-width contract. A palette refresh must
            # not traverse or repack the widget's existing layout hierarchy.
            _constrain_control_width(widget)
            QWidget.update(widget)
    # QMessageBox stores a rendered pixmap for its standard icon. Qt refreshes
    # it on StyleChange, but a palette-only update leaves that bitmap cached.
    # Regenerate after child palettes are polished, preserving custom pixmaps
    # (setIconPixmap marks their owner as NoIcon).
    for widget in widgets:
        if isinstance(widget, QMessageBox) and shiboken6.isValid(widget):
            icon = widget.icon()
            if icon != QMessageBox.Icon.NoIcon:
                widget.setIcon(icon)


def apply_global_theme(app: QApplication, settings_manager=None):
    """Keep one Fusion style and stylesheet; change only the theme palette."""
    try:
        _install_control_width_guard(app)
        style = install_icon_style(app)
        mode = _resolve_theme_mode(app=app, settings_manager=settings_manager)
        is_dark = mode == "dark" or (mode == "system" and detect_system_dark())
        palette = style.standardPalette()
        if is_dark:
            palette = _dark_palette(palette)
        elif mode == "light":
            palette = _light_palette()
        elif mode == "system":
            palette.setColor(QPalette.PlaceholderText, QColor(128, 128, 128))
        palette_changed = app.palette() != palette
        if palette_changed:
            app.setPalette(palette)
        # Fusion paints global surfaces from the palette. Only invariant
        # geometry belongs in global QSS, so a theme change needs no reset.
        if app.styleSheet() != GLOBAL_THEME_RULES:
            app.setStyleSheet(GLOBAL_THEME_RULES)
        elif palette_changed:
            _refresh_palette_styles(app)
    except Exception:
        logger.exception("Failed to apply the application theme")


def connect_color_scheme_listener(app: QApplication, settings_manager=None):
    try:
        QGuiApplication.styleHints().colorSchemeChanged.connect(
            lambda: apply_global_theme(app, settings_manager=settings_manager)
        )
    except Exception:
        pass


def apply_titlebar_scheme_from_settings(settings_manager=None):
    try:
        app = QApplication.instance()
        mode = _resolve_theme_mode(app=app, settings_manager=settings_manager)
        hints = QGuiApplication.styleHints()
        if mode == "dark":
            try:
                hints.setColorScheme(Qt.ColorScheme.Dark)
            except Exception:
                pass
        elif mode == "light":
            try:
                hints.setColorScheme(Qt.ColorScheme.Light)
            except Exception:
                pass
        else:
            try:
                hints.unsetColorScheme()
            except Exception:
                pass
        try:
            enable = False
            if mode == "dark":
                enable = True
            elif mode == "system":
                enable = detect_system_dark()
            app = QApplication.instance()
            if app:
                for w in app.topLevelWidgets():
                    if not _is_titlebar_scheme_target(w):
                        continue
                    try:
                        import ctypes

                        hwnd = int(w.winId())
                        value = ctypes.c_int(1 if enable else 0)
                        try:
                            DWMWA_USE_IMMERSIVE_DARK_MODE = 20
                            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                                hwnd,
                                DWMWA_USE_IMMERSIVE_DARK_MODE,
                                ctypes.byref(value),
                                ctypes.sizeof(value),
                            )
                        except Exception:
                            DWMWA_USE_IMMERSIVE_DARK_MODE = 19
                            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                                hwnd,
                                DWMWA_USE_IMMERSIVE_DARK_MODE,
                                ctypes.byref(value),
                                ctypes.sizeof(value),
                            )
                        try:
                            if enable:
                                caption = ctypes.c_int(int(0x002B2B2B))
                                text = ctypes.c_int(int(0x00FFFFFF))
                            else:
                                caption = ctypes.c_int(int(0x00F0F0F0))
                                text = ctypes.c_int(int(0x00000000))
                            DWMWA_CAPTION_COLOR = 35
                            DWMWA_TEXT_COLOR = 36
                            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                                hwnd,
                                DWMWA_CAPTION_COLOR,
                                ctypes.byref(caption),
                                ctypes.sizeof(caption),
                            )
                            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                                hwnd,
                                DWMWA_TEXT_COLOR,
                                ctypes.byref(text),
                                ctypes.sizeof(text),
                            )
                        except Exception:
                            pass
                    except Exception:
                        pass
        except Exception:
            pass
    except Exception:
        pass


def apply_titlebar_scheme_for_widget(widget, settings_manager=None):
    if not _is_titlebar_scheme_target(widget):
        return
    try:
        app = QApplication.instance()
        mode = _resolve_theme_mode(app=app, settings_manager=settings_manager)
        enable = False
        if mode == "dark":
            enable = True
        elif mode == "system":
            enable = detect_system_dark()
        import ctypes

        hwnd = int(widget.winId())
        value = ctypes.c_int(1 if enable else 0)
        try:
            DWMWA_USE_IMMERSIVE_DARK_MODE = 20
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd,
                DWMWA_USE_IMMERSIVE_DARK_MODE,
                ctypes.byref(value),
                ctypes.sizeof(value),
            )
        except Exception:
            try:
                DWMWA_USE_IMMERSIVE_DARK_MODE = 19
                ctypes.windll.dwmapi.DwmSetWindowAttribute(
                    hwnd,
                    DWMWA_USE_IMMERSIVE_DARK_MODE,
                    ctypes.byref(value),
                    ctypes.sizeof(value),
                )
            except Exception:
                pass
        try:
            if enable:
                caption = ctypes.c_int(int(0x002B2B2B))
                textc = ctypes.c_int(int(0x00FFFFFF))
            else:
                caption = ctypes.c_int(int(0x00F0F0F0))
                textc = ctypes.c_int(int(0x00000000))
            DWMWA_CAPTION_COLOR = 35
            DWMWA_TEXT_COLOR = 36
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, DWMWA_CAPTION_COLOR, ctypes.byref(caption), ctypes.sizeof(caption)
            )
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, DWMWA_TEXT_COLOR, ctypes.byref(textc), ctypes.sizeof(textc)
            )
        except Exception:
            pass
    except Exception:
        pass


class _TitlebarAutoApplier(QObject):
    def eventFilter(self, obj, event):
        if not isinstance(event, QEvent) or not isinstance(obj, QObject):
            return False
        try:
            if event.type() in (QEvent.Show, QEvent.WindowStateChange):
                try:
                    from PySide6.QtWidgets import QWidget

                    if isinstance(obj, QWidget):
                        _schedule_titlebar_scheme_apply(obj)
                except Exception:
                    pass
            return False
        except Exception:
            return False


def install_titlebar_auto_apply(app: QApplication):
    try:
        for widget in _iter_titlebar_scheme_targets(app):
            try:
                _schedule_titlebar_scheme_apply(widget)
            except Exception:
                pass

        if not _should_install_live_titlebar_auto_apply():
            return

        applier = _TitlebarAutoApplier(app)
        app.installEventFilter(applier)
        try:
            setattr(app, "_titlebar_auto_applier", applier)
        except Exception:
            pass
    except Exception:
        pass
