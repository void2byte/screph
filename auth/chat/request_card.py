"""The card of one request under its message. It asks for actions and never switches code on."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QCoreApplication, QEvent, QSize, Qt, Signal
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QMenu, QPlainTextEdit, QPushButton, QSizePolicy, QToolButton, QVBoxLayout,
    QWidget,
)

from ui_common.compact_icons import set_compact_icon
from ui_common.palette import make_secondary

from .request_contract import MAX_NOTE, NOTE_REQUIRED
from .request_session import RequestView
from .styles import COLORS, card_button_style, request_card_style

CARD_WIDTH = 544
translate = QCoreApplication.translate


def kind_text(kind: str) -> str:
    return (translate("SupportRequestCard", "Ошибка") if kind == "error"
            else translate("SupportRequestCard", "Изменение"))


def status_text(request: dict[str, Any]) -> str:
    status, resolution = request["status"], request["resolution"]
    if status == "shipped" and request["released_version"]:
        return translate("SupportRequestCard", "Вошло в версию {version}").format(
            version=request["released_version"])
    if status == "closed" and resolution == "duplicate" and request["duplicate_of"]:
        return translate("SupportRequestCard", "Объединено с № {number}").format(number=request["duplicate_of"])
    known = {
        "received": translate("SupportRequestCard", "Получено"),
        "needs_info": translate("SupportRequestCard", "Нужен ваш ответ"),
        "proposed": translate("SupportRequestCard", "Рассматривается"),
        "accepted": translate("SupportRequestCard", "Взято в работу"),
        "in_progress": translate("SupportRequestCard", "Делается"),
        "review": translate("SupportRequestCard", "Проверяется"),
        "ready": translate("SupportRequestCard", "Готово, можно попробовать"),
        "confirmed": translate("SupportRequestCard", "Подошло"),
        "shipped": translate("SupportRequestCard", "Вошло в общую версию"),
        "closed": {
            "declined": translate("SupportRequestCard", "Не будем делать"),
            "already_exists": translate("SupportRequestCard", "Уже есть"),
            "duplicate": translate("SupportRequestCard", "Объединено с другим запросом"),
            "withdrawn": translate("SupportRequestCard", "Отозвано"),
            "no_answer": translate("SupportRequestCard", "Закрыто без ответа"),
        }.get(resolution, translate("SupportRequestCard", "Закрыто")),
    }
    # A newer site may know more states: its own word is better than a wrong one.
    return known.get(status, status)


def view_status_text(view: RequestView) -> str:
    if view.request is not None:
        return status_text(view.request)
    return (translate("SupportRequestCard", "Отправляем запрос…") if view.busy
            else translate("SupportRequestCard", "Запрос не отправлен"))


def error_text(code: str) -> str:
    refused = translate("SupportRequestCard", "Сервер не принял этот запрос.")
    return {
        "request_invalid": refused, "request_conflict": refused, "message_not_found": refused,
        "message_has_request": translate("SupportRequestCard", "По этому сообщению запрос уже создан."),
        "diagnostics_not_found": translate(
            "SupportRequestCard", "На сервере нет отчёта, названного в сообщении. Повторите, и запрос уйдёт без него."),
        "request_not_found": translate("SupportRequestCard", "На сервере такого запроса уже нет."),
        "too_many_actions": translate("SupportRequestCard", "По этому запросу слишком много действий."),
        "request_not_sent": translate(
            "SupportRequestCard", "Сообщение доставлено, а сам запрос ещё нет."),
        "request_not_saved": translate(
            "SupportRequestCard", "Не удалось сохранить запрос на этом компьютере."),
        "state_changed": translate(
            "SupportRequestCard", "Состояние запроса успело измениться. Проверьте его и повторите."),
        "transition_not_allowed": translate("SupportRequestCard", "Сейчас это действие недоступно."),
        "too_many_open_requests": translate(
            "SupportRequestCard", "Открытых запросов слишком много. Ответьте на готовое изменение "
            "или отзовите один из запросов и повторите."),
        "change_not_offered": translate("SupportRequestCard", "Это изменение больше не предлагается."),
        "request_helper_unavailable": translate(
            "SupportRequestCard", "Перезапустите программу, чтобы работать с запросами."),
        "network_error": translate("SupportRequestCard", "Нет связи с сервером. Повторите позже."),
        "timeout": translate("SupportRequestCard", "Сервер долго не отвечает. Повторите позже."),
    }.get(code, translate("SupportRequestCard", "Действие не выполнено. Повторите позже."))


class _CardText(QLabel):
    """Plain wrapped text. It asks for its natural width: QLabel's narrow guess makes the history too tall."""

    def __init__(self, name: str, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName(name)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setWordWrap(True)

    def sizeHint(self) -> QSize:
        width = min(CARD_WIDTH, self.fontMetrics().size(0, self.text()).width() + 2)
        return QSize(width, self.heightForWidth(width))


class _InlineForm(QWidget):
    """A question inside the card: text to send or a decision to confirm."""

    submitted = Signal(str, str)  # action, text
    closed = Signal()

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.action = ""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 0)
        layout.setSpacing(6)
        self.label = _CardText("supportRequestQuestion", self)
        layout.addWidget(self.label)
        self.edit = QPlainTextEdit(self)
        self.edit.setObjectName("supportRequestText")
        self.edit.setTabChangesFocus(True)
        self.edit.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.edit.setFixedHeight(self.edit.fontMetrics().lineSpacing() * 3 + 16)
        self.edit.textChanged.connect(self._update)
        self.edit.installEventFilter(self)
        layout.addWidget(self.edit)
        row = QHBoxLayout()
        self.confirm = QPushButton(self)
        self.confirm.setObjectName("supportRequestConfirm")
        self.confirm.setStyleSheet(card_button_style(primary=True))
        self.confirm.clicked.connect(self._submit)
        row.addWidget(self.confirm)
        self.cancel = QPushButton(self)
        self.cancel.setObjectName("supportRequestCancel")
        self.cancel.setStyleSheet(card_button_style())
        self.cancel.clicked.connect(self.close_question)
        row.addWidget(self.cancel)
        row.addStretch()
        layout.addLayout(row)
        self._busy = False
        self.hide()

    @property
    def needs_text(self) -> bool:
        return self.action in NOTE_REQUIRED

    def ask(self, action: str, question: str, confirm: str) -> None:
        self.action = action
        self._question = question
        self.confirm.setText(confirm)
        self.cancel.setText(self.tr("Отмена"))
        self.edit.setVisible(self.needs_text)
        self.edit.setAccessibleName(question)
        self.show()
        self._update()

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.edit.setReadOnly(busy)
        self.cancel.setEnabled(not busy)
        self._update()

    def close_question(self) -> None:
        self.action = ""
        self.hide()
        self.closed.emit()

    def _update(self) -> None:
        if not self.action:
            return
        text = self.edit.toPlainText()
        too_long = self.needs_text and len(text) > MAX_NOTE
        self.label.setText(self.tr("Текст слишком длинный: {count} из {limit} знаков.").format(
            count=len(text), limit=MAX_NOTE) if too_long else self._question)
        self.confirm.setEnabled(not self._busy and not too_long and (not self.needs_text or bool(text.strip())))

    def _submit(self) -> None:
        if self.confirm.isEnabled():
            self.submitted.emit(self.action, self.edit.toPlainText().strip() if self.needs_text else "")

    def eventFilter(self, watched, event) -> bool:
        if (watched is self.edit and event.type() == QEvent.Type.KeyPress
                and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
                and event.modifiers() & Qt.KeyboardModifier.ControlModifier):
            self._submit()
            return True
        return super().eventFilter(watched, event)


