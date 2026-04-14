import os
from PySide6.QtWidgets import (
    QApplication,
    QAbstractButton,
    QAbstractSpinBox,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
)
from PySide6.QtCore import QObject, QEvent
from PySide6.QtGui import QPalette, QColor, QGuiApplication
from PySide6.QtCore import Qt
from settings_modules.settings_manager import SettingsManager

_CONTROL_WIDTH_GUARD = None
_EXPANDING_WIDTH_OPT_OUT = "screph_allow_expanding_width"
_ACTION_ROW_OPT_OUT = "screph_keep_spread_row"
_ACTION_ROW_PACKED = "screph_action_row_packed"


class _ControlWidthGuard(QObject):
    """Prevents small controls from stretching across the whole window."""

    def eventFilter(self, watched, event):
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
    if layout is None:
        return

    yield layout
    for index in range(layout.count()):
        item = layout.itemAt(index)
        child_layout = item.layout()
        if child_layout is not None:
            yield from _iter_layouts(child_layout)
            continue

        child_widget = item.widget()
        if child_widget is not None and child_widget.layout() is not None:
            yield from _iter_layouts(child_widget.layout())


def _is_compact_action_widget(widget) -> bool:
    return isinstance(
        widget,
        (
            QAbstractButton,
            QComboBox,
            QAbstractSpinBox,
            QLabel,
        ),
    )


def _should_pack_action_row(layout) -> bool:
    if not isinstance(layout, QHBoxLayout):
        return False
    if bool(layout.property(_ACTION_ROW_OPT_OUT)):
        return False
    if bool(layout.property(_ACTION_ROW_PACKED)):
        return False
    if layout.count() == 0:
        return False

    last_item = layout.itemAt(layout.count() - 1)
    if last_item is not None and last_item.spacerItem() is not None:
        return False

    widgets_count = 0
    buttons_count = 0

    for index in range(layout.count()):
        item = layout.itemAt(index)
        if item.spacerItem() is not None:
            return False
        if item.layout() is not None:
            return False

        widget = item.widget()
        if widget is None:
            return False
        if not _is_compact_action_widget(widget):
            return False

        widgets_count += 1
        if isinstance(widget, QAbstractButton):
            buttons_count += 1

    return widgets_count > 0 and buttons_count > 0


def _pack_action_row(layout):
    if not _should_pack_action_row(layout):
        return

    layout.addStretch(1)
    if layout.spacing() < 0 or layout.spacing() > 8:
        layout.setSpacing(8)
    layout.setProperty(_ACTION_ROW_PACKED, True)


def _compact_action_rows(widget):
    layout_method = getattr(widget, "layout", None)
    if layout_method is None:
        return

    try:
        widget_layout = widget.layout()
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
    try:
        if os.name == "nt":
            v = os.environ.get("QT_QPA_PLATFORM", "")
            if not v or "windows:darkmode" not in v:
                os.environ["QT_QPA_PLATFORM"] = "windows:darkmode=2"
    except Exception:
        pass


def detect_system_dark() -> bool:
    try:
        hints = QGuiApplication.styleHints()
        scheme = hints.colorScheme()
        return int(scheme) == int(Qt.ColorScheme.Dark)
    except Exception:
        try:
            from PySide6.QtCore import QSettings

            s = QSettings(
                r"HKEY_CURRENT_USER\\Software\\Microsoft\\Windows\\CurrentVersion\\Themes\\Personalize",  # pragma: allowlist secret
                QSettings.NativeFormat,
            )
            v = s.value("AppsUseLightTheme", 1)
            return int(v) == 0
        except Exception:
            return False


