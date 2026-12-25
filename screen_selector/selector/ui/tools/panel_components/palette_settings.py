"""Quick Canvas settings projected into the tool palette.

The application adapter reads the existing owners; the spoiler keeps no
independent copy of their state.
"""

from __future__ import annotations

import logging

from PySide6.QtCore import QCoreApplication, QEvent, QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QGroupBox,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from screen_selector.selector.ui.canvas.settings_access import (
    geometry_settings_for_controller,
)
from screen_selector.voice_annotation_settings import (
    VOICE_ANNOTATION_AUTOSTART_SETTING_KEY,
    voice_annotation_autostart_enabled,
)

logger = logging.getLogger(__name__)

VOICE_AUTOSTART = "voice_autostart"
AUTO_PAN = "auto_pan"
NAVIGATOR = "navigator"
CURSOR_GUIDES = "cursor_guides"
MAGNIFIER = "magnifier"


class CanvasPaletteSettingsAdapter:
    """Apply palette changes through the same settings and live UI owners."""

    def __init__(self, main_window) -> None:
        self._window = main_window

    def available(self, key: str) -> bool:
        window = self._window
        if key == NAVIGATOR:
            return getattr(window, "navigator_controller", None) is not None
        if key == MAGNIFIER:
            return bool(
                getattr(window, "image_inspection_panel", None) is not None
                and getattr(window, "ui_manager", None) is not None
                and getattr(
                    getattr(window, "canvas_controller", None), "image_source", None
                ) is not None
            )
        if key in (VOICE_AUTOSTART, AUTO_PAN, CURSOR_GUIDES):
            return getattr(window, "settings_manager", None) is not None
        raise KeyError(key)

    def read(self, key: str) -> bool:
        window = self._window
        if key == VOICE_AUTOSTART:
            return voice_annotation_autostart_enabled(window.settings_manager)
        if key == AUTO_PAN:
            return geometry_settings_for_controller(
                window.canvas_controller
            ).auto_pan_enabled()
        if key == CURSOR_GUIDES:
            return geometry_settings_for_controller(
                window.canvas_controller
            ).cursor_guides_enabled()
        if key == NAVIGATOR:
            navigator = getattr(window, "navigator_controller", None)
            return bool(navigator is not None and navigator.is_enabled())
        if key == MAGNIFIER:
            manager = getattr(window, "ui_manager", None)
            return bool(manager is not None and manager.is_magnifier_visible())
        raise KeyError(key)

    def apply(self, key: str, enabled: bool) -> bool:
        from settings_modules.change_history import user_settings_change

        window = self._window
        enabled = bool(enabled)
        if not self.available(key):
            return False
        if key == NAVIGATOR:
            window.navigator_controller.set_enabled(enabled)
            return self.read(key) == enabled
        if key == MAGNIFIER:
            with user_settings_change(QCoreApplication.translate(
                "CanvasPaletteSettingsSpoiler", "Настройки Canvas"
            )):
                window.ui_manager.toggle_magnifier(enabled)
            return self.read(key) == enabled
        setting_key = {
            VOICE_AUTOSTART: VOICE_ANNOTATION_AUTOSTART_SETTING_KEY,
            AUTO_PAN: "selection.geometry.auto_pan_enabled",
            CURSOR_GUIDES: "selection.geometry.cursor_guides_enabled",
        }[key]
        with user_settings_change(QCoreApplication.translate(
            "CanvasPaletteSettingsSpoiler", "Настройки Canvas"
        )):
            saved = window.settings_manager.set_setting(setting_key, enabled)
        if saved and key == CURSOR_GUIDES:
            window.canvas_controller.update_view()
        return bool(saved) and self.read(key) == enabled


