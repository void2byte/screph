"""One line with open requests above the history: their messages may be far away or already cut off."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QSize, Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QMenu, QPushButton, QSizePolicy, QToolButton, QWidget

from ui_common.literal_text import literal_text

from .request_card import view_status_text
from .request_session import RequestView
from .styles import request_strip_style

_FIRST = ("ready", "needs_info")


class _ElidedButton(QPushButton):
    """Keeps one line at any width; the full text stays in the tooltip and for accessibility."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self._full_text = ""
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_full_text(self, text: str) -> None:
        self._full_text = text
        self.setToolTip(literal_text(text))
        self.setAccessibleName(text)
        self._elide()

    def minimumSizeHint(self) -> QSize:
        return QSize(self.fontMetrics().averageCharWidth() * 12, super().minimumSizeHint().height())

    def sizeHint(self) -> QSize:
        return QSize(self.fontMetrics().horizontalAdvance(self._full_text) + 16, super().sizeHint().height())

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._elide()

    def _elide(self) -> None:
        # A mnemonic mark must not eat an ampersand of the person's words.
        text = self.fontMetrics().elidedText(self._full_text, Qt.TextElideMode.ElideRight, self.width() - 16)
        self.setText(text.replace("&", "&&"))


class RequestStrip(QWidget):
    activated = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("supportRequestStrip")
        self.setStyleSheet(request_strip_style())
        self._views: list[RequestView] = []
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        self.first = _ElidedButton(self)
        self.first.setObjectName("supportRequestFirst")
        self.first.clicked.connect(lambda: self.activated.emit(self._views[0].key))
        row.addWidget(self.first, 1)
        self.more = QToolButton(self)
        self.more.setObjectName("supportRequestMore")
        self.more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.menu = QMenu(self.more)
        self.menu.setToolTipsVisible(True)
        self.more.setMenu(self.menu)
        row.addWidget(self.more)
        self.hide()

    def show_views(self, views: list[RequestView]) -> None:
        """What waits for the person goes first, then the newest request."""
        views = [view for view in views if view.is_open]
        views.sort(key=lambda view: (
            view.request is not None and view.request["status"] not in _FIRST, -view.number))
        if views != self._views:
            self._views = views
            self._render()

    def _render(self) -> None:
        self.setVisible(bool(self._views))
        if not self._views:
            return
        self.first.set_full_text(self._text(self._views[0]))
        self.menu.clear()
        for view in self._views[1:]:
            action = self.menu.addAction(self._text(view, 60).replace("&", "&&"))
            action.triggered.connect(lambda _checked=False, key=view.key: self.activated.emit(key))
        self.more.setVisible(len(self._views) > 1)
        self.more.setText(self.tr("Ещё {count}").format(count=len(self._views) - 1))
        self.more.setAccessibleName(self.tr("Другие открытые запросы: {count}").format(
            count=len(self._views) - 1))

    def _text(self, view: RequestView, limit: int = 0) -> str:
        title = view.title if not limit or len(view.title) <= limit else view.title[:limit - 1] + "…"
        text = view_status_text(view)
        if view.number:
            text = self.tr("№ {number}: {status}").format(number=view.number, status=text)
        return f"{text} · {title}" if title else text

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self._render()
