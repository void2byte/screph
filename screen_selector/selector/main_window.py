"""
Модуль содержит главное окно приложения для выделения элементов.
"""

import os
import sys
import logging
from typing import Dict, Optional
from PySide6.QtWidgets import (
    QMainWindow,
    QMessageBox,
    QApplication,
    QDockWidget,
)
from PySide6.QtCore import QPointF
try:
    from settings_modules.settings_manager import SettingsManager
    from settings_modules.selector_settings_dialog import SelectorSettingsDialog
except ModuleNotFoundError:
    _current_dir = os.path.dirname(os.path.abspath(__file__))
    _project_root = os.path.abspath(
        os.path.join(_current_dir, "..", "..")
    )
    if _project_root not in sys.path:
        sys.path.insert(0, _project_root)
    from settings_modules.settings_manager import SettingsManager
    from settings_modules.selector_settings_dialog import SelectorSettingsDialog

from screen_selector.selector.domain.graph import GraphManager
from screen_selector.selector.ui.canvas.connection_ui import (
    ConnectionUIManager,
)
from screen_selector.selector.application.screenshot_service import ScreenshotService
from screen_selector.selector.actions import (
    MainWindowActionHandler,
)
from screen_selector.selector.ui.shell.ui_manager import UIManager
from screen_selector.capture.widget import ScreenCaptureWidget
from screen_selector.shared.translation import (
    TranslationManager,
    get_translation_manager,
)
from screen_selector.selector.ui.zoom.zoom_manager import ZoomManager
from screen_selector.selector.ui.shell.tooltip_manager import TooltipManager
from screen_selector.selector.integrations.voice.voice_annotation_binder import (
    VoiceAnnotationBinder,
)
from screen_selector.selector.ui.shell.main_window_setup import (
    finalize_main_window_ui,
    setup_canvas_area,
    setup_info_panel_and_selection,
    setup_tools_panel,
)
from screen_selector.selector.ui.shell.main_window_events import (
    handle_close_event,
    handle_key_press,
    handle_mouse_move,
    refresh_after_project_load,
    refresh_ui,
    reset_panels_and_managers,
)
from screen_selector.selector.ui.shell.window_mode_manager import WindowModeManager
from screen_selector.selector.ui.shell.window_state import (
    load_window_state as restore_window_state,
)

logger = logging.getLogger(__name__)