def apply_global_theme(app: QApplication):
    try:
        _install_control_width_guard(app)
        base_rules = (
            "QSpinBox, QDoubleSpinBox { max-width: 120px; }\n"
            "QComboBox { min-width: 0px; qproperty-sizeAdjustPolicy: AdjustToContents; qproperty-minimumContentsLength: 0; }"
        )
        sm = SettingsManager.instance()
        val = sm.get_setting("ui.theme", "system")
        text = str(val).strip().lower()
        mapping = {
            "system": "system",
            "light": "light",
            "dark": "dark",
            "системная": "system",
            "светлая": "light",
            "темная": "dark",
        }
        mode = mapping.get(text, "system")
        if mode == "system":
            is_dark = False
            try:
                hints = QGuiApplication.styleHints()
                scheme = hints.colorScheme()
                is_dark = int(scheme) == int(Qt.ColorScheme.Dark)
            except Exception:
                try:
                    from PySide6.QtCore import QSettings

                    s = QSettings(
                        r"HKEY_CURRENT_USER\\Software\\Microsoft\\Windows\\CurrentVersion\\Themes\\Personalize",  # pragma: allowlist secret
                        QSettings.NativeFormat,
                    )
                    v = s.value("AppsUseLightTheme", 1)
                    is_dark = int(v) == 0
                except Exception:
                    is_dark = False
            if is_dark:
                p = QPalette()
                p.setColor(QPalette.Window, QColor(53, 53, 53))
                p.setColor(QPalette.WindowText, QColor(255, 255, 255))
                p.setColor(QPalette.Base, QColor(35, 35, 35))
                p.setColor(QPalette.AlternateBase, QColor(53, 53, 53))
                p.setColor(QPalette.ToolTipBase, QColor(255, 255, 255))
                p.setColor(QPalette.ToolTipText, QColor(255, 255, 255))
                p.setColor(QPalette.Text, QColor(255, 255, 255))
                try:
                    p.setColor(QPalette.PlaceholderText, QColor(180, 180, 180))
                except Exception:
                    pass
                p.setColor(QPalette.Button, QColor(53, 53, 53))
                p.setColor(QPalette.ButtonText, QColor(255, 255, 255))
                p.setColor(QPalette.BrightText, QColor(255, 0, 0))
                p.setColor(QPalette.Link, QColor(42, 130, 218))
                p.setColor(QPalette.Highlight, QColor(42, 130, 218))
                p.setColor(QPalette.HighlightedText, QColor(0, 0, 0))
                p.setColor(QPalette.Dark, QColor(35, 35, 35))
                p.setColor(QPalette.Shadow, QColor(20, 20, 20))
                p.setColor(
                    QPalette.Disabled, QPalette.WindowText, QColor(127, 127, 127)
                )
                p.setColor(QPalette.Disabled, QPalette.Text, QColor(127, 127, 127))
                p.setColor(
                    QPalette.Disabled, QPalette.ButtonText, QColor(127, 127, 127)
                )
                p.setColor(QPalette.Disabled, QPalette.Highlight, QColor(80, 80, 80))
                p.setColor(
                    QPalette.Disabled, QPalette.HighlightedText, QColor(127, 127, 127)
                )
                app.setStyle("Fusion")
                app.setPalette(p)
                dark_rules = (
                    "QMenuBar { background-color: #353535; color: #ffffff; }\n"
                    "QMenuBar::item:selected { background-color: #2a82da; }\n"
                    "QMenu { background-color: #353535; color: #ffffff; border: 1px solid #666; }\n"
                    "QMenu::item:selected { background-color: #2a82da; }\n"
                    "QToolTip { background-color: #2b2b2b; color: #ffffff; border: 1px solid #666666; }\n"
                    "QTabWidget::pane { border: 1px solid #666; }\n"
                    "QTabBar::tab { background: #3a3a3a; color: #ffffff; border: 1px solid #666; padding: 6px; }\n"
                    "QTabBar::tab:selected { background: #2a82da; }\n"
                    "QTabBar::tab:hover { background: #4d4d4d; }"
                )
                app.setStyleSheet(base_rules + "\n" + dark_rules)
            else:
                app.setStyle("Fusion")
                try:
                    pal = QPalette()
                    pal.setColor(QPalette.PlaceholderText, QColor(128, 128, 128))
                    app.setPalette(pal)
                except Exception:
                    app.setPalette(QPalette())
                app.setStyleSheet(base_rules)
        elif mode == "dark":
            p = QPalette()
            p.setColor(QPalette.Window, QColor(53, 53, 53))
            p.setColor(QPalette.WindowText, QColor(255, 255, 255))
            p.setColor(QPalette.Base, QColor(35, 35, 35))
            p.setColor(QPalette.AlternateBase, QColor(53, 53, 53))
            p.setColor(QPalette.ToolTipBase, QColor(255, 255, 255))
            p.setColor(QPalette.ToolTipText, QColor(255, 255, 255))
            p.setColor(QPalette.Text, QColor(255, 255, 255))
            try:
                p.setColor(QPalette.PlaceholderText, QColor(180, 180, 180))
            except Exception:
                pass
            p.setColor(QPalette.Button, QColor(53, 53, 53))
            p.setColor(QPalette.ButtonText, QColor(255, 255, 255))
            p.setColor(QPalette.BrightText, QColor(255, 0, 0))
            p.setColor(QPalette.Link, QColor(42, 130, 218))
            p.setColor(QPalette.Highlight, QColor(42, 130, 218))
            p.setColor(QPalette.HighlightedText, QColor(0, 0, 0))
            p.setColor(QPalette.Dark, QColor(35, 35, 35))
            p.setColor(QPalette.Shadow, QColor(20, 20, 20))
            p.setColor(QPalette.Disabled, QPalette.WindowText, QColor(127, 127, 127))
            p.setColor(QPalette.Disabled, QPalette.Text, QColor(127, 127, 127))
            p.setColor(QPalette.Disabled, QPalette.ButtonText, QColor(127, 127, 127))
            p.setColor(QPalette.Disabled, QPalette.Highlight, QColor(80, 80, 80))
            p.setColor(
                QPalette.Disabled, QPalette.HighlightedText, QColor(127, 127, 127)
            )
            app.setStyle("Fusion")
            app.setPalette(p)
            dark_rules = (
                "QMenuBar { background-color: #353535; color: #ffffff; }\n"
                "QMenuBar::item:selected { background-color: #2a82da; }\n"
                "QMenu { background-color: #353535; color: #ffffff; border: 1px solid #666; }\n"
                "QMenu::item:selected { background-color: #2a82da; }\n"
                "QToolTip { background-color: #2b2b2b; color: #ffffff; border: 1px solid #666666; }\n"
                "QTabWidget::pane { border: 1px solid #666; }\n"
                "QTabBar::tab { background: #3a3a3a; color: #ffffff; border: 1px solid #666; padding: 6px; }\n"
                "QTabBar::tab:selected { background: #2a82da; }\n"
                "QTabBar::tab:hover { background: #4d4d4d; }"
            )
            app.setStyleSheet(base_rules + "\n" + dark_rules)
        else:
            app.setStyle("Fusion")
            app.setPalette(QPalette())
            app.setStyleSheet(base_rules)
    except Exception:
        pass


