"""Scrollable support conversation: messages, received images and reading position."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from PySide6.QtCore import QCoreApplication, QEvent, QLocale, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QIcon, QImage, QPixmap, QTextDocument
from PySide6.QtWidgets import (
    QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea, QSizePolicy,
    QToolButton, QToolTip, QVBoxLayout, QWidget,
)

from feedback.text_references import message_html, reference_ids, supported_url
from ui_common.literal_text import literal_text
from ui_common.palette import make_secondary
from ui_common.scroll_area import install_scroll_area_content_guard

from .request_card import SupportRequestCard
from .request_session import RequestView
from .styles import bubble_style, new_messages_button_style, scroll_area_style

CONTEXT_SCHEMAS = ("feedback-context.v1", "feedback-context.v2", "feedback-context.v3")
MAX_TEXT_WIDTH = 520
MAX_IMAGE_SIZE = QSize(320, 200)
# Older images are fetched when the user asks for them.
AUTOMATIC_IMAGES = 6
NEAR_BOTTOM = 24


def message_time(value: object) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(value or "").strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment.astimezone() if moment.tzinfo is not None else moment


def message_images(message: dict[str, Any]) -> tuple[tuple[str, str], ...]:
    """Addresses and names of the images that came with one message."""
    images = []
    url = str(message.get("attachment_image_url") or "").strip()
    if url:
        images.append((url, str(message.get("attachment_original_name") or "image")))
    summary = message.get("context_summary")
    media = summary.get("media") if type(summary) is dict else None
    for item in media if type(media) is list else ():
        if type(item) is dict and type(item.get("url")) is str and item["url"]:
            own = item.get("capture_kind") == "user-image"
            images.append((item["url"], QCoreApplication.translate("SupportChatMessageBubble", "Изображение") if own
                           else QCoreApplication.translate("SupportChatMessageBubble", "Снимок области окна")))
    return tuple(images)


class _MessageText(QLabel):
    """Wrapped text that asks for its natural width instead of QLabel's narrow guess."""

    def __init__(self, html: str, parent=None):
        super().__init__(parent)
        self.setTextFormat(Qt.TextFormat.RichText)
        self.setWordWrap(True)
        self.setText(html)

    def sizeHint(self) -> QSize:
        document = QTextDocument()
        document.setDefaultFont(self.font())
        document.setDocumentMargin(0)
        document.setHtml(self.text())
        width = min(MAX_TEXT_WIDTH, int(document.idealWidth()) + 2)
        return QSize(width, self.heightForWidth(width))


