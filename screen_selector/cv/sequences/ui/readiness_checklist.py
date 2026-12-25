"""Visual readiness checklist replacing the single-line execution label."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from PySide6.QtCore import QCoreApplication, QT_TRANSLATE_NOOP, Qt, Signal
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)


class ReadinessLevel(Enum):
    """Severity of a single checklist item."""

    OK = "ok"
    WARNING = "warning"
    ERROR = "error"
    PENDING = "pending"


_LEVEL_ICONS = {
    ReadinessLevel.OK: "✅",
    ReadinessLevel.WARNING: "⚠️",
    ReadinessLevel.ERROR: "❌",
    ReadinessLevel.PENDING: "⏳",
}

_LEVEL_COLORS = {
    ReadinessLevel.OK: "#2e7d32",
    ReadinessLevel.WARNING: "#e65100",
    ReadinessLevel.ERROR: "#c62828",
    ReadinessLevel.PENDING: "#546e7a",
}

_ACTION_TOOLTIPS = {
    "select_method": QT_TRANSLATE_NOOP(
        "SequenceReadinessChecklist", "Перейти к выбору операции"
    ),
    "configure_method": QT_TRANSLATE_NOOP(
        "SequenceReadinessChecklist", "Открыть параметры операции"
    ),
    "select_range": QT_TRANSLATE_NOOP(
        "SequenceReadinessChecklist", "Перейти к настройке диапазона"
    ),
}


@dataclass(frozen=True, slots=True)
class ReadinessItem:
    """One line in the visual checklist."""

    level: ReadinessLevel
    text: str
    action_hint: str = ""


class _ReadinessRow(QWidget):
    """Clickable row inside the checklist."""

    clicked = Signal(str)

    def __init__(
        self,
        item: ReadinessItem,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._action_hint = item.action_hint
        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 2, 4, 2)
        layout.setSpacing(6)

        icon = QLabel(_LEVEL_ICONS.get(item.level, "❓"), self)
        icon.setFixedWidth(24)
        icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(icon)

        label = QLabel(item.text, self)
        label.setWordWrap(True)
        label.setStyleSheet(f"color: {_LEVEL_COLORS.get(item.level, '#000000')};")
        layout.addWidget(label, 1)

        if item.action_hint:
            self.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
            source = _ACTION_TOOLTIPS.get(
                item.action_hint,
                QT_TRANSLATE_NOOP(
                    "SequenceReadinessChecklist", "Перейти к настройке"
                ),
            )
            self.setToolTip(
                QCoreApplication.translate("SequenceReadinessChecklist", source)
            )

    def mousePressEvent(self, event) -> None:
        if self._action_hint:
            self.clicked.emit(self._action_hint)
        super().mousePressEvent(event)


class SequenceReadinessChecklist(QWidget):
    """Visual checklist for execution readiness conditions.

    Renders an itemised list of ✅/❌/⚠️/⏳ conditions. Each row can carry an optional
    *action_hint* string that is emitted via :pyattr:`item_clicked` when
    the user clicks the row.
    """

    item_clicked = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("sequence_readiness_checklist")
        self.setAccessibleName(self.tr("Чеклист готовности запуска обработки"))
        self._items: tuple[ReadinessItem, ...] = ()
        self._row_widgets: list[_ReadinessRow] = []

        self._root = QVBoxLayout(self)
        self._root.setContentsMargins(0, 0, 0, 0)
        self._root.setSpacing(0)

        self._title = QLabel(
            self.tr("④ Готовность к запуску"),
            self,
        )
        self._title.setObjectName("sequence_readiness_title")
        font = self._title.font()
        font.setBold(True)
        self._title.setFont(font)
        self._root.addWidget(self._title)

        self._rows_container = QWidget(self)
        self._rows_layout = QVBoxLayout(self._rows_container)
        self._rows_layout.setContentsMargins(0, 0, 0, 0)
        self._rows_layout.setSpacing(0)
        self._root.addWidget(self._rows_container)

        self.setSizePolicy(
            QSizePolicy.Policy.Preferred,
            QSizePolicy.Policy.Maximum,
        )

    @property
    def items(self) -> tuple[ReadinessItem, ...]:
        return self._items

    def retranslate_ui(self) -> None:
        self.setAccessibleName(self.tr("Чеклист готовности запуска обработки"))
        self._title.setText(self.tr("④ Готовность к запуску"))
        self._rebuild_rows()

    def set_items(self, items: tuple[ReadinessItem, ...]) -> None:
        """Replace the checklist contents."""
        self._items = tuple(items)
        self._rebuild_rows()

    def _rebuild_rows(self) -> None:
        for widget in self._row_widgets:
            self._rows_layout.removeWidget(widget)
            widget.deleteLater()
        self._row_widgets.clear()
        for item in self._items:
            row = _ReadinessRow(item, self._rows_container)
            row.clicked.connect(self.item_clicked.emit)
            self._rows_layout.addWidget(row)
            self._row_widgets.append(row)


__all__ = [
    "ReadinessItem",
    "ReadinessLevel",
    "SequenceReadinessChecklist",
]