class SupportRequestCard(QWidget):
    action_requested = Signal(int, str, str)  # number, action, text
    review_requested = Signal(int)
    retry_requested = Signal(str)
    discard_requested = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.view: RequestView | None = None
        self._ai: dict[str, Any] | None = None
        self._submitted = False
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        row.addSpacing(40)
        row.addStretch(1)
        self.frame = QFrame(self)
        self.frame.setObjectName("supportRequestCard")
        self.frame.setStyleSheet(request_card_style())
        self.frame.setMaximumWidth(CARD_WIDTH)
        row.addWidget(self.frame, 1000)
        layout = QVBoxLayout(self.frame)
        layout.setContentsMargins(12, 8, 8, 8)
        layout.setSpacing(4)
        head = QHBoxLayout()
        self.status = _CardText("supportRequestStatus", self.frame)
        self.status.setStyleSheet("font-weight: bold;")
        head.addWidget(self.status, 1)
        self.menu_button = QToolButton(self.frame)
        self.menu_button.setObjectName("supportRequestMenu")
        self.menu_button.setAutoRaise(True)
        self.menu_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.menu_button.setStyleSheet("QToolButton::menu-indicator { image: none; }")
        self.menu = QMenu(self.menu_button)
        self.menu_button.setMenu(self.menu)
        self.withdraw_action = self.menu.addAction("")
        self.withdraw_action.setObjectName("supportRequestWithdraw")
        self.withdraw_action.triggered.connect(lambda: self._ask("withdraw"))
        self.consent_on_action = self.menu.addAction("")
        self.consent_on_action.setObjectName("supportRequestConsentOn")
        self.consent_on_action.triggered.connect(lambda: self._ask("consent_on"))
        self.consent_off_action = self.menu.addAction("")
        self.consent_off_action.setObjectName("supportRequestConsentOff")
        self.consent_off_action.triggered.connect(lambda: self._act("consent_off"))
        head.addWidget(self.menu_button, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(head)
        self.title = _CardText("supportRequestTitle", self.frame)
        make_secondary(self.title, "font-size: 11px;")
        layout.addWidget(self.title)
        self.note = _CardText("supportRequestNote", self.frame)
        self.note.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.note)
        self.hint = _CardText("supportRequestHint", self.frame)
        layout.addWidget(self.hint)

        self.buttons = QWidget(self.frame)
        buttons = QHBoxLayout(self.buttons)
        buttons.setContentsMargins(0, 4, 0, 0)
        self.review = self._button("supportRequestReview", primary=True)
        self.review.clicked.connect(lambda: self.review_requested.emit(self.view.number))
        self.answer = self._button("supportRequestAnswer", primary=True)
        self.answer.clicked.connect(lambda: self._ask("answer"))
        self.fits = self._button("supportRequestFits")
        self.fits.clicked.connect(lambda: self._act("fits"))
        self.not_it = self._button("supportRequestNotIt")
        self.not_it.clicked.connect(lambda: self._ask("not_it"))
        self.retry = self._button("supportRequestRetry", primary=True)
        self.retry.clicked.connect(lambda: self.retry_requested.emit(self.view.key))
        self.discard = self._button("supportRequestDiscard")
        self.discard.clicked.connect(lambda: self.discard_requested.emit(self.view.key))
        for button in self._all_buttons():
            buttons.addWidget(button)
        buttons.addStretch()
        layout.addWidget(self.buttons)
        self.form = _InlineForm(self.frame)
        self.form.submitted.connect(self._submit)
        self.form.closed.connect(self._form_closed)
        layout.addWidget(self.form)

    def _button(self, name: str, *, primary: bool = False) -> QPushButton:
        button = QPushButton(self.frame)
        button.setObjectName(name)
        button.setStyleSheet(card_button_style(primary=primary))
        return button

    def _all_buttons(self) -> tuple[QPushButton, ...]:
        return self.review, self.answer, self.fits, self.not_it, self.retry, self.discard

    # --- State ----------------------------------------------------------------------------------

    def show_view(self, view: RequestView, ai: dict[str, Any] | None) -> None:
        if (view, ai) == (self.view, self._ai):
            return
        if ai != self._ai and self.form.action == "consent_on":
            self.form.close_question()  # The person has read other terms.
        previous, self.view, self._ai = self.view, view, ai
        if self._submitted and previous.busy and not view.busy:
            self._submitted = False
            if not view.error:
                self.form.edit.clear()
                self.form.close_question()
        if self.form.action and self.form.action not in view.actions:
            self.form.close_question()  # The text stays in the field in case the state returns.
        self._render()

    def _render(self) -> None:
        view = self.view
        status = view_status_text(view)
        self.status.setText(status)
        name = (self.tr("{kind} № {number}").format(kind=kind_text(view.kind), number=view.number)
                if view.number else kind_text(view.kind))
        self.title.setText(f"{name} · {view.title}" if view.title else name)
        self.frame.setAccessibleName(f"{name}. {status}")
        note = view.request["note"] if view.request else ""
        self.note.setText(self.tr("Разработчик: {text}").format(text=note) if note else "")
        self.note.setVisible(bool(note))
        self._render_hint()
        waiting = view.request is not None and view.request["status"] in ("needs_info", "ready")
        if self.frame.property("attention") != waiting:
            self.frame.setProperty("attention", waiting)
            self.frame.style().polish(self.frame)

        self.review.setText(self.tr("Посмотреть изменение"))
        self.answer.setText(self.tr("Ответить"))
        self.fits.setText(self.tr("Подошло"))
        self.not_it.setText(self.tr("Не то…"))
        self.retry.setText(self.tr("Повторить"))
        self.discard.setText(self.tr("Убрать"))
        self.discard.setToolTip(self.tr("Убрать запрос, который сервер не принял. Сообщение останется."))
        self.withdraw_action.setText(self.tr("Отозвать запрос…"))
        self.consent_on_action.setText(self.tr("Разрешить обработку с помощью ИИ…"))
        self.consent_off_action.setText(self.tr("Запретить обработку с помощью ИИ"))
        set_compact_icon(self.menu_button, self.tr("Другие действия с запросом"), glyph="more")

        unsent = view.request is None
        possible = {
            self.review: not unsent and bool(view.request["change"]) and view.made_here
            and view.request["status"] in ("ready", "confirmed"),
            self.answer: "answer" in view.actions, self.fits: "fits" in view.actions,
            self.not_it: "not_it" in view.actions, self.retry: unsent and not view.busy,
            self.discard: view.removable and not view.busy,
        }
        for button, visible in possible.items():
            button.setVisible(visible)
            button.setEnabled(not view.busy)
        self.buttons.setVisible(any(possible.values()) and not self.form.action)
        menu = {self.withdraw_action: "withdraw", self.consent_on_action: "consent_on",
                self.consent_off_action: "consent_off"}
        for action, name in menu.items():
            action.setVisible(name in view.actions)
        self.menu_button.setVisible(any(name in view.actions for name in menu.values()))
        self.menu_button.setEnabled(not view.busy and not self.form.action)
        self.form.set_busy(view.busy)

    def _render_hint(self) -> None:
        view = self.view
        error = bool(view.error)
        if error:
            text = error_text(view.error)
        elif view.busy and view.request is not None:
            text = self.tr("Отправляем…")
        elif view.request is not None and view.request["change"] and not view.made_here:
            text = self.tr("Изменение подготовлено для другой копии программы. Откройте этот чат в ней. "
                           "Если вы перенесли или переименовали папку программы, отправьте запрос ещё раз.")
        else:
            text = ""
        self.hint.setText(text)
        self.hint.setStyleSheet(f"color: {COLORS['danger']};" if error else "")
        self.hint.setVisible(bool(text))

    def focus_action(self) -> None:
        """Put the keyboard on the first thing that the person can do with this request."""
        for button in (*self._all_buttons(), self.menu_button):
            if button.isVisibleTo(self) and button.isEnabled():
                button.setFocus()
                return

    # --- Actions --------------------------------------------------------------------------------

    def _ask(self, action: str) -> None:
        self._open_form(action)
        (self.form.edit if self.form.needs_text else self.form.confirm).setFocus()

    def _open_form(self, action: str) -> None:
        question, confirm = {
            "answer": (self.tr("Ваш ответ разработчику"), self.tr("Ответить")),
            "not_it": (self.tr("Что не так? Запрос вернётся в работу."), self.tr("Отправить")),
            "withdraw": (self.tr("Отозвать запрос? Работа над ним прекратится."), self.tr("Отозвать")),
            "consent_on": (consent_explanation(self._ai), self.tr("Разрешить")),
        }[action]
        self.form.ask(action, question, confirm)
        self._render()

    def _form_closed(self) -> None:
        if self.view is not None:
            self._render()

    def _submit(self, action: str, text: str) -> None:
        self._submitted = True
        self._act(action, text)

    def _act(self, action: str, text: str = "") -> None:
        self.action_requested.emit(self.view.number, action, text)

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange and self.view is not None:
            if self.form.action:
                self._open_form(self.form.action)
            else:
                self._render()


def consent_explanation(ai: dict[str, Any] | None) -> str:
    """What goes where. The same words stand beside the choice in the composer and in the card."""
    provider = ai["provider"] if ai else ""
    if ai and ai["country"]:
        provider = f"{provider} ({ai['country']})"
    return translate(
        "SupportRequestCard",
        "Текст просьбы и описания приложенных объектов получит {provider}. Решение принимает человек. "
        "Разрешение можно отозвать в карточке запроса.").format(provider=provider)