class MainWindow(QMainWindow):
    """
    Главное окно приложения для выделения элементов на экране.
    """

    SESSION_DATA_SUBDIR = "session_data"  # Имя поддиректории

    def __init__(
        self,
        settings_manager=None,
        default_save_dir=None,
        auto_save_base_dir: Optional[str] = None,
        translation_manager=None,
        on_settings_requested_callback=None,
    ):
        super().__init__()
        # Callback для открытия настроек (если передан)
        self.on_settings_requested_callback = on_settings_requested_callback

        # Инициализация TranslationManager
        if translation_manager:
            self.translation_manager = translation_manager
        else:
            # Если TranslationManager не передан, получаем его через get_translation_manager
            # который должен быть уже инициализирован с SettingsManager в tray_app
            # или создаем новый, если это автономный запуск.
            if not settings_manager:
                self.settings_manager = SettingsManager.instance()
            else:
                self.settings_manager = settings_manager
            self.translation_manager = get_translation_manager(self.settings_manager)
        self.unsaved_changes = False
        self.last_annotation_screenshot_path: Optional[str] = None
        self.auto_save_base_dir = auto_save_base_dir  # <-- Сохраняем

        self.original_window_flags = (
            self.windowFlags()
        )  # Сохраняем оригинальные флаги окна
        self.is_true_fullscreen = False
        self.dock_widgets_visibility_before_fullscreen: Dict[str, bool] = {}
        self.tools_dock: Optional[QDockWidget] = None
        self.info_dock: Optional[QDockWidget] = None
        self.capture_dock: Optional[QDockWidget] = None

        # Инициализация SettingsManager
        if settings_manager:
            self.settings_manager = settings_manager
        else:
            self.settings_manager = (
                SettingsManager.instance()
            )  # Создаем по умолчанию, если не передан

        self.default_save_dir = default_save_dir  # Сохраняем default_save_dir

        self.selection_manager = GraphManager()
        self.connection_ui_manager = ConnectionUIManager(
            graph_manager=self.selection_manager, main_window=self
        )

        if self.auto_save_base_dir:
            base_selector_path = os.path.join(
                self.auto_save_base_dir, "selector"
            )
        else:
            project_root = os.path.abspath(
                os.path.join(os.path.dirname(__file__), "..", "..")
            )
            base_selector_path = os.path.join(
                project_root,
                "automation_runtime",
                "project",
                "autosave",
                "selector",
            )
        base_selector_path = os.path.abspath(base_selector_path)
        self.session_data_path = os.path.join(
            base_selector_path, self.SESSION_DATA_SUBDIR
        )

        self.setGeometry(100, 100, 1200, 800)

        # Не показываем окно внутри конструктора: тяжёлая инициализация dock/widget-ов
        # идёт ниже, и ранний show приводит к белому экрану на время блокировки UI-потока.
        # Состояние maximized/geometry восстанавливается через window_state.load_window_state(),
        # а фактический показ происходит в launch_main_window().

        # Строка меню и состояния должны быть видимы по умолчанию
        # self.menuBar().setVisible(False) # Убираем скрытие
        # self.statusBar().setVisible(False) # Убираем скрытие

        # Устанавливаем нулевые отступы для самого QMainWindow
        self.setContentsMargins(0, 0, 0, 0)

        self.screenshot_service = ScreenshotService(
            self, self.session_data_path, parent=self
        )
        self.screenshot_manager = self.screenshot_service

        # Инициализация ActionHandler
        self.action_handler = MainWindowActionHandler(
            self, default_save_dir=self.default_save_dir
        )

        # Инициализация UIManager
        self.ui_manager = UIManager(
            self, self.settings_manager, self.translation_manager
        )
        self.voice_annotation_handler = self.ui_manager.voice_annotation_handler
        # Инициализация ZoomManager
        self.zoom_manager = ZoomManager()
        # Подключение диагностических сигналов голосовой аннотации
        self.voice_binder = VoiceAnnotationBinder(self)
        self.voice_binder.connect()

        self.tooltip_manager = TooltipManager(self.settings_manager)
        self.tooltip_manager.apply_global_style()
        self.tooltip_manager.install()

        self.init_ui()

        # Включаем лупу по умолчанию после полной инициализации UI
        if self.ui_manager:
            logger.info("MainWindow: Включение лупы по умолчанию.")
            self.ui_manager.toggle_magnifier(True)

        self.screenshot_service.screenshot_ready.connect(
            self.action_handler._handle_new_project_screenshot
        )
        self.screenshot_service.annotation_screenshot_ready.connect(
            self.action_handler._handle_annotation_screenshot
        )
        self.screenshot_service.status_update.connect(self.update_status_bar)

        # Подключаем сигнал о загрузке данных проекта
        if hasattr(self.canvas_controller, "project_data_loaded"):
            self.canvas_controller.project_data_loaded.connect(
                self._handle_project_data_loaded
            )
        else:
            logger.warning(
                "CanvasController не имеет сигнала project_data_loaded. Обновление UI после загрузки может не работать."
            )

        # Включаем отслеживание мыши для обновления лупы
        self.setMouseTracking(True)

        if self.translation_manager:
            self.translation_manager.language_changed.connect(self._on_language_changed)

        self.retranslate_ui()

    def _on_language_changed(self, lang_code):
        self.retranslate_ui()

    def connect_voice_annotation_signals(self):
        self.voice_binder.connect()

    def _start_voice_annotation_safe(self, *args, **kwargs):
        """Безопасный запуск голосовой аннотации с диагностикой ошибок."""
        try:
            self.ui_manager.start_voice_annotation(*args, **kwargs)
        except Exception as e:
            logger.exception(
                "VA-MW-010: Ошибка запуска голосовой аннотации", exc_info=True
            )
            QMessageBox.critical(
                self,
                self.tr("Ошибка голосовой аннотации"),
                self.tr(
                    "Не удалось запустить голосовую аннотацию.\nКод: VA-MW-010\n{}"
                ).format(str(e)),
            )

    def _on_voice_annotation_error(self, code: str, detail: str):
        """Диагностическая обработка ошибок, приходящих из VoiceAnnotationHandler."""
        try:
            self.statusBar().showMessage(
                self.tr(f"Голосовая аннотация: ошибка {code} — {detail}"), 5000
            )
        except Exception:
            pass
        logger.error(f"VA-MW-020: {code}: {detail}")
        try:
            QMessageBox.warning(
                self,
                self.tr("Голосовая аннотация — ошибка"),
                self.tr(f"{code}: {detail}"),
            )
        except Exception:
            # Если нет UI-контекста для диалога, ограничимся логом
            logger.debug(
                "VA-MW-021: Показ предупреждения невозможен в текущем контексте"
            )

    def _on_recording_stopped_log(self):
        logger.info("VA-MW-030: Получен recording_stopped от виджета")

    def _on_recognition_started_log(self):
        logger.info("VA-MW-030S: Получен recognition_started от виджета")

    def _on_recognition_finished_log(self, text: str):
        safe_len = len(text) if isinstance(text, str) else 0
        logger.info(f"VA-MW-031: Получен recognition_finished; длина текста={safe_len}")

    def _on_annotation_updated_log(self, element_id: str, text: str):
        safe_len = len(text) if isinstance(text, str) else 0
        logger.info(
            f"VA-MW-032: Обновлена аннотация элемента {element_id}; длина={safe_len}"
        )

    def retranslate_ui(self):
        self.setWindowTitle(self.tr("Упрощенный селектор элементов (Qt)"))
        if self.tools_dock:
            self.tools_dock.setWindowTitle(self.tr("Инструменты"))
        if self.info_dock:
            self.info_dock.setWindowTitle(self.tr("Информация"))
        if self.capture_dock:
            self.capture_dock.setWindowTitle(self.tr("Работа с изображениями"))
        if hasattr(self, "capture_tabs") and self.capture_tabs:
            idx0 = (
                self.capture_tabs.indexOf(self.screen_capture_widget)
                if hasattr(self, "screen_capture_widget")
                else -1
            )
            if idx0 != -1:
                self.capture_tabs.setTabText(idx0, self.tr("Захват"))
            try:
                from PySide6.QtWidgets import QScrollArea

                for i in range(self.capture_tabs.count()):
                    w = self.capture_tabs.widget(i)
                    if (
                        isinstance(w, QScrollArea)
                        and hasattr(self, "cv_panel_widget")
                        and w.widget() is self.cv_panel_widget
                    ):
                        self.capture_tabs.setTabText(i, self.tr("Анализ ROI"))
                        if hasattr(self.cv_panel_widget, "retranslate_ui"):
                            try:
                                self.cv_panel_widget.retranslate_ui()
                            except Exception:
                                pass
                        break
            except Exception:
                pass

        # Пересоздаем или обновляем меню и действия
        if hasattr(self, "ui_manager") and self.ui_manager:
            self.ui_manager.retranslate_ui()

        # Обновляем другие элементы, если они есть
        # Например, сообщения в QMessageBox
        # Этот код нужно будет вызывать в местах, где создаются диалоги
        # QMessageBox.critical(self, self.tr("Ошибка создания директории"),
        #                              self.tr("Не удалось создать директорию для данных сессии: {}\n{}").format(dir_path, e))

    def _ensure_dir(self, dir_path: str):
        """Убеждается, что директория существует, и создает ее при необходимости."""
        if not os.path.exists(dir_path):
            try:
                os.makedirs(dir_path)
                logger.info(f"Создана директория: {dir_path}")
            except OSError as e:
                logger.error(f"Не удалось создать директорию {dir_path}: {e}")
                QMessageBox.critical(
                    self,
                    self.tr("Ошибка создания директории"),
                    self.tr(
                        "Не удалось создать директорию для данных сессии: {}\n{}"
                    ).format(dir_path, e),
                )

    def show_selector_settings_dialog(self):
        """Открывает диалог настроек селектора элементов."""
        try:
            dialog = SelectorSettingsDialog(
                settings_manager=self.settings_manager, active_element_selector=self
            )
            dialog.exec()
        except Exception as e:
            logger.error(f"Не удалось открыть диалог настроек селектора: {e}")

    def init_ui(self):
        """Инициализирует элементы интерфейса."""
        setup_tools_panel(self)
        setup_canvas_area(self)
        setup_info_panel_and_selection(self)
        finalize_main_window_ui(self)

    def _on_tooltips_toggled(self, checked: bool):
        try:
            self.tooltip_manager.set_enabled(bool(checked))
        except Exception:
            pass

    def mark_dirty(self):
        self.project_actions.mark_dirty()

    def mark_clean(self):
        self.project_actions.mark_clean()

    def update_current_project_label(self, project_name: Optional[str]):
        if hasattr(self, "tools_panel") and self.tools_panel:
            try:
                self.tools_panel.set_current_project_name(project_name)
            except Exception:
                pass

    def keyPressEvent(self, event):
        """Обрабатывает нажатия клавиш для всего окна."""
        if not handle_key_press(self, event):
            super().keyPressEvent(event)

    def set_mode(self, mode_str: str):
        """Устанавливает режим работы в CanvasController."""
        try:
            creation_modes = {
                "create",
                "create_ellipse",
                "create_polygon",
                "create_lasso",
            }
            if (
                mode_str in creation_modes
                and hasattr(self, "cv_panel_widget")
                and hasattr(self.cv_panel_widget, "apply_or_save_if_dirty")
            ):
                self.cv_panel_widget.apply_or_save_if_dirty(self)
        except Exception:
            pass
        self.ui_manager.auto_finalize_if_pending()
        if self.canvas_controller:
            self.canvas_controller.set_mode(mode_str)
            self.update_status_bar(f"Режим: {mode_str}")

    def on_voice_annotation_requested_on_canvas(self, element_id: str):
        """Слот для специального сигнала: запуск виджета голосовой аннотации.
        element_id передается для логгирования; выбранный элемент уже установлен.
        """
        logger.debug(
            f"MainWindow: Запрошен запуск голосовой аннотации для элемента {element_id}"
        )
        try:
            self.ui_manager.start_voice_annotation()
        except Exception as e:
            logger.warning(f"Запуск голосовой аннотации из canvas не удался: {e}")

    def on_element_double_clicked(self, element_id: str):
        """Обрабатывает двойной клик по элементу."""
        logger.info(f"Двойной клик по элементу {element_id}. ID элемента: {element_id}")
        pass

    def update_status_bar(self, message: str):
        """Обновляет сообщение в статус-баре."""
        self.statusBar().showMessage(message)

    # Методы управления масштабом холста
    def zoom_in(self):
        if hasattr(self, "view_transform") and self.view_transform:
            self.view_transform.zoom_in()

    def zoom_out(self):
        if hasattr(self, "view_transform") and self.view_transform:
            self.view_transform.zoom_out()

    def reset_zoom(self):
        if hasattr(self, "view_transform") and self.view_transform:
            self.view_transform.reset_zoom()

    def zoom_in_at(self, widget_pos: QPointF):
        if hasattr(self, "view_transform") and self.view_transform:
            self.view_transform.zoom_in_at(widget_pos)

    def zoom_out_at(self, widget_pos: QPointF):
        if hasattr(self, "view_transform") and self.view_transform:
            self.view_transform.zoom_out_at(widget_pos)

    # --- Панорамирование и синхронизация ползунков ---
    def update_pan_sliders(self):
        if hasattr(self, "view_transform") and self.view_transform:
            self.view_transform.update_pan_sliders()

    def sync_pan_sliders_with_view(self):
        if hasattr(self, "view_transform") and self.view_transform:
            self.view_transform.sync_pan_sliders_with_view()

    def on_pan_x_changed(self, value: int):
        if hasattr(self, "view_transform") and self.view_transform:
            self.view_transform.on_pan_x_changed(value)

    def on_pan_y_changed(self, value: int):
        if hasattr(self, "view_transform") and self.view_transform:
            self.view_transform.on_pan_y_changed(value)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # self.update_pan_sliders()

    def reset_panels_and_managers(self):
        reset_panels_and_managers(self)

    def open_project(self):
        """Открывает проект из JSON-файла через action handler."""
        logger.info("Открытие проекта через диалог выбора файла.")
        self.action_handler.load_elements()

    def update_ui(self):
        refresh_ui(self)

    def mouseMoveEvent(
        self, event: "QMouseEvent"
    ):  # QMouseEvent импортируется при TYPE_CHECKING
        """Обрабатывает движение мыши для обновления лупы."""
        handle_mouse_move(self, event)
        super().mouseMoveEvent(event)

    def closeEvent(
        self, event: "QCloseEvent"
    ):  # QCloseEvent импортируется при TYPE_CHECKING
        """Обрабатывает событие закрытия окна."""
        handle_close_event(self, event)

    def disconnect_voice_annotation_signals(self):
        self.voice_binder.disconnect()

    def mark_dirty_from_canvas(self):
        """Слот для сигнала elements_changed из CanvasController."""
        self.mark_dirty()

    def set_image_on_canvas(self, image_path: str) -> None:
        """Устанавливает изображение на холст."""

    def handle_save_project(self):
        self.action_handler.quick_save()

    def on_project_loaded(self):
        self.project_actions.on_project_loaded()

    def toggle_full_screen_mode(self):
        if not hasattr(self, "window_mode_manager") or self.window_mode_manager is None:
            self.window_mode_manager = WindowModeManager()
        self.window_mode_manager.toggle_fullscreen(self)

    def toggle_all_panels(self):
        if not hasattr(self, "window_mode_manager") or self.window_mode_manager is None:
            self.window_mode_manager = WindowModeManager()
        self.window_mode_manager.toggle_all_panels(self)

    def _handle_project_data_loaded(self):
        refresh_after_project_load(self)

    def load_window_state(self):
        restore_window_state(self)

    def _on_dock_visibility_changed(self, dock_widget_name: str, visible: bool):
        """Вызывается при изменении состояния док-виджета."""
        # logger.debug(f"MainWindow: Изменение видимости док-виджета {dock_widget_name}: {visible}")
        # self.settings_manager.setValue(f"Window/{dock_widget_name}_visible", visible)


# Пример использования, если этот файл запускается напрямую
if __name__ == "__main__":
    try:
        from gui.theme import configure_platform_darkmode

        configure_platform_darkmode()
    except Exception:
        pass
    app = QApplication(sys.argv)
    from gui.theme import apply_global_theme

    apply_global_theme(app)
    # Настройка логирования
    logging.basicConfig(
        level=logging.DEBUG,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
        handlers=[logging.StreamHandler(sys.stdout)],  # Вывод в консоль
    )
    # Установка пути для автосохранения, если нужно
    # test_auto_save_dir = os.path.join(os.path.expanduser("~"), "Screph_Test_AutoSave")
    # if not os.path.exists(test_auto_save_dir):
    #     os.makedirs(test_auto_save_dir)
    # logger.info(f"Тестовая директория для автосохранения: {test_auto_save_dir}")

    # window = MainWindow(auto_save_base_dir=test_auto_save_dir)
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


