# canvas_mvc/controllers/canvas_controller.py
import os
from pathlib import Path
from typing import Dict, Optional

from PySide6.QtCore import QObject, QPoint, QPointF, Qt, Signal, Slot
from PySide6.QtGui import QPixmap

# Импортируем ScreenElement и Edge
from screen_selector.selector.domain.models import ScreenElement, Edge

# Импортируем новые суб-контроллеры
from . import canvas_cursor
from . import canvas_events
from . import canvas_project_io
from . import canvas_rendering
from .element_controller import ElementController
from .edge_controller import EdgeController
from .edge_layout_engine import EdgeLayoutEngine

# Импортируем DataManager
from screen_selector.selector.persistence.data_manager import DataManager

from screen_selector.shared.enums import InteractionMode

import logging

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[5]
DEFAULT_PROJECTS_DIR = os.fspath(PROJECT_ROOT / "automation_runtime" / "project")


class CanvasController(QObject):
    element_selected_on_canvas = Signal(
        object
    )  # Новый сигнал (object может быть str или None)
    mode_changed = Signal(str)  # Сигнал об изменении режима
    elements_changed_signal = (
        Signal()
    )  # Сигнал об изменении элементов (например, после загрузки)
    # Специальный сигнал: запрос на запуск виджета голосовой аннотации для только что созданного элемента
    voice_annotation_requested_on_canvas = Signal(str)
    project_data_loaded = (
        Signal()
    )  # Для MainWindow, чтобы знать, когда обновить UI после загрузки

    def __init__(
        self,
        view,
        graph_manager,
        selection_manager,
        elements_cache,
        main_window_logic,
        auto_save_base_dir: Optional[str] = None,
        parent=None,
    ):
        super().__init__(parent)
        self.view = view
        self.graph_manager = graph_manager
        self.selection_manager = selection_manager
        self.elements_cache: Dict[str, ScreenElement] = elements_cache
        self.main_window_logic = main_window_logic
        self.auto_save_base_dir = (
            auto_save_base_dir  # Сохраняем для возможного использования
        )

        self.current_project_file_path: Optional[str] = None
        self.current_project_name: Optional[str] = None

        self.base_pixmap: QPixmap | None = None
        self.current_mouse_pos = QPointF()
        # ID элемента под курсором для подсветки при наведении
        self.hover_element_id: Optional[str] = None

        # Инициализация DataManager
        self.data_manager = DataManager(
            canvas_controller=self, auto_save_base_dir=auto_save_base_dir
        )
        self.edge_layout_engine = EdgeLayoutEngine()

        # Инициализация суб-контроллеров
        self.element_controller = ElementController(
            view=self.view,
            graph_manager=self.graph_manager,
            selection_manager=self.selection_manager,
            elements_cache=self.elements_cache,
            main_window_logic=self.main_window_logic,
            canvas_controller=self,
            parent=self,
        )
        self.edge_controller = EdgeController(
            view=self.view,
            graph_manager=self.graph_manager,
            selection_manager=self.selection_manager,
            elements_cache=self.elements_cache,
            main_window_logic=self.main_window_logic,
            canvas_controller=self,
            parent=self,
        )

        # Подключаем сигналы от ElementController к сигналу CanvasController
        # Оставляем только реакцию на явный выбор элемента, чтобы не дублировать вызовы on_element_selected.
        logger.debug(
            "CanvasController: element_created больше не ретранслируется в element_selected_on_canvas (уменьшение дублей выбора)."
        )

        if hasattr(self.element_controller, "element_selected") and hasattr(
            self.element_controller.element_selected, "connect"
        ):
            self.element_controller.element_selected.connect(
                self.element_selected_on_canvas.emit
            )
            logger.debug(
                "CanvasController: Connected element_controller.element_selected to self.element_selected_on_canvas.emit"
            )
        else:
            logger.warning(
                "CanvasController: ElementController.element_selected signal not found or not connectable."
            )

        # Пробрасываем специальный сигнал голосовой аннотации наверх
        if hasattr(self.element_controller, "voice_annotation_requested") and hasattr(
            self.element_controller.voice_annotation_requested, "connect"
        ):
            self.element_controller.voice_annotation_requested.connect(
                self.voice_annotation_requested_on_canvas.emit
            )
            logger.debug(
                "CanvasController: Connected element_controller.voice_annotation_requested to self.voice_annotation_requested_on_canvas.emit"
            )
        else:
            logger.warning(
                "CanvasController: ElementController.voice_annotation_requested signal not found or not connectable."
            )

        # Подключаем сигналы от view к текущему контроллеру
        if self.view:
            self.view.mouse_press_signal.connect(self.handle_mouse_press)
            self.view.mouse_move_signal.connect(self.handle_mouse_move)
            self.view.mouse_release_signal.connect(self.handle_mouse_release)
            self.view.mouse_wheel_signal.connect(self.handle_mouse_wheel)
            self.view.canvas_double_click_signal.connect(self.handle_mouse_double_click)

        self.mode = InteractionMode.SELECT

    # --- Properties for DataManager ---
    @property
    def canvas_view(
        self,
    ):  # DataManager обращается к self.canvas_controller.canvas_view
        return self.view

    @property
    def elements_map(self) -> Dict[str, ScreenElement]:
        return self.elements_cache

    @property
    def edges_map(self) -> Dict[str, Edge]:
        # Option 1: GraphManager has a dedicated method
        if self.graph_manager and hasattr(
            self.graph_manager, "get_all_edge_objects_map"
        ):  # This method doesn't exist based on current view of GraphManager
            return self.graph_manager.get_all_edge_objects_map()
        # Option 2: GraphManager has a direct attribute 'edge_objects' which is a Dict[str, Edge]
        elif self.graph_manager and hasattr(self.graph_manager, "edge_objects"):
            # Ensure it's the correct type (dictionary of Edge objects)
            potential_edges = self.graph_manager.edge_objects
            if isinstance(potential_edges, dict):
                # The type hint in GraphManager for edge_objects is Dict[str, Edge],
                # so we assume the values are Edge instances.
                return potential_edges
            # else:
            #    logger.warning(f"CanvasController: graph_manager.edge_objects is not a dict.")

        logger.warning(
            "CanvasController: Could not retrieve edges_map from graph_manager. Checked for 'get_all_edge_objects_map' and 'edge_objects'."
        )
        return {}

    # --- Methods for DataManager integration ---
    def clear_all_data(self):
        logger.info("CanvasController: Clearing all data.")
        self.elements_cache.clear()

        # Используем clear_all_data из GraphManager для полной очистки, включая счетчик ID
        if self.graph_manager and hasattr(self.graph_manager, "clear_all_data"):
            self.graph_manager.clear_all_data()
        elif self.graph_manager and hasattr(
            self.graph_manager, "clear_all_edges"
        ):  # Оставляем как fallback, если clear_all_data нет
            logger.warning(
                "GraphManager does not have clear_all_data method, using clear_all_edges as fallback."
            )
            self.graph_manager.clear_all_edges()
        else:
            logger.warning(
                "GraphManager does not have clear_all_data or clear_all_edges method."
            )

        if self.selection_manager and hasattr(self.selection_manager, "select_element"):
            self.selection_manager.select_element(None)  # Сбрасываем выделение

        self.element_controller.reset_state()
        self.edge_controller.reset_state()

        self.set_base_image(None)
        self.elements_changed_signal.emit()
        self.update_view()

    def refresh_elements_from_graph_manager(self):
        """Обновляет elements_cache и UI на основе текущего состояния GraphManager."""
        logger.debug("CanvasController: Обновление elements_cache из GraphManager.")
        if not self.graph_manager:
            logger.error(
                "CanvasController: GraphManager не инициализирован. Невозможно обновить элементы."
            )
            return

        if hasattr(self.graph_manager, "elements") and self.elements_cache is getattr(
            self.graph_manager, "elements", None
        ):
            logger.info(
                f"CanvasController: elements_cache уже ссылается на GraphManager.elements, содержит {len(self.elements_cache)} элементов."
            )
            self.elements_changed_signal.emit()
            self.update_view()
            return

        all_gm_elements = []
        if hasattr(self.graph_manager, "get_all_elements_flat"):
            all_gm_elements = self.graph_manager.get_all_elements_flat()
        elif hasattr(self.graph_manager, "elements"):
            all_gm_elements = list(self.graph_manager.elements.values())
        else:
            logger.warning(
                "CanvasController: Не удалось получить элементы из GraphManager."
            )

        self.elements_cache.clear()
        for element in all_gm_elements:
            if element and element.id:
                self.elements_cache[element.id] = element
            else:
                logger.warning(
                    f"CanvasController: Пропущен элемент при обновлении из GraphManager (отсутствует или нет ID): {element}"
                )

        logger.info(
            f"CanvasController: elements_cache обновлен, содержит {len(self.elements_cache)} элементов."
        )
        self.elements_changed_signal.emit()
        self.update_view()

    def add_element(self, element: ScreenElement, skip_signal: bool = False):
        logger.debug(
            f"CanvasController: Adding element {element.id} programmatically. Skip signal: {skip_signal}"
        )
        if self.element_controller and hasattr(
            self.element_controller, "add_element_programmatically"
        ):
            self.element_controller.add_element_programmatically(
                element, skip_signal=skip_signal
            )
        else:
            # Fallback: напрямую добавляем в кеш, если метод в контроллере отсутствует
            # Это менее предпочтительно, т.к. обходит логику ElementController
            logger.warning(
                "CanvasController: ElementController has no add_element_programmatically. Adding directly."
            )
            self.elements_cache[element.id] = element
            if not skip_signal:
                self.elements_changed_signal.emit()
        self.update_view()

    def add_edge_object(self, edge: Edge, skip_signal: bool = False):
        logger.debug(
            f"CanvasController: Adding edge {edge.id} programmatically. Skip signal: {skip_signal}"
        )
        if self.edge_controller and hasattr(
            self.edge_controller, "add_edge_programmatically"
        ):
            self.edge_controller.add_edge_programmatically(
                edge, skip_signal=skip_signal
            )
        else:
            # Fallback для GraphManager, если EdgeController не имеет нужного метода
            logger.warning(
                "CanvasController: EdgeController has no add_edge_programmatically. Trying GraphManager."
            )
            if self.graph_manager and hasattr(self.graph_manager, "add_edge_object"):
                self.graph_manager.add_edge_object(
                    edge
                )  # Предполагается, что такой метод есть
                if not skip_signal:
                    self.elements_changed_signal.emit()
            else:
                logger.error(
                    "CanvasController: Cannot add edge. No suitable method in EdgeController or GraphManager."
                )
        self.update_view()

    # --- Public API for Save/Load ---
    def save_project(
        self, filepath: Optional[str] = None, project_name: Optional[str] = None
    ) -> bool:
        return canvas_project_io.save_project(
            self,
            DEFAULT_PROJECTS_DIR,
            filepath=filepath,
            project_name=project_name,
        )

    def load_project(self, filepath: Optional[str] = None) -> bool:
        return canvas_project_io.load_project(
            self,
            DEFAULT_PROJECTS_DIR,
            filepath=filepath,
        )

    def get_mode(self) -> InteractionMode:
        """Возвращает текущий режим взаимодействия."""
        return self.mode

    def set_mode(self, new_mode_str: str):
        logger.debug(f"CanvasController: Попытка установить режим: {new_mode_str}")

        try:
            mode_enum_member = InteractionMode[new_mode_str.upper()]
        except KeyError:
            logger.error(
                f"CanvasController: Неизвестный режим '{new_mode_str}'. Оставляем текущий режим: {self.mode.name if isinstance(self.mode, InteractionMode) else self.mode}"
            )
            return

        if self.mode == mode_enum_member:
            return

        self.element_controller.reset_state()
        self.edge_controller.reset_state()
        self.mode = mode_enum_member

        # Обновляем статус-бар через main_window_logic, передавая значение enum
        if self.main_window_logic and hasattr(
            self.main_window_logic, "update_status_bar"
        ):
            self.main_window_logic.update_status_bar(f"Режим: {self.mode.value}")
        else:
            logger.info(f"CanvasController: Режим установлен: {self.mode.value}")

        self.mode_changed.emit(self.mode.value)  # Испускаем сигнал об изменении режима

        if self.view:
            self.view.set_custom_cursor(Qt.CursorShape.ArrowCursor)
            try:
                if self.mode == InteractionMode.CREATE and hasattr(
                    self.view, "clear_cv_overlay"
                ):
                    self.view.clear_cv_overlay()
            except Exception:
                pass

        self.update_view()

    def set_base_image(self, pixmap: QPixmap | None):
        if pixmap is None:
            logger.warning("Попытка установить None как базовое изображение.")
            if self.view and not self.view.size().isEmpty():
                self.base_pixmap = QPixmap(self.view.size())
                self.base_pixmap.fill(Qt.GlobalColor.lightGray)
            else:
                self.base_pixmap = QPixmap()
        else:
            self.base_pixmap = pixmap.copy()

        if self.view:
            self.view.set_base_pixmap(self.base_pixmap)
        # Обновляем лупу актуальным изображением, если UIManager доступен
        try:
            if (
                self.main_window_logic
                and hasattr(self.main_window_logic, "ui_manager")
                and self.main_window_logic.ui_manager
            ):
                self.main_window_logic.ui_manager.update_magnifier_pixmap(
                    self.base_pixmap
                )
        except Exception as e:
            logger.warning(f"Не удалось обновить pixmap лупы: {e}")
        self.update_view()

    def handle_mouse_press(self, event):
        canvas_events.handle_mouse_press(self, event)

    def handle_mouse_move(self, event):
        canvas_events.handle_mouse_move(self, event)

    def handle_mouse_release(self, event):
        canvas_events.handle_mouse_release(self, event)

    def _get_edge_hit_width_canvas(self) -> float:
        return canvas_rendering.get_edge_hit_width_canvas(self)

    def _edge_focus_enabled(self) -> bool:
        return canvas_rendering.edge_focus_enabled(self)

    def _edge_focus_id(self, selected_id: str | None) -> str | None:
        return canvas_rendering.edge_focus_id(self, selected_id)

    def update_view(self):
        canvas_rendering.update_view(self)

    @Slot(object)  # Принимает str (element_id) или None
    def select_element_on_canvas(self, element_id_obj: Optional[str]):
        """
        Слот для обработки запросов на выбор элемента, исходящих извне холста,
        например, из древовидного представления InfoPanel.
        """
        element_id = str(element_id_obj) if element_id_obj is not None else None
        current_selected_id = self.graph_manager.selected_element_id

        if element_id == current_selected_id:
            logger.debug(
                f"CanvasController: Элемент {element_id} уже выбран. Изменений нет."
            )
            return

        if element_id is None:
            if current_selected_id is not None:
                # Предполагаем, что graph_manager.select_element(None) снимает выделение
                self.graph_manager.select_element(None)
                logger.debug(
                    "CanvasController: Снято выделение со всех элементов по внешнему запросу (None)."
                )
                self.update_view()
            else:
                logger.debug(
                    "CanvasController: Выделенных элементов не было, запрошено снятие выделения (None). Изменений нет."
                )
            return

        # Проверяем, существует ли элемент
        if self.elements_cache.get(element_id):
            self.graph_manager.select_element(
                element_id
            )  # Это должно обновить graph_manager.selected_element_id
            logger.debug(
                f"CanvasController: Элемент {element_id} выбран по внешнему запросу."
            )
            self.update_view()
        else:
            logger.warning(
                f"CanvasController: Попытка выбрать несуществующий элемент ID '{element_id}' по внешнему запросу."
            )
            # Опционально: снять выделение, если текущий выбранный элемент стал невалидным
            if current_selected_id is not None and not self.elements_cache.get(
                current_selected_id
            ):
                self.graph_manager.select_element(None)
                self.update_view()

    def handle_mouse_double_click(self, event):
        canvas_events.handle_mouse_double_click(self, event)

    def _update_cursor_shape(self, mouse_pos: QPointF):
        canvas_cursor.update_cursor_shape(self, mouse_pos)

    def get_current_elements(self) -> dict:
        return self.elements_cache

    def request_repaint(self):
        self.update_view()

    def clear_all_elements_and_edges(self):
        """Очищает все элементы и ребра из GraphManager и обновляет представление."""
        if self.graph_manager:
            self.graph_manager.clear_all_data()
        self.update_view()
        logger.info("Все элементы и ребра очищены.")

    def trigger_auto_save(self):
        """Инициирует автосохранение."""
        self.data_manager.trigger_auto_save()

    def handle_mouse_wheel(self, event):
        """Обрабатывает прокрутку колеса для масштабирования с якорем под курсором."""
        canvas_events.handle_mouse_wheel(self, event)