class _ReceivedImage(QToolButton):
    """A thumbnail that opens the image, or a request to load it."""

    def __init__(self, url: str, name: str, loader, automatic: bool, parent=None):
        super().__init__(parent)
        self.url, self.name = url, name
        self._loader = loader
        self._state = "waiting"
        self.setObjectName("supportChatReceivedImage")
        self.setAutoRaise(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        if loader is not None:
            loader.loaded.connect(self._loaded)
            loader.failed.connect(self._failed)
        self._retranslate()
        if loader is not None and (automatic or loader.thumbnail(url) is not None):
            self.load()

    def load(self) -> None:
        self._state = "loading"
        self._retranslate()
        self._loader.request(self.url)

    @property
    def ready(self) -> bool:
        return self._state == "ready"

    def _loaded(self, url: str, image: QImage) -> None:
        if url != self.url:
            return
        self._state = "ready"
        size = image.size()
        if size.width() > MAX_IMAGE_SIZE.width() or size.height() > MAX_IMAGE_SIZE.height():
            size = size.scaled(MAX_IMAGE_SIZE, Qt.AspectRatioMode.KeepAspectRatio)
        self.setIcon(QIcon(QPixmap.fromImage(image)))
        self.setIconSize(size)
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        self._retranslate()
        self.updateGeometry()

    def _failed(self, url: str) -> None:
        if url == self.url:
            self._state = "failed"
            self._retranslate()

    def _retranslate(self) -> None:
        text = {
            "waiting": self.tr("Показать изображение: {name}"),
            "loading": self.tr("Загружаем изображение: {name}"),
            "failed": self.tr("Изображение не загрузилось: {name}. Повторить"),
            "ready": self.tr("Открыть изображение: {name}"),
        }[self._state].format(name=self.name)
        self.setText(text)
        self.setToolTip(literal_text(text))
        self.setAccessibleName(text)
        self.setEnabled(self._state != "loading" or self._loader is None)


class SupportChatMessageBubble(QWidget):
    image_activated = Signal(str)

    def __init__(self, message: dict[str, Any], parent: QWidget | None = None, *,
                 loader=None, automatic_images: bool = False):
        super().__init__(parent)
        role = str(message.get("author_role") or "")
        is_developer, is_user = role == "developer", role == "user"
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        if is_user:
            row.addSpacing(40)
            row.addStretch(1)
        frame = QFrame(self)
        frame.setObjectName("supportChatMessageBubble")
        frame.setStyleSheet(bubble_style(is_developer))
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(4)

        author = (QCoreApplication.translate("AccountMessages", "Разработчик") if is_developer
                  else QCoreApplication.translate("AccountMessages", "Вы") if is_user
                  else str(message.get("author_label") or ""))
        moment = message_time(message.get("created_at"))
        meta = QLabel(f"{author} · {moment:%H:%M}" if moment is not None else author, frame)
        meta.setObjectName("supportChatMessageMeta")
        meta.setTextFormat(Qt.TextFormat.PlainText)
        make_secondary(meta, "font-size: 11px;")
        if moment is not None:
            meta.setToolTip(QLocale().toString(moment, QLocale.FormatType.LongFormat))
        layout.addWidget(meta)

        body = str(message.get("body") or "").strip()
        if body:
            text = _MessageText(message_html(body), frame)
            text.setObjectName("supportChatMessageText")
            text.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
            text.setOpenExternalLinks(False)
            text.linkActivated.connect(self._open_link)
            # The label of a link may hide its address; show where it leads.
            text.linkHovered.connect(lambda url, label=text: QToolTip.showText(
                label.cursor().pos(), literal_text(url), label) if url else QToolTip.hideText())
            if reference_ids(body):
                text.setToolTip(self.tr("Выделены объекты интерфейса, приложенные к этому сообщению."))
            layout.addWidget(text)

        for url, name in message_images(message):
            image = _ReceivedImage(url, name, loader, automatic_images, frame)
            image.clicked.connect(lambda _checked=False, item=image: self._image_clicked(item))
            layout.addWidget(image, 0, Qt.AlignmentFlag.AlignLeft)

        summary = message.get("context_summary")
        if (type(summary) is dict and summary.get("schema") in CONTEXT_SCHEMAS
                and type(summary.get("observation_count")) is int
                and 1 <= summary["observation_count"] <= 16):
            label = QLabel(self.tr("Приложено объектов интерфейса: {count}").format(
                count=summary["observation_count"]), frame)
            label.setObjectName("supportContextSummary")
            label.setTextFormat(Qt.TextFormat.PlainText)
            make_secondary(label, "font-size: 11px;")
            layout.addWidget(label)
        row.addWidget(frame)
        if not is_user:
            row.addStretch(1)
            row.addSpacing(40)

    @staticmethod
    def _open_link(url: str) -> None:
        if url.startswith(("https://", "http://")) and supported_url(url):
            QDesktopServices.openUrl(QUrl(url))

    def _image_clicked(self, image: _ReceivedImage) -> None:
        if image.ready:
            self.image_activated.emit(image.url)
        else:
            image.load()


class MessageHistory(QWidget):
    """Keeps the reading position: only a reader at the bottom follows new messages."""

    image_activated = Signal(str)
    request_card_created = Signal(object)

    def __init__(self, loader=None, parent: QWidget | None = None):
        super().__init__(parent)
        self._loader = loader
        self._messages: list[dict[str, Any]] = []
        self._rows: list[QWidget] = []
        self._cards: dict[str, SupportRequestCard] = {}
        self._wanted = ""
        self._follow = True
        self._truncated = False
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        self.scroll_area = QScrollArea(self)
        self.scroll_area.setObjectName("supportChatHistory")
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setMinimumHeight(180)
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.scroll_area.setStyleSheet(scroll_area_style())
        self.container = QWidget()
        content = QVBoxLayout(self.container)
        content.setContentsMargins(0, 0, 6, 0)
        content.setSpacing(8)
        # Requests whose messages are no longer among the loaded ones.
        self.earlier = QWidget(self.container)
        self.earlier.setObjectName("supportEarlierRequests")
        self.earlier_layout = QVBoxLayout(self.earlier)
        self.earlier_layout.setContentsMargins(0, 0, 0, 0)
        self.earlier_layout.setSpacing(8)
        self.earlier_label = QLabel(self.earlier)
        self.earlier_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.earlier_label.setWordWrap(True)
        make_secondary(self.earlier_label, "font-size: 11px;")
        self.earlier_layout.addWidget(self.earlier_label)
        self.earlier.hide()
        content.addWidget(self.earlier)
        messages = QWidget(self.container)
        content.addWidget(messages, 1)
        self.messages_layout = QVBoxLayout(messages)
        self.messages_layout.setContentsMargins(0, 0, 0, 0)
        self.messages_layout.setSpacing(8)
        self.messages_layout.addStretch()
        self.scroll_area.setWidget(self.container)
        install_scroll_area_content_guard(self.scroll_area, self.container)
        grid.addWidget(self.scroll_area, 0, 0)
        self.empty_label = QLabel(self)
        self.empty_label.setObjectName("supportChatEmpty")
        self.empty_label.setTextFormat(Qt.TextFormat.PlainText)
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_label.setWordWrap(True)
        make_secondary(self.empty_label)
        self.empty_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        grid.addWidget(self.empty_label, 0, 0)
        self.new_messages_button = QPushButton(self)
        self.new_messages_button.setObjectName("supportChatNewMessages")
        self.new_messages_button.setStyleSheet(new_messages_button_style())
        self.new_messages_button.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Maximum)
        self.new_messages_button.clicked.connect(self.scroll_to_bottom)
        self.new_messages_button.hide()
        grid.addWidget(self.new_messages_button, 0, 0,
                       Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignBottom)
        bar = self.scroll_area.verticalScrollBar()
        bar.rangeChanged.connect(self._range_changed)
        bar.valueChanged.connect(self._moved)
        self.retranslate_ui()

    def set_empty_text(self, text: str) -> None:
        self.empty_label.setText(text)

    def set_messages(self, messages: list[dict[str, Any]], *, truncated: bool = False,
                     follow: bool = False) -> None:
        """Replace only the messages that differ from the shown ones."""
        messages = list(messages)
        same = 0
        if truncated == self._truncated:
            limit = min(len(messages), len(self._messages))
            while same < limit and messages[same] == self._messages[same]:
                same += 1
        appended = same == len(self._messages) and same < len(messages)
        self._remove_rows(same)
        self._truncated = truncated
        previous = message_time(messages[same - 1].get("created_at")) if same else None
        for index in range(same, len(messages)):
            message = messages[index]
            moment = message_time(message.get("created_at"))
            new_day = moment is not None and (previous is None or moment.date() != previous.date())
            row = self._row(message, moment.date() if new_day else None, notice=truncated and index == 0,
                            automatic=index >= len(messages) - AUTOMATIC_IMAGES)
            self.messages_layout.insertWidget(index, row)
            self._rows.append(row)
            previous = moment or previous
        self._messages = messages
        self._place_cards()
        self._show_empty_label()
        if follow or not messages:
            self._follow = True
            self.new_messages_button.hide()
        elif appended and not self._follow and messages[-1].get("author_role") == "developer":
            self.new_messages_button.show()
            self.new_messages_button.raise_()

    def clear(self) -> None:
        self.set_requests([], None)
        self.set_messages([])

    def _remove_rows(self, first: int) -> None:
        removed, self._rows = self._rows[first:], self._rows[:first]
        for card in self._cards.values():
            if card.parentWidget() in removed:
                # The card keeps the text that the person is typing in it.
                self.earlier_layout.addWidget(card)
        for row in removed:
            self.messages_layout.removeWidget(row)
            row.deleteLater()

    def set_requests(self, views: list[RequestView], ai: dict[str, Any] | None) -> None:
        """Show every request once, under the message that asked for it."""
        for key in self._cards.keys() - {view.key for view in views}:
            card = self._cards.pop(key)
            card.hide()
            card.deleteLater()
        for view in views:
            if view.key not in self._cards:
                self._cards[view.key] = card = SupportRequestCard(self.earlier)
                self.request_card_created.emit(card)
            self._cards[view.key].show_view(view, ai)
        self._place_cards()
        self._show_empty_label()
        if self._wanted in self._cards:
            QTimer.singleShot(0, self, lambda: self.show_request(self._wanted))  # The new card has a place by then.

    def _place_cards(self) -> None:
        rows = {message["id"]: row for message, row in zip(self._messages, self._rows)
                if type(message.get("id")) is int}
        for card in self._cards.values():
            row = rows.get(card.view.message_id, self.earlier)
            if card.parentWidget() is not row or row.layout().indexOf(card) < 0:
                row.layout().addWidget(card)
                card.show()
        self.earlier.setVisible(any(card.parentWidget() is self.earlier for card in self._cards.values()))

    def show_request(self, key: str) -> None:
        """Scroll to the card, now or as soon as the conversation with it is loaded."""
        card = self._cards.get(key)
        self._wanted = key if card is None else ""
        if card is not None:
            self._follow = False
            self.scroll_area.ensureWidgetVisible(card, 0, NEAR_BOTTOM)
            card.focus_action()

    def _show_empty_label(self) -> None:
        self.empty_label.setVisible(not self._messages and not self._cards)

    def _row(self, message, day: date | None, *, notice: bool, automatic: bool) -> QWidget:
        row = QWidget()
        layout = QVBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        if notice:
            label = QLabel(self.tr("Показаны последние сообщения. Более ранние хранятся на сервере."), row)
            label.setObjectName("supportChatTruncated")
            label.setWordWrap(True)
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            make_secondary(label, "font-size: 11px;")
            layout.addWidget(label)
        if day is not None:
            label = QLabel(self._day_text(day), row)
            label.setObjectName("supportChatDate")
            make_secondary(label, "font-size: 11px;")
            label.setContentsMargins(0, 4, 0, 4)
            layout.addWidget(label, 0, Qt.AlignmentFlag.AlignHCenter)
        bubble = SupportChatMessageBubble(message, loader=self._loader, automatic_images=automatic)
        bubble.image_activated.connect(self.image_activated)
        layout.addWidget(bubble)
        return row

    def _day_text(self, day: date) -> str:
        distance = (date.today() - day).days
        if distance == 0:
            return self.tr("Сегодня")
        if distance == 1:
            return self.tr("Вчера")
        return QLocale().toString(day, QLocale.FormatType.LongFormat)

    def _range_changed(self, _minimum: int, maximum: int) -> None:
        if self._follow:
            self.scroll_area.verticalScrollBar().setValue(maximum)

    def _moved(self, value: int) -> None:
        self._follow = value >= self.scroll_area.verticalScrollBar().maximum() - NEAR_BOTTOM
        if self._follow:
            self.new_messages_button.hide()

    def scroll_to_bottom(self) -> None:
        bar = self.scroll_area.verticalScrollBar()
        bar.setValue(bar.maximum())

    def retranslate_ui(self) -> None:
        self.scroll_area.setAccessibleName(self.tr("Переписка с разработчиком"))
        self.new_messages_button.setText(self.tr("Новое сообщение ↓"))
        self.earlier_label.setText(self.tr("Запросы из более ранних сообщений"))
        messages, truncated = self._messages, self._truncated
        self._remove_rows(0)
        self._messages = []
        self.set_messages(messages, truncated=truncated)

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
