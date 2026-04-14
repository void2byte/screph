import logging
from PySide6.QtCore import QObject, QPointF, Qt
from PySide6.QtGui import QPen, QColor, QPainter
from PySide6.QtWidgets import (
    QMessageBox,
    QMenu,
    QInputDialog,
    QDialog,
    QVBoxLayout,
    QTextEdit,
    QDialogButtonBox,
    QLabel,
)
from PySide6.QtGui import QAction
from voice_control.voice_annotation_widget import VoiceAnnotationWidget
from .element.context_menu_builder import build_vertex_context_menu
from typing import Dict

# Предполагаем, что EdgeRendererView, GraphManager и т.д. будут переданы или импортированы
# from ..views.edge_renderer_view import EdgeRendererView
# from ....core.selection_manager import GraphManager
from screen_selector.shared.enums import InteractionMode
from screen_selector.selector.domain.models import ScreenElement, Edge, EdgeType

logger = logging.getLogger(__name__)


class EdgeController(QObject):
    def __init__(
        self,
        view,
        graph_manager,
        selection_manager,
        elements_cache: Dict[str, ScreenElement],
        main_window_logic,
        canvas_controller,
        parent=None,
    ):
        """
        Инициализирует EdgeController с необходимыми компонентами и состояниями для управления рёбрами.

        Args:
            view: Экземпляр CanvasWidgetView.
            graph_manager: Управляет структурой данных графа.
            selection_manager: Обрабатывает логику выделения на холсте.
            elements_cache: Словарь, хранящий кэшированные элементы по их идентификаторам.
            main_window_logic: Логика главного окна для обработки состояния приложения.
            canvas_controller: CanvasController для взаимодействия с основным холстом.
            parent: Родительский QObject, если есть.
        """
        super().__init__(parent)
        self.view = view
        self.graph_manager = graph_manager
        self.selection_manager = selection_manager
        self.elements_cache = elements_cache
        self.main_window_logic = main_window_logic
        self.canvas_controller = canvas_controller

        # Состояния, связанные с перетаскиванием ребер
        self.dragging_marker_info = None
        self.drag_edge_start_pos = None
        self.drag_edge_current_pos = None
        self.drag_edge_start_element_id = None
        self.is_dragging_edge = False
        self.temp_connection_possible = False  # Для подсветки возможного соединения

    def handle_mouse_press(self, event, mode) -> bool:
        """Пытается начать перетаскивание нового ребра, если нажатие на элементе.
        Возвращает True, если перетаскивание начато, иначе False.
        """
        if mode != InteractionMode.HIERARCHY:
            return False

        pos = self.view.map_widget_to_canvas(event.position())
        start_element_obj = self.find_element_at_point(pos)

        if start_element_obj:
            self.is_dragging_edge = True
            self.drag_edge_start_element_id = start_element_obj.id
            # Начальная точка для рисования - центр элемента
            center_x = (start_element_obj.x1 + start_element_obj.x2) / 2
            center_y = (start_element_obj.y1 + start_element_obj.y2) / 2
            self.drag_edge_start_pos = QPointF(center_x, center_y)
            self.drag_edge_current_pos = (
                self.drag_edge_start_pos
            )  # Инициализируем текущую позицию

            logger.debug(
                f"EdgeController: Начало перетаскивания ребра от элемента {self.drag_edge_start_element_id} с позиции {self.drag_edge_start_pos}"
            )
            if self.canvas_controller:  # Обновляем вид сразу
                self.canvas_controller.update_view()
            return True
        else:
            # logger.debug("EdgeController: Не найден элемент в точке нажатия для начала создания ребра.")
            self.reset_state()  # Убедимся, что состояние чистое, если не начали drag
            return False

    def handle_mouse_move(self, event, mode):
        # Логика для режимов, связанных с ребрами
        if mode != InteractionMode.HIERARCHY:
            return

        if not self.is_dragging_edge:
            # Логика для подсветки возможных соединений при наведении, если не тащим ребро
            # current_element_under_mouse = self.find_element_at_point(event.position())
            # if current_element_under_mouse:
            #     self.temp_connection_possible = True # Установить флаг
            #     # Можно также сохранить ID элемента для подсветки в CanvasWidgetView
            # else:
            #     self.temp_connection_possible = False
            # self.canvas_controller.update_view() # Обновить вид для показа/скрытия подсветки
            return

        # logger.debug(f"EdgeController: MOUSE_MOVE received. IsDraggingEdge: {self.is_dragging_edge}, StartElem: {self.drag_edge_start_element_id}, StartPos: {self.drag_edge_start_pos}")
        self.drag_edge_current_pos = self.view.map_widget_to_canvas(
            event.position()
        )  # Используем drag_edge_current_pos
        # logger.debug(f"EdgeController: Dragging edge. Current Pos: {self.drag_edge_current_pos}")
        if self.canvas_controller:
            self.canvas_controller.update_view()

    def handle_mouse_release(self, event, mode):
        if mode != InteractionMode.HIERARCHY:
            return False

        if not self.is_dragging_edge:
            return False

        pos = self.view.map_widget_to_canvas(event.position())
        target_element_obj = self.find_element_at_point(pos)
        source_id = self.drag_edge_start_element_id
        created_edge = False

        logger.debug(
            f"EdgeController: Mouse release. Source ID: {source_id}, Target Element ID: {target_element_obj.id if target_element_obj else 'None'}"
        )

        if source_id and target_element_obj and source_id != target_element_obj.id:
            source_element = self.elements_cache.get(source_id)

            if not source_element:
                logger.error(
                    f"EdgeController: Source element {source_id} not found in cache."
                )
            else:
                # Сценарий: Пользователь пытается сделать source_element родителем своего текущего родителя (target_element_obj)
                # Это означает, что source_element.parent_id ЭТО target_element_obj.id
                # Пользователь перетаскивает ОТ source_element К target_element_obj
                if source_element.parent_id == target_element_obj.id:
                    logger.info(
                        f"Конфликт: Пользователь пытается сделать {source_element.id} родителем своего текущего родителя {target_element_obj.id}."
                    )
                    msg_box = QMessageBox(self.view)
                    msg_box.setWindowTitle(self.tr("Конфликт иерархии"))
                    msg_box.setText(
                        f"Элемент '{source_element.id}' (откуда тянете) уже является дочерним для '{target_element_obj.id}' (куда тянете).\n"
                        f"Хотите сделать '{source_element.id}' родителем для '{target_element_obj.id}'?"
                    )
                    msg_box.setIcon(QMessageBox.Warning)

                    btn_make_source_parent = msg_box.addButton(
                        self.tr(
                            f"Да, сделать '{source_element.id}' родителем '{target_element_obj.id}'"
                        ),
                        QMessageBox.YesRole,
                    )
                    btn_cancel = msg_box.addButton(
                        self.tr("Отмена"), QMessageBox.RejectRole
                    )

                    msg_box.exec()
                    clicked_button = msg_box.clickedButton()

                    if clicked_button == btn_make_source_parent:
                        logger.info(
                            f"Пользователь выбрал сделать {source_element.id} родителем {target_element_obj.id}."
                        )
                        created_edge = self._establish_hierarchical_relationship(
                            source_element, target_element_obj
                        )
                    else:  # btn_cancel or dialog closed
                        logger.info(
                            "Пользователь отменил операцию из-за конфликта иерархии."
                        )
                        created_edge = False

                # Сценарий: Пользователь пытается сделать target_element_obj родителем своего текущего родителя (source_element)
                # Это означает, что target_element_obj.parent_id ЭТО source_element.id
                # Пользователь перетаскивает ОТ source_element К target_element_obj. Это действие подтвердит/переустановит source_element как родителя.
                elif target_element_obj.parent_id == source_element.id:
                    logger.info(
                        f"Избыточное: Пользователь пытается сделать {source_element.id} родителем {target_element_obj.id}, что уже так."
                    )
                    created_edge = self._establish_hierarchical_relationship(
                        source_element, target_element_obj
                    )

                else:  # Нет прямого конфликта родитель-потомок, как определено выше
                    logger.info(
                        f"EdgeController: Стандартная попытка создания иерархического ребра от {source_id} к {target_element_obj.id}"
                    )
                    created_edge = self._establish_hierarchical_relationship(
                        source_element, target_element_obj
                    )

                if created_edge:
                    self.canvas_controller.data_manager.trigger_auto_save()  # <--- АВТОСОХРАНЕНИЕ

        elif source_id and target_element_obj and source_id == target_element_obj.id:
            logger.debug(
                "EdgeController: Перетаскивание ребра завершено над тем же элементом. Ребро не создано."
            )
        elif source_id:
            logger.debug(
                "EdgeController: Перетаскивание ребра завершено не над целевым элементом. Ребро не создано."
            )

        self.reset_state()
        if self.canvas_controller:
            self.canvas_controller.update_view()
        return created_edge

    def reset_state(self):
        """Сбрасывает внутреннее состояние контроллера, связанное с текущей операцией."""
        self.is_dragging_edge = False
        self.drag_edge_start_pos = None
        self.drag_edge_current_pos = None
        self.drag_edge_start_element_id = None
        self.temp_connection_possible = False
        self.dragging_marker_info = None

    def find_element_at_point(self, point: QPointF) -> ScreenElement | None:
        """Находит элемент в заданной точке. Если элементов несколько, выбирает наименьший по площади."""
        # logger.debug(f"find_element_at_point: Ищем элемент в точке {point}, кэш: {list(self.elements_cache.keys())}")
        candidate_elements = []
        for element_id, element_data in self.elements_cache.items():
            # logger.debug(f"find_element_at_point: Проверка элемента {element_id} с Rect {element_data.rect_qrectf}")
            if element_data.rect_qrectf and element_data.rect_qrectf.contains(point):
                candidate_elements.append(element_data)

        if not candidate_elements:
            # logger.debug(f"find_element_at_point: Элемент в точке {point} не найден.")
            return None

        if len(candidate_elements) == 1:
            # logger.debug(f"find_element_at_point: Найден один элемент {candidate_elements[0].id} в точке {point}")
            return candidate_elements[0]

        # Если найдено несколько, выбираем самый маленький по площади
        # logger.debug(f"find_element_at_point: Найдено несколько элементов: {[el.id for el in candidate_elements]}. Выбираем наименьший.")
        # Ensure rect_qrectf exists before accessing width/height for safety, though it should from the earlier check.
        smallest_element = min(
            candidate_elements,
            key=lambda el: (
                (el.rect_qrectf.width() * el.rect_qrectf.height())
                if el.rect_qrectf
                else float("inf")
            ),
        )
        # logger.debug(f"find_element_at_point: Выбран наименьший элемент {smallest_element.id} в точке {point}")
        return smallest_element

    def add_edge_programmatically(self, edge: Edge, skip_signal: bool = False):
        """Добавляет ребро программно (например, при загрузке из файла)."""
        if not self.graph_manager or not hasattr(self.graph_manager, "add_edge_object"):
            logger.error(
                "GraphManager is not available or does not have 'add_edge_object' method."
            )
            return

        logger.debug(
            f"EdgeController: Programmatically adding edge {edge.id} from {edge.source_element_id} to {edge.target_element_id}"
        )
        self.graph_manager.add_edge_object(
            edge
        )  # Предполагается, что GraphManager хранит объект Edge

        # Если тип ребра - иерархия, обновляем parent_id и children_ids в моделях ScreenElement
        if edge.edge_type == EdgeType.HIERARCHY:
            source_element = self.elements_cache.get(edge.source_element_id)
            target_element = self.elements_cache.get(edge.target_element_id)

            if source_element and target_element:
                if edge.target_element_id not in source_element.children_ids:
                    source_element.children_ids.append(edge.target_element_id)

                if target_element.parent_id != edge.source_element_id:
                    # Если у целевого элемента уже был другой родитель, удаляем его из children_ids старого родителя
                    if (
                        target_element.parent_id
                        and target_element.parent_id != edge.source_element_id
                    ):
                        old_parent = self.elements_cache.get(target_element.parent_id)
                        if (
                            old_parent
                            and edge.target_element_id in old_parent.children_ids
                        ):
                            old_parent.children_ids.remove(edge.target_element_id)
                            logger.debug(
                                f"Removed {edge.target_element_id} from old parent {old_parent.id}'s children."
                            )
                    target_element.parent_id = edge.source_element_id
                logger.debug(
                    f"Updated parent/child relationships for HIERARCHY edge: {edge.source_element_id} -> {edge.target_element_id}"
                )
            else:
                logger.warning(
                    f"Could not find source ({edge.source_element_id}) or target ({edge.target_element_id}) element in cache to update hierarchy for edge {edge.id}."
                )

        if (
            not skip_signal
            and self.canvas_controller
            and hasattr(self.canvas_controller, "elements_changed_signal")
        ):
            self.canvas_controller.elements_changed_signal.emit()
        # self.canvas_controller.update_view() # CanvasController вызовет update_view после этой операции
        self.canvas_controller.data_manager.trigger_auto_save()  # <--- АВТОСОХРАНЕНИЕ

    def get_control_points_data(self, elements: list[ScreenElement]) -> list:
        """
        DEPRECATED: Контрольные точки больше не используются в UI
        (для контекстного меню и взаимодействия используется mid‑marker на ребре).
        Оставлено временно для совместимости; готово для удаления.
        """
        control_points_list = []
        # Отображаем контрольные точки всегда, чтобы можно было начать тянуть ребро
        # (ранее было условие на режим HIERARCHY)
        for element in elements:
            if not element:
                continue

            x1, y1, x2, y2 = (
                float(element.x1),
                float(element.y1),
                float(element.x2),
                float(element.y2),
            )
            center_x = x1 + (x2 - x1) / 2
            center_y = y1 + (y2 - y1) / 2

            # Можно сделать настраиваемым, какие точки показывать
            marker_positions = {
                "top_center": QPointF(center_x, y1),
                "bottom_center": QPointF(center_x, y2),
                "left_center": QPointF(x1, center_y),
                "right_center": QPointF(x2, center_y),
                # "center": QPointF(center_x, center_y), # Если нужна центральная
            }

            for name, pos in marker_positions.items():
                control_points_list.append(
                    {"position": pos, "element_id": element.id, "marker_type": name}
                )
        return control_points_list

    def _establish_hierarchical_relationship(
        self, new_parent: ScreenElement, new_child: ScreenElement
    ):
        if not new_parent or not new_child or new_parent.id == new_child.id:
            logger.warning(
                "_establish_hierarchical_relationship: Некорректные элементы для отношения."
            )
            return False

        logger.info(
            f"_establish_hierarchical_relationship: Устанавливаю {new_parent.id} как родителя для {new_child.id}"
        )

        original_parent_id_of_child = (
            new_child.parent_id
        )  # Захватываем ID текущего родителя ДО изменений

        # 1. Очистить new_child из списка потомков старого родителя (если он был и отличается от нового)
        #    И удалить соответствующее ребро ИЕРАРХИИ из GraphManager
        if original_parent_id_of_child and original_parent_id_of_child != new_parent.id:
            old_parent_element = self.graph_manager.get_element_by_id(
                original_parent_id_of_child
            )
            if old_parent_element:  # Убедимся, что старый родительский элемент найден
                if new_child.id in old_parent_element.children_ids:
                    old_parent_element.children_ids.remove(new_child.id)
                    logger.debug(
                        f"Удален {new_child.id} из списка потомков старого родителя {old_parent_element.id}."
                    )

            # Найти и удалить старое ребро ИЕРАРХИИ
            edge_id_to_remove = None
            # Итерация по копии элементов словаря, если планируется его изменение внутри цикла (здесь не строго обязательно, т.к. только ищем ID)
            for edge_id, edge_obj in list(self.graph_manager.edge_objects.items()):
                if (
                    edge_obj.source_element_id == original_parent_id_of_child
                    and edge_obj.target_element_id == new_child.id
                    and edge_obj.edge_type == EdgeType.HIERARCHY
                ):
                    edge_id_to_remove = edge_id
                    break

            if edge_id_to_remove:
                if edge_id_to_remove in self.graph_manager.edge_objects:
                    del self.graph_manager.edge_objects[edge_id_to_remove]
                    logger.info(
                        f"Удален старый объект ребра ИЕРАРХИИ {edge_id_to_remove} из GraphManager.edge_objects."
                    )

                # Предполагается, что GraphManager.graph содержит только ребра иерархии,
                # или что (source, target) однозначно идентифицирует ребро иерархии.
                if self.graph_manager.graph.has_edge(
                    original_parent_id_of_child, new_child.id
                ):
                    self.graph_manager.graph.remove_edge(
                        original_parent_id_of_child, new_child.id
                    )
                    logger.info(
                        f"Удалено старое ребро ИЕРАРХИИ из GraphManager.graph между {original_parent_id_of_child} и {new_child.id}."
                    )
                else:
                    logger.warning(
                        f"Старое ребро ИЕРАРХИИ между {original_parent_id_of_child} и {new_child.id} не найдено в GraphManager.graph для удаления (возможно, уже удалено или не существовало)."
                    )
            else:
                # Это предупреждение имеет смысл, только если original_parent_id_of_child был установлен и отличался от new_parent.id
                logger.warning(
                    f"Не найден объект старого ребра ИЕРАРХИИ для удаления между {original_parent_id_of_child} и {new_child.id} в GraphManager.edge_objects (возможно, уже удалено или не существовало)."
                )

        # 2. Установить нового родителя для new_child
        new_child.parent_id = new_parent.id

        # 3. Добавить new_child в children_ids new_parent (если не уже присутствует)
        if new_child.id not in new_parent.children_ids:
            new_parent.children_ids.append(new_child.id)

        # 4. ВАЖНО: Разорвать обратную иерархическую связь, если new_parent был потомком new_child
        # Это предотвращает прямые циклы parent_id, такие как A->B и B->A одновременно.
        if new_parent.parent_id == new_child.id:
            new_parent.parent_id = (
                None  # new_parent больше не имеет new_child в качестве своего родителя
            )
            # new_parent больше не имеет new_child в качестве своего родителя
            if (
                new_parent.id in new_child.children_ids
            ):  # Remove new_parent from new_child's children
                # Удалить new_parent из потомков new_child
                new_child.children_ids.remove(new_parent.id)
            logger.info(
                f"Broken reverse link: {new_parent.id} is no longer child of {new_child.id}"
            )

        # 5. КРИТИЧЕСКИ ВАЖНО: Добавить ребро в GraphManager
        self.graph_manager.add_edge(
            new_parent.id, new_child.id, edge_type=EdgeType.HIERARCHY
        )

        logger.info(
            f"_establish_hierarchical_relationship: Установлено отношение: {new_parent.id} (parent) -> {new_child.id} (child)"
        )
        return True

    def show_edge_context_menu(self, edge_id: str | None, global_pos) -> None:
        """Отображает контекстное меню для изменения типа и описания ребра."""
        if not edge_id:
            return
        edge = self.graph_manager.edge_objects.get(edge_id)
        if not edge:
            logger.warning(f"Контекстное меню: ребро {edge_id} не найдено")
            return

        menu = QMenu(self.view)

        # Подменю изменения типа ребра
        type_menu = QMenu(self.view.tr("Тип связи"), menu)
        act_hierarchy = QAction(self.view.tr("Иерархия"), type_menu)
        act_generic = QAction(self.view.tr("Логическая"), type_menu)
        act_flow = QAction(self.view.tr("Поток"), type_menu)
        act_assoc = QAction(self.view.tr("Ассоциация"), type_menu)

        def set_type(new_type: EdgeType):
            edge.edge_type = new_type
            # Обновляем представление в GraphManager/NetworkX
            self.graph_manager.add_edge_object(edge)
            if self.canvas_controller:
                self.canvas_controller.update_view()

        act_hierarchy.triggered.connect(lambda: set_type(EdgeType.HIERARCHY))
        act_generic.triggered.connect(lambda: set_type(EdgeType.GENERIC_RELATIONSHIP))
        act_flow.triggered.connect(lambda: set_type(EdgeType.FLOW))
        act_assoc.triggered.connect(lambda: set_type(EdgeType.ASSOCIATION))

        type_menu.addAction(act_hierarchy)
        type_menu.addAction(act_generic)
        type_menu.addAction(act_flow)
        type_menu.addAction(act_assoc)

        # Изменение описания ребра
        act_edit_desc = QAction(self.view.tr("Описание"), menu)

        def edit_description():
            current_text = edge.description or ""

            # Создаем кастомный диалог
            dialog = QDialog(self.view)
            dialog.setWindowTitle(self.view.tr("Описание связи"))
            dialog.setMinimumSize(400, 300)

            layout = QVBoxLayout(dialog)

            layout.addWidget(QLabel(self.view.tr("Введите описание:")))

            text_edit = QTextEdit()
            text_edit.setPlainText(current_text)
            layout.addWidget(text_edit)

            # Добавляем виджет голосовой аннотации
            # Используем VoiceAnnotationWidget напрямую, как в VoiceAnnotationHandler
            voice_widget = VoiceAnnotationWidget(parent=dialog)
            layout.addWidget(voice_widget)

            # Обработчик завершения распознавания
            def on_annotation_ready(text):
                if text:
                    # Добавляем текст к существующему или заменяем
                    current_content = text_edit.toPlainText()
                    if current_content:
                        text_edit.setPlainText(current_content + " " + text)
                    else:
                        text_edit.setPlainText(text)

            voice_widget.annotation_ready.connect(on_annotation_ready)

            # Кнопки OK/Cancel
            button_box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
            button_box.accepted.connect(dialog.accept)
            button_box.rejected.connect(dialog.reject)
            layout.addWidget(button_box)

            if dialog.exec() == QDialog.Accepted:
                text = text_edit.toPlainText()
                edge.description = text
                self.graph_manager.add_edge_object(edge)
                if self.canvas_controller:
                    self.canvas_controller.update_view()

        act_edit_desc.triggered.connect(edit_description)

        # Удаление связи
        act_delete = QAction(self.view.tr("Удалить связь"), menu)

        def delete_edge():
            try:
                edge_obj = self.graph_manager.edge_objects.get(edge_id)
                if not edge_obj:
                    logger.warning(f"Удаление: ребро {edge_id} не найдено")
                    return

                # Если это иерархия — обновим модели элементов
                if edge_obj.edge_type == EdgeType.HIERARCHY:
                    source_element = self.elements_cache.get(edge_obj.source_element_id)
                    target_element = self.elements_cache.get(edge_obj.target_element_id)
                    if source_element and target_element:
                        if target_element.id in source_element.children_ids:
                            source_element.children_ids.remove(target_element.id)
                        if target_element.parent_id == source_element.id:
                            target_element.parent_id = None

                # Удаляем ребро из графа NetworkX
                try:
                    if self.graph_manager.graph.has_edge(
                        edge_obj.source_element_id, edge_obj.target_element_id
                    ):
                        self.graph_manager.graph.remove_edge(
                            edge_obj.source_element_id, edge_obj.target_element_id
                        )
                except Exception as e:
                    logger.warning(
                        f"Удаление ребра из графа завершилось предупреждением: {e}"
                    )

                # Удаляем из edge_objects
                if edge_obj.id in self.graph_manager.edge_objects:
                    del self.graph_manager.edge_objects[edge_obj.id]

                # Обновляем UI и автосохранение
                if self.canvas_controller:
                    self.canvas_controller.update_view()
                    self.canvas_controller.data_manager.trigger_auto_save()
                logger.info(f"Связь {edge_obj.id} удалена")
            except Exception as e:
                logger.error(f"Ошибка удаления связи {edge_id}: {e}")

        act_delete.triggered.connect(delete_edge)

        menu.addMenu(type_menu)
        menu.addAction(act_edit_desc)
        menu.addAction(act_delete)

        # Показать меню на позиции клика
        try:
            if global_pos is not None:
                # global_pos уже в глобальных координатах
                menu.exec(global_pos.toPoint())
            else:
                # Фоллбек: рядом с текущим курсором
                from PySide6.QtGui import QCursor

                menu.exec(QCursor.pos())
        except Exception:
            from PySide6.QtGui import QCursor

            menu.exec(QCursor.pos())

