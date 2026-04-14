import logging
from typing import TYPE_CHECKING, Optional

from PySide6.QtCore import QPoint, QPointF, QTimer, QRect, QStandardPaths, QSize
from PySide6.QtGui import QCursor, QPixmap, QPainter, QColor, QGuiApplication, QAction
from PySide6.QtWidgets import QMessageBox

from screen_selector.selector.integrations.voice.voice_annotation_adapter import (
    VoiceAnnotationHandler,
)

# VoiceAnnotationWidget больше не создается здесь напрямую
# from voice_control.voice_annotation_widget import VoiceAnnotationWidget

# Импорты для лупы
from screen_selector.selector.ui.tools.magnifier.magnifier_widget import MagnifierWidget
from screen_selector.selector.ui.tools.magnifier.magnifier_settings_handler import MagnifierSettingsHandler
from settings_modules.settings_manager import SettingsManager

if TYPE_CHECKING:
    from .main_window import MainWindow

logger = logging.getLogger(__name__)


class UIManager:
    def tr(self, text):
        return self.translation_manager.translate(text)

    def retranslate_ui(self):
        # Обновление переводов управляемых компонент.
        # Делегируем переводы виджета голосовой аннотации адаптеру, если поддерживается.
        try:
            if hasattr(self.voice_annotation_handler, "retranslate_ui"):
                self.voice_annotation_handler.retranslate_ui()
        except Exception:
            pass

    def __init__(
        self,
        main_window_ref: "MainWindow",
        settings_manager: SettingsManager,
        translation_manager,
    ):
        self.translation_manager = translation_manager
        self.main_window_ref = main_window_ref
        self.settings_manager = settings_manager

        self.voice_annotation_handler = VoiceAnnotationHandler(
            main_window_ref=self.main_window_ref,
            settings_manager=self.settings_manager,
            translation_manager=self.translation_manager,
            q_object_parent=self.main_window_ref,
        )
        self.voice_annotation_handler.annotation_updated.connect(
            self._on_voice_annotation_handler_updated
        )

        # Инициализация лупы
        self.magnifier_settings_handler = MagnifierSettingsHandler(
            parent=self.main_window_ref
        )
        initial_magnifier_size = QSize(
            self.magnifier_settings_handler.size, self.magnifier_settings_handler.size
        )
        initial_zoom_factor = self.magnifier_settings_handler.zoom_factor

        self.magnifier_widget = MagnifierWidget(
            parent=self.main_window_ref,
            initial_size=initial_magnifier_size,
            zoom_factor=initial_zoom_factor,
        )
        self.magnifier_widget.set_grid_visible(
            self.magnifier_settings_handler.grid_enabled
        )
        # self.magnifier_widget.set_grid_pixel_size(self.magnifier_settings_handler.grid_pixel_size) # Если есть в настройках

        self.magnifier_widget.visibility_changed.connect(
            self._on_magnifier_visibility_changed
        )

        # TODO: Подключить сигналы от MagnifierSettingsHandler к методам UIManager или MagnifierWidget
        # self.magnifier_settings_handler.settings_changed.connect(self.apply_magnifier_settings_from_handler)

        # Включаем лупу по умолчанию при запуске - ПЕРЕНЕСЕНО В MAINWINDOW
        # logger.info("UIManager: Попытка включить лупу по умолчанию при запуске.")
        # self.toggle_magnifier(True)

    def auto_finalize_if_pending(self) -> bool:
        """
        Проверяет, есть ли активная сессия голосовой аннотации, и если да,
        принудительно её завершает.
        Возвращает True, если аннотация была активна и предпринята попытка завершения,
        иначе False.
        """
        if self.voice_annotation_handler.is_widget_visible():
            target_id = self.voice_annotation_handler.get_target_element_id()
            logger.info(
                f"Обнаружена активная голосовая аннотация для элемента {target_id}. Принудительное завершение."
            )
            return self.voice_annotation_handler.force_finalize_annotation()
        return False

    def start_voice_annotation(self):
        """Инициирует процесс голосовой аннотации, показывая виджет, если элемент выбран."""
        # Сначала проверяем и завершаем любую "подвисшую" аннотацию
        if self.auto_finalize_if_pending():
            logger.debug(
                "Предыдущая голосовая аннотация была принудительно завершена. Добавляем задержку перед новой сессией."
            )
            # Добавляем задержку чтобы дать время на завершение распознавания
            QTimer.singleShot(200, self._proceed_with_new_annotation)
            return  # Возвращаемся, чтобы не начинать новую сессию сразу

        # Если нет активной сессии, продолжаем сразу
        self._proceed_with_new_annotation()

    def _proceed_with_new_annotation(self):
        """Продолжает процесс создания новой голосовой аннотации."""
        # Дополнительная защита от наложения: если к этому моменту активна сессия, завершаем и перезапланируем
        if self.auto_finalize_if_pending():
            logger.debug(
                "Обнаружена активная аннотация непосредственно перед запуском новой; перезапланируем старт через 200 мс."
            )
            QTimer.singleShot(200, self._proceed_with_new_annotation)
            return
        current_element_id = (
            self.main_window_ref.info_panel_controller.current_selected_element_id
        )

        if not current_element_id:
            QMessageBox.information(
                self.main_window_ref,
                self.tr("Голосовая аннотация"),
                self.tr("Пожалуйста, сначала выберите элемент для аннотирования."),
            )
            logger.debug(
                "UIManager: Попытка голосовой аннотации без выбранного элемента."
            )
            return

        logger.debug(
            f"UIManager: Запрос на отображение виджета голосовой аннотации для элемента {current_element_id}"
        )
        target_element = self.main_window_ref.selection_manager.get_element_by_id(
            current_element_id
        )
        if not target_element:
            QMessageBox.warning(
                self.main_window_ref,
                self.tr("Ошибка"),
                self.tr(f"Не удалось найти элемент с ID: {current_element_id}"),
            )
            logger.error(
                f"UIManager: Не удалось получить объект элемента для ID: {current_element_id}"
            )
            return

        current_pos = QCursor.pos()
        self.voice_annotation_handler.start_annotation(target_element, current_pos)

    def _on_voice_annotation_handler_updated(self, element_id: str, text: str):
        """Обрабатывает сигнал annotation_updated от VoiceAnnotationHandler."""
        if element_id and text.strip():
            logger.info(
                f"UIManager: Получена голосовая аннотация для элемента {element_id}: '{text[:50]}...' ({len(text)} символов)"
            )
            self.main_window_ref.info_panel_controller.update_element_main_annotation(
                element_id, text.strip()
            )
            self.main_window_ref.update_status_bar(
                self.tr(f"Голосовая аннотация добавлена к элементу {element_id}.")
            )
        elif not element_id:
            logger.warning(
                "UIManager: Голосовая аннотация получена, но ID элемента отсутствует."
            )
            self.main_window_ref.update_status_bar(
                self.tr("Ошибка: ID элемента не был передан для сохранения аннотации.")
            )
        else:  # text.strip() is empty
            logger.debug(
                f"UIManager: Получена пустая голосовая аннотация для элемента {element_id}."
            )
            self.main_window_ref.info_panel_controller.update_element_main_annotation(
                element_id, ""
            )
            self.main_window_ref.update_status_bar(
                self.tr(f"Пустая аннотация сохранена для элемента {element_id}.")
            )

    # --- Методы для управления лупой ---
    def _on_magnifier_visibility_changed(self, visible: bool):
        """Слот для обработки изменения видимости лупы. Обновляет кнопку в ToolsPanel."""
        if (
            hasattr(self.main_window_ref, "tools_panel")
            and self.main_window_ref.tools_panel
        ):
            self.main_window_ref.tools_panel.set_magnifier_button_checked(visible)
            logger.debug(
                f"UIManager: Кнопка лупы в ToolsPanel обновлена на {'checked' if visible else 'unchecked'}"
            )

    def toggle_magnifier(self, checked: bool):
        if not self.magnifier_widget:
            logger.error(
                "UIManager: MagnifierWidget не инициализирован, создание нового MagnifierWidget."
            )
            self.magnifier_widget = MagnifierWidget(
                parent=self.main_window_ref,
                initial_size=QSize(
                    self.magnifier_settings_handler.size,
                    self.magnifier_settings_handler.size,
                ),
                zoom_factor=self.magnifier_settings_handler.zoom_factor,
            )

        logger.debug(f"UIManager: toggle_magnifier вызван с checked={checked}")

        if checked:
            canvas_pixmap = None
            if self.main_window_ref and self.main_window_ref.canvas_controller:
                canvas_pixmap = self.main_window_ref.canvas_controller.base_pixmap

            if canvas_pixmap and not canvas_pixmap.isNull():
                self.magnifier_widget.set_pixmap(canvas_pixmap)
                current_cursor_pos = QPointF(QCursor.pos())
                self.magnifier_widget.update_position_and_show(current_cursor_pos)
                self.magnifier_widget.raise_()
            else:
                logger.warning(
                    "UIManager: Не удалось получить валидный pixmap для лупы. Лупа не будет показана."
                )
                self.magnifier_widget.hide_widget()
                # Кнопка должна вернуться в отжатое состояние, сигнал visibility_changed это сделает
        else:
            self.magnifier_widget.hide_widget()

    def update_magnifier_position(self, global_pos: QPointF):
        """Обновляет позицию лупы. Вызывается при движении мыши."""
        if self.magnifier_widget and self.magnifier_widget.is_intended_to_be_visible:
            self.magnifier_widget.update_position_and_show(global_pos)

    def update_magnifier_pixmap(self, pixmap: QPixmap):
        """Обновляет изображение в лупе (например, после нового скриншота)."""
        if not self.magnifier_widget:
            return

        self.magnifier_widget.set_pixmap(pixmap)
        if (
            self.magnifier_widget.is_intended_to_be_visible
            and pixmap
            and not pixmap.isNull()
        ):
            current_cursor_pos = QPointF(QCursor.pos())
            self.magnifier_widget.update_position_and_show(current_cursor_pos)
            logger.debug(
                "UIManager: Pixmap лупы обновлен, позиция и видимость актуализированы."
            )
        elif not pixmap or pixmap.isNull():
            if self.magnifier_widget.is_intended_to_be_visible:
                logger.debug("UIManager: Передан невалидный pixmap, скрываем лупу.")
                self.magnifier_widget.hide_widget()

    def apply_magnifier_settings(self, settings: dict):
        """Применяет настройки к лупе из переданного словаря."""
        logger.debug(f"UIManager: Применение настроек лупы из словаря: {settings}")
        if not self.magnifier_widget:
            return

        if "zoom_factor" in settings:
            self.magnifier_widget.set_zoom_factor(float(settings["zoom_factor"]))
        if "size" in settings:
            self.magnifier_widget.set_widget_size(int(settings["size"]))
        if "grid_enabled" in settings:
            self.magnifier_widget.set_grid_visible(bool(settings["grid_enabled"]))
        if "grid_pixel_size" in settings:
            self.magnifier_widget.set_grid_pixel_size(int(settings["grid_pixel_size"]))

    def get_magnifier_settings_handler(self) -> MagnifierSettingsHandler:
        """Возвращает обработчик настроек лупы."""
        return self.magnifier_settings_handler

    def is_magnifier_visible(self) -> bool:
        """Проверяет, видна ли лупа."""
        return self.magnifier_widget.isVisible()

    def cleanup_resources(self):
        """Очищает ресурсы, используемые UIManager."""
        logger.debug("UIManager: Очистка ресурсов...")
        self.voice_annotation_handler.cleanup_resources()
        if self.magnifier_widget:
            self.magnifier_widget.hide()
            self.magnifier_widget.deleteLater()
            self.magnifier_widget = None
        logger.debug("UIManager: Ресурсы очищены.")

