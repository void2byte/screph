"""Common transcript viewport with disclosure, copy, streaming and stable scroll."""
from __future__ import annotations

from typing import Callable, Sequence
from urllib.parse import unquote

from PySide6.QtCore import QEvent, QPoint, QTimer, QUrl, Qt, Signal
from PySide6.QtGui import (
    QCursor, QKeySequence, QShortcut, QTextCursor, QTextDocument, QTextDocumentFragment, QTextOption,
)
from PySide6.QtWidgets import QApplication, QSizePolicy, QStyle, QTextBrowser, QToolTip

from ui_common.icons import themed_icon
from .controls import ChatIconButton
from .places import TranscriptPlaces
from .rendering import COPY_ICON_URL, TranscriptMessage, render_message_html, safe_web_link
from .search import TranscriptSearchBar


class ChatTranscriptView(QTextBrowser):
    content_link_activated = Signal(QUrl)
    command_activated = Signal(str, str)  # message and name of its object or action

    def __init__(self, parent=None):
        super().__init__(parent)
        self._messages: list[TranscriptMessage] = []
        self._stream: TranscriptMessage | None = None
        self._expanded: set[str] = set()
        self._expanded_activity: set[str] = set()
        self._follow_latest = True
        self._rendering = False
        self._adjusting_scroll = False
        self._layout_pending = False
        self._allowed_link: Callable[[str], bool] = safe_web_link
        self._html_cache = {}
        self._rendered: tuple[TranscriptMessage, ...] = ()
        self._last_start: int | None = None
        self._copy_icon = themed_icon("copy", "muted")
        self._search_shortcuts = []
        self._render_timer = QTimer(self)
        self._render_timer.setSingleShot(True)
        self._render_timer.setInterval(40)
        self._render_timer.timeout.connect(self._render)
        self._scroll_timer = QTimer(self)
        self._scroll_timer.setSingleShot(True)
        self._scroll_timer.timeout.connect(self._settle_layout)
        self.setOpenLinks(False)
        self.setOpenExternalLinks(False)
        self.setReadOnly(True)
        self.setLineWrapMode(QTextBrowser.LineWrapMode.WidgetWidth)
        self.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setStyleSheet("QTextBrowser { border: none; padding: 8px; background: palette(base); }")
        self.document().setDocumentMargin(8)
        self.places = TranscriptPlaces(self)
        self.anchorClicked.connect(self._activate_link)
        self.highlighted.connect(self._link_highlighted)
        self.search_bar = TranscriptSearchBar(self)
        self.search_bar.installEventFilter(self)
        self.search_bar.close_requested.connect(self.close_search)
        self.search_bar.navigated.connect(self._pause_for_search)
        self.bind_search_shortcut(self)
        self.jump_to_latest = ChatIconButton("down", self.viewport())
        self.jump_to_latest.setObjectName("chatJumpToLatest")
        self.jump_to_latest.setStyleSheet(
            "QToolButton { background: palette(base); color: palette(text); "
            "border: 1px solid palette(mid); border-radius: 15px; padding: 4px; }"
            "QToolButton:hover { background: palette(alternate-base); }"
            "QToolButton:focus { border-color: palette(highlight); }"
        )
        self.jump_to_latest.clicked.connect(self.scroll_to_latest)
        self.verticalScrollBar().valueChanged.connect(self._scroll_changed)
        self.verticalScrollBar().rangeChanged.connect(self._scroll_range_changed)
        self.verticalScrollBar().actionTriggered.connect(self._user_scroll)
        self.verticalScrollBar().sliderPressed.connect(self._user_scroll)
        self.viewport().installEventFilter(self)
        self.verticalScrollBar().installEventFilter(self)
        self.retranslate_ui()
        self._update_jump()

    def retranslate_ui(self):
        self.setAccessibleName(self.tr("Диалог агента"))
        self.setPlaceholderText(self.tr("Начните с задачи или вопроса. Ответы и действия агента появятся здесь."))
        self.search_bar.retranslate_ui()
        self.jump_to_latest.set_label(self.tr("Перейти к последнему сообщению"))
        self.jump_to_latest.adjustSize()

    def bind_search_shortcut(self, widget):
        shortcut = QShortcut(QKeySequence.StandardKey.Find, widget)
        shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        shortcut.activated.connect(self.open_search)
        self._search_shortcuts.append(shortcut)

    def open_search(self):
        self.search_bar.show()
        self._position_search()
        self.search_bar.query.setFocus()
        self.search_bar.query.selectAll()
        self.search_bar.refresh()

    def close_search(self):
        self.search_bar.hide()
        self.search_bar.refresh()
        self._position_search()
        self.setFocus()

    def _pause_for_search(self):
        self._follow_latest = False

    def _position_search(self):
        height = 0 if self.search_bar.isHidden() else self.search_bar.sizeHint().height()
        if self.viewportMargins().top() != height:
            self.setViewportMargins(0, height, 0, 0)
        inset = self.frameWidth() + 8
        self.search_bar.setGeometry(inset, self.frameWidth(), max(0, self.width() - 2 * inset), height)
        self.updateGeometry()

    def minimumSizeHint(self):
        size = super().minimumSizeHint()
        if hasattr(self, "search_bar") and not self.search_bar.isHidden():
            width = self.search_bar.minimumSizeHint().width() + 2 * (self.frameWidth() + 8)
            size.setWidth(max(size.width(), width))
        return size

    def _link_highlighted(self, url):
        self.setToolTip(self.tr("Копировать сообщение") if url.toString().startswith("screph-chat:copy/") else "")

    def set_allowed_link(self, callback):
        self._allowed_link = callback
        self._html_cache.clear()
        self._render(rebuild=True)

    def set_messages(self, messages: Sequence[TranscriptMessage], *, streaming: bool = False):
        messages = list(messages)
        if self._messages == messages and not self._render_timer.isActive():
            return
        previous_ids = {message.id for message in self._messages}
        next_ids = {message.id for message in messages}
        if previous_ids and not previous_ids.intersection(next_ids):
            self.clear()
        self._messages = messages
        self._expanded.intersection_update(message.id for message in self._all_messages())
        self._expanded_activity.intersection_update(message.id for message in self._messages)
        if streaming:
            self._queue_render()
        else:
            self._render()

    def append_message(self, message: TranscriptMessage):
        self._messages.append(message)
        self._render()

    def update_message(self, message: TranscriptMessage):
        for index, current in enumerate(self._messages):
            if current.id == message.id:
                self._messages[index] = message
                self._render()
                return
        self.append_message(message)

    def set_streaming_text(self, text: str, label: str = ""):
        self._stream = TranscriptMessage("__stream__", "assistant", label or self.tr("Агент отвечает…"), text)
        self._queue_render()

    def _queue_render(self):
        # Coalesce token bursts instead of reparsing the entire Qt document per token.
        if not self._render_timer.isActive():
            self._render_timer.start()

    def clear_streaming(self):
        if self._stream is not None:
            self._stream = None
            self._render()

    def clear(self):
        self._render_timer.stop()
        self._scroll_timer.stop()
        self.places.close_all()
        self.places.set_messages(())
        self._messages.clear()
        self._stream = None
        self._expanded.clear()
        self._expanded_activity.clear()
        self._html_cache.clear()
        self._rendered = ()
        self._last_start = None
        self._rendering = True
        try:
            super().clear()
        finally:
            self._rendering = False
        self._follow_latest = True
        self._layout_pending = False
        self.search_bar.refresh()
        self._update_jump()

    def _message_html(self, message, icon_size):
        expanded = frozenset(self._expanded)
        activity = message.id in self._expanded_activity
        key = (message, self.palette().cacheKey(), icon_size, expanded, activity)
        cached = self._html_cache.get(message.id)
        if cached is None or cached[0] != key:
            cached = (key, render_message_html(
                message, self.palette(), expanded=message.id in expanded, allowed_link=self._allowed_link,
                activity_expanded=activity, expanded_ids=expanded, icon_size=icon_size))
            self._html_cache[message.id] = cached
        return cached[1]

    def _write_last(self, message, icon_size, *, append):
        document = self.document()
        tail = QTextDocument()
        if not append and self._last_start is None:
            # Locate the last message once after a full render, in Qt positions (including tables).
            tail.setHtml(self._html_cache[message.id][1])
            self._last_start = document.characterCount() - tail.characterCount()
        tail.setHtml(self._message_html(message, icon_size))
        cursor = QTextCursor(document)
        cursor.beginEditBlock()
        try:
            if append:
                cursor.movePosition(QTextCursor.MoveOperation.End)
                if not cursor.atBlockStart():
                    cursor.insertBlock()
                self._last_start = cursor.position()
            else:
                cursor.setPosition(self._last_start)
                cursor.movePosition(QTextCursor.MoveOperation.End, QTextCursor.MoveMode.KeepAnchor)
                cursor.removeSelectedText()
            # Fragment insertion inherits the destination paragraph's alignment and margins.
            cursor.setBlockFormat(tail.firstBlock().blockFormat())
            cursor.insertFragment(QTextDocumentFragment(tail))
        finally:
            cursor.endEditBlock()

    def _render(self, *, rebuild=False):
        self._render_timer.stop()
        scrollbar = self.verticalScrollBar()
        cursor = self.textCursor()
        selected_text = cursor.selectedText()
        position, anchor = cursor.position(), cursor.anchor()
        old_scroll = scrollbar.value()
        messages = tuple(self._messages)
        if self._stream is not None:
            messages += (self._stream,)
        icon_size = max(self.fontMetrics().height(), self.style().pixelMetric(QStyle.PixelMetric.PM_SmallIconSize))
        self._rendering = True
        self._layout_pending = True
        self.places.set_messages(messages)
        written = 0
        try:
            if not rebuild and self._rendered and messages[:-1] == self._rendered:
                self._write_last(messages[-1], icon_size, append=True)
                written = self._last_start
            elif (not rebuild and self._rendered and messages and messages[-1].id == self._rendered[-1].id
                  and messages[:-1] == self._rendered[:-1]):
                self._write_last(messages[-1], icon_size, append=False)
                written = self._last_start
            else:
                active_ids = {message.id for message in messages}
                self._html_cache = {key: value for key, value in self._html_cache.items() if key in active_ids}
                self.document().addResource(QTextDocument.ResourceType.ImageResource, QUrl(COPY_ICON_URL),
                                            self._copy_icon.pixmap(icon_size, icon_size).toImage())
                self.setHtml("".join(self._message_html(message, icon_size) for message in messages))
                self._last_start = None
            self._rendered = messages
            if position != anchor:
                end = max(0, self.document().characterCount() - 1)
                restored = QTextCursor(self.document())
                restored.setPosition(min(anchor, end))
                restored.setPosition(min(position, end), QTextCursor.MoveMode.KeepAnchor)
                if restored.selectedText() == selected_text:
                    self.setTextCursor(restored)
                elif self.textCursor().hasSelection():
                    self.moveCursor(QTextCursor.MoveOperation.Start)
            scrollbar.setValue(scrollbar.maximum() if self._follow_latest else old_scroll)
        finally:
            self._rendering = False
        self.places.text_written(written)
        # Qt can lay out wrapped text after setHtml/show/resize. Keep the user's
        # follow intent independently of the transient scrollbar range.
        self._scroll_timer.start(0)
        self.search_bar.refresh()
        self._update_jump()

    def _all_messages(self):
        for message in self._messages:
            yield message
            yield from message.activity

    def _activate_link(self, url: QUrl):
        value = url.toString()
        if value.startswith("screph-chat:"):
            command, _, identifier = value.removeprefix("screph-chat:").partition("/")
            if command == "do":
                identifier, _, name = identifier.partition("/")
            identifier = unquote(identifier)
            message = next((item for item in self._all_messages() if item.id == identifier), None)
            if message is None:
                message = self._stream if self._stream is not None and self._stream.id == identifier else None
            if message is None:
                return
            if command == "copy":
                QApplication.clipboard().setText(message.content)
                QToolTip.showText(QCursor.pos(), self.tr("Скопировано"), self)
            elif command == "do":
                name = unquote(name)  # The text on screen can be older than the message.
                if any(name == known for _label, known in (*message.objects, *message.actions)):
                    self.command_activated.emit(identifier, name)
            elif command == "toggle":
                if identifier in self._expanded:
                    self._expanded.remove(identifier)
                else:
                    self._expanded.add(identifier)
                self._render(rebuild=True)
            elif command == "activity" and message.activity:
                if identifier in self._expanded_activity:
                    self._expanded_activity.remove(identifier)
                else:
                    self._expanded_activity.add(identifier)
                self._render(rebuild=True)
        elif self._allowed_link(value):
            self.content_link_activated.emit(url)

    def scroll_to_latest(self):
        self._follow_latest = True
        self._follow_bottom()

    def _follow_bottom(self):
        if self._follow_latest and not self._rendering:
            self._adjusting_scroll = True
            try:
                self.verticalScrollBar().setValue(self.verticalScrollBar().maximum())
            finally:
                self._adjusting_scroll = False
        self._update_jump()

    def _scroll_changed(self, value):
        if not self._rendering and not self._adjusting_scroll and not self._layout_pending:
            self._follow_latest = value >= self.verticalScrollBar().maximum() - 2
        self.places.follow()
        self._update_jump()

    def _scroll_range_changed(self, *_args):
        self._layout_pending = True
        if self._follow_latest and not self._rendering:
            self._follow_bottom()
        self._scroll_timer.start(0)
        self._update_jump()

    def _settle_layout(self):
        self._layout_pending = False
        self._follow_bottom()

    def _user_scroll(self, *_args):
        # Explicit input wins even if a document-layout callback is queued.
        self._layout_pending = False
        self._scroll_timer.stop()

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.LayoutRequest and watched is getattr(self, "search_bar", None):
            self._position_search()
        if event.type() in (QEvent.Type.Wheel, QEvent.Type.MouseButtonPress, QEvent.Type.KeyPress):
            self._user_scroll()
        return super().eventFilter(watched, event)

    def keyPressEvent(self, event):
        self._user_scroll()
        super().keyPressEvent(event)

    def _update_jump(self, *_args):
        scrollbar = self.verticalScrollBar()
        self.jump_to_latest.setVisible(bool(self._messages or self._stream)
                                      and scrollbar.maximum() - scrollbar.value() > 12)
        self.jump_to_latest.move(max(0, self.viewport().width() - self.jump_to_latest.width() - 12),
                                 max(0, self.viewport().height() - self.jump_to_latest.height() - 12))

    def resizeEvent(self, event):
        # Another width moves every line: the one at the top is where the person reads.
        reading = (None if self._follow_latest or event.size().width() == event.oldSize().width()
                   else self.cursorForPosition(QPoint(0, 0)))
        self._rendering = True
        self._layout_pending = True
        try:
            super().resizeEvent(event)
            if reading is not None:
                self.verticalScrollBar().setValue(self.verticalScrollBar().value() + self.cursorRect(reading).top())
        finally:
            self._rendering = False
        self._position_search()
        self._follow_bottom()
        self._scroll_timer.start(0)

    def showEvent(self, event):
        super().showEvent(event)
        self.places.follow()

    def hideEvent(self, event):
        self.places.rest()
        super().hideEvent(event)

    def changeEvent(self, event):
        super().changeEvent(event)
        if not hasattr(self, "jump_to_latest"):
            return
        if event.type() == QEvent.Type.LanguageChange:
            self._html_cache.clear()
            self.retranslate_ui()
            self._render(rebuild=True)
        elif event.type() in (QEvent.Type.PaletteChange, QEvent.Type.FontChange):
            self._position_search()
            self._render(rebuild=True)
