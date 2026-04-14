import logging
from PySide6.QtCore import QObject, QPointF, QRectF, Signal
from typing import Optional
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.shared.enums import InteractionMode, ResizeHandleType
from .element import handle_helpers
from .element import interaction_flow
from .element import lifecycle_helpers
from .element import vertex_actions
from .element.settings_adapter import GeometrySettingsAccessor
from .element.hit_test_service import element_contains_point

logger = logging.getLogger(__name__)

class ElementController(QObject):
    element_created = Signal(str)
    # Специальный сигнал для запуска виджета голосовой аннотации
    voice_annotation_requested = Signal(str)
    element_selected = Signal(object)
    element_removed = Signal(str)  # <--- ДОБАВЛЕНО

    def __init__(
        self,
        view,
        graph_manager,
        selection_manager,
        elements_cache,
        main_window_logic,
        canvas_controller,
        parent=None,
    ):
        super().__init__(parent)
        self.view = view
        self.graph_manager = graph_manager
        self.selection_manager = selection_manager
        self.elements_cache = elements_cache
        self.main_window_logic = main_window_logic
        self.canvas_controller = canvas_controller
        # Состояния создания
        self.is_creating_element = False
        self.start_point = None
        self.current_point = None
        # Полигон
        self.is_creating_polygon = False
        self.polygon_points: list[QPointF] = []
        self.polygon_preview_point: QPointF | None = None
        self.polygon_snap_to_start: bool = False
        # Лассо
        self.is_creating_lasso = False
        self.lasso_points: list[QPointF] = []
        self.lasso_snap_to_start: bool = False

        self.is_moving_element = False
        self.element_being_moved_id = None
        self.drag_start_mouse_pos = None
        self.drag_start_element_pos = None

        self.is_resizing_element = False
        self.element_being_resized_id = None
        self.resize_handle_type = None
        self.drag_start_mouse_pos_resize = None
        self.drag_start_element_rect_resize = None
        self.snap_to_grid = False
        self.grid_size = 5
        self.settings_accessor = GeometrySettingsAccessor(
            main_window_logic.settings_manager
        )

    def _find_element_at_point(self, point: QPointF) -> ScreenElement | None:
        for element_id in reversed(list(self.elements_cache.keys())):
            element_data = self.elements_cache[element_id]
            if element_contains_point(point, element_data, self.settings_accessor):
                return element_data
        return None

    def _get_close_snap_radius(self) -> float:
        return self.settings_accessor.get_close_snap_radius()

    def _get_handle_size(self) -> float:
        try:
            return float(self.settings_accessor.get_handle_size())
        except Exception:
            return 8.0

    def handle_mouse_press(self, event, mode):
        interaction_flow.handle_mouse_press(self, event, mode)
        self.canvas_controller.update_view()

    def handle_mouse_move(self, event, mode):
        interaction_flow.handle_mouse_move(self, event, mode)

    def handle_mouse_release(self, event, mode):
        interaction_flow.handle_mouse_release(self, event, mode)

    def reset_state(self):
        self.start_point = None
        self.current_point = None
        self.is_creating_element = False

        self.is_moving_element = False
        self.element_being_moved_id = None
        self.drag_start_mouse_pos = None
        self.drag_start_element_pos = None

        self.is_resizing_element = False
        self.element_being_resized_id = None
        self.resize_handle_type = None
        self.drag_start_mouse_pos_resize = None
        self.drag_start_element_rect_resize = None

    def add_element_programmatically(
        self, element: ScreenElement, skip_signal: bool = False
    ):
        """Добавляет элемент программно (например, при загрузке из файла)."""
        if not element or not element.id:
            logger.error(
                "ElementController: Attempted to add an invalid or ID-less element programmatically."
            )
            return

        if element.id in self.elements_cache:
            logger.warning(
                f"ElementController: Element with ID {element.id} already exists in cache. Overwriting."
            )

        self.elements_cache[element.id] = element
        logger.debug(
            f"ElementController: Programmatically added element {element.id} to cache."
        )

        if not skip_signal:
            # При программном добавлении, особенно при загрузке, elements_changed_signal у CanvasController может быть более уместен,
            # чем element_created, который обычно используется для интерактивного создания.
            if self.canvas_controller and hasattr(
                self.canvas_controller, "elements_changed_signal"
            ):
                self.canvas_controller.elements_changed_signal.emit()
            else:
                self.element_created.emit(
                    element.id
                )  # Fallback, если canvas_controller или сигнал отсутствуют

        self.canvas_controller.data_manager.trigger_auto_save()  # <--- АВТОСОХРАНЕНИЕ
        # self.canvas_controller.update_view() # CanvasController вызовет update_view после этой операции

    def _get_resize_handle_at_point(
        self, element: ScreenElement, point: QPointF
    ) -> ResizeHandleType | None:
        return handle_helpers.get_resize_handle_at_point(self, element, point)

    def _get_polygon_vertex_index_at_point(
        self, element: ScreenElement, point: QPointF
    ) -> Optional[int]:
        return handle_helpers.get_polygon_vertex_index_at_point(self, element, point)

    def get_resize_handles_rects(self, element_id: str) -> dict | None:
        return handle_helpers.get_resize_handles_rects(self, element_id)

    def _try_auto_assign_parent(self, child_element: ScreenElement):
        lifecycle_helpers.try_auto_assign_parent(self, child_element)

    def _finish_creating_element(self, rect: QRectF) -> Optional[ScreenElement]:
        return lifecycle_helpers.finish_creating_element(self, rect)

    def delete_selected_element(self) -> None:
        # self.selection_manager это экземпляр GraphManager
        selected_id = self.selection_manager.selected_element_id  # это числовой ID
        if selected_id:
            logger.info(
                f"ElementController: Запрос на удаление выбранного элемента с числовым ID: {selected_id}"
            )

            # Получаем UUID перед удалением для логгирования или других нужд, если необходимо
            element_to_delete_from_cache = self.elements_cache.get(selected_id)
            uuid_val_for_log = (
                element_to_delete_from_cache.uuid_val
                if element_to_delete_from_cache
                else "N/A"
            )

            # Удаляем из GraphManager (он обновит selected_element_id на None, если надо)
            removed_from_graph = self.graph_manager.remove_element(selected_id)

            # Удаляем из локального кеша ElementController
            if selected_id in self.elements_cache:
                del self.elements_cache[selected_id]
                logger.debug(
                    f"ElementController: Элемент {selected_id} (UUID: {uuid_val_for_log}) удален из локального кеша."
                )
            else:
                logger.warning(
                    f"ElementController: Элемент {selected_id} (UUID: {uuid_val_for_log}) не найден в локальном кеше при удалении."
                )

            if removed_from_graph:
                logger.info(
                    f"ElementController: Элемент {selected_id} (UUID: {uuid_val_for_log}) успешно удален из GraphManager."
                )
                # Обновляем представление (CanvasView должен отреагировать на изменение в GraphManager или через сигнал)
                self.element_removed.emit(
                    selected_id
                )  # Передаем числовой ID удаленного элемента
                self.view.update_view()  # Обновляем виджет
            else:
                logger.error(
                    f"ElementController: Не удалось удалить элемент {selected_id} (UUID: {uuid_val_for_log}) из GraphManager."
                )
        else:
            logger.info("ElementController: Нет выбранного элемента для удаления.")

    def finish_polygon_creation(self, force_close: bool = False):
        lifecycle_helpers.finish_polygon_creation(self, force_close)

    def delete_active_vertex(self):
        vertex_actions.delete_active_vertex(self)

    def _insert_vertex_on_nearest_edge(self, element: ScreenElement, pos: QPointF):
        vertex_actions.insert_vertex_on_nearest_edge(self, element, pos)

    def nudge_active_vertex(self, dx: int, dy: int):
        vertex_actions.nudge_active_vertex(self, dx, dy)

    def focus_next_vertex(self):
        vertex_actions.focus_next_vertex(self)

    def focus_prev_vertex(self):
        vertex_actions.focus_prev_vertex(self)

    def toggle_snap_to_grid(self):
        vertex_actions.toggle_snap_to_grid(self)

    def set_grid_size(self, size: int):
        vertex_actions.set_grid_size(self, size)

