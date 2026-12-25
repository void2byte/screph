"""Non-blocking decision dialog for a run-owned model budget stop."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QEvent, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..model_budget import ModelLimits
from .model_panel import ModelLimitsEditor


class ModelLimitDialog(QDialog):
    """Collect an explicit stop-or-continue decision from the test operator.

    The runner owns whether the edited limits are sufficient for its current
    consumption.  This widget only validates the limits' value contract and
    never treats closing the dialog as consent to continue.
    """

    decision_made = Signal(object)

    def __init__(self, review: dict[str, Any], limits: ModelLimits, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("modelLimitExceededDialog")
        self.setModal(False)
        self._stop_sent = False
        self._review = dict(review)

        layout = QVBoxLayout(self)
        self.message = QLabel(self)
        self.message.setWordWrap(True)
        layout.addWidget(self.message)

        self.review_group = QGroupBox(self)
        review_form = QFormLayout(self.review_group)
        self.review_values: dict[str, QLabel] = {}
        for key in ("reason", "model", "observed", "reserved", "window"):
            value = QLabel(self.review_group)
            value.setObjectName(f"modelLimitReview_{key}")
            value.setWordWrap(True)
            self.review_values[key] = value
            review_form.addRow(QLabel(self.review_group), value)
        layout.addWidget(self.review_group)

        self.limits_editor = ModelLimitsEditor(self)
        self.limits_editor.setObjectName("modelLimitDialogEditor")
        self.limits_editor.load(limits)
        layout.addWidget(self.limits_editor)

        self.remove_ceilings = QCheckBox(self)
        self.remove_ceilings.setObjectName("modelLimitRemoveCeilings")
        layout.addWidget(self.remove_ceilings)
        self.limits_editor.disable_spending_limits.toggled.connect(self._permanent_limits_changed)
        self._permanent_limits_changed(self.limits_editor.disable_spending_limits.isChecked())

        self.validation_error = QLabel(self)
        self.validation_error.setObjectName("modelLimitValidationError")
        self.validation_error.setWordWrap(True)
        self.validation_error.setVisible(False)
        layout.addWidget(self.validation_error)

        self.buttons = QDialogButtonBox(self)
        self.stop_button = QPushButton(self.buttons)
        self.stop_button.setObjectName("modelLimitStopButton")
        self.stop_button.setDefault(True)
        self.continue_button = QPushButton(self.buttons)
        self.continue_button.setObjectName("modelLimitContinueButton")
        self.continue_button.setDefault(False)
        self.buttons.addButton(self.stop_button, QDialogButtonBox.ButtonRole.RejectRole)
        self.buttons.addButton(self.continue_button, QDialogButtonBox.ButtonRole.AcceptRole)
        self.stop_button.clicked.connect(self.reject)
        self.continue_button.clicked.connect(self._continue_run)
        layout.addWidget(self.buttons)

        self.retranslate_ui()
        self._set_review_values()

    def retranslate_ui(self) -> None:
        self.setWindowTitle(self.tr("Превышен лимит модели"))
        self.message.setText(self.tr(
            "Достигнут локальный лимит расхода.\n\n"
            "Лимиты заданы как защитный механизм, чтобы ошибка или зацикливание "
            "агента не привели к избыточному расходу токенов и непредвиденным затратам.\n\n"
            "Вы можете задать свои значения ниже, отключить ограничения до конца "
            "текущего запуска или полностью отключить локальные лимиты расхода. "
            "Измените настройки и нажмите «Продолжить» либо выберите «Остановить»."
        ))
        self.review_group.setTitle(self.tr("Причина остановки"))
        labels = {
            "reason": self.tr("Причина"),
            "model": self.tr("Модель"),
            "observed": self.tr("Наблюдено"),
            "reserved": self.tr("Зарезервировано"),
            "window": self.tr("Окно"),
        }
        form = self.review_group.layout()
        for key, label in labels.items():
            form.labelForField(self.review_values[key]).setText(label)
        self.remove_ceilings.setText(self.tr("Убрать потолок лимитов до конца запуска"))
        self.remove_ceilings.setToolTip(self.tr("Действует только до завершения текущего запуска."))
        if not self.validation_error.text():
            self.validation_error.setText(self.tr("Значения лимитов недопустимы."))
        self.stop_button.setText(self.tr("Остановить"))
        self.continue_button.setText(self.tr("Продолжить"))
        self.limits_editor.retranslate_ui()

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
            self._set_review_values()

    def reject(self) -> None:
        self._emit_stop()
        super().reject()

    def closeEvent(self, event) -> None:
        self._emit_stop()
        super().closeEvent(event)

    def _continue_run(self) -> None:
        try:
            limits = self.limits_editor.limits()
        except ValueError:
            self.validation_error.setVisible(True)
            return
        self.validation_error.setVisible(False)
        # The runner rechecks its current consumption after every request.  It
        # accepts this dialog only after it can resume, so an operator can edit
        # and submit another Continue decision after a rejected one.
        self.decision_made.emit({
            "continue": True,
            "limits": limits,
            "remove_ceilings": self.remove_ceilings.isChecked(),
        })

    def show_error(self, message: str) -> None:
        """Keep the dialog open and expose a runner-side continuation error."""
        self.validation_error.setText(str(message))
        self.validation_error.setVisible(True)

    def _emit_stop(self) -> None:
        if not self._stop_sent:
            self._stop_sent = True
            self.decision_made.emit({"continue": False})

    def _set_review_values(self) -> None:
        for key, label in self.review_values.items():
            label.setText(self._review_text(key))
        raw_reason = self._review.get("reason")
        self.review_values["reason"].setToolTip(str(raw_reason) if raw_reason else "")

    def _permanent_limits_changed(self, disabled: bool) -> None:
        self.remove_ceilings.setEnabled(not disabled)
        if disabled:
            self.remove_ceilings.setChecked(False)

    def _review_text(self, key: str) -> str:
        rolling = self._review.get("rolling")
        rolling = rolling if isinstance(rolling, dict) else {}
        daily = self._review.get("daily") or {}
        if key == "reason":
            if not self._review.get("pending_reservation"):
                observed_reason = {
                    "daily_tokens": self.tr("Достигнут суточный предел фактических токенов."),
                    "total_tokens": self.tr("Расход превысил общий предел токенов."),
                    "window_tokens": self.tr("Расход превысил предел скользящего окна."),
                }.get(self._review.get("kind"))
                if observed_reason:
                    return observed_reason
            return {
                "daily_tokens": self.tr("Достигнут суточный предел фактических токенов."),
                "requests": self.tr("Достигнут предел числа запросов."),
                "total_tokens": self.tr("Требуемый резерв превышает общий предел токенов."),
                "output_tokens": self.tr("Ответ превысил предел токенов."),
                "window_tokens": self.tr("Требуемый резерв превышает предел скользящего окна."),
            }.get(self._review.get("kind"), self.tr("Превышен локальный лимит расхода."))
        if key == "model":
            return str(self._review.get("model") or "—")
        if key == "observed":
            if self._review.get("kind") == "daily_tokens":
                return self.tr("{tokens} токенов").format(tokens=daily.get("tokens", 0))
            tokens = rolling.get("observed_tokens", self._review.get("observed_tokens", rolling.get("tokens")))
            return self.tr("{tokens} токенов").format(tokens=tokens) if tokens is not None else "—"
        if key == "reserved":
            reserved = rolling.get("reserved_tokens", self._review.get("reserved_tokens"))
            required = self._review.get("pending_reservation", self._review.get("required_tokens"))
            if reserved is None:
                return self.tr("Для нового запроса: {tokens} токенов").format(tokens=required) if required is not None else "—"
            text = self.tr("{tokens} токенов").format(tokens=reserved)
            if required:
                text += " " + self.tr("Ещё требуется: {tokens} токенов.").format(tokens=required)
            return text
        if key == "window":
            if self._review.get("kind") == "daily_tokens":
                return self.tr("{tokens} из {limit} токенов за {date}.").format(
                    tokens=daily.get("tokens", 0), limit=daily.get("limit_tokens", 0),
                    date=daily.get("date", ""))
            if not rolling:
                return "—"
            if rolling.get("ceilings_removed", False):
                return self.tr("Потолок снят до конца запуска.")
            limit = rolling.get("limit_tokens", 0)
            return self.tr("{tokens} из {limit} токенов за {seconds} с.").format(
                tokens=rolling.get("tokens", 0),
                limit=limit or self.tr("без потолка"),
                seconds=rolling.get("seconds", 0),
            )
        return "—"
