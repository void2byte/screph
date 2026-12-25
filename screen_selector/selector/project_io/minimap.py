from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QBrush
from PySide6.QtWidgets import QTreeWidget, QTreeWidgetItem

from .models import (
    PROJECT_KIND_AGENT_EXPORT,
    PROJECT_KIND_AUTOSAVE,
    PROJECT_KIND_CANONICAL,
    PROJECT_KIND_TREE_MODULE,
    PROJECT_STATUS_ERROR,
    PROJECT_STATUS_WARNING,
    ProjectMapNode,
)


class ProjectMinimapWidget(QTreeWidget):
    project_activated = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setColumnCount(4)
        self.setHeaderLabels(
            [
                self.tr("Узел"),
                self.tr("Тип"),
                self.tr("Статус"),
                self.tr("Детали"),
            ]
        )
        self.setRootIsDecorated(True)
        self.setAlternatingRowColors(True)
        self.setUniformRowHeights(True)
        self.itemDoubleClicked.connect(self._on_item_double_clicked)
        self.set_map(None)

    def set_map(self, root: ProjectMapNode | None) -> None:
        self.clear()
        if root is None:
            empty = QTreeWidgetItem(
                [
                    self.tr("Проект не выбран"),
                    "",
                    "",
                    "",
                ]
            )
            self.addTopLevelItem(empty)
            return
        item = self._item_for_node(root)
        self.addTopLevelItem(item)
        item.setExpanded(True)
        self.resizeColumnToContents(0)
        self.resizeColumnToContents(1)

    def _item_for_node(self, node: ProjectMapNode) -> QTreeWidgetItem:
        item = QTreeWidgetItem(
            [
                node.title,
                _kind_label(node.kind),
                _status_label(node.status),
                node.detail,
            ]
        )
        item.setData(0, Qt.ItemDataRole.UserRole, node.path)
        item.setToolTip(0, node.path or node.detail)
        _apply_status_brush(item, node.status)
        for child in node.children:
            item.addChild(self._item_for_node(child))
        return item

    def _on_item_double_clicked(self, item: QTreeWidgetItem, _column: int) -> None:
        path = str(item.data(0, Qt.ItemDataRole.UserRole) or "").strip()
        if path:
            self.project_activated.emit(path)


def _kind_label(kind: str) -> str:
    if kind == PROJECT_KIND_CANONICAL:
        return "project"
    if kind == PROJECT_KIND_AUTOSAVE:
        return "autosave"
    if kind == PROJECT_KIND_TREE_MODULE:
        return "module"
    if kind == PROJECT_KIND_AGENT_EXPORT:
        return "agent"
    return kind or "item"


def _status_label(status: str) -> str:
    if status == PROJECT_STATUS_ERROR:
        return "error"
    if status == PROJECT_STATUS_WARNING:
        return "warning"
    return status or "ready"


def _apply_status_brush(item: QTreeWidgetItem, status: str) -> None:
    if status == PROJECT_STATUS_ERROR:
        brush = QBrush(QColor("#b91c1c"))
    elif status == PROJECT_STATUS_WARNING or status in {"stale", "missing_file"}:
        brush = QBrush(QColor("#b45309"))
    else:
        brush = QBrush(QColor("#047857"))
    item.setForeground(2, brush)
