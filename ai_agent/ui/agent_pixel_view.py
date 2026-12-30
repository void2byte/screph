"""What an agent changed in a mask or in the draft of an image: before, after and the difference on one scale.

The pictures come on request and only from this program. Nothing is kept once the person leaves them.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from PySide6.QtCore import QCoreApplication, QSize, Qt, Signal, Slot
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QButtonGroup, QHBoxLayout, QLabel, QSizePolicy, QToolButton, QVBoxLayout, QWidget

from .agent_spots import SpotImageView

if TYPE_CHECKING:
    from .agent_pixels import PixelComparison

translate = QCoreApplication.translate
BEFORE, AFTER, DIFFERENCE = "before", "after", "difference"
Receive = Callable[["PixelComparison | None", str], None]


def difference_picture(after: QImage, difference: QImage) -> QImage:
    """The changes over a pale copy of the result, so that their place is seen too."""
    picture = QImage(after.size(), QImage.Format.Format_RGB32)
    picture.fill(Qt.GlobalColor.black)
    painter = QPainter(picture)
    painter.setOpacity(0.4)
    painter.drawImage(0, 0, after)
    painter.setOpacity(1.0)
    painter.drawImage(0, 0, difference)
    painter.end()
    return picture


def pixel_text(image: QImage, x: int, y: int) -> str:
    if image.format() == QImage.Format.Format_Indexed8:
        return str(image.pixelIndex(x, y))
    color = image.pixelColor(x, y)
    text = f"{color.red()}, {color.green()}, {color.blue()}"
    return text if color.alpha() == 255 else f"{text}, α {color.alpha()}"


def change_text(data: PixelComparison) -> str:
    """``None`` is not zero: such a number was not counted."""
    parts = [text.format(count=count) for text, count in (
        (translate("AgentPixelView", "добавлено {count} px"), data.added),
        (translate("AgentPixelView", "убрано {count} px"), data.removed),
        (translate("AgentPixelView", "изменено {count} px"),
         (data.changed or 0) - (data.added or 0) - (data.removed or 0))) if count]
    if not parts and data.difference is not None and not any((data.added, data.removed, data.changed)):
        parts = [translate("AgentPixelView", "Пиксели не изменились")]
    text = ", ".join(parts)
    return text[:1].upper() + text[1:]


class AgentPixelView(QWidget):
    picture_changed = Signal()  # also whether its places have an address in the source

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("agentPixelView")
        self._cancel: Callable[[], None] | None = None
        self._request: object | None = None
        self._data: PixelComparison | None = None
        self.note = QLabel(self)
        self.note.setObjectName("agentPixelNote")
        self.note.setTextFormat(Qt.TextFormat.PlainText)
        self.note.setWordWrap(True)
        self.view = SpotImageView(self)
        self.view.setObjectName("agentPixelImage")
        self._group = QButtonGroup(self)
        self.buttons: dict[str, QToolButton] = {}
        row = QHBoxLayout()
        row.setSpacing(2)
        for key, name in ((BEFORE, "agentPixelBefore"), (AFTER, "agentPixelAfter"),
                          (DIFFERENCE, "agentPixelDifference")):
            button = self.buttons[key] = QToolButton(self)
            button.setObjectName(name)
            button.setCheckable(True)
            button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
            self._group.addButton(button)
            row.addWidget(button)
        self._group.buttonClicked.connect(self._show)
        row.addWidget(self.note, 1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(row)
        layout.addWidget(self.view, 1)
        self.levels = QLabel(self)  # always has its line, so the picture does not jump under the pointer
        self.levels.setObjectName("agentPixelLevels")
        self.levels.setTextFormat(Qt.TextFormat.PlainText)
        self.levels.setMinimumHeight(self.levels.fontMetrics().height())
        layout.addWidget(self.levels)
        self.view.pixel_hovered.connect(self._tell_levels)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._offer()

    def open(self, request: Callable[[Receive], None], cancel: Callable[[], None]) -> None:
        """``request`` may answer at once or later; an answer after ``close_pixels`` is not shown."""
        self.close_pixels()
        self.buttons[BEFORE].setText(translate("AgentPixelView", "Было"))
        self.buttons[AFTER].setText(translate("AgentPixelView", "Стало"))
        self.buttons[DIFFERENCE].setText(translate("AgentPixelView", "Разница"))
        self.view.set_image(None, empty_text=translate("AgentPixelView", "Загрузка изображения…"))
        token = self._request = object()
        self._cancel = cancel

        def receive(data: PixelComparison | None, reason: str) -> None:
            if token is self._request:
                self._request = self._cancel = None
                self._receive(data, reason)

        request(receive)

    def close_pixels(self, reason: str = "") -> None:
        """Forgets the pictures. ``reason`` stands in their place."""
        cancel, self._request, self._cancel = self._cancel, None, None
        if cancel is not None:
            cancel()
        self._receive(None, reason)

    def _receive(self, data: PixelComparison | None, reason: str) -> None:
        self._data = data
        self.levels.clear()
        self._offer()
        if data is None:
            self.note.clear()
            self.view.set_image(None, empty_text=reason)
            self.picture_changed.emit()
            return
        self.view.set_source_grid((1.0, 1.0), data.offset or (0, 0))
        self.view.set_image(None)  # another comparison starts from the whole picture
        self.buttons[DIFFERENCE if data.difference is not None else AFTER].setChecked(True)
        self._show()

    def address_refusal(self) -> str:
        """Why a place of this picture cannot be named in the source image."""
        if self._data is None:
            return translate("AgentPixelView", "Снимка для указания пока нет.")
        if self.buttons[BEFORE].isChecked():  # the agent can only change what there is now
            return translate("AgentPixelView", "Укажите место на снимке «Стало» или «Разница».")
        return "" if self._data.offset is not None else translate(
            "AgentPixelView", "Сетка изображения изменилась: место на этом снимке нельзя назвать в исходном кадре.")

    def _offer(self) -> None:
        data = self._data
        for key, button in self.buttons.items():
            button.setEnabled(data is not None and getattr(data, key) is not None)

    @Slot()
    def _show(self) -> None:
        data = self._data
        if data is None:
            return
        key = next(key for key, button in self.buttons.items() if button.isChecked())
        picture = getattr(data, key)
        if key == DIFFERENCE:
            picture = difference_picture(data.after, picture)
        self.view.set_image(picture, preserve_view=True)
        self.view.setAccessibleName(self.buttons[key].text())
        before = translate("AgentPixelView", "Было: {method}").format(
            method=data.before_method) if key == BEFORE and data.before_method else ""
        self.note.setText(" · ".join(filter(None, (before, change_text(data), data.reason))))
        self.picture_changed.emit()

    @Slot(object)
    def _tell_levels(self, hovered: tuple[int, ...] | None) -> None:
        """The exact values, not the colours that make a mask legible."""
        data = self._data
        if data is None or hovered is None:
            self.levels.clear()
            return
        x, y = hovered[:2]
        # Without a difference the grids do not match, even when the sizes do: only the shown picture counts.
        shown = data.before if self.buttons[BEFORE].isChecked() else data.after
        images = (shown,) if data.difference is None else (data.before, data.after)
        values = [pixel_text(image, x, y) for image in images]
        left, top = data.offset or (0, 0)
        place = f"x {x + left}, y {y + top}"
        if data.offset is None:
            place = translate("AgentPixelView", "{place} на снимке").format(place=place)
        self.levels.setText(f"{place} · " + " → ".join(values))

    def minimumSizeHint(self) -> QSize:
        return QSize(240, 180)


__all__ = ["AgentPixelView", "change_text", "difference_picture", "pixel_text"]