def connect_color_scheme_listener(app: QApplication):
    try:
        QGuiApplication.styleHints().colorSchemeChanged.connect(
            lambda: apply_global_theme(app)
        )
    except Exception:
        pass


def apply_titlebar_scheme_from_settings():
    try:
        sm = SettingsManager.instance()
        val = sm.get_setting("ui.theme", "system")
        text = str(val).strip().lower()
        mapping = {
            "system": "system",
            "light": "light",
            "dark": "dark",
            "системная": "system",
            "светлая": "light",
            "темная": "dark",
        }
        mode = mapping.get(text, "system")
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
        try:
            app = QApplication.instance()
            if app:
                for w in app.topLevelWidgets():
                    try:
                        was_visible = w.isVisible()
                        w.hide()
                        if was_visible:
                            w.show()
                    except Exception:
                        pass
        except Exception:
            pass
    except Exception:
        pass


def apply_titlebar_scheme_for_widget(widget):
    try:
        sm = SettingsManager.instance()
        val = sm.get_setting("ui.theme", "system")
        text = str(val).strip().lower()
        mapping = {
            "system": "system",
            "light": "light",
            "dark": "dark",
            "системная": "system",
            "светлая": "light",
            "темная": "dark",
        }
        mode = mapping.get(text, "system")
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
        try:
            if event.type() in (QEvent.Show, QEvent.WindowStateChange):
                try:
                    from PySide6.QtWidgets import QWidget

                    if isinstance(obj, QWidget) and obj.isWindow():
                        apply_titlebar_scheme_for_widget(obj)
                except Exception:
                    pass
            return False
        except Exception:
            return False


def install_titlebar_auto_apply(app: QApplication):
    try:
        applier = _TitlebarAutoApplier(app)
        app.installEventFilter(applier)
        try:
            setattr(app, "_titlebar_auto_applier", applier)
        except Exception:
            pass
    except Exception:
        pass
