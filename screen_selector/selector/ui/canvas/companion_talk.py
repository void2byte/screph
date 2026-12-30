"""A short talk with an agent beside its character on the Canvas: one answer, one message. The rest is in the chat.

Only widgets: who the agent is, what is sent, dictation and speech belong to the owner of the character.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
import math

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QPoint, QRect, QRectF, QSize, Qt, Signal, Slot
from PySide6.QtGui import QKeySequence, QPainter, QPalette, QPen, QShortcut
from PySide6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QMenu, QPlainTextEdit, QPushButton, QSizePolicy, QTextBrowser,
    QToolButton, QVBoxLayout, QWidget)

from ui_common.agent_chat.composer import ChatComposerFrame, ChatSubmitButton
from ui_common.agent_chat.rendering import markdown_html
from ui_common.literal_text import literal_text
from ui_common.palette import make_secondary
from ui_common.voice_input import MessageDictation

translate = QCoreApplication.translate
_WIDTH, _GAP, _MARGIN = 330, 10, 8
_NAME_WIDTH = 190  # beside «Ответить в чате»
_FIELD_LINES, _ANSWER_LINES = 4, 9
_STATE_CHARS = 100  # a question can be long, and the answer below has all of it


@dataclass(frozen=True, slots=True)
class TalkFacts:
    """What the bubble says of the agent."""

    name: str = ""
    state: str = ""  # what it does and when it reads a message
    answer: str = ""
    at: str = ""
    note: str = ""  # what has become of the message
    refusal: str = ""  # why nothing can be written here
    asks: bool = False  # the message will be the answer to its question
    waits: bool = False  # for an answer or for a decision, which is made in the chat
    can_stop: bool = False
    nobody: bool = False  # there is no agent yet


@dataclass(frozen=True, slots=True)
class TalkChoices:
    input: str = "text"  # or voice
    speak: bool = False
    memories: bool = True
    voice_refusal: str = ""


def fill_talk_menu(menu: QMenu, choices: TalkChoices, changed: Callable[[TalkChoices], None]) -> None:
    ways = menu.addMenu(translate("CompanionTalk", "Как обращаться"))
    for value, text in (("text", translate("CompanionTalk", "Писать текстом")),
                        ("voice", translate("CompanionTalk", "Говорить голосом"))):
        action = ways.addAction(text)
        action.setObjectName(f"companionTalkInput_{value}")
        action.setCheckable(True)
        action.setChecked(choices.input == value)
        action.triggered.connect(lambda _checked=False, value=value: changed(replace(choices, input=value)))
        if value == "voice" and choices.voice_refusal:
            action.setEnabled(False)
            action.setToolTip(choices.voice_refusal)
            ways.setToolTipsVisible(True)
    for name, text in (("speak", translate("CompanionTalk", "Читать ответы вслух")),
                       ("memories", translate("CompanionTalk", "Показывать последний ответ"))):
        action = menu.addAction(text)
        action.setObjectName(f"companionTalk_{name}")
        action.setCheckable(True)
        action.setChecked(getattr(choices, name))
        action.toggled.connect(lambda checked, name=name: changed(replace(choices, **{name: checked})))


class _TalkField(QPlainTextEdit):
    submitted = Signal()

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("companionTalkField")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setStyleSheet("QPlainTextEdit { background: transparent; }")
        self.setTabChangesFocus(True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.document().documentLayout().documentSizeChanged.connect(lambda _size: self.updateGeometry())

    def sizeHint(self) -> QSize:
        lines = max(1, min(_FIELD_LINES, round(self.document().size().height())))
        frame = 2 * (self.frameWidth() + round(self.document().documentMargin()))
        return QSize(super().sizeHint().width(), lines * self.fontMetrics().lineSpacing() + frame + 2)

    def minimumSizeHint(self) -> QSize:
        return QSize(80, self.sizeHint().height())

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not (
                event.modifiers() & Qt.KeyboardModifier.ShiftModifier):
            event.accept()
            self.submitted.emit()
            return
        super().keyPressEvent(event)


class _Bubble(QWidget):
    def __init__(self, host: QWidget) -> None:
        super().__init__(host)
        self.setObjectName("companionTalk")
        self.setAttribute(Qt.WidgetAttribute.WA_NoMousePropagation)  # the Canvas is under it
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.PreventContextMenu)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(self.palette().color(QPalette.ColorRole.Mid), 1))
        painter.setBrush(self.palette().color(QPalette.ColorRole.Window))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 10, 10)
        painter.end()


class _Answer(QTextBrowser):
    """The last answer in full; a long one scrolls. The words can be copied, the links stay in the dialogue."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("companionTalkAnswer")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setOpenLinks(False)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setStyleSheet("QTextBrowser { background: transparent; }")
        self.document().setDocumentMargin(0)
        self._text = ""
        self.hide()

    def tell(self, text: str) -> None:
        if text != self._text:
            self._text = text
            self.setHtml(markdown_html(text, lambda _link: False))
        self.setVisible(bool(text))

    def fit(self, width: int) -> None:
        self.document().setTextWidth(width)
        full = math.ceil(self.document().size().height())
        most = _ANSWER_LINES * self.fontMetrics().lineSpacing()
        self.setFixedHeight(max(1, min(full, most)))
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn if full > most
                                        else Qt.ScrollBarPolicy.ScrollBarAlwaysOff)


