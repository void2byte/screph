"""Live widgets inside the transcript: their room is a part of the text, the widgets exist only on the screen."""

from __future__ import annotations

from collections import OrderedDict
from typing import Any, Hashable, Protocol
from urllib.parse import quote, unquote

from PySide6.QtCore import QObject, QPointF, QRect, QRectF, QSize, QSizeF, QTimer
from PySide6.QtGui import (
    QImage, QPainter, QPalette, QPixmap, QPyTextObject, QTextBlock, QTextCursor, QTextDocument, QTextFormat)
from PySide6.QtWidgets import QWidget

PLACE_URL = "screph-chat-place:"
LIVE_LIMIT = 4
KEPT_PICTURES = 16
_OBJECT = "\ufffc"
_SETTLED_MS = 70  # nothing is made while the text is moving


def place_url(message_id: str) -> str:
    return PLACE_URL + quote(message_id, safe="")


class PlaceWidget(Protocol):
    """A widget which the owner of a place makes."""

    in_use: bool  # the person works in it: it stays although the text has scrolled away

    def update_place(self, place: Hashable) -> None: ...

    def state(self) -> Any: ...

    def picture(self) -> QPixmap | None: ...

    def close_view(self) -> None: ...


class PlaceOwner(Protocol):
    def size(self, place: Hashable, width: int) -> QSize:
        """The room in a column of this width. It never depends on what is loaded."""

    def open(self, message_id: str, place: Hashable, parent: QWidget, state: Any,
             picture: QPixmap | None) -> PlaceWidget: ...


class _Images(QPyTextObject):
    """Draws the images of the document; a place takes its room from its owner whenever lines are laid out."""

    def __init__(self, places: TranscriptPlaces) -> None:
        super().__init__(places)
        self._places = places

    def intrinsicSize(self, document: QTextDocument, _position: int, image: QTextFormat) -> QSizeF:
        image = image.toImageFormat()
        if image.name().startswith(PLACE_URL):
            return QSizeF(self._places.size(_message_of(image.name())))
        return QSizeF(image.width(), image.height())

    def drawObject(self, painter: QPainter, rect: QRectF, document: QTextDocument, _position: int,
                   image: QTextFormat) -> None:
        name = image.toImageFormat().name()
        if name.startswith(PLACE_URL):
            self._places.draw(painter, rect, _message_of(name))
            return
        picture = document.resource(QTextDocument.ResourceType.ImageResource, name)
        if isinstance(picture, QImage) and not picture.isNull():
            painter.drawImage(rect, picture)


def _message_of(url: str) -> str:
    return unquote(url.removeprefix(PLACE_URL))


