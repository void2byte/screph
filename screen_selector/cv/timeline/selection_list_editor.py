from __future__ import annotations

from PySide6.QtCore import QEvent, QTimer, Qt, Signal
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

from .interval_controls import TimelineIntervalBoundsEditor


class TimelineSelectionListEditor(QWidget):
    active_selection_requested = Signal(str)
    remove_selection_requested = Signal(str)
    metadata_update_requested = Signal(str, str, object, str)
    dataset_split_requested = Signal(str, str)
    undo_requested = Signal()
    redo_requested = Signal()
    duplicate_selection_requested = Signal(str)
    split_selection_requested = Signal(str)
    merge_selection_requested = Signal(str)
    interval_bounds_requested = Signal(str, int, int)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._snapshot: object | None = None
        self._selected_selection_id = ""
        self._last_applied_metadata = ("", (), "")
        self._auto_apply_timer = QTimer(self)
        self._auto_apply_timer.setInterval(250)
        self._auto_apply_timer.setSingleShot(True)
        self._auto_apply_timer.timeout.connect(self._emit_metadata_update_if_dirty)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        header_layout = QHBoxLayout()
        header_layout.setContentsMargins(0, 0, 0, 0)
        header_layout.setSpacing(8)

        self.title_label = QLabel(self)
        self.undo_button = QPushButton(self)
        self.redo_button = QPushButton(self)
        self.duplicate_button = QPushButton(self)
        self.split_button = QPushButton(self)
        self.merge_button = QPushButton(self)
        self.remove_button = QPushButton(self)
        self.undo_button.clicked.connect(self.undo_requested.emit)
        self.redo_button.clicked.connect(self.redo_requested.emit)
        self.duplicate_button.clicked.connect(self._emit_duplicate_selected)
        self.split_button.clicked.connect(self._emit_split_selected)
        self.merge_button.clicked.connect(self._emit_merge_selected)
        self.remove_button.clicked.connect(self._emit_remove_selected)

        header_layout.addWidget(self.title_label)
        header_layout.addStretch(1)
        header_layout.addWidget(self.undo_button)
        header_layout.addWidget(self.redo_button)
        header_layout.addWidget(self.duplicate_button)
        header_layout.addWidget(self.split_button)
        header_layout.addWidget(self.merge_button)
        header_layout.addWidget(self.remove_button)
        for moved_button in (
            self.undo_button,
            self.redo_button,
            self.duplicate_button,
            self.split_button,
            self.merge_button,
            self.remove_button,
        ):
            moved_button.setVisible(False)

        self.list_widget = QListWidget(self)
        self.bounds_editor = TimelineIntervalBoundsEditor(self)
        self.bounds_editor.bounds_requested.connect(self.interval_bounds_requested.emit)
        self.list_widget.currentItemChanged.connect(self._on_current_item_changed)
        self.label_edit = QLineEdit(self)
        self.label_edit.setPlaceholderText("")
        self.tags_edit = QLineEdit(self)
        self.tags_edit.setPlaceholderText("")
        self.note_edit = QTextEdit(self)
        self.note_edit.setPlaceholderText("")
        self.note_edit.setFixedHeight(72)
        for editor in (self.label_edit, self.tags_edit, self.note_edit):
            editor.installEventFilter(self)
        split_layout = QHBoxLayout()
        split_layout.setContentsMargins(0, 0, 0, 0)
        split_layout.setSpacing(6)
        self.split_status_label = QLabel(self)
        self.train_button = QPushButton(self)
        self.val_button = QPushButton(self)
        self.test_button = QPushButton(self)
        self.clear_split_button = QPushButton(self)
        for button in (
            self.train_button,
            self.val_button,
            self.test_button,
            self.clear_split_button,
        ):
            button.setCheckable(True)
        self.train_button.clicked.connect(lambda: self._emit_dataset_split("train"))
        self.val_button.clicked.connect(lambda: self._emit_dataset_split("val"))
        self.test_button.clicked.connect(lambda: self._emit_dataset_split("test"))
        self.clear_split_button.clicked.connect(
            lambda: self._emit_dataset_split("unspecified")
        )
        split_layout.addWidget(self.split_status_label)
        split_layout.addWidget(self.train_button)
        split_layout.addWidget(self.val_button)
        split_layout.addWidget(self.test_button)
        split_layout.addWidget(self.clear_split_button)
        self.apply_button = QPushButton(self)
        self.apply_button.clicked.connect(self._emit_metadata_update)
        self.label_edit.textChanged.connect(self._schedule_metadata_auto_apply)
        self.tags_edit.textChanged.connect(self._schedule_metadata_auto_apply)
        self.note_edit.textChanged.connect(self._schedule_metadata_auto_apply)

        layout.addLayout(header_layout)
        layout.addWidget(self.list_widget)
        layout.addWidget(self.bounds_editor)
        layout.addWidget(self.label_edit)
        layout.addWidget(self.tags_edit)
        layout.addWidget(self.note_edit)
        layout.addLayout(split_layout)
        layout.addWidget(self.apply_button)
        for moved_button in (
            self.train_button,
            self.val_button,
            self.test_button,
            self.clear_split_button,
            self.apply_button,
        ):
            moved_button.setVisible(False)
        self.retranslate_ui()
        self.set_snapshot(None)

    def set_snapshot(self, snapshot: object | None) -> None:
        self._snapshot = snapshot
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
            item_text = (
                f"{label} ({start_frame}-{end_frame})"
                if label
                else self.tr("{start}-{end}").format(start=start_frame, end=end_frame)
            )
            item = QListWidgetItem(item_text, self.list_widget)
            item.setData(Qt.ItemDataRole.UserRole, getattr(selection, "selection_id", ""))
            if getattr(selection, "selection_id", "") == active_id:
                current_row = index
                current_selection = selection

        if current_row >= 0:
            self.list_widget.setCurrentRow(current_row)
        self.list_widget.blockSignals(False)
        self.remove_button.setEnabled(self.list_widget.count() > 0)
        self._update_list_height()
        self._set_editor_values(current_selection)

    def _update_list_height(self) -> None:
        rows = max(1, min(6, self.list_widget.count()))
        row_height = self.list_widget.fontMetrics().height() + 2
        height = sum(max(row_height, self.list_widget.sizeHintForRow(index)) for index in range(rows))
        margins = self.list_widget.contentsMargins()
        height += margins.top() + margins.bottom() + self.list_widget.frameWidth() * 2
        height += self.list_widget.spacing() * rows * 2
        self.list_widget.setFixedHeight(height)

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.FontChange and hasattr(self, "list_widget"):
            self._update_list_height()

    def set_history_state(self, can_undo: bool, can_redo: bool) -> None:
        self.undo_button.setEnabled(bool(can_undo))
        self.redo_button.setEnabled(bool(can_redo))

    def set_frame_count(self, count: int) -> None:
        self.bounds_editor.set_frame_count(count)

    def _emit_remove_selected(self) -> None:
        current_item = self.list_widget.currentItem()
        if current_item is None:
            return
        selection_id = str(current_item.data(Qt.ItemDataRole.UserRole) or "")
        if selection_id:
            self.remove_selection_requested.emit(selection_id)

    def _emit_duplicate_selected(self) -> None:
        current_item = self.list_widget.currentItem()
        if current_item is None:
            return
        selection_id = str(current_item.data(Qt.ItemDataRole.UserRole) or "")
        if selection_id:
            self.duplicate_selection_requested.emit(selection_id)

    def _emit_split_selected(self) -> None:
        current_item = self.list_widget.currentItem()
        if current_item is None:
            return
        selection_id = str(current_item.data(Qt.ItemDataRole.UserRole) or "")
        if selection_id:
            self.split_selection_requested.emit(selection_id)

    def _emit_merge_selected(self) -> None:
        current_item = self.list_widget.currentItem()
        if current_item is None:
            return
        selection_id = str(current_item.data(Qt.ItemDataRole.UserRole) or "")
        if selection_id:
            self.merge_selection_requested.emit(selection_id)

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
            # Committing may synchronously rebuild the list. Keep the requested
            # ID, and flush fields using their owner rather than the new row.
            self._emit_metadata_update_if_dirty()
            self.active_selection_requested.emit(selection_id)

    def _emit_metadata_update(self) -> None:
        self._emit_metadata_update_if_dirty(force=True)

    def _emit_metadata_update_if_dirty(self, force: bool = False) -> None:
        selection_id = self._selected_selection_id
        if not selection_id:
            return
        self._auto_apply_timer.stop()
        label, tags, note = self._current_metadata_values()
        if not force and (selection_id, label, tags, note) == (
            self._selected_selection_id,
            *self._last_applied_metadata,
        ):
            return
        self._last_applied_metadata = (label, tags, note)
        self.metadata_update_requested.emit(
            selection_id,
            label,
            tags,
            note,
        )

    def _set_editor_values(self, selection: object | None) -> None:
        self.bounds_editor.set_selection(selection)
        self._auto_apply_timer.stop()
        self.label_edit.blockSignals(True)
        self.tags_edit.blockSignals(True)
        self.note_edit.blockSignals(True)
        self.label_edit.setText("" if selection is None else str(getattr(selection, "label", "") or ""))
        self.tags_edit.setText(
            "" if selection is None else ", ".join(getattr(selection, "tags", ()) or ())
        )
        self.note_edit.setPlainText("" if selection is None else str(getattr(selection, "note", "") or ""))
        self._selected_selection_id = (
            "" if selection is None else str(getattr(selection, "selection_id", "") or "")
        )
        self._last_applied_metadata = self._current_metadata_values()
        enabled = selection is not None
        self.label_edit.setEnabled(enabled)
        self.tags_edit.setEnabled(enabled)
        self.note_edit.setEnabled(enabled)
        self.duplicate_button.setEnabled(enabled)
        self.split_button.setEnabled(enabled)
        self.merge_button.setEnabled(enabled)
        self.split_status_label.setEnabled(enabled)
        self.train_button.setEnabled(enabled)
        self.val_button.setEnabled(enabled)
        self.test_button.setEnabled(enabled)
        self.clear_split_button.setEnabled(enabled)
        self.apply_button.setEnabled(enabled)
        self._set_split_state(self._detect_dataset_split(selection))
        if not enabled:
            self._selected_selection_id = ""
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
            self._set_split_state(split)

    def _schedule_metadata_auto_apply(self) -> None:
        if not self._selected_selection_id:
            return
        if not self.label_edit.isEnabled():
            return
        self._auto_apply_timer.start()

    def eventFilter(self, watched: object, event: object) -> bool:
        if watched in (self.label_edit, self.tags_edit, self.note_edit) and isinstance(event, QEvent):
            if event.type() == QEvent.Type.FocusOut:
                self._emit_metadata_update_if_dirty()
        return super().eventFilter(watched, event)

    def _current_metadata_values(self) -> tuple[str, tuple[str, ...], str]:
        tags = tuple(
            tag.strip()
            for tag in self.tags_edit.text().split(",")
            if tag.strip()
        )
        return (
            self.label_edit.text(),
            tags,
            self.note_edit.toPlainText(),
        )

    def _detect_dataset_split(self, selection: object | None) -> str:
        if selection is None:
            return "unspecified"
        for tag in tuple(getattr(selection, "tags", ()) or ()):
            normalized = str(tag or "").strip().lower()
            if normalized in {"train", "val", "test"}:
                return normalized
            if normalized in {"valid", "validation"}:
                return "val"
        return "unspecified"

    def _set_split_state(self, split: str) -> None:
        normalized = str(split or "unspecified").strip().lower()
        if normalized not in {"train", "val", "test"}:
            normalized = "unspecified"
        self.train_button.setChecked(normalized == "train")
        self.val_button.setChecked(normalized == "val")
        self.test_button.setChecked(normalized == "test")
        self.clear_split_button.setChecked(normalized == "unspecified")
        status_map = {
            "train": self.tr("Текущий split: Train"),
            "val": self.tr("Текущий split: Val"),
            "test": self.tr("Текущий split: Test"),
            "unspecified": self.tr("Текущий split: Не задан"),
        }
        self.split_status_label.setText(status_map[normalized])

    def retranslate_ui(self) -> None:
        self.bounds_editor.retranslate_ui()
        self.title_label.setText(self.tr("Интервалы выделения"))
        self.undo_button.setText(self.tr("Отменить"))
        self.undo_button.setToolTip(
            self.tr("Отменить последнее изменение интервалов (Ctrl+Z)")
        )
        self.redo_button.setText(self.tr("Повторить"))
        self.redo_button.setToolTip(
            self.tr("Повторить последнее изменение интервалов (Ctrl+Y, Ctrl+Shift+Z)")
        )
        self.duplicate_button.setText(self.tr("Дублировать"))
        self.duplicate_button.setToolTip(
            self.tr("Дублировать активный интервал (Ctrl+D)")
        )
        self.split_button.setText(self.tr("Разделить"))
        self.split_button.setToolTip(
            self.tr("Разделить активный интервал по текущему кадру (Ctrl+E)")
        )
        self.merge_button.setText(self.tr("Объединить"))
        self.merge_button.setToolTip(
            self.tr("Объединить активный интервал с соседними (Ctrl+M)")
        )
        self.remove_button.setText(self.tr("Удалить выбранный"))
        self.remove_button.setToolTip(
            self.tr("Удалить активный интервал (Del)")
        )
        self.label_edit.setPlaceholderText(self.tr("Имя выделения"))
        self.tags_edit.setPlaceholderText(self.tr("Теги через запятую"))
        self.note_edit.setPlaceholderText(self.tr("Заметка к выделению"))
        self.split_status_label.setText(self.tr("Текущий split: Не задан"))
        self.train_button.setText(self.tr("Train"))
        self.val_button.setText(self.tr("Val"))
        self.test_button.setText(self.tr("Test"))
        self.clear_split_button.setText(self.tr("Сбросить split"))
        self.apply_button.setText(self.tr("Сохранить сейчас"))
        self.set_snapshot(self._snapshot)
