"""
Виджет для отображения серии изображений элемента.
"""

from __future__ import annotations

import logging
from typing import Any, List

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QAction, QColor, QMouseEvent, QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from screen_selector.cv.methods.core.output_modes import (
    output_display_label,
    output_kind_to_mode,
)


logger = logging.getLogger(__name__)

THUMBNAIL_SIZE = QSize(128, 128)


class _OutputTile(QFrame):
    open_requested = Signal(str)
    make_primary_requested = Signal(object, str)
    delete_output_requested = Signal(str, str)

    def __init__(self, output_data: dict[str, Any], entry_ref: Any, parent=None):
        super().__init__(parent)
        self._output_data = dict(output_data or {})
        self._entry_ref = entry_ref
        self._init_ui()

    def _init_ui(self) -> None:
        self.setObjectName("InfoPanelOutputTile")
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.setStyleSheet(
            """
            QFrame#InfoPanelOutputTile {
                border: 1px solid rgba(120, 132, 145, 150);
                border-radius: 10px;
                background: rgba(28, 32, 38, 170);
            }
            """
        )

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        self._preview_label = QLabel(self)
        self._preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._preview_label.setFixedSize(THUMBNAIL_SIZE)
        self._preview_label.setStyleSheet(
            "background: rgba(56, 62, 70, 150); border-radius: 6px;"
        )
        layout.addWidget(self._preview_label, alignment=Qt.AlignmentFlag.AlignCenter)

        title = str(self._output_data.get("label") or "").strip() or output_display_label(
            self._output_data.get("kind")
        )
        if bool(self._output_data.get("is_primary")):
            title = f"{title} [{self.tr('основной')}]"
        self._title_label = QLabel(title, self)
        self._title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._title_label.setWordWrap(True)
        layout.addWidget(self._title_label)

        image_path = str(self._output_data.get("image_path") or "").strip()
        pixmap = QPixmap(image_path)
        if not pixmap.isNull():
            self._preview_label.setPixmap(
                pixmap.scaled(
                    THUMBNAIL_SIZE,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
        else:
            placeholder = QPixmap(THUMBNAIL_SIZE)
            placeholder.fill(QColor(70, 70, 70))
            self._preview_label.setPixmap(placeholder)
            if image_path:
                logger.warning("Не удалось загрузить миниатюру: %s", image_path)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            image_path = str(self._output_data.get("image_path") or "").strip()
            if image_path:
                self.open_requested.emit(image_path)
                event.accept()
                return
        super().mouseDoubleClickEvent(event)

    def contextMenuEvent(self, event) -> None:
        menu = QMenu(self)
        image_path = str(self._output_data.get("image_path") or "").strip()
        kind = str(self._output_data.get("kind") or "").strip().lower()
        output_mode = output_kind_to_mode(kind)
        run_id = str(self._output_data.get("cv_run_id") or "").strip()
        is_primary = bool(self._output_data.get("is_primary"))

        if image_path:
            open_action = QAction(self.tr("Открыть файл"), self)
            open_action.triggered.connect(lambda: self.open_requested.emit(image_path))
            menu.addAction(open_action)

        if output_mode and not is_primary:
            primary_action = QAction(self.tr("Сделать основным"), self)
            primary_action.triggered.connect(
                lambda: self.make_primary_requested.emit(self._entry_ref, output_mode)
            )
            menu.addAction(primary_action)

        if run_id and kind:
            delete_action = QAction(self.tr("Убрать output"), self)
            delete_action.triggered.connect(
                lambda: self.delete_output_requested.emit(run_id, kind)
            )
            menu.addAction(delete_action)

        if not menu.actions():
            return
        menu.exec(self.mapToGlobal(event.pos()))


class _RunCard(QFrame):
    edit_annotation_requested = Signal(object)
    delete_entry_requested = Signal(object)
    open_image_requested = Signal(str)
    change_output_mode_requested = Signal(object, str)
    delete_output_requested = Signal(str, str)

    def __init__(self, card_data: dict[str, Any], parent=None):
        super().__init__(parent)
        self._card_data = dict(card_data or {})
        self._entry_ref = self._card_data.get("entry_ref")
        self._init_ui()

    def _init_ui(self) -> None:
        self.setObjectName("InfoPanelRunCard")
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.setStyleSheet(
            """
            QFrame#InfoPanelRunCard {
                border: 1px solid rgba(95, 108, 122, 150);
                border-radius: 12px;
                background: rgba(18, 22, 28, 190);
            }
            """
        )

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)

        header_row = QHBoxLayout()
        header_row.setSpacing(8)

        annotation = str(self._card_data.get("annotation") or self.tr("Без аннотации"))
        header_label = QLabel(annotation, self)
        header_label.setWordWrap(True)
        header_label.setStyleSheet("font-weight: 600;")
        header_row.addWidget(header_label, 1)

        timestamp = str(self._card_data.get("timestamp") or "").split("T")[0]
        if timestamp:
            timestamp_label = QLabel(timestamp, self)
            timestamp_label.setStyleSheet("color: rgba(210, 216, 223, 170);")
            header_row.addWidget(timestamp_label, 0)

        outputs = list(self._card_data.get("outputs") or [])
        if outputs:
            count_label = QLabel(str(len(outputs)), self)
            count_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            count_label.setFixedWidth(22)
            count_label.setStyleSheet(
                "border: 1px solid rgba(120, 132, 145, 140); border-radius: 11px;"
            )
            header_row.addWidget(count_label, 0)

        layout.addLayout(header_row)

        outputs_row = QHBoxLayout()
        outputs_row.setContentsMargins(0, 0, 0, 0)
        outputs_row.setSpacing(8)
        for output_data in outputs:
            tile = _OutputTile(output_data, self._entry_ref, self)
            tile.open_requested.connect(self.open_image_requested)
            tile.make_primary_requested.connect(self.change_output_mode_requested)
            tile.delete_output_requested.connect(self.delete_output_requested)
            outputs_row.addWidget(tile, 0)
        outputs_row.addStretch(1)
        layout.addLayout(outputs_row)

    def contextMenuEvent(self, event) -> None:
        menu = QMenu(self)
        edit_action = QAction(self.tr("Редактировать аннотацию"), self)
        edit_action.triggered.connect(
            lambda: self.edit_annotation_requested.emit(self._entry_ref)
        )
        menu.addAction(edit_action)

        delete_action = QAction(self.tr("Удалить запись"), self)
        delete_action.triggered.connect(
            lambda: self.delete_entry_requested.emit(self._entry_ref)
        )
        menu.addAction(delete_action)

        menu.exec(self.mapToGlobal(event.pos()))


class ImageSeriesWidget(QWidget):
    add_current_view_requested = Signal()
    edit_annotation_requested = Signal(object)
    delete_entry_requested = Signal(object)
    delete_output_requested = Signal(str, str)
    open_image_requested = Signal(str)
    change_output_mode_requested = Signal(object, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._init_ui()

    def _init_ui(self):
        self.layout = QVBoxLayout(self)
        self.setLayout(self.layout)
        self.layout.setContentsMargins(0, 0, 0, 0)
        self.layout.setSpacing(8)

        self.image_series_label = QLabel(self.tr("Серия изображений элемента:"), self)
        self.layout.addWidget(self.image_series_label)

        self.scroll_area = QScrollArea(self)
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

        self.cards_container = QWidget(self.scroll_area)
        self.cards_layout = QVBoxLayout(self.cards_container)
        self.cards_layout.setContentsMargins(0, 0, 0, 0)
        self.cards_layout.setSpacing(8)
        self.cards_layout.addStretch(1)
        self.scroll_area.setWidget(self.cards_container)
        self.scroll_area.setMinimumHeight(90)
        self.layout.addWidget(self.scroll_area, 1)

        self.add_view_button = QPushButton(
            self.tr("Добавить текущий вид в серию"), self
        )
        self.add_view_button.clicked.connect(self.add_current_view_requested)
        self.layout.addWidget(self.add_view_button)

    def update_list(self, image_series_data: List[dict]):
        while self.cards_layout.count() > 1:
            item = self.cards_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

        if not image_series_data:
            return

        for card_data in image_series_data:
            card = _RunCard(card_data, self.cards_container)
            card.edit_annotation_requested.connect(self.edit_annotation_requested)
            card.delete_entry_requested.connect(self.delete_entry_requested)
            card.delete_output_requested.connect(self.delete_output_requested)
            card.open_image_requested.connect(self.open_image_requested)
            card.change_output_mode_requested.connect(self.change_output_mode_requested)
            self.cards_layout.insertWidget(self.cards_layout.count() - 1, card)

    def set_enabled_state(self, enabled: bool):
        self.image_series_label.setVisible(enabled)
        self.scroll_area.setEnabled(enabled)
        self.scroll_area.setVisible(enabled)
        self.add_view_button.setEnabled(enabled)
        if not enabled:
            self.update_list([])
