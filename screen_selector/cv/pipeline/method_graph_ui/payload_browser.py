from __future__ import annotations

from typing import Iterable, List

from PySide6.QtCore import QEvent, Qt, Signal, QSignalBlocker
from PySide6.QtGui import QImage, QPalette
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .payload_inspector import StructuredPayloadTable
from .inspection_geometry import draw_inspection_geometry, resolve_inspection_geometry


class StructuredPayloadBrowser(QWidget):
    previewChanged = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._tables: List[StructuredPayloadTable] = []
        self._row_indices: list[int] = []
        self._default_preview: QImage | None = None
        self._visible_table_key: str | None = None
        self._stale = False

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(6)

        toolbar = QHBoxLayout()
        toolbar.setSpacing(6)

        self.table_selector = QComboBox(self)
        self.table_selector.setObjectName("cv_graph_payload_table_selector")
        self.table_selector.setMinimumWidth(180)
        root.addWidget(self.table_selector)
        root.addLayout(toolbar)

        self.filter_edit = QLineEdit(self)
        self.filter_edit.setObjectName("cv_graph_payload_filter")
        self.filter_edit.setPlaceholderText(self.tr("Фильтровать строки"))
        toolbar.addWidget(self.filter_edit, 1)

        self.next_error_btn = QPushButton(self.tr("К следующей ошибке"), self)
        self.next_error_btn.setObjectName("cv_graph_payload_next_error")
        self.next_error_btn.setToolTip(self.tr("Показать ошибку в записанном запуске"))
        toolbar.addWidget(self.next_error_btn)

        self.info_label = QLabel(self)
        self.info_label.setWordWrap(True)
        self.info_label.setTextFormat(Qt.TextFormat.PlainText)
        root.addWidget(self.info_label)

        self.table = QTableWidget(self)
        self.table.setObjectName("cv_graph_payload_rows")
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        root.addWidget(self.table, 1)

        self.inspection_label = QLabel(self)
        self.inspection_label.setObjectName("cv_graph_payload_inspection_context")
        self.inspection_label.setWordWrap(True)
        self.inspection_label.setTextFormat(Qt.TextFormat.PlainText)
        root.addWidget(self.inspection_label)
        self.row_details = QPlainTextEdit(self)
        self.row_details.setObjectName("cv_graph_nested_trace_details")
        self.row_details.setReadOnly(True)
        root.addWidget(self.row_details, 1)

        self.table_selector.currentIndexChanged.connect(self._reload_table)
        self.filter_edit.textChanged.connect(self._reload_table)
        self.table.itemSelectionChanged.connect(self._refresh_row_inspection)
        self.next_error_btn.clicked.connect(self._select_next_error)

        self.clear()

    def clear(self, message: str = "Для текущего выбора нет структурированной таблицы payload") -> None:
        self._tables = []
        self._row_indices = []
        self._default_preview = None
        self._visible_table_key = None
        self.table_selector.blockSignals(True)
        self.table_selector.clear()
        self.table_selector.blockSignals(False)
        self.table_selector.setVisible(False)
        self.filter_edit.clear()
        self.filter_edit.setEnabled(False)
        self.table.setRowCount(0)
        self.table.setColumnCount(0)
        self.info_label.setText(str(message or "").strip())
        self.next_error_btn.setVisible(False)
        self.row_details.clear()
        self.row_details.setVisible(False)
        self.inspection_label.clear()
        self.previewChanged.emit(None)

    def retranslate_ui(self) -> None:
        self.filter_edit.setPlaceholderText(self.tr("Фильтровать строки"))
        self.next_error_btn.setText(self.tr("К следующей ошибке"))
        self.next_error_btn.setToolTip(self.tr("Показать ошибку в записанном запуске"))
        if not self._tables:
            if not str(self.info_label.text() or "").strip():
                self.clear()
            return
        self._reload_table()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange and hasattr(self, "row_details"):
            self.retranslate_ui()

    def set_tables(self, tables: Iterable[StructuredPayloadTable], *, empty_message: str = "") -> None:
        self._tables = list(tables or [])
        self._visible_table_key = None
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
        self.next_error_btn.setVisible(bool(self._error_locations()))
        self._reload_table()

    def set_default_preview(self, qimg: QImage | None) -> None:
        self._default_preview = qimg if isinstance(qimg, QImage) and not qimg.isNull() else None
        self._refresh_row_inspection()

    def mark_stale(self, stale: bool = True) -> None:
        """Project the host's existing freshness state; never run or change a recipe."""
        self._stale = bool(stale)
        self._refresh_row_inspection()

    def _recorded_run_text(self) -> str:
        if self._stale:
            return self.tr("Просмотр предыдущего запуска: схема изменена. Выбор строки не запускает обработку.")
        return self.tr("Просмотр записанного запуска. Выбор строки не запускает обработку.")

    def _filtered_rows(self, table: StructuredPayloadTable) -> list[dict[str, str]]:
        needle = str(self.filter_edit.text() or "").strip().lower()
        rows = [dict(row) for row in table.rows]
        if not needle:
            self._row_indices = list(range(len(rows)))
            return rows
        filtered: list[dict[str, str]] = []
        self._row_indices = []
        for index, row in enumerate(rows):
            haystack = " ".join(
                f"{row.get(column, '')} {self._cell_text(table, column, row.get(column, ''))}"
                for column in table.columns
            ).lower()
            if needle in haystack:
                filtered.append(row)
                self._row_indices.append(index)
        return filtered

    def _cell_text(self, table: StructuredPayloadTable, column: str, value: str) -> str:
        text = str(value)
        if table.kind != "values" or "measurement_id" not in table.columns:
            return text
        labels = {
            "quantity": {
                "width": self.tr("Ширина"), "height": self.tr("Высота"),
                "area": self.tr("Площадь"), "perimeter": self.tr("Периметр"),
                "radius": self.tr("Радиус"), "diameter": self.tr("Диаметр"),
                "distance": self.tr("Расстояние"), "angle": self.tr("Угол"),
                "changed_area": self.tr("Площадь изменений"),
            },
            "unit": {"px": self.tr("пикс."), "px2": self.tr("пикс.²"),
                     "mm": self.tr("мм"), "mm2": self.tr("мм²"), "deg": self.tr("°")},
            "basis": {
                "pixel_geometry": self.tr("Геометрия в пикселях"),
                "pixel_distance": self.tr("Расстояние в пикселях"),
                "mm_per_pixel": self.tr("Масштаб мм/пикс."),
                "world_transform": self.tr("Мировые координаты"),
                "exact_calibrated_plane": self.tr("Калиброванная плоскость"),
                "reference_diff": self.tr("Сравнение с эталоном"),
            },
            "passed": {"True": self.tr("Да"), "False": self.tr("Нет"), "": self.tr("Не проверен")},
        }
        return labels.get(column, {}).get(text, text)

    def _reload_table(self) -> None:
        if not self._tables:
            self.clear()
            return
        index = max(self.table_selector.currentIndex(), 0)
        if index >= len(self._tables):
            index = 0
        table = self._tables[index]
        selected_row = self.table.currentRow()
        selected_index = (self._row_indices[selected_row]
                          if self._visible_table_key == table.key and 0 <= selected_row < len(self._row_indices)
                          else None)
        self._visible_table_key = table.key
        rows = self._filtered_rows(table)

        selection_blocker = QSignalBlocker(self.table)
        self.table.clearSelection()
        self.table.setCurrentItem(None)
        self.table.setColumnCount(len(table.columns))
        column_labels = {
            "id": self.tr("ID"), "class_id": self.tr("ID класса"), "label": self.tr("Метка"),
            "confidence": self.tr("Уверенность"), "bbox": self.tr("Рамка"), "bbox_format": self.tr("Формат рамки"),
            "measurement_id": self.tr("ID измерения"), "quantity": self.tr("Величина"),
            "value": self.tr("Значение"), "unit": self.tr("Единица"), "basis": self.tr("Основание"),
            "passed": self.tr("Допуск соблюдён"),
            "object_id": self.tr("ID объекта"), "index": self.tr("№"),
            "status": self.tr("Состояние"), "error": self.tr("Ошибка"),
            "roi": self.tr("Область"), "coordinate_space": self.tr("Координаты"),
            "title": self.tr("Шаг"), "summary": self.tr("Результат"),
            "outputs": self.tr("Выходы"),
        }
        self.table.setHorizontalHeaderLabels([column_labels.get(column, column) for column in table.columns])
        self.table.setRowCount(len(rows))

        for row_index, row in enumerate(rows):
            for column_index, column in enumerate(table.columns):
                raw = str(row.get(column, ""))
                item = QTableWidgetItem(self._cell_text(table, column, raw))
                if item.text() != raw:
                    item.setToolTip(raw)
                item.setTextAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
                self.table.setItem(row_index, column_index, item)

        if selected_index is not None and selected_index in self._row_indices:
            selected_row = self._row_indices.index(selected_index)
            self.table.setCurrentCell(selected_row, 0)
            self.table.selectRow(selected_row)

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
        del selection_blocker
        self._refresh_row_inspection()

    def _refresh_row_inspection(self) -> None:
        self.row_details.clear()
        self.row_details.setVisible(False)
        if not self._tables:
            self.inspection_label.clear()
            self.previewChanged.emit(self._default_preview)
            return
        table = self._tables[max(self.table_selector.currentIndex(), 0)]
        row = self.table.currentRow()
        run_text = self._recorded_run_text()
        self.inspection_label.setText(run_text)
        if row < 0 or row >= len(self._row_indices):
            self.previewChanged.emit(self._default_preview)
            return
        original_index = self._row_indices[row]
        if original_index < len(table.row_details) and table.row_details[original_index]:
            self.row_details.setPlainText(table.row_details[original_index])
            self.row_details.setVisible(True)
        qimg = self._default_preview
        if original_index < len(table.row_previews) and table.row_previews[original_index] is not None:
            qimg = table.row_previews[original_index]
        geometry = table.row_geometry[original_index] if original_index < len(table.row_geometry) else {}
        if geometry or table.kind in {"detections", "roi_batch"}:
            resolved = resolve_inspection_geometry(table.inspection_preview, geometry)
            reasons = {
                "missing_preview": self.tr("Нет предпросмотра с объявленными координатами"),
                "undeclared_coordinate_space": self.tr("Пространство координат не объявлено"),
                "unsupported_coordinate_space": self.tr("Это пространство координат не поддерживает показ рамки на изображении"),
                "coordinate_space_mismatch": self.tr("Пространства координат области и изображения различаются"),
                "missing_source": self.tr("Источник области или изображения не объявлен"),
                "source_mismatch": self.tr("Область и изображение относятся к разным источникам"),
                "missing_spatial": self.tr("Преобразование координат не объявлено"),
                "spatial_mismatch": self.tr("Преобразования области и изображения различаются"),
                "preview_size_mismatch": self.tr("Исходный размер изображения не объявлен"),
                "invalid_bbox": self.tr("Некорректная рамка области"),
                "unsupported_bbox_format": self.tr("Формат рамки не объявлен или не поддерживается"),
                "outside_preview": self.tr("Область выходит за границы изображения"),
            }
            if resolved.reason:
                self.inspection_label.setText(self.tr("Область не показана: {reason}. Координаты: {space}.").format(
                    reason=reasons[resolved.reason], space=resolved.coordinate_space or self.tr("неизвестны")) + " " + run_text)
            else:
                source = ", ".join(f"{key}={value}" for key, value in resolved.source_identity.items())
                source = source[:240] + ("…" if len(source) > 240 else "")
                self.inspection_label.setText(self.tr("Область выбранной строки · Координаты: {space} · Источник: {source}").format(
                    space=resolved.coordinate_space, source=source) + " · " + run_text)
                qimg = draw_inspection_geometry(resolved, self.palette().color(QPalette.ColorRole.Highlight))
        self.previewChanged.emit(qimg)

    def _error_locations(self) -> list[tuple[int, int]]:
        locations = []
        for table_index, table in enumerate(self._tables):
            for row_index, row in enumerate(table.rows):
                if (row_index in table.error_rows or row.get("error", "") not in ("", "None")
                        or str(row.get("status", "")).lower() in {"error", "failed", "user_config_error", "runtime_error"}):
                    locations.append((table_index, row_index))
        return locations

    def _select_next_error(self) -> None:
        locations = self._error_locations()
        if not locations:
            return
        row = self.table.currentRow()
        original = self._row_indices[row] if 0 <= row < len(self._row_indices) else -1
        current = (self.table_selector.currentIndex(), original)
        target = next((location for location in locations if location > current), locations[0])
        self.filter_edit.clear()
        self.table_selector.setCurrentIndex(target[0])
        if target[1] in self._row_indices:
            visible_row = self._row_indices.index(target[1])
            self.table.setCurrentCell(visible_row, 0)
            self.table.selectRow(visible_row)
            self.table.scrollToItem(self.table.item(visible_row, 0))