class CompanionTalk(QObject):
    """The bubble with the last answer and a field. A draft belongs to its agent.

    ``recorder`` is the ``UIManager`` of the Selector; without it there is only text.
    """

    submitted = Signal(str)
    dialogue_requested = Signal()
    stop_requested = Signal()
    connection_requested = Signal()
    closed = Signal()

    def __init__(self, host: QWidget, parent: QObject, *, recorder=None) -> None:
        super().__init__(parent)
        self._host = host
        self._key = ""
        self._drafts: dict[str, str] = {}
        self._generation = 0  # words dictated before ``forget`` belong to nobody
        self._side = ""
        self._figure, self._avoid = QRect(), ()
        self._facts = TalkFacts()
        self._sending: set[str] = set()  # agents whose text is on its way
        self.bubble = _Bubble(host)
        self.bubble.hide()
        self._name = QLabel(self.bubble)
        self._name.setObjectName("companionTalkName")
        font = self._name.font()
        font.setBold(True)
        self._name.setFont(font)
        self._dialogue = QToolButton(self.bubble)
        self._dialogue.setObjectName("companionTalkDialogue")
        self._dialogue.setAutoRaise(True)
        self._dialogue.setStyleSheet(
            "QToolButton { border: none; padding: 2px; color: palette(link); }"
            "QToolButton:hover, QToolButton:focus { text-decoration: underline; }")
        self._state = QLabel(self.bubble)
        self._state.setObjectName("companionTalkState")
        self._answer = _Answer(self.bubble)
        self._at = QLabel(self.bubble)
        self._connect = QPushButton(self.bubble)
        self._connect.setObjectName("companionTalkConnect")
        self._composer = ChatComposerFrame(self.bubble)
        self._note = QLabel(self.bubble)
        self._note.setObjectName("companionTalkNote")
        self._selection = QLabel(self.bubble)
        self._selection.setObjectName("companionTalkSelection")
        self._selection.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self._selection.installEventFilter(self)
        self._selection.hide()
        self._problem = QLabel(self.bubble)
        self._problem.setObjectName("companionTalkProblem")
        for label in (self._name, self._state, self._at, self._note, self._selection, self._problem):
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        for label in (self._state, self._note, self._problem):
            label.setWordWrap(True)
        for label in (self._state, self._at, self._note, self._selection):
            make_secondary(label)
        self.field = _TalkField(self._composer)
        self._stop = QPushButton(self._composer)
        self._stop.setObjectName("companionTalkStop")
        self._send = ChatSubmitButton(self._composer)
        self._send.setObjectName("companionTalkSend")
        layout = QVBoxLayout(self.bubble)
        layout.setContentsMargins(12, 8, 10, 10)
        layout.setSpacing(6)
        head = QHBoxLayout()
        head.addWidget(self._name)
        head.addStretch(1)
        head.addWidget(self._dialogue)
        layout.addLayout(head)
        for widget in (self._state, self._answer, self._at, self._composer, self._note, self._problem):
            layout.addWidget(widget)
        layout.addWidget(self._connect, 0, Qt.AlignmentFlag.AlignLeft)
        inside = self._composer.content_layout
        inside.setContentsMargins(8, 6, 6, 6)
        inside.setSpacing(4)
        inside.addWidget(self._selection)
        inside.addWidget(self.field)
        row = QHBoxLayout()
        row.setSpacing(4)
        row.addStretch(1)
        self.dictation = MessageDictation(self.field, recorder, self.bubble) if recorder is not None else None
        if self.dictation is not None:  # it only writes into the field; the person sends
            row.addWidget(self.dictation.button)
            self.dictation.refused.connect(self._tell_problem)
            self.dictation.recording_changed.connect(self._offer)
        row.addWidget(self._stop)
        row.addWidget(self._send)
        inside.addLayout(row)
        self._send.bind_composer(self.field)
        self._send.send_requested.connect(self._submit)
        self._dialogue.clicked.connect(self.dialogue_requested)
        self._stop.clicked.connect(self.stop_requested)
        self._connect.clicked.connect(self.connection_requested)
        QShortcut(QKeySequence(Qt.Key.Key_Escape), self.bubble, self.close,
                  context=Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.bubble.installEventFilter(self)

    def is_open(self) -> bool:
        return not self.bubble.isHidden()

    def set_selection(self, names: Sequence[str]) -> None:
        """Only the current Canvas selection. No empty row or placeholder."""
        line = " · ".join(" ".join(name.split()) for name in names)
        self._selection.setAccessibleName(line)
        self._selection.setToolTip(literal_text(line))
        self._fit_selection()
        self._selection.setVisible(bool(line))

    def _fit_selection(self) -> None:
        label = self._selection
        label.setText(label.fontMetrics().elidedText(
            label.accessibleName(), Qt.TextElideMode.ElideRight, label.width()))

    def open(self, key: str, facts: TalkFacts = TalkFacts(), *, voice: bool = False) -> None:
        """After a click of the person. ``key`` names the agent; ``voice`` begins with a recording."""
        if key != self._key:
            self._keep_draft()
            if self.dictation is not None:  # the words still being recognized were said to the former agent
                self.dictation.leave(lambda text, former=self._key, generation=self._generation:
                                     self._add_to_draft(former, text, generation))
            self._key = key
            self.field.setPlainText(self._drafts.pop(key, ""))
            self.field.moveCursor(self.field.textCursor().MoveOperation.End)
        self._problem.clear()
        self.update(facts)
        if not self.is_open():
            self._side = ""
            QApplication.instance().installEventFilter(self)
        self.bubble.show()
        self.bubble.raise_()
        self.place(self._figure, self._avoid)
        if self.field.isEnabled() and self.field.isVisible():
            self.field.setFocus(Qt.FocusReason.MouseFocusReason)
            if voice and self.dictation is not None:
                self.dictation.start()

    def update(self, facts: TalkFacts = TalkFacts()) -> None:
        """News of the same agent: the text and the focus stay."""
        if self._facts.refusal and self._problem.text() == self._facts.refusal:
            self._problem.clear()  # the agent is back
        self._facts = facts
        self._name.setText(self._name.fontMetrics().elidedText(
            facts.name, Qt.TextElideMode.ElideRight, _NAME_WIDTH))
        self._name.setToolTip(literal_text(facts.name))
        state = " ".join(facts.state.split())
        self._state.setText(state if len(state) <= _STATE_CHARS else state[:_STATE_CHARS - 1].rstrip() + "…")
        self._state.setToolTip(literal_text(state))
        self._state.setVisible(bool(state))
        self._answer.tell(facts.answer)
        self._at.setText(facts.at)
        self._at.setVisible(bool(facts.answer and facts.at))
        self._note.setText(facts.note)
        self._stop.setVisible(facts.can_stop)
        self._connect.setVisible(facts.nobody)
        self._composer.setVisible(not facts.nobody)
        self._retranslate()
        self._offer()
        if self.is_open():
            self.place(self._figure, self._avoid)

    def sent(self, ok: bool, reason: str = "") -> None:
        """The answer to ``submitted`` of the agent in the bubble. A refused text stays in the field."""
        self._sending.discard(self._key)
        if ok:
            self.field.clear()
        self._offer()
        self._tell_problem("" if ok else reason)

    def forget_sent(self, key: str, text: str) -> None:
        """A late acceptance, whichever agent the bubble shows now. A text changed since then stays."""
        self._sending.discard(key)
        if key == self._key:
            if self.field.toPlainText().strip() == text:
                self.field.clear()
            self._offer()
        elif self._drafts.get(key, "").strip() == text:
            del self._drafts[key]

    def refuse_sent(self, key: str, reason: str) -> None:
        """A late refusal: the text may be sent again."""
        if key == self._key:
            self.sent(False, reason)
        else:
            self._sending.discard(key)

    def forget(self) -> None:
        """Another project or a revoked access: no text and no word still being recognized is kept."""
        if self.dictation is not None:
            self.dictation.leave(lambda _text: None)
        self._generation += 1
        self._drafts.clear()
        self._sending.clear()
        self._key = ""
        self.field.clear()  # its undo history, too
        self.set_selection(())
        self.update()
        self._tell_problem("")
        self.close()

    @Slot(str)
    def _tell_problem(self, reason: str) -> None:
        self._problem.setText(reason)
        self._problem.setVisible(bool(reason))
        if self.is_open():
            self.place(self._figure, self._avoid)

    @Slot()
    def close(self) -> None:
        if not self.is_open():
            return
        QApplication.instance().removeEventFilter(self)
        self.bubble.hide()
        self.closed.emit()

    def _keep_draft(self) -> None:
        if self._key and self.field.toPlainText().strip():
            self._drafts[self._key] = self.field.toPlainText()

    def _add_to_draft(self, key: str, text: str, generation: int) -> None:
        if generation != self._generation:
            return
        if key == self._key:  # the person has already come back
            self.field.appendPlainText(text)
        else:
            self._drafts[key] = "\n".join(filter(None, (self._drafts.get(key, ""), text)))

    def _retranslate(self) -> None:
        self.field.setPlaceholderText(translate("CompanionTalk", "Ответить агенту") if self._facts.asks
                                      else translate("CompanionTalk", "Написать агенту"))
        self.field.setAccessibleName(self.field.placeholderText())
        self.field.setToolTip("{} — Enter".format(translate("CompanionTalk", "Отправить")))
        self._dialogue.setText(translate("CompanionTalk", "Ответить в чате")
                               if self._facts.waits and not self._facts.asks
                               else translate("CompanionTalk", "Открыть чат"))
        self._stop.setText(translate("CompanionTalk", "Остановить"))
        self._connect.setText(translate("CompanionTalk", "Подключить агента…"))

    @Slot()
    def _offer(self) -> None:
        sending = self._key in self._sending
        self.field.setReadOnly(sending)
        refusal = self._facts.refusal
        self.field.setEnabled(not refusal)
        recording = self.dictation is not None and self.dictation.recording  # its words are still to come
        self._send.set_available(not (recording or sending or refusal))
        if self.dictation is not None:
            self.dictation.button.setEnabled(not sending and not refusal)
        if refusal:
            self._problem.setText(refusal)
        self._problem.setVisible(bool(self._problem.text()))
        self._note.setVisible(bool(self._note.text()))

    @Slot()
    def _submit(self) -> None:
        if self.is_open():
            self._sending.add(self._key)
            self._problem.clear()
            self._offer()
            self.submitted.emit(self.field.toPlainText().strip())

    # -- the place

    def place(self, figure: QRect, avoid: Sequence[QRect] = ()) -> None:
        """Beside the character, or beside what covers that place. The side changes only when there is no room on it."""
        self._figure, self._avoid = QRect(figure), tuple(avoid)
        if not self.is_open():
            return
        bounds = self._host.rect().adjusted(_MARGIN, _MARGIN, -_MARGIN, -_MARGIN)
        width = min(_WIDTH, bounds.width())
        margins = self.bubble.layout().contentsMargins()
        self._answer.fit(width - margins.left() - margins.right())
        self.bubble.layout().activate()
        height = min(max(self.bubble.layout().heightForWidth(width), self.bubble.minimumSizeHint().height()),
                     bounds.height())
        middle = figure.center().y() - height // 2
        spots = {"right": QPoint(figure.right() + _GAP, middle), "left": QPoint(figure.left() - _GAP - width, middle),
                 "below": QPoint(figure.center().x() - width // 2, figure.bottom() + _GAP),
                 "above": QPoint(figure.center().x() - width // 2, figure.top() - _GAP - height)}
        for index, item in enumerate(self._avoid):  # in a narrow pane the minimap takes the whole corner
            spots[f"left of {index}"] = QPoint(item.left() - _GAP - width, middle)
            spots[f"below {index}"] = QPoint(figure.center().x() - width // 2, item.bottom() + _GAP)
        best = None
        for side in sorted(spots, key=lambda side: side != self._side):  # sorting keeps the order of the others
            x = max(bounds.left(), min(spots[side].x(), bounds.right() + 1 - width))
            y = max(bounds.top(), min(spots[side].y(), bounds.bottom() + 1 - height))
            rect = QRect(x, y, width, height)
            covered = sum(part.width() * part.height() for part in (
                rect.intersected(item) for item in (figure, *self._avoid)) if not part.isEmpty())
            if best is None or covered < best[0]:
                best = covered, side, rect
        _, self._side, rect = best
        if self.bubble.geometry() != rect:
            self.bubble.setGeometry(rect)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self._selection and event.type() == QEvent.Type.Resize:
            self._fit_selection()
        elif watched is self.bubble:
            if event.type() == QEvent.Type.LayoutRequest:
                self.place(self._figure, self._avoid)
            elif event.type() == QEvent.Type.LanguageChange:
                self._retranslate()
        elif event.type() == QEvent.Type.MouseButtonPress and isinstance(watched, QWidget):
            # A click in this window but not in the bubble. Menus and dialogs are windows of their own.
            if watched.window() is self._host.window() and watched is not self.bubble \
                    and not self.bubble.isAncestorOf(watched):
                self.close()
        return False


__all__ = ["CompanionTalk", "TalkChoices", "TalkFacts", "fill_talk_menu"]
