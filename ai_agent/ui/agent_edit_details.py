"""How far an agent moves the edges of objects, in pixels of the frame. Read-only: nothing here edits the project."""

from __future__ import annotations

from collections.abc import Sequence
from typing import NamedTuple

from PySide6.QtCore import QCoreApplication, QSize, Qt, Signal, Slot
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QSizePolicy, QTreeWidget, QTreeWidgetItem, QWidget

from ai_agent.chat.frame_read import AgentRegion

translate = QCoreApplication.translate
_MAX_ROWS = 5


class RegionShift(NamedTuple):
    region_id: str
    name: str
    edges: tuple[float, float, float, float]  # left, top, right, bottom; right and down are positive
    before: tuple[float, float]  # width and height
    after: tuple[float, float]
    reshaped: bool  # the outline differs in a way that the edges do not tell


def _box(region: AgentRegion) -> tuple[float, float, float, float]:
    xs, ys = zip(*region.points)
    return min(xs), min(ys), max(xs), max(ys)


def region_shifts(before: Sequence[AgentRegion], after: Sequence[AgentRegion]) -> list[RegionShift]:
    old = {region.id: region for region in before}
    shifts = []
    for region in after:
        was = old.get(region.id)
        if was is None or not was.points or not region.points:
            continue
        a, b = _box(was), _box(region)
        edges = tuple(new - previous for previous, new in zip(a, b))
        reshaped = was.shape != region.shape or not any(edges) and was.points != region.points
        shifts.append(RegionShift(region.id, region.name, edges, (a[2] - a[0], a[3] - a[1]),
                                  (b[2] - b[0], b[3] - b[1]), reshaped))
    return shifts


def pixels(value: float, *, signed: bool = False) -> str:
    """A shift below the shown precision is not called zero."""
    if signed and value and abs(value) < 0.05:
        return "≈0"
    text = f"{abs(value):.1f}".removesuffix(".0")
    sign = ("−" if value < 0 else "+" if signed else "") if text != "0" else ""
    return sign + text


def _size_text(shift: RegionShift) -> str:
    before, after = ("×".join(pixels(side) for side in size) for size in (shift.before, shift.after))
    text = before if before == after else f"{before} → {after}"
    if not shift.reshaped:
        return text
    same = not any(shift.edges)
    return f"{text}, " + (translate("AgentEditDetails", "границы те же, форма изменена") if same
                          else translate("AgentEditDetails", "форма изменена"))


class AgentEditDetails(QTreeWidget):
    """One row for an object. The chosen row stands out on the frame above, not on the Canvas."""

    region_chosen = Signal(str)

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("agentEditDetails")
        self.setColumnCount(6)
        self.setRootIsDecorated(False)
        self.setUniformRowHeights(True)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        self.header().setStretchLastSection(True)
        self.header().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.itemSelectionChanged.connect(self._choose)
        self._shifts: list[RegionShift] = []
        self.hide()

    def set_shifts(self, shifts: list[RegionShift]) -> None:
        if shifts == self._shifts:  # a proposal was accepted as it was: the chosen row stays
            return
        self._shifts = shifts
        self.clear()
        self.setAccessibleName(translate("AgentEditDetails", "Сдвиг границ в пикселях кадра"))
        self.setHeaderLabels([
            translate("AgentEditDetails", "Объект"), translate("AgentEditDetails", "Левый"),
            translate("AgentEditDetails", "Верхний"), translate("AgentEditDetails", "Правый"),
            translate("AgentEditDetails", "Нижний"), translate("AgentEditDetails", "Размер, px")])
        for column in range(1, 5):
            self.headerItem().setToolTip(column, translate(
                "AgentEditDetails", "Сдвиг края в пикселях кадра: плюс вправо и вниз, минус влево и вверх"))
        for index, shift in enumerate(shifts):
            item = QTreeWidgetItem(self, [f"{index + 1} {shift.name}".rstrip(),
                                          *(pixels(edge, signed=True) for edge in shift.edges), _size_text(shift)])
            item.setData(0, Qt.ItemDataRole.UserRole, shift.region_id)
            item.setToolTip(0, shift.name)
            item.setToolTip(5, item.text(5))
            for column in range(1, 5):
                item.setTextAlignment(column, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.setVisible(bool(shifts))
        self.updateGeometry()

    def sizeHint(self) -> QSize:
        rows = min(max(self.topLevelItemCount(), 1), _MAX_ROWS)
        height = self.header().sizeHint().height() + rows * max(self.sizeHintForRow(0), 1) + 2 * self.frameWidth()
        if self.horizontalScrollBar().maximum():
            height += self.horizontalScrollBar().sizeHint().height()
        return QSize(super().sizeHint().width(), height)

    @Slot()
    def _choose(self) -> None:
        chosen = self.selectedItems()
        self.region_chosen.emit(chosen[0].data(0, Qt.ItemDataRole.UserRole) if chosen else "")


__all__ = ["AgentEditDetails", "RegionShift", "pixels", "region_shifts"]