class TranscriptPlaces(QObject):
    """For one transcript. Without an owner it does nothing."""

    def __init__(self, view) -> None:
        super().__init__(view)
        self._view = view
        self._owner: PlaceOwner | None = None
        self._places: dict[str, Hashable] = {}
        self._marks: dict[str, QTextCursor] = {}  # follow the text while it is edited
        self._rects: dict[str, QRect] | None = None  # in the document; None after a new layout
        self._live: dict[str, Any] = {}
        self._states: dict[str, Any] = {}
        self._pictures: OrderedDict[str, QPixmap] = OrderedDict()
        self._opening = QTimer(self, singleShot=True, interval=_SETTLED_MS, timeout=self._open_next)
        self._images = _Images(self)
        layout = view.document().documentLayout()
        layout.registerHandler(QTextFormat.ObjectTypes.ImageObject.value, self._images)
        layout.documentSizeChanged.connect(self._laid_out)

    @property
    def live(self) -> dict[str, Any]:
        return dict(self._live)

    def set_owner(self, owner: PlaceOwner) -> None:
        self._owner = owner

    # -- the text

    def set_messages(self, messages) -> None:
        """Before the text is written: its lines ask for the sizes."""
        places = {message.id: message.place for message in messages if message.place is not None
                  } if self._owner is not None else {}
        for key in [key for key in self._live if key not in places]:
            self._close(key)
        for key in self._places.keys() - places.keys():
            self._states.pop(key, None)
            self._pictures.pop(key, None)
        for key, widget in self._live.items():
            if places[key] != self._places.get(key):
                widget.update_place(places[key])
        for key, place in places.items():
            if key not in self._live and place != self._places.get(key, place):
                self._pictures.pop(key, None)
                self._states.pop(key, None)
        self._places = places

    def text_written(self, start: int = 0) -> None:
        """``start``: what stands before it is the same text."""
        self._rects = None
        if not self._places:
            self._marks.clear()
            return
        self._marks = {key: mark for key, mark in self._marks.items()
                       if key in self._places and start and mark.position() < start}
        found = QTextCursor(self._view.document())
        found.setPosition(start)
        while not (found := self._view.document().find(_OBJECT, found)).isNull():
            image = found.charFormat().toImageFormat()
            if image.name().startswith(PLACE_URL):
                mark = QTextCursor(found)
                mark.setPosition(found.selectionStart())
                self._marks[_message_of(image.name())] = mark
        self.follow()

    def _laid_out(self, *_args) -> None:
        self._rects = None
        self.follow()

    def size(self, key: str) -> QSize:
        place = self._places.get(key)
        document = self._view.document()
        width = int(self._view.viewport().width() - 2 * document.documentMargin())
        return self._owner.size(place, max(1, width)) if place is not None and width > 0 else QSize(0, 0)

    def draw(self, painter: QPainter, rect: QRectF, key: str) -> None:
        if key in self._live:
            return
        picture = self._picture(key, rect.size().toSize())
        if picture is not None:
            painter.drawPixmap(rect, picture, QRectF(picture.rect()))
        elif key in self._places:
            painter.fillRect(rect, self._view.palette().color(QPalette.ColorRole.AlternateBase))

    def _picture(self, key: str, size: QSize) -> QPixmap | None:
        """The kept one, unless the column has another width now."""
        picture = self._pictures.get(key)
        if picture is not None and picture.deviceIndependentSize().toSize() != size:
            picture = self._pictures.pop(key) and None
        return picture

    # -- the widgets

    def follow(self) -> None:
        """The text has moved: the widgets stand on their room, new ones wait until it stops."""
        if not self._marks and not self._live:
            return
        rects = self._on_screen()
        for key, widget in self._live.items():
            if key in rects:
                widget.setGeometry(rects[key])
                widget.show()
            else:
                widget.hide()  # its message is folded
        wanted = self._wanted(rects)
        if any(key not in wanted for key in self._live) or any(key not in self._live for key in wanted):
            self._opening.start(_SETTLED_MS)

    def _on_screen(self) -> dict[str, QRect]:
        view = self._view
        if self._rects is None:
            self._rects = {key: rect for key, mark in self._marks.items() if (rect := self._room(mark.block()))}
        shift = -view.horizontalScrollBar().value(), -view.verticalScrollBar().value()
        return {key: rect.translated(*shift) for key, rect in self._rects.items()}

    def _room(self, block: QTextBlock) -> QRect | None:
        """A place stands alone on its line."""
        self._view.document().documentLayout().blockBoundingRect(block)  # lays the text out as far as here
        line = block.layout().lineForTextPosition(0)
        if not line.isValid():
            return None
        area = line.naturalTextRect().translated(block.layout().position())
        size = self.size(_message_of(block.begin().fragment().charFormat().toImageFormat().name()))
        return QRect(QPointF(area.left(), area.top()).toPoint(), size)

    def _wanted(self, rects: dict[str, QRect]) -> list[str]:
        """Those on the screen and just beside it, the nearest to its middle first."""
        view = self._view
        if self._owner is None or not view.isVisible():
            return []
        height = view.viewport().height()
        near = [(abs(rect.center().y() - height // 2), key) for key, rect in rects.items()
                if rect.bottom() > -height // 3 and rect.top() < height + height // 3]
        return [key for _distance, key in sorted(near)[:LIVE_LIMIT]]

    def _open_next(self) -> None:
        """One widget at a time: between two of them the window answers the person."""
        rects = self._on_screen()
        wanted = self._wanted(rects)
        for key in [key for key, widget in self._live.items() if key not in wanted and not widget.in_use]:
            self._close(key, keep=True)
        missing = [key for key in wanted if key not in self._live]
        if not missing or len(self._live) >= LIVE_LIMIT:
            return
        key = missing[0]
        widget = self._live[key] = self._owner.open(
            key, self._places[key], self._view.viewport(), self._states.get(key),
            self._picture(key, rects[key].size()))
        widget.setGeometry(rects[key])
        widget.show()
        self._view.jump_to_latest.raise_()
        if len(missing) > 1:
            self._opening.start(0)

    def _close(self, key: str, *, keep: bool = False) -> None:
        widget = self._live.pop(key)
        if keep:
            self._states[key] = widget.state()
            if (picture := widget.picture()) is not None:
                self._pictures[key] = picture
                self._pictures.move_to_end(key)
                while len(self._pictures) > KEPT_PICTURES:
                    self._pictures.popitem(last=False)
        widget.close_view()

    def rest(self) -> None:
        """The transcript is off the screen."""
        self._opening.stop()
        for key in [key for key, widget in self._live.items() if not widget.in_use]:
            self._close(key, keep=True)

    def close_all(self) -> None:
        self._opening.stop()
        for key in list(self._live):
            self._close(key)


__all__ = ["LIVE_LIMIT", "PlaceOwner", "PlaceWidget", "TranscriptPlaces", "place_url"]
