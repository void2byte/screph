import logging
from typing import Optional
from screen_selector.selector.domain.models import EdgeType

# Предполагается, что GraphManager будет передан извне,
# чтобы избежать циклических зависимостей с core.
# from ..core.selection_manager import GraphManager # Так делать не будем для начала

logger = logging.getLogger(__name__)


class ConnectionUIManager:
    """
    Управляет процессом создания и изменения связей между элементами через UI.
    """

    def __init__(self, graph_manager, main_window=None):
        """
        Инициализирует менеджер соединений.

        Args:
            graph_manager: Экземпляр GraphManager для взаимодействия с графом.
            main_window: Экземпляр MainWindow (опционально, для будущих UI взаимодействий, например, диалогов).
        """
        self.graph_manager = graph_manager
        self.main_window = (
            main_window  # Для будущих диалогов или обновлений статус-бара
        )

        self.source_node_id: Optional[int] = None
        self.is_connecting_active: bool = False  # Флаг, что мы в режиме создания связей

        # Для будущих расширений:
        # self.connection_type: str = "directed" # "directed", "undirected", "custom"
        # self.edge_attributes: dict = {}

    def set_connection_mode(self, active: bool):
        """
        Активирует или деактивирует режим создания связей.
        При деактивации сбрасывает текущее состояние выбора источника.
        """
        self.is_connecting_active = active
        if not active:
            self.reset_connection_state()
        logger.debug(f"Режим создания связей: {'активен' if active else 'неактивен'}")

    def reset_connection_state(self):
        """Сбрасывает состояние выбора исходного узла."""
        if self.source_node_id is not None:
            logger.debug(
                f"Отменен выбор исходного узла {self.source_node_id} для связи."
            )
            # DEPRECATED: хук визуальной подсветки узла.
            # main_window.canvas.update_visual_feedback_for_node не используется; готово к удалению.
            # if self.main_window and hasattr(self.main_window, 'canvas'):
            #      self.main_window.canvas.update_visual_feedback_for_node(self.source_node_id, 'normal')
        self.source_node_id = None
        # self.edge_attributes = {} # Если будут атрибуты

    def handle_node_click(self, clicked_node_id: Optional[int]) -> bool:
        """
        Обрабатывает клик на узел в режиме создания связей.

        Args:
            clicked_node_id: ID узла, на который кликнули. None, если клик был не по узлу.

        Returns:
            bool: True, если была предпринята попытка создать ребро (успешно или нет).
                  False, если был выбран только исходный узел или сброшен выбор.
        """
        if not self.is_connecting_active:
            logger.warning("Попытка обработать клик для связи, когда режим неактивен.")
            return False

        if clicked_node_id is None:
            logger.debug(
                "Клик в режиме связи пришелся не на узел. Текущий источник сброшен."
            )
            self.reset_connection_state()
            return False

        if self.source_node_id is None:
            # Первый клик: выбираем исходный узел
            self.source_node_id = clicked_node_id
            logger.info(f"Выбран исходный узел для связи: {self.source_node_id}")
            # DEPRECATED: визуальная обратная связь через canvas.update_visual_feedback_for_node
            # if self.main_window and hasattr(self.main_window, 'canvas'):
            #      self.main_window.canvas.update_visual_feedback_for_node(self.source_node_id, 'source_selected')
            if self.main_window and hasattr(self.main_window, "update_status_bar"):
                self.main_window.update_status_bar(
                    f"Выбран узел-источник {self.source_node_id}. Кликните на целевой узел."
                )
            return False

        elif self.source_node_id == clicked_node_id:
            # Повторный клик на исходный узел: отменяем выбор
            logger.info(
                f"Отменен выбор исходного узла {self.source_node_id} для связи."
            )
            self.reset_connection_state()
            if self.main_window and hasattr(self.main_window, "update_status_bar"):
                self.main_window.update_status_bar("Выбор узла-источника отменен.")
            return False

        else:
            # Второй клик: выбираем целевой узел и создаем ребро
            target_node_id = clicked_node_id
            logger.info(
                f"Выбран целевой узел для связи: {target_node_id}. Попытка создать ребро {self.source_node_id} -> {target_node_id}."
            )

            # В будущем здесь можно будет открыть диалог для выбора типа/направления ребра
            # connection_properties = self.get_connection_properties_from_user(self.source_node_id, target_node_id)
            # if connection_properties is None: # Пользователь отменил
            #     self.reset_connection_state()
            #     return False

            # Создаем направленное ребро с актуальным API GraphManager
            properties = {"ui_created": True, "creation_mode": "manual_connection"}
            new_edge = self.graph_manager.add_edge(
                source_id=str(self.source_node_id),
                target_id=str(target_node_id),
                edge_type=EdgeType.GENERIC_RELATIONSHIP,
                description="Связь создана через UI",
                properties=properties,
            )

            if new_edge:
                logger.info(
                    f"Успешно создано ребро: {self.source_node_id} -> {target_node_id}"
                )
                if self.main_window and hasattr(self.main_window, "update_status_bar"):
                    self.main_window.update_status_bar(
                        f"Создана связь: {self.source_node_id} → {target_node_id}"
                    )
                if self.main_window and hasattr(
                    self.main_window, "canvas"
                ):  # Обновить холст для отображения нового ребра
                    self.main_window.canvas.update()
            else:
                logger.warning(
                    f"Не удалось создать ребро: {self.source_node_id} -> {target_node_id}"
                )
                if self.main_window and hasattr(self.main_window, "update_status_bar"):
                    self.main_window.update_status_bar(
                        f"Ошибка создания связи: {self.source_node_id} → {target_node_id}"
                    )

            # Сбрасываем исходный узел для следующей операции
            # но сначала снимаем с него подсветку "источника"
            # DEPRECATED: сброс визуальной обратной связи через canvas.update_visual_feedback_for_node
            # if self.main_window and hasattr(self.main_window, 'canvas'):
            #      self.main_window.canvas.update_visual_feedback_for_node(self.source_node_id, 'normal')
            self.source_node_id = None  # Сброс после попытки соединения
            return True  # Была попытка создать ребро

    # --- Методы для будущего расширения ---
    # def get_connection_properties_from_user(self, source_id, target_id):
    #     """ Открывает диалог для настройки свойств ребра (направление, тип, атрибуты). """
    #     if not self.main_window:
    #         logger.warning("MainWindow не предоставлен, невозможно открыть диалог свойств соединения.")
    #         # По умолчанию создаем направленное ребро без доп. атрибутов
    #         return {"source": source_id, "target": target_id, "attributes": {"type": "default_directed"}}

    #     # Здесь будет логика вызова QDialog
    #     # dialog = ConnectionPropertiesDialog(self.main_window, source_id, target_id)
    #     # if dialog.exec():
    #     #     return dialog.get_properties()
    #     # else:
    #     #     return None
    #     pass

    def get_source_node_id(self) -> Optional[int]:
        """Возвращает ID текущего выбранного исходного узла, если он есть."""
        return self.source_node_id