class CanvasPaletteSettingsSpoiler(QWidget):
    """Collapsed, grouped controls inside the quick palette's widget action."""

    geometry_changed = Signal()

    def __init__(self, adapter: CanvasPaletteSettingsAdapter, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("CanvasPaletteSettingsSpoiler")
        self._adapter = adapter
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 0)
        layout.setSpacing(4)

        self.toggle_button = QPushButton(self)
        self.toggle_button.setObjectName("CanvasPaletteSettingsToggle")
        self.toggle_button.setCheckable(True)
        self.toggle_button.setFlat(True)
        self.toggle_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.toggle_button.setStyleSheet(
            "text-align:left; padding:3px 6px; color:palette(button-text);"
        )
        self.toggle_button.toggled.connect(self._set_expanded)
        layout.addWidget(self.toggle_button)

        self.body = QWidget(self)
        self.body.setObjectName("CanvasPaletteSettingsBody")
        body_layout = QVBoxLayout(self.body)
        body_layout.setContentsMargins(4, 0, 4, 2)
        body_layout.setSpacing(6)
        self.groups: dict[str, QGroupBox] = {}
        for name in ("voice", "navigation", "display"):
            group = QGroupBox(self.body)
            group.setObjectName(f"CanvasPaletteSettingsGroup_{name}")
            group_layout = QVBoxLayout(group)
            group_layout.setContentsMargins(8, 6, 8, 6)
            group_layout.setSpacing(3)
            body_layout.addWidget(group)
            self.groups[name] = group

        self.checks: dict[str, QCheckBox] = {}
        for key, group_name in (
            (VOICE_AUTOSTART, "voice"),
            (AUTO_PAN, "navigation"),
            (NAVIGATOR, "navigation"),
            (CURSOR_GUIDES, "display"),
            (MAGNIFIER, "display"),
        ):
            checkbox = QCheckBox(self.groups[group_name])
            checkbox.setObjectName(f"CanvasPaletteSetting_{key}")
            checkbox.toggled.connect(
                lambda checked, setting=key: self._apply(setting, checked)
            )
            self.groups[group_name].layout().addWidget(checkbox)
            self.checks[key] = checkbox

        self.error_label = QLabel(self.body)
        self.error_label.setObjectName("CanvasPaletteSettingsError")
        self.error_label.setWordWrap(True)
        self.error_label.hide()
        body_layout.addWidget(self.error_label)
        self.body.hide()
        layout.addWidget(self.body)
        self.retranslate_ui()
        self.sync()

    def _set_expanded(self, expanded: bool) -> None:
        if expanded:
            self.sync()
        self.body.setVisible(expanded)
        self._update_toggle_text()
        self.geometry_changed.emit()

    def _update_toggle_text(self) -> None:
        label = self.tr("Настройки Canvas")
        self.toggle_button.setText(
            ("▾ " if self.toggle_button.isChecked() else "▸ ") + label
        )
        self.toggle_button.setAccessibleName(label)

    def sync(self) -> None:
        for key, checkbox in self.checks.items():
            try:
                available = self._adapter.available(key)
                checked = self._adapter.read(key) if available else False
            except Exception:
                logger.exception("Canvas palette setting state failed: %s", key)
                available = checked = False
            blocker = QSignalBlocker(checkbox)
            checkbox.setChecked(checked)
            checkbox.setEnabled(available)
            del blocker

    def _apply(self, key: str, checked: bool) -> None:
        try:
            saved = self._adapter.apply(key, checked)
        except Exception:
            logger.exception("Canvas palette setting update failed: %s", key)
            saved = False
        self.sync()
        self.error_label.setVisible(not saved)
        if not saved:
            self.error_label.setText(
                self.tr("Не удалось сохранить или применить настройку Canvas.")
            )
        self.geometry_changed.emit()

    def retranslate_ui(self) -> None:
        self._update_toggle_text()
        self.toggle_button.setToolTip(
            self.tr(
                "Быстрые настройки текущего Canvas. Раскройте блок, чтобы "
                "изменить голосовую аннотацию, навигацию и отображение."
            )
        )
        self.toggle_button.setAccessibleDescription(self.toggle_button.toolTip())
        self.groups["voice"].setTitle(self.tr("Голосовая аннотация"))
        self.groups["navigation"].setTitle(self.tr("Навигация"))
        self.groups["display"].setTitle(self.tr("Отображение"))
        labels_and_help = {
            VOICE_AUTOSTART: (
                self.tr("Автозапуск после действий"),
                self.tr(
                    "Автоматически открывать голосовую аннотацию после действий "
                    "на Canvas. Ручной запуск остаётся доступным через кнопку "
                    "«Голос. аннот.». Микрофон используется только во время "
                    "голосовой сессии."
                ),
            ),
            AUTO_PAN: (
                self.tr("Автоперемещение у края"),
                self.tr(
                    "Автоматически сдвигать изображение, когда активное "
                    "выделение подведено к краю видимой области. Изменение "
                    "действует со следующего жеста."
                ),
            ),
            NAVIGATOR: (
                self.tr("Миникарта"),
                self.tr(
                    "Показать или скрыть миникарту активного изображения; "
                    "размер меняется за левый нижний угол."
                ),
            ),
            CURSOR_GUIDES: (
                self.tr("Направляющие курсора"),
                self.tr(
                    "Показывать горизонтальную и вертикальную направляющие "
                    "через курсор в режимах создания элементов, областей и признаков."
                ),
            ),
            MAGNIFIER: (
                self.tr("Лупа"),
                self.tr(
                    "Показать или скрыть лупу для точного выбора пикселей и "
                    "границ. Нужны загруженное изображение и доступный инспектор."
                ),
            ),
        }
        for key, (label, tooltip) in labels_and_help.items():
            checkbox = self.checks[key]
            checkbox.setText(label)
            checkbox.setToolTip(tooltip)
            checkbox.setAccessibleDescription(tooltip)
        self.error_label.setText(
            self.tr("Не удалось сохранить или применить настройку Canvas.")
        )

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange and hasattr(self, "checks"):
            self.retranslate_ui()
