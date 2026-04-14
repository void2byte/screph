"""
Модуль для применения настроек к различным компонентам приложения (новая версия).
Использует точечную нотацию ключей и опциональную инъекцию SettingsManager.
"""

import logging
import os
import datetime
from typing import Optional

from PySide6.QtCore import QObject, Signal

from .settings_manager import SettingsManager
from screen_selector.selector.ui.styling.selection_style_settings import (
    SelectionStyleSettings,
)

logger = logging.getLogger(__name__)


class SettingsApplicator(QObject):
    """Класс для применения настроек к компонентам приложения"""

    hotkeys_changed = Signal(dict)
    voice_settings_changed = Signal(dict)
    ui_settings_changed = Signal(dict)
    notification_settings_changed = Signal(dict)
    file_settings_changed = Signal(dict)
    magnifier_settings_changed = Signal(dict)

    def __init__(self, settings_manager: Optional[SettingsManager] = None):
        super().__init__()
        self.settings_manager = settings_manager or SettingsManager.instance()

    def apply_all_settings(
        self,
        tray_app=None,
        element_selector=None,
        voice_widget=None,
        magnifier_widget=None,
    ):
        if tray_app:
            self.apply_hotkey_settings(tray_app)
            self.apply_notification_settings(tray_app)
        if element_selector:
            self.apply_element_selector_settings(element_selector)
        if voice_widget:
            self.apply_voice_annotation_settings(voice_widget)
        if magnifier_widget:
            self.apply_magnifier_settings(magnifier_widget)

    def apply_hotkey_settings(self, tray_app):
        hotkeys = {
            "start_selection": self.settings_manager.get_setting(
                "hotkeys.start_selection", "Ctrl+Alt+S"
            ),
            "minimize_dialog": self.settings_manager.get_setting(
                "hotkeys.minimize_dialog", "S"
            ),
            "voice_annotation": self.settings_manager.get_setting(
                "hotkeys.voice_annotation", "V"
            ),
        }
        self.hotkeys_changed.emit(hotkeys)
        logger.debug("Применены настройки горячих клавиш")

    def apply_element_selector_settings(self, element_selector):
        # Включает применение UI и magnifier
        self.apply_ui_settings(element_selector)
        if hasattr(element_selector, "magnifier"):
            self.apply_magnifier_settings(element_selector.magnifier)
        selection_settings = {
            "min_width": self.settings_manager.get_setting("selection.min_width", 10),
            "min_height": self.settings_manager.get_setting("selection.min_height", 10),
            "darkening_factor": self.settings_manager.get_setting(
                "selection.darkening_factor", 0.5
            ),
        }
        # Применение стиля выделения к CanvasWidgetView
        style = SelectionStyleSettings(
            fixed_thickness=bool(
                self.settings_manager.get_setting(
                    "selection.style.fixed_thickness", True, expected_type=bool
                )
            ),
            default_width=float(
                self.settings_manager.get_setting(
                    "selection.style.default_width", 1.0, expected_type=float
                )
            ),
            selected_width=float(
                self.settings_manager.get_setting(
                    "selection.style.selected_width", 2.0, expected_type=float
                )
            ),
            highlight_width=float(
                self.settings_manager.get_setting(
                    "selection.style.highlight_width", 2.0, expected_type=float
                )
            ),
            edge_width=float(
                self.settings_manager.get_setting(
                    "selection.style.edge_width", 1.5, expected_type=float
                )
            ),
            dash_len_ratio=float(
                self.settings_manager.get_setting(
                    "selection.style.dash_len_ratio", 3.0, expected_type=float
                )
            ),
            dash_gap_ratio=float(
                self.settings_manager.get_setting(
                    "selection.style.dash_gap_ratio", 2.0, expected_type=float
                )
            ),
            default_color=str(
                self.settings_manager.get_setting(
                    "selection.style.default_color", "#000000", expected_type=str
                )
            ),
            selected_color=str(
                self.settings_manager.get_setting(
                    "selection.style.selected_color", "#FF0000", expected_type=str
                )
            ),
            highlight_color=str(
                self.settings_manager.get_setting(
                    "selection.style.highlight_color", "#00FF00", expected_type=str
                )
            ),
            edge_color=str(
                self.settings_manager.get_setting(
                    "selection.style.edge_color", "#FFD700", expected_type=str
                )
            ),
        )
        try:
            if (
                element_selector
                and hasattr(element_selector, "canvas_view")
                and element_selector.canvas_view
            ):
                element_selector.canvas_view.set_selection_style(style)
                logger.debug("Применён стиль выделения к CanvasWidgetView")
        except Exception as e:
            logger.warning(f"Не удалось применить стиль выделения: {e}")
        magnifier_settings = {
            "enabled": self.settings_manager.get_setting("magnifier.enabled", True),
            "zoom_factor": self.settings_manager.get_setting(
                "magnifier.zoom_factor", 2.0
            ),
            "size": self.settings_manager.get_setting("magnifier.size", 200),
            "grid_enabled": self.settings_manager.get_setting(
                "magnifier.grid_enabled", True
            ),
        }
        ui_settings = {
            "highlight_color": self.settings_manager.get_setting(
                "ui.highlight_color", "#FF0000"
            ),
            "selection_border_width": self.settings_manager.get_setting(
                "ui.selection_border_width", 2
            ),
        }
        self.ui_settings_changed.emit(
            {
                "selection": selection_settings,
                "magnifier": magnifier_settings,
                "ui": ui_settings,
            }
        )
        logger.debug("Применены настройки селектора элементов")

    def apply_voice_annotation_settings(self, voice_widget):
        recognizer_type = self.settings_manager.get_setting(
            "voice_recognition.recognizer_type", "vosk"
        )
        provider_key = (
            f"voice_recognition.{recognizer_type}.max_duration"
            if recognizer_type in {"vosk", "yandex", "google", "openai"}
            else None
        )
        max_duration = (
            self.settings_manager.get_setting(provider_key, 300)
            if provider_key
            else 300
        )
        voice_settings = {
            "max_duration": max_duration,
            "auto_recognition": self.settings_manager.get_setting(
                "voice_annotation.auto_recognition", True
            ),
            "audio_quality": self.settings_manager.get_setting(
                "voice_annotation.audio_quality", "medium"
            ),
        }
        self.voice_settings_changed.emit(voice_settings)

    def apply_magnifier_settings(self, magnifier_widget):
        magnifier_settings = {
            "zoom_factor": self.settings_manager.get_setting(
                "magnifier.zoom_factor", 3.0
            ),
            "size": self.settings_manager.get_setting("magnifier.size", 240),
            "grid_enabled": self.settings_manager.get_setting(
                "magnifier.grid_enabled", True
            ),
            "grid_size": self.settings_manager.get_setting("magnifier.grid_size", 20),
        }
        self.magnifier_settings_changed.emit(magnifier_settings)
        if magnifier_widget:
            if hasattr(magnifier_widget, "set_zoom_factor"):
                magnifier_widget.set_zoom_factor(magnifier_settings["zoom_factor"])
            if hasattr(magnifier_widget, "set_size"):
                magnifier_widget.set_size(magnifier_settings["size"])
            if hasattr(magnifier_widget, "set_grid_enabled"):
                magnifier_widget.set_grid_enabled(magnifier_settings["grid_enabled"])
            if hasattr(magnifier_widget, "set_grid_size"):
                magnifier_widget.set_grid_size(magnifier_settings["grid_size"])
        logger.debug("Применены настройки лупы")

    def apply_notification_settings(self, tray_app):
        notification_settings = {
            "show_on_startup": self.settings_manager.get_setting(
                "notifications.show_on_startup", True
            ),
            "show_on_capture": self.settings_manager.get_setting(
                "notifications.show_on_capture", True
            ),
            "show_on_save": self.settings_manager.get_setting(
                "notifications.show_on_save", True
            ),
            "sound_enabled": self.settings_manager.get_setting(
                "notifications.sound_enabled", True
            ),
        }
        self.notification_settings_changed.emit(notification_settings)
        logger.debug("Применены настройки уведомлений")

    def apply_ui_settings(self, element_selector):
        # Хук для совместимости, если нужен прямой апдейт UI
        pass

    def get_file_name(self, base_name: str, extension: Optional[str] = None) -> str:
        add_timestamp = self.settings_manager.get_setting("files.add_timestamp", True)
        timestamp_format = self.settings_manager.get_setting(
            "files.timestamp_format", "%Y%m%d_%H%M%S"
        )
        image_format = extension or self.settings_manager.get_setting(
            "files.image_format", "png"
        )
        if add_timestamp:
            timestamp = datetime.datetime.now().strftime(timestamp_format)
            file_name = f"{base_name}_{timestamp}.{image_format}"
        else:
            file_name = f"{base_name}.{image_format}"
        if self.settings_manager.get_setting("files.create_subdirs_by_date", False):
            date_dir = datetime.datetime.now().strftime("%Y-%m-%d")
            file_name = os.path.join(date_dir, file_name)
            if not os.path.exists(date_dir):
                os.makedirs(date_dir)
        return file_name

    def get_image_save_options(self) -> dict:
        image_format = self.settings_manager.get_setting("files.image_format", "png")
        # Всегда используем PNG для сохранения (с альфой), игнорируя jpg в новых режимах
        png_compression = int(
            self.settings_manager.get_setting("files.png_compression", 6)
        )
        return {"format": "png", "png_compression": png_compression}
        options = {"format": image_format}
        if image_format == "jpg":
            quality = self.settings_manager.get_setting("files.jpg_quality", 90)
            options["quality"] = quality
        return options
