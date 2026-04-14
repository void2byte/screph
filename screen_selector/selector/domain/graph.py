"""
Модуль содержит упрощенный класс для управления выделенными элементами
с использованием библиотеки NetworkX.
"""

from typing import List, Dict, Optional, Tuple, Any, Set
import logging
import sys
import networkx as nx
import matplotlib.pyplot as plt
import uuid

# Импортируем ScreenElement из модуля models вместо локального определения
from screen_selector.selector.domain.models import (
    ScreenElement,
    Edge,
    EdgeType,
)  # Добавили Edge, EdgeType

# Настраиваем логгер с прямым выводом в консоль
logger = logging.getLogger(__name__)


class GraphManager:
    """Менеджер для управления выделением элементов и их иерархическими отношениями с использованием графовой структуры."""

    def __init__(self):
        self.elements: Dict[str, ScreenElement] = {}  # числовой id -> элемент
        self.edge_objects: Dict[str, Edge] = {}
        self.selected_element_id: Optional[str] = None  # будет числовым id
        self.graph = nx.DiGraph()  # Направленный граф для представления иерархии
        self._next_numeric_id: int = 1  # Счетчик для числовых ID, начинаем с 1
        self.uuid_to_numeric_id_map: Dict[str, str] = (
            {}
        )  # Карта UUID элемента -> числовой ID
        logger.debug("Инициализирован GraphManager с использованием NetworkX")

    def add_element(self, element: ScreenElement) -> str:
        """Добавляет новый элемент. Использует element.id если он предоставлен, валиден и не занят.
        В противном случае генерирует новый числовой ID. Возвращает числовой ID или пустую строку при ошибке.
        """
        if not element.uuid_val:
            logger.error(
                f"GraphManager: Элемент поступает без uuid_val. Генерация нового UUID для элемента с именем {element.name}."
            )
            element.uuid_val = str(uuid.uuid4())

        proposed_numeric_id_str: Optional[str] = None
        id_from_element = getattr(element, "id", None)

        if (
            id_from_element is not None
            and isinstance(id_from_element, str)
            and id_from_element.isdigit()
        ):
            if id_from_element not in self.elements:
                proposed_numeric_id_str = id_from_element
                logger.debug(
                    f"GraphManager: Используем предложенный ID из элемента: {proposed_numeric_id_str} для UUID {element.uuid_val}"
                )
            else:
                # Конфликт с ID из файла, если он уже занят другим элементом (с другим UUID)
                if self.elements[id_from_element].uuid_val != element.uuid_val:
                    logger.warning(
                        f"GraphManager: Предложенный ID из файла '{id_from_element}' для UUID {element.uuid_val} уже занят элементом UUID {self.elements[id_from_element].uuid_val}. Будет сгенерирован новый ID."
                    )
                else:
                    # Это тот же самый элемент (тот же UUID), пытаемся добавить его снова с тем же ID. Это может быть ОК при перезагрузке.
                    proposed_numeric_id_str = id_from_element
                    logger.debug(
                        f"GraphManager: Элемент с UUID {element.uuid_val} и ID {id_from_element} уже существует. Повторное добавление с тем же ID."
                    )

        if proposed_numeric_id_str is None:
            numeric_id_str = str(self._next_numeric_id)
            # Проверка на конфликт сгенерированного ID (маловероятно, если _next_numeric_id управляется правильно)
            while numeric_id_str in self.elements:
                logger.warning(
                    f"GraphManager: Сгенерированный ID '{numeric_id_str}' уже используется. Инкрементируем _next_numeric_id."
                )
                self._next_numeric_id += 1
                numeric_id_str = str(self._next_numeric_id)
            proposed_numeric_id_str = numeric_id_str
            logger.debug(
                f"GraphManager: Генерируем новый ID: {proposed_numeric_id_str} для UUID {element.uuid_val}"
            )

        # На данном этапе proposed_numeric_id_str должен быть уникальным и готовым к использованию
        numeric_id_str = proposed_numeric_id_str

        # Проверка на маловероятный конфликт числовых ID (если счетчик работает некорректно)
        # Эта проверка теперь менее актуальна, если proposed_numeric_id_str уже проверен или сгенерирован уникально
        # if numeric_id_str in self.elements and self.elements[numeric_id_str].uuid_val != element.uuid_val:
        #     logger.critical(f"GraphManager: КРИТИЧЕСКАЯ ОШИБКА - Конфликт числового ID! ID '{numeric_id_str}' уже используется элементом UUID {self.elements[numeric_id_str].uuid_val}. Новый элемент UUID: {element.uuid_val}. Это не должно происходить. Добавление отменено.")
        #     return "" # Явный признак серьезной ошибки

        original_id_before_assign = element.id  # Сохраняем на случай отката
        element.id = numeric_id_str
        element.display_id = (
            numeric_id_str  # Используем тот же числовой ID для отображения
        )

        # Временно добавляем в словарь elements. Если в графе произойдет ошибка, откатим.
        self.elements[element.id] = element

        try:
            # Добавляем узел в граф с атрибутами (используем числовой ID)
            self.graph.add_node(
                element.id,  # Числовой ID
                label=element.name or f"Элемент {element.id}",
                uuid_val=element.uuid_val,  # Сохраняем UUID в данных узла для справки
                data=element,  # Сам объект элемента
            )

            parent_id = getattr(
                element, "parent_id", None
            )  # parent_id должен быть числовым ID

            if parent_id is not None and parent_id in self.elements:
                # Убедимся, что родительский узел также существует в графе
                if not self.graph.has_node(parent_id):
                    logger.error(
                        f"GraphManager: Родительский узел {parent_id} для элемента {element.id} не найден в графе, хотя элемент-родитель есть в self.elements. Ребро не будет создано."
                    )
                else:
                    self.graph.add_edge(
                        parent_id, element.id, relationship="parent-child"
                    )
                    parent_element = self.elements[parent_id]
                    if element.id not in parent_element.children_ids:
                        parent_element.children_ids.append(element.id)

            if element.uuid_val and element.id is not None:
                self.uuid_to_numeric_id_map[element.uuid_val] = str(element.id)
                logger.debug(
                    f"GraphManager: Добавлена запись в uuid_map: {element.uuid_val} -> {element.id}"
                )

            logger.debug(
                f"GraphManager: Успешно добавлен элемент с числовым ID {element.id} (UUID: {element.uuid_val}), размерами {element.width}x{element.height}"
            )
            # Обновляем _next_numeric_id, чтобы он был больше текущего максимального ID
            self._next_numeric_id = max(self._next_numeric_id, int(numeric_id_str) + 1)
            return element.id  # Возвращаем присвоенный числовой ID

        except Exception as e:
            logger.error(
                f"GraphManager: Ошибка при добавлении элемента (числовой ID {numeric_id_str}, UUID {element.uuid_val}) в граф или при установке связей: {e}"
            )
            # Откатываем добавление элемента из словаря, если что-то пошло не так в try
            if (
                element.id in self.elements
                and self.elements[element.id].uuid_val == element.uuid_val
            ):  # Убедимся, что удаляем именно тот элемент, который пытались добавить/обновить
                del self.elements[element.id]
            # Если узел был добавлен в граф, но потом произошла ошибка, его тоже стоит удалить
            if self.graph.has_node(element.id):
                self.graph.remove_node(element.id)

            element.id = original_id_before_assign  # Восстанавливаем исходный ID элемента, если он был
            return ""  # Явный признак ошибки при добавлении

    def select_element(self, element_id: Optional[str]) -> None:
        """Выбирает элемент по его числовому ID."""
        if element_id is None:
            self.selected_element_id = None
            logger.debug("GraphManager: Выделение снято.")
            return

        if element_id not in self.elements:
            logger.warning(
                f"GraphManager: Попытка выбрать несуществующий элемент с числовым ID {element_id}"
            )
            return

        self.selected_element_id = element_id
        logger.debug(f"GraphManager: Выбран элемент с числовым ID {element_id}")

    def get_element_by_id(self, element_id: str) -> Optional[ScreenElement]:
        """Возвращает элемент по его числовому ID."""
        return self.elements.get(element_id)

    def get_element_by_uuid(self, uuid_val: str) -> Optional[ScreenElement]:
        """Возвращает элемент по его UUID."""
        for element in self.elements.values():
            if element.uuid_val == uuid_val:
                return element
        return None

    def get_all_elements_flat(self) -> List[ScreenElement]:
        """Возвращает плоский список всех элементов."""
        return list(self.elements.values())

    def remove_element(self, element_id: str, remove_children: bool = False) -> bool:
        """Удаляет элемент по его числовому ID."""
        element_to_remove = self.elements.get(element_id)
        if not element_to_remove:
            logger.warning(
                f"GraphManager: Попытка удалить несуществующий элемент с числовым ID: {element_id}"
            )
            return False

        # Если выбранный элемент удаляется, снимаем выделение
        if self.selected_element_id == element_id:
            self.selected_element_id = None

        # Удаление из графа и из словаря elements
        children_to_handle = []
        if self.graph.has_node(element_id):
            # Собираем потомков перед удалением узла из графа
            children_to_handle = list(self.graph.successors(element_id))
            self.graph.remove_node(element_id)

        if element_id in self.elements:  # Проверяем перед удалением
            del self.elements[element_id]
            logger.info(
                f"GraphManager: Элемент с числовым ID {element_id} (UUID: {element_to_remove.uuid_val}) удален."
            )
            if (
                element_to_remove.uuid_val
                and element_to_remove.uuid_val in self.uuid_to_numeric_id_map
            ):
                del self.uuid_to_numeric_id_map[element_to_remove.uuid_val]
                logger.debug(
                    f"GraphManager: Удалена запись из uuid_map для UUID {element_to_remove.uuid_val}"
                )
        else:
            logger.warning(
                f"GraphManager: Элемент с числовым ID {element_id} не найден в self.elements при попытке удаления (возможно, уже удален или ошибка)."
            )
            # Если элемента нет в словаре, но он мог быть в графе, то граф уже обработан.
            # Возвращаем False, если основное хранилище не содержало элемент.
            return False

        # Обновляем parent_id у непосредственных потомков (они становятся без родителя)
        # или удаляем их, если remove_children=True
        for child_id in children_to_handle:  # child_id здесь уже числовой
            child_element = self.elements.get(child_id)
            if child_element:
                if remove_children:
                    logger.info(
                        f"GraphManager: Рекурсивное удаление потомка {child_id} элемента {element_id}"
                    )
                    self.remove_element(child_id, remove_children=True)
                else:
                    child_element.parent_id = None

        # Удаляем элемент из списка children_ids его родителя (если родитель существует)
        parent_id = element_to_remove.parent_id
        if parent_id and parent_id in self.elements:
            parent_element = self.elements[parent_id]
            if element_id in parent_element.children_ids:
                parent_element.children_ids.remove(element_id)

        # Удаляем все ребра, связанные с этим элементом
        edges_to_remove_ids = [
            edge.id
            for edge in self.edge_objects.values()
            if edge.source_element_id == element_id
            or edge.target_element_id == element_id
        ]
        for edge_id_to_remove in edges_to_remove_ids:
            if edge_id_to_remove in self.edge_objects:
                del self.edge_objects[edge_id_to_remove]
                logger.debug(
                    f"GraphManager: Объект Edge {edge_id_to_remove} удален, т.к. связан с элементом {element_id}."
                )

        return True

    def clear_all_data(self) -> None:
        """Очищает все данные: элементы, ребра, граф, сбрасывает счетчики."""
        self.elements.clear()
        self.edge_objects.clear()
        self.graph = nx.DiGraph()
        self.selected_element_id = None
        self._next_numeric_id = 0  # Сбрасываем счетчик числовых ID
        self.uuid_to_numeric_id_map.clear()  # Очистка карты UUID
        logger.info(
            "GraphManager: Все данные очищены (элементы, ребра, граф, счетчики сброшены)."
        )

    def get_children(self, parent_id: str) -> List[ScreenElement]:
        """Возвращает список дочерних элементов для указанного числового parent_id."""
        if parent_id not in self.elements:
            return []
        if self.graph.has_node(parent_id):
            child_ids = list(self.graph.successors(parent_id))
            return [
                self.elements[child_id]
                for child_id in child_ids
                if child_id in self.elements
            ]
        return []

    def get_parent(self, child_id: str) -> Optional[ScreenElement]:
        """Возвращает родительский элемент для указанного числового child_id."""
        child_element = self.elements.get(child_id)
        if (
            child_element
            and child_element.parent_id
            and child_element.parent_id in self.elements
        ):
            return self.elements[child_element.parent_id]
        return None

    def add_edge_object(self, edge: Edge) -> None:
        """Добавляет существующий объект Edge. ID узлов в Edge должны быть числовыми."""
        if not isinstance(edge, Edge) or not edge.id:
            logger.error(
                f"GraphManager: Попытка добавить некорректный объект Edge: {edge}"
            )
            return
        if edge.id in self.edge_objects:
            logger.warning(
                f"GraphManager: Объект Edge с ID {edge.id} уже существует. Перезапись."
            )

        self.edge_objects[edge.id] = edge

        if not self.graph.has_node(edge.source_element_id):
            logger.error(
                f"GraphManager: Исходный узел {edge.source_element_id} для ребра {edge.id} не найден в графе. Ребро не добавлено в граф."
            )
            # Возможно, стоит удалить edge из self.edge_objects, если он не может быть представлен в графе
            # del self.edge_objects[edge.id]
            return
        if not self.graph.has_node(edge.target_element_id):
            logger.error(
                f"GraphManager: Целевой узел {edge.target_element_id} для ребра {edge.id} не найден в графе. Ребро не добавлено в граф."
            )
            # del self.edge_objects[edge.id]
            return

        graph_edge_attrs = {
            "edge_id": edge.id,
            "type": (
                edge.edge_type.value
                if hasattr(edge.edge_type, "value")
                else str(edge.edge_type)
            ),
            "description": edge.description,
        }

        if self.graph.has_edge(edge.source_element_id, edge.target_element_id):
            logger.info(
                f"GraphManager: Ребро ({edge.source_element_id} -> {edge.target_element_id}) уже существует в nx.DiGraph. Обновление атрибутов для edge_id: {edge.id}"
            )
            self.graph.edges[edge.source_element_id, edge.target_element_id].update(
                graph_edge_attrs
            )
        else:
            self.graph.add_edge(
                edge.source_element_id, edge.target_element_id, **graph_edge_attrs
            )

        logger.debug(
            f"GraphManager: Добавлен объект Edge {edge.id} ({edge.source_element_id} -> {edge.target_element_id}) (ID узлов числовые)"
        )

    def add_edge(
        self,
        source_id: str,
        target_id: str,
        edge_type: EdgeType = EdgeType.GENERIC_RELATIONSHIP,
        description: str = "",
        edge_id: Optional[str] = None,
        properties: Optional[Dict[str, Any]] = None,
    ) -> Optional[Edge]:
        """
        Добавляет направленное ребро source_id → target_id (числовые ID узлов).
        Создает объект Edge и добавляет его в хранилище.
        ID самого ребра (edge.id) остается UUID.
        """
        if source_id == target_id:
            logger.warning(
                f"GraphManager: Попытка создать ребро из элемента в самого себя: {source_id}"
            )
            return None
        if source_id not in self.elements or not self.graph.has_node(source_id):
            logger.warning(
                f"GraphManager: Исходный элемент {source_id} не существует для создания ребра."
            )
            return None
        if target_id not in self.elements or not self.graph.has_node(target_id):
            logger.warning(
                f"GraphManager: Целевой элемент {target_id} не существует для создания ребра."
            )
            return None

        new_edge_id = edge_id if edge_id else str(uuid.uuid4())

        if new_edge_id in self.edge_objects:
            existing_edge = self.edge_objects[new_edge_id]
            logger.warning(
                f"GraphManager: Ребро с ID {new_edge_id} уже существует. Обновляем его атрибуты."
            )
            existing_edge.source_element_id = source_id
            existing_edge.target_element_id = target_id
            existing_edge.edge_type = edge_type
            existing_edge.description = description
            existing_edge.properties = (
                properties if properties is not None else existing_edge.properties
            )  # Обновляем properties
            # Обновляем также в графе, если ребро существует (оно должно, если объект edge есть)
            self.add_edge_object(existing_edge)  # Это также обновит атрибуты в графе
            return existing_edge

        new_edge = Edge(
            id=new_edge_id,
            source_element_id=source_id,
            target_element_id=target_id,
            edge_type=edge_type,
            description=description,
            properties=properties if properties is not None else {},
        )
        self.add_edge_object(new_edge)
        return new_edge

    def sync_elements_from_cache(self, elements_map: Dict[str, ScreenElement]):
        """
        Синхронизирует GraphManager с элементами, загруженными извне (например, из DataManager).
        Предполагается, что elements_map содержит элементы с уже присвоенными числовыми id и uuid_val.
        Восстанавливает граф и связи parent/child.
        """
        self.clear_all_data()

        max_id_val = -1
        temp_elements_with_parents = []

        for numeric_id_str, element in elements_map.items():
            if not element.id:
                logger.warning(
                    f"GraphManager.sync: Элемент с UUID {element.uuid_val} пришел без числового ID. Пропускаем."
                )
                continue
            if element.id != numeric_id_str:
                logger.warning(
                    f"GraphManager.sync: Ключ элемента '{numeric_id_str}' в elements_map не совпадает с element.id '{element.id}'. Используется element.id. UUID: {element.uuid_val}"
                )

            # Убеждаемся, что используется element.id как ключ для self.elements
            current_id_to_use = element.id

            self.elements[current_id_to_use] = element
            self.graph.add_node(
                current_id_to_use,
                label=element.name or f"Элемент {current_id_to_use}",
                uuid_val=element.uuid_val,
                data=element,
            )
            try:
                current_numeric_id = int(current_id_to_use)
                if current_numeric_id > max_id_val:
                    max_id_val = current_numeric_id
            except ValueError:
                logger.warning(
                    f"GraphManager.sync: Числовой ID элемента '{current_id_to_use}' не является числом. Счетчик может быть некорректным."
                )

            if element.parent_id:
                temp_elements_with_parents.append(element)

        for element in temp_elements_with_parents:
            parent_id = element.parent_id
            # Убеждаемся, что используется актуальный ID элемента (который теперь current_id_to_use)
            child_id_to_use = element.id

            if parent_id and parent_id in self.elements:
                if self.graph.has_node(parent_id) and self.graph.has_node(
                    child_id_to_use
                ):
                    self.graph.add_edge(
                        parent_id, child_id_to_use, relationship="parent-child"
                    )
                    parent_element = self.elements[parent_id]
                    if child_id_to_use not in parent_element.children_ids:
                        parent_element.children_ids.append(child_id_to_use)
                else:
                    logger.warning(
                        f"GraphManager.sync: Не удалось создать ребро для {child_id_to_use} от {parent_id} - один из узлов отсутствует в графе."
                    )
            elif parent_id:
                logger.warning(
                    f"GraphManager.sync: Родительский элемент {parent_id} для {child_id_to_use} не найден в загруженных элементах."
                )

        self._next_numeric_id = max_id_val + 1
        logger.info(
            f"GraphManager: Синхронизация завершена. Загружено {len(self.elements)} элементов. Следующий числовой ID: {self._next_numeric_id}"
        )

    # ... другие существующие методы ...
