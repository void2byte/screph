"""
Модуль для виджета дерева элементов.
"""

import logging
from PySide6.QtWidgets import QTreeWidget, QTreeWidgetItem
from PySide6.QtCore import Signal, Qt
from typing import Dict, Optional, Any
from screen_selector.selector.domain.models import ScreenElement

logger = logging.getLogger(__name__)


class ElementTreeWidget(QTreeWidget):
    item_selected = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.element_item_map: Dict[str, QTreeWidgetItem] = {}
        self._init_ui()

    def _init_ui(self):
        self.setColumnCount(2)
        self.setHeaderLabels(["Имя элемента", "ID"])
        self.setColumnWidth(0, 150)
        self.setSortingEnabled(True)
        self.sortByColumn(0, Qt.SortOrder.AscendingOrder)
        self.itemClicked.connect(self._on_item_clicked)

    def _on_item_clicked(self, item: QTreeWidgetItem, column: int):
        element_id = item.text(1)
        if element_id:
            logger.debug(f"ElementTreeWidget: Клик по элементу ID {element_id}")
            self.item_selected.emit(element_id)
        else:
            logger.warning("ElementTreeWidget: Клик по элементу дерева без ID.")

    def update_tree(
        self, elements_data: Dict[str, Any], current_selected_id: Optional[str]
    ):
        """Обновляет дерево элементов и строит иерархическую структуру по parent_id/children_ids.
        elements_data: Словарь, где ключ - ID элемента, значение - объект ScreenElement или словарь.
        """
        self.blockSignals(True)
        self.clear()
        self.element_item_map.clear()

        if not elements_data:
            logger.debug("ElementTreeWidget: Нет данных для обновления дерева.")
            self.blockSignals(False)
            return

        # Первая фаза: создаём QTreeWidgetItem для каждого элемента, не добавляя в дерево
        temp_items: Dict[str, QTreeWidgetItem] = {}
        labels_cache: Dict[str, str] = {}
        parents_map: Dict[str, Optional[str]] = {}

        for element_id, element_obj in elements_data.items():
            if isinstance(element_obj, ScreenElement):
                label_text = (
                    element_obj.name
                    if element_obj.name
                    else f"Элемент (ID: {element_id[:4]}...)"
                )
                actual_id = element_obj.id or element_id
                parent_id = element_obj.parent_id
            elif isinstance(element_obj, dict):
                label_text = (
                    element_obj.get("name") or f"Элемент (ID: {element_id[:4]}...)"
                )
                actual_id = element_obj.get("id", element_id)
                parent_id = element_obj.get("parent_id")
            else:
                label_text = f"Элемент (ID: {element_id[:4]}...)"
                actual_id = element_id
                parent_id = None

            item = QTreeWidgetItem([label_text, actual_id])
            item.setData(0, Qt.ItemDataRole.UserRole, actual_id)
            temp_items[actual_id] = item
            labels_cache[actual_id] = label_text
            parents_map[actual_id] = parent_id

        # Вторая фаза: привязываем к родителям или добавляем как верхнеуровневые
        for actual_id, item in temp_items.items():
            parent_id = parents_map.get(actual_id)
            if parent_id and parent_id in temp_items:
                temp_items[parent_id].addChild(item)
            else:
                self.addTopLevelItem(item)
            self.element_item_map[actual_id] = item

        self.blockSignals(False)

        # Выбор текущего элемента, если задан
        if current_selected_id and current_selected_id in self.element_item_map:
            self.select_item_in_tree(current_selected_id, emit_signal=False)

        logger.debug(
            f"ElementTreeWidget: Дерево обновлено, {len(elements_data)} элементов (иерархия построена)."
        )

    def select_item_in_tree(self, element_id: Optional[str], emit_signal: bool = True):
        """Выделяет элемент в дереве. Если emit_signal=True, отправляет сигнал item_selected."""
        self.blockSignals(True)
        if element_id and element_id in self.element_item_map:
            item_to_select = self.element_item_map[element_id]
            self.setCurrentItem(item_to_select)
            self.scrollToItem(item_to_select, QTreeWidget.ScrollHint.EnsureVisible)
            logger.debug(f"ElementTreeWidget: Элемент {element_id} выделен в дереве.")
            if emit_signal:
                self.item_selected.emit(element_id)
        elif element_id is None:
            self.setCurrentItem(None)
            logger.debug("ElementTreeWidget: Выделение в дереве снято.")
            if emit_signal:
                self.item_selected.emit(None)
        else:
            self.setCurrentItem(None)
            logger.warning(
                f"ElementTreeWidget: Элемент {element_id} не найден в дереве для выделения."
            )
            if emit_signal:
                self.item_selected.emit(None)
        self.blockSignals(False)
