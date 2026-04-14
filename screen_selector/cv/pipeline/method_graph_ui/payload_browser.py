from __future__ import annotations

from typing import Iterable, List

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .payload_inspector import StructuredPayloadTable


class StructuredPayloadBrowser(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._tables: List[StructuredPayloadTable] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(6)

        toolbar = QHBoxLayout()
        toolbar.setSpacing(6)
        root.addLayout(toolbar)

        self.table_selector = QComboBox(self)
        self.table_selector.setMinimumWidth(180)
        toolbar.addWidget(self.table_selector)

        self.filter_edit = QLineEdit(self)
        self.filter_edit.setPlaceholderText(self.tr("Фильтровать строки"))
        toolbar.addWidget(self.filter_edit, 1)

        self.info_label = QLabel(self)
        self.info_label.setWordWrap(True)
        root.addWidget(self.info_label)

        self.table = QTableWidget(self)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        root.addWidget(self.table, 1)

        self.table_selector.currentIndexChanged.connect(self._reload_table)
        self.filter_edit.textChanged.connect(self._reload_table)

        self.clear()

    def clear(self, message: str = "Для текущего выбора нет структурированной таблицы payload") -> None:
        self._tables = []
        self.table_selector.blockSignals(True)
        self.table_selector.clear()
        self.table_selector.blockSignals(False)
        self.table_selector.setVisible(False)
        self.filter_edit.clear()
        self.filter_edit.setEnabled(False)
        self.table.setRowCount(0)
        self.table.setColumnCount(0)
        self.info_label.setText(str(message or "").strip())

    def set_tables(self, tables: Iterable[StructuredPayloadTable], *, empty_message: str = "") -> None:
        self._tables = list(tables or [])
        if not self._tables:
            self.clear(empty_message or self.tr("Для текущего выбора нет структурированной таблицы payload"))
            return

        self.table_selector.blockSignals(True)
        self.table_selector.clear()
        for table in self._tables:
            self.table_selector.addItem(table.title, table.key)
        self.table_selector.blockSignals(False)
        self.table_selector.setVisible(len(self._tables) > 1)
        self.filter_edit.setEnabled(True)
        self._reload_table()

    def _filtered_rows(self, table: StructuredPayloadTable) -> list[dict[str, str]]:
        needle = str(self.filter_edit.text() or "").strip().lower()
        rows = [dict(row) for row in table.rows]
        if not needle:
            return rows
        filtered: list[dict[str, str]] = []
        for row in rows:
            haystack = " ".join(str(row.get(column, "")) for column in table.columns).lower()
            if needle in haystack:
                filtered.append(row)
        return filtered

    def _reload_table(self) -> None:
        if not self._tables:
            self.clear()
            return
        index = max(self.table_selector.currentIndex(), 0)
        if index >= len(self._tables):
            index = 0
        table = self._tables[index]
        rows = self._filtered_rows(table)

        self.table.setColumnCount(len(table.columns))
        self.table.setHorizontalHeaderLabels(list(table.columns))
        self.table.setRowCount(len(rows))

        for row_index, row in enumerate(rows):
            for column_index, column in enumerate(table.columns):
                item = QTableWidgetItem(str(row.get(column, "")))
                item.setTextAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
                self.table.setItem(row_index, column_index, item)

        shown = len(rows)
        total = max(int(table.total_rows), shown)
        summary = str(table.summary or "").strip()
        suffix = f" | {summary}" if summary else ""
        self.info_label.setText(
            self.tr("{title}: показано {shown} из {total} строк{suffix}").format(
                title=table.title,
                shown=shown,
                total=total,
                suffix=suffix,
            )
        )
