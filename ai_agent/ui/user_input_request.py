"""Non-modal user response popup for an Agent question proposal."""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from ui_common.agent_dialogs import mark_human_only


logger = logging.getLogger(__name__)


class AgentUserInputRequest(QDialog):
    """Qt-owned presentation; never invents an answer or applies an action."""

    answers_submitted = Signal(str, object)
    request_cancelled = Signal(str)

    def __init__(
        self, parent: QWidget | None = None, *,
        play_sound: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("agent_user_input_request")
        mark_human_only(self)
        self.setWindowModality(Qt.WindowModality.NonModal)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
        self.resize(520, 360)
        self._play_sound = play_sound or QApplication.beep
        self._token = ""
        self._questions: tuple[dict[str, Any], ...] = ()
        self._controls: dict[str, tuple[QComboBox | None, QLineEdit]] = {}
        self._settled = True

        layout = QVBoxLayout(self)
        self.intro_label = QLabel(self)
        self.intro_label.setWordWrap(True)
        layout.addWidget(self.intro_label)
        self.scroll = QScrollArea(self)
        self.scroll.setObjectName("agent_user_input_scroll")
        self.scroll.setWidgetResizable(True)
        layout.addWidget(self.scroll, 1)
        self.questions_widget = QWidget(self.scroll)
        self.questions_layout = QVBoxLayout(self.questions_widget)
        self.questions_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.scroll.setWidget(self.questions_widget)
        self.error_label = QLabel(self)
        self.error_label.setObjectName("agent_user_input_error")
        self.error_label.setWordWrap(True)
        layout.addWidget(self.error_label)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.cancel_button = QPushButton(self)
        self.cancel_button.setObjectName("agent_user_input_cancel")
        self.submit_button = QPushButton(self)
        self.submit_button.setObjectName("agent_user_input_submit")
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.submit_button)
        layout.addLayout(buttons)
        self.cancel_button.clicked.connect(self.cancel_request)
        self.submit_button.clicked.connect(self.submit_answers)
        self.submit_button.setDefault(True)
        self.retranslate_ui()

    @property
    def preview_token(self) -> str:
        return self._token

    def present(self, preview_token: str, questions: Sequence[Mapping[str, Any]], *, sound: bool = True) -> None:
        token = str(preview_token or "").strip()
        if not token or not 1 <= len(questions) <= 3:
            raise ValueError("invalid_user_input_presentation")
        incoming = tuple(dict(item) for item in questions)
        if token == self._token and not self._settled:
            self.show()
            self.raise_()
            return
        if self._token and not self._settled:
            old = self._token
            self._settled = True
            self.request_cancelled.emit(old)
        self._token = token
        self._questions = incoming
        self._settled = False
        self.error_label.clear()
        self._rebuild_questions()
        self.show()
        self.raise_()
        self.activateWindow()
        if sound:
            try:
                self._play_sound()
            except Exception:
                logger.exception("agent.user_input.sound_failed")

    def _rebuild_questions(self) -> None:
        while self.questions_layout.count():
            item = self.questions_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self._controls.clear()
        for index, question in enumerate(self._questions):
            identity = str(question.get("id") or "")
            title = QLabel(f"{index + 1}. {str(question.get('question') or '')}", self.questions_widget)
            title.setObjectName(f"agent_user_input_question_{identity}")
            title.setWordWrap(True)
            self.questions_layout.addWidget(title)
            reason = str(question.get("reason") or "").strip()
            if reason:
                explanation = QLabel(reason, self.questions_widget)
                explanation.setWordWrap(True)
                self.questions_layout.addWidget(explanation)
            combo: QComboBox | None = None
            options = list(question.get("options") or [])
            if options:
                combo = QComboBox(self.questions_widget)
                combo.setObjectName(f"agent_user_input_choice_{identity}")
                combo.setAccessibleName(str(question.get("question") or ""))
                combo.addItem(self.tr("Выберите вариант"), "")
                for option in options:
                    combo.addItem(str(option["label"]), str(option["id"]))
                self.questions_layout.addWidget(combo)
            field = QLineEdit(self.questions_widget)
            field.setObjectName(f"agent_user_input_text_{identity}")
            field.setAccessibleName(str(question.get("question") or ""))
            field.setMaxLength(2000)
            field.setPlaceholderText(self.tr("Или напишите свой ответ") if options else self.tr("Ваш ответ"))
            self.questions_layout.addWidget(field)
            title.setBuddy(combo or field)
            self._controls[identity] = (combo, field)
        self.questions_layout.addStretch(1)

    def submit_answers(self) -> None:
        if self._settled or not self._token:
            return
        answers: dict[str, str] = {}
        for question in self._questions:
            identity = str(question["id"])
            combo, field = self._controls[identity]
            free_text = field.text().strip()
            selected = str(combo.currentData() or "") if combo is not None else ""
            answer = free_text or selected
            if not answer:
                self.error_label.setText(self.tr("Ответьте на каждый вопрос."))
                field.setFocus()
                return
            answers[identity] = answer
        token = self._token
        self._settled = True
        self.hide()
        self.answers_submitted.emit(token, answers)

    def cancel_request(self) -> None:
        if self._settled or not self._token:
            self.hide()
            return
        token = self._token
        self._settled = True
        self.hide()
        self.request_cancelled.emit(token)

    def accept(self) -> None:
        self.submit_answers()

    def reject(self) -> None:
        self.cancel_request()

    def closeEvent(self, event) -> None:
        if not self._settled and self._token:
            token = self._token
            self._settled = True
            self.request_cancelled.emit(token)
        super().closeEvent(event)

    def retranslate_ui(self) -> None:
        prior = {
            identity: (str(combo.currentData() or "") if combo is not None else "", field.text())
            for identity, (combo, field) in self._controls.items()
        }
        self.setWindowTitle(self.tr("Вопросы Агента"))
        self.intro_label.setText(self.tr("Агенту нужен ваш ответ, чтобы продолжить задачу."))
        self.cancel_button.setText(self.tr("Отмена"))
        self.submit_button.setText(self.tr("Ответить и продолжить"))
        if self._questions:
            self._rebuild_questions()
            for identity, (selected, text) in prior.items():
                controls = self._controls.get(identity)
                if controls is None:
                    continue
                combo, field = controls
                if combo is not None:
                    position = combo.findData(selected)
                    combo.setCurrentIndex(max(0, position))
                field.setText(text)

    def changeEvent(self, event) -> None:
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)
