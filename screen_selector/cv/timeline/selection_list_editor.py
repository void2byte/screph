from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QLineEdit,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)


class TimelineSelectionListEditor(QWidget):
    active_selection_requested = Signal(str)
    remove_selection_requested = Signal(str)
    metadata_update_requested = Signal(str, str, object, str)
    dataset_split_requested = Signal(str, str)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        header_layout = QHBoxLayout()
        header_layout.setContentsMargins(0, 0, 0, 0)
        header_layout.setSpacing(8)

        self.title_label = QLabel("Selection Intervals", self)
        self.remove_button = QPushButton("Remove Selected", self)
        self.remove_button.clicked.connect(self._emit_remove_selected)

        header_layout.addWidget(self.title_label)
        header_layout.addStretch(1)
        header_layout.addWidget(self.remove_button)

        self.list_widget = QListWidget(self)
        self.list_widget.currentItemChanged.connect(self._on_current_item_changed)
        self.label_edit = QLineEdit(self)
        self.label_edit.setPlaceholderText("Selection name")
        self.tags_edit = QLineEdit(self)
        self.tags_edit.setPlaceholderText("Tags, comma-separated")
        self.note_edit = QTextEdit(self)
        self.note_edit.setPlaceholderText("Selection note")
        self.note_edit.setFixedHeight(72)
        split_layout = QHBoxLayout()
        split_layout.setContentsMargins(0, 0, 0, 0)
        split_layout.setSpacing(6)
        self.train_button = QPushButton("Train", self)
        self.val_button = QPushButton("Val", self)
        self.test_button = QPushButton("Test", self)
        self.clear_split_button = QPushButton("Clear Split", self)
        self.train_button.clicked.connect(lambda: self._emit_dataset_split("train"))
        self.val_button.clicked.connect(lambda: self._emit_dataset_split("val"))
        self.test_button.clicked.connect(lambda: self._emit_dataset_split("test"))
        self.clear_split_button.clicked.connect(
            lambda: self._emit_dataset_split("unspecified")
        )
        split_layout.addWidget(self.train_button)
        split_layout.addWidget(self.val_button)
        split_layout.addWidget(self.test_button)
        split_layout.addWidget(self.clear_split_button)
        self.apply_button = QPushButton("Apply Metadata", self)
        self.apply_button.clicked.connect(self._emit_metadata_update)

        layout.addLayout(header_layout)
        layout.addWidget(self.list_widget)
        layout.addWidget(self.label_edit)
        layout.addWidget(self.tags_edit)
        layout.addWidget(self.note_edit)
        layout.addLayout(split_layout)
        layout.addWidget(self.apply_button)
        self.set_snapshot(None)

    def set_snapshot(self, snapshot: object | None) -> None:
        selections = tuple(getattr(snapshot, "selections", ()) or ())
        active = getattr(snapshot, "active", None)
        active_id = getattr(active, "selection_id", "")
        current_selection = None

        self.list_widget.blockSignals(True)
        self.list_widget.clear()
        current_row = -1

        for index, selection in enumerate(selections):
            interval = getattr(selection, "interval", None)
            if interval is None:
                continue
            start_frame = getattr(interval, "normalized_start_frame", 0) + 1
            end_frame = getattr(interval, "normalized_end_frame", 0) + 1
            label = str(getattr(selection, "label", "") or "").strip()
            item_text = f"{label} ({start_frame}-{end_frame})" if label else f"{start_frame}-{end_frame}"
            item = QListWidgetItem(item_text, self.list_widget)
            item.setData(Qt.ItemDataRole.UserRole, getattr(selection, "selection_id", ""))
            if getattr(selection, "selection_id", "") == active_id:
                current_row = index
                current_selection = selection

        if current_row >= 0:
            self.list_widget.setCurrentRow(current_row)
        self.list_widget.blockSignals(False)
        self.remove_button.setEnabled(self.list_widget.count() > 0)
        self._set_editor_values(current_selection)

    def _emit_remove_selected(self) -> None:
        current_item = self.list_widget.currentItem()
        if current_item is None:
            return
        selection_id = str(current_item.data(Qt.ItemDataRole.UserRole) or "")
        if selection_id:
            self.remove_selection_requested.emit(selection_id)

    def _on_current_item_changed(
        self,
        current: QListWidgetItem | None,
        previous: QListWidgetItem | None,
    ) -> None:
        del previous
        if current is None:
            return
        selection_id = str(current.data(Qt.ItemDataRole.UserRole) or "")
        if selection_id:
            self.active_selection_requested.emit(selection_id)

    def _emit_metadata_update(self) -> None:
        current_item = self.list_widget.currentItem()
        if current_item is None:
            return
        selection_id = str(current_item.data(Qt.ItemDataRole.UserRole) or "")
        if not selection_id:
            return
        tags = [
            tag.strip()
            for tag in self.tags_edit.text().split(",")
            if tag.strip()
        ]
        self.metadata_update_requested.emit(
            selection_id,
            self.label_edit.text(),
            tuple(tags),
            self.note_edit.toPlainText(),
        )

    def _set_editor_values(self, selection: object | None) -> None:
        self.label_edit.blockSignals(True)
        self.tags_edit.blockSignals(True)
        self.note_edit.blockSignals(True)
        self.label_edit.setText("" if selection is None else str(getattr(selection, "label", "") or ""))
        self.tags_edit.setText(
            "" if selection is None else ", ".join(getattr(selection, "tags", ()) or ())
        )
        self.note_edit.setPlainText("" if selection is None else str(getattr(selection, "note", "") or ""))
        enabled = selection is not None
        self.label_edit.setEnabled(enabled)
        self.tags_edit.setEnabled(enabled)
        self.note_edit.setEnabled(enabled)
        self.train_button.setEnabled(enabled)
        self.val_button.setEnabled(enabled)
        self.test_button.setEnabled(enabled)
        self.clear_split_button.setEnabled(enabled)
        self.apply_button.setEnabled(enabled)
        self.label_edit.blockSignals(False)
        self.tags_edit.blockSignals(False)
        self.note_edit.blockSignals(False)

    def _emit_dataset_split(self, split: str) -> None:
        current_item = self.list_widget.currentItem()
        if current_item is None:
            return
        selection_id = str(current_item.data(Qt.ItemDataRole.UserRole) or "")
        if selection_id:
            self.dataset_split_requested.emit(selection_id, split)
