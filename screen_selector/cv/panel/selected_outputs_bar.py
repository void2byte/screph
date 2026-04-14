from __future__ import annotations

from typing import Any, Iterable

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QAction, QColor, QImage, QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from screen_selector.cv.methods.core.output_modes import (
    normalize_output_modes,
    output_mode_labels,
)


THUMBNAIL_SIZE = QSize(128, 128)


class _PreviewOutputTile(QFrame):
    remove_requested = Signal(str)

    def __init__(self, output_data: dict[str, Any], removable: bool, parent=None):
        super().__init__(parent)
        self._output_data = dict(output_data or {})
        self._removable = bool(removable)
        self._init_ui()

    def _init_ui(self) -> None:
        self.setObjectName("CvPreviewOutputTile")
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.setStyleSheet(
            """
            QFrame#CvPreviewOutputTile {
                border: 1px solid rgba(120, 132, 145, 150);
                border-radius: 10px;
                background: rgba(28, 32, 38, 170);
            }
            """
        )

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        preview_label = QLabel(self)
        preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        preview_label.setFixedSize(THUMBNAIL_SIZE)
        preview_label.setStyleSheet(
            "background: rgba(56, 62, 70, 150); border-radius: 6px;"
        )
        layout.addWidget(preview_label, alignment=Qt.AlignmentFlag.AlignCenter)

        title = str(self._output_data.get("label") or self.tr("Preview"))
        title_label = QLabel(title, self)
        title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title_label.setWordWrap(True)
        layout.addWidget(title_label)

        preview_qimg = self._output_data.get("preview_qimg")
        if isinstance(preview_qimg, QImage) and not preview_qimg.isNull():
            preview_label.setPixmap(
                QPixmap.fromImage(preview_qimg).scaled(
                    THUMBNAIL_SIZE,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
        else:
            placeholder = QPixmap(THUMBNAIL_SIZE)
            placeholder.fill(QColor(70, 70, 70))
            preview_label.setPixmap(placeholder)

    def contextMenuEvent(self, event) -> None:
        menu = QMenu(self)
        remove_action = QAction(self.tr("Убрать output"), self)
        remove_action.setEnabled(self._removable)
        remove_action.triggered.connect(
            lambda: self.remove_requested.emit(str(self._output_data.get("mode") or ""))
        )
        menu.addAction(remove_action)
        menu.exec(self.mapToGlobal(event.pos()))


class SelectedOutputsBar(QWidget):
    remove_mode_requested = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._outputs: list[dict[str, Any]] = []
        self._init_ui()

    def _init_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(6)

        self._card = QFrame(self)
        self._card.setObjectName("CvPreviewOutputsCard")
        self._card.setFrameShape(QFrame.Shape.StyledPanel)
        self._card.setStyleSheet(
            """
            QFrame#CvPreviewOutputsCard {
                border: 1px solid rgba(95, 108, 122, 150);
                border-radius: 12px;
                background: rgba(18, 22, 28, 190);
            }
            """
        )
        card_layout = QVBoxLayout(self._card)
        card_layout.setContentsMargins(10, 10, 10, 10)
        card_layout.setSpacing(8)

        header_row = QHBoxLayout()
        header_row.setSpacing(8)
        self._title_label = QLabel(self.tr("Выходы preview"), self._card)
        self._title_label.setStyleSheet("font-weight: 600;")
        header_row.addWidget(self._title_label, 1)
        self._count_label = QLabel("", self._card)
        self._count_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._count_label.setFixedWidth(22)
        self._count_label.setStyleSheet(
            "border: 1px solid rgba(120, 132, 145, 140); border-radius: 11px;"
        )
        header_row.addWidget(self._count_label, 0)
        card_layout.addLayout(header_row)

        self._scroll = QScrollArea(self._card)
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self._scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setMinimumHeight(THUMBNAIL_SIZE.height() + 70)

        self._container = QWidget(self._scroll)
        self._row = QHBoxLayout(self._container)
        self._row.setContentsMargins(0, 0, 0, 0)
        self._row.setSpacing(8)
        self._row.addStretch(1)
        self._scroll.setWidget(self._container)
        card_layout.addWidget(self._scroll)

        root.addWidget(self._card)
        self.setVisible(False)

    def set_output_modes(self, modes: Iterable[str] | None) -> None:
        normalized = normalize_output_modes(tuple(modes or ()), default=())
        outputs = [
            {"mode": mode, "label": label, "preview_qimg": None}
            for mode, label in zip(normalized, output_mode_labels(normalized, default=()))
        ]
        self.set_preview_outputs(outputs)

    def set_preview_outputs(
        self,
        outputs: Iterable[dict[str, Any]] | None,
        *,
        title: str = "",
    ) -> None:
        self._outputs = [dict(item or {}) for item in list(outputs or [])]
        self._title_label.setText(str(title or self.tr("Выходы preview")))
        self._rebuild()

    def _rebuild(self) -> None:
        while self._row.count() > 1:
            item = self._row.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

        outputs = list(self._outputs or [])
        removable = len(outputs) > 1
        self._count_label.setText(str(len(outputs)))
        self._count_label.setVisible(bool(outputs))

        for output_data in outputs:
            tile = _PreviewOutputTile(output_data, removable, self._container)
            tile.remove_requested.connect(self.remove_mode_requested)
            self._row.insertWidget(self._row.count() - 1, tile)

        self.setVisible(bool(outputs))
