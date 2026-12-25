"""Window-message controls with frozen targets, cancellation and queued results."""

import math
import time

from PySide6.QtCore import QEvent, Qt, QTimer, Signal, Slot
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from ..core.input_contract import COMMANDS, InputFailure, InputOutcome, InputStatus
from .input_worker import WindowInputController


class InteractionTab(QWidget):
    busy_changed = Signal(bool)

    def __init__(self, logger, window_manager):
        super().__init__()
        self.logger, self.window_manager = logger, window_manager
        self._pending = None
        self._busy = False
        self._last_outcome = None
        self._clear_text = None
        self.controller = WindowInputController(window_manager, self)
        self.controller.finished.connect(self._finished)
        self.timer = QTimer(self)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self._countdown)
        layout = QVBoxLayout(self)
        self.help_label = QLabel()
        self.help_label.setWordWrap(True)
        layout.addWidget(self.help_label)
        self.text_input = QTextEdit()
        self.text_input.setObjectName("windowInputText")
        layout.addWidget(self.text_input, 1)
        form = QFormLayout()
        self.delay_spin = QSpinBox()
        self.delay_spin.setRange(1, 10)
        self.delay_label = QLabel()
        form.addRow(self.delay_label, self.delay_spin)
        self.focus_checkbox = QCheckBox()
        form.addRow(self.focus_checkbox)
        self.clear_after_send = QCheckBox()
        form.addRow(self.clear_after_send)
        layout.addLayout(form)
        buttons = QHBoxLayout()
        self.send_button = QPushButton()
        self.send_button.setObjectName("windowSendText")
        self.clipboard_button = QPushButton()
        self.clipboard_button.setObjectName("windowSendClipboard")
        self.send_button.clicked.connect(self.on_send_text_clicked)
        self.clipboard_button.clicked.connect(self.on_send_clipboard_clicked)
        buttons.addWidget(self.send_button)
        buttons.addWidget(self.clipboard_button)
        layout.addLayout(buttons)
        command_row = QHBoxLayout()
        self.command_combo = QComboBox()
        self.command_combo.addItems(COMMANDS)
        self.send_command_button = QPushButton()
        self.send_command_button.clicked.connect(self.on_send_command_clicked)
        command_row.addWidget(self.command_combo, 1)
        command_row.addWidget(self.send_command_button)
        layout.addLayout(command_row)
        click_row = QHBoxLayout()
        self.coords_label = QLabel()
        click_row.addWidget(self.coords_label)
        self.x_coord, self.y_coord = QSpinBox(), QSpinBox()
        for axis, widget in (("X", self.x_coord), ("Y", self.y_coord)):
            widget.setRange(0, 32767)
            widget.setPrefix(axis + ": ")
            widget.setAccessibleName(axis)
            click_row.addWidget(widget)
        self.click_button = QPushButton()
        self.click_button.clicked.connect(self.on_click_button_clicked)
        click_row.addWidget(self.click_button)
        layout.addLayout(click_row)
        self.status_label = QLabel()
        self.status_label.setObjectName("windowInputStatus")
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)
        self.cancel_button = QPushButton()
        self.cancel_button.setObjectName("windowCancelInput")
        self.cancel_button.clicked.connect(self.cancel)
        layout.addWidget(self.cancel_button)
        self.apply_settings(window_manager.settings)
        self.retranslate_ui()
        self.update_window_info()

    @property
    def busy(self):
        return self._busy

    def apply_settings(self, settings):
        self.delay_spin.setValue(settings["default_delay"])
        self.clear_after_send.setChecked(settings["clear_after_send"])

    def _set_busy(self, busy):
        self._busy = busy
        self.set_controls_enabled(
            bool(self.window_manager.get_window_info()) and not busy
        )
        self.cancel_button.setEnabled(busy)
        self.busy_changed.emit(busy)

    def set_controls_enabled(self, enabled):
        for widget in (
            self.text_input,
            self.send_button,
            self.clipboard_button,
            self.command_combo,
            self.send_command_button,
            self.x_coord,
            self.y_coord,
            self.click_button,
            self.delay_spin,
            self.focus_checkbox,
            self.clear_after_send,
        ):
            widget.setEnabled(enabled)

    def update_window_info(self):
        if self.busy:
            self.cancel()
            return
        self._last_outcome = None
        self._set_busy(False)
        self._show_status()

    def _start(self, kind, value):
        if self.busy:
            return
        try:
            request = self.window_manager.prepare(
                kind, value, with_focus=self.focus_checkbox.isChecked()
            )
        except InputFailure as exc:
            self._last_outcome = InputOutcome(exc.status, error_code=exc.error_code)
            self._show_status()
            return
        self._clear_text = (
            value if kind == "text" and self.clear_after_send.isChecked() else None
        )
        self._pending = request
        self._last_outcome = None
        self._due = time.monotonic() + self.delay_spin.value()
        self._set_busy(True)
        self.timer.start()
        self._countdown()

    def on_send_text_clicked(self):
        # Preserve indentation and trailing whitespace, including whitespace-only input.
        self._start("text", self.text_input.toPlainText())

    def on_send_clipboard_clicked(self):
        self.text_input.setPlainText(QApplication.clipboard().text())
        self.on_send_text_clicked()

    def on_send_command_clicked(self):
        self._start("command", self.command_combo.currentText())

    def on_click_button_clicked(self):
        self._start("click", (self.x_coord.value(), self.y_coord.value()))

    def _countdown(self):
        if self._pending is None:
            return
        remaining = self._due - time.monotonic()
        if remaining > 0:
            self.status_label.setText(
                self.tr("Отправка через {seconds} сек...").format(
                    seconds=math.ceil(remaining)
                )
            )
            return
        self.timer.stop()
        request, self._pending = self._pending, None
        self.status_label.setText(self.tr("Отправка сообщений в выбранное окно…"))
        if not self.controller.start(request):
            self._finished(InputOutcome(InputStatus.BUSY))

    def cancel(self):
        if self._pending is not None:
            self.timer.stop()
            self._pending = None
            self._finished(InputOutcome(InputStatus.CANCELLED))
        elif self.busy:
            self.controller.cancel()
            self.status_label.setText(self.tr("Остановка ввода…"))

    @Slot(object)
    def _finished(self, outcome):
        if (
            outcome.dispatched
            and self._clear_text is not None
            and self.text_input.toPlainText() == self._clear_text
        ):
            self.text_input.clear()
        self._clear_text = None
        self._last_outcome = outcome
        self._set_busy(False)
        self._show_status()

    def _show_status(self):
        result = self._last_outcome
        if result is None:
            self.status_label.setText(
                self.tr("Готов к отправке в выбранное окно")
                if self.window_manager.get_window_info()
                else self.tr("Окно не выбрано")
            )
            return
        descriptions = {
            InputStatus.DISPATCHED: self.tr(
                "Сообщения переданы. Проверьте результат в целевом приложении."
            ),
            InputStatus.CANCELLED: self.tr(
                "Ввод отменён. Уже переданные сообщения не отменяются."
            ),
            InputStatus.TIMED_OUT: self.tr(
                "Время ожидания истекло. Проверьте частичный результат перед повтором."
            ),
            InputStatus.TARGET_CHANGED: self.tr(
                "Целевое окно изменилось или закрыто. Выберите его заново."
            ),
            InputStatus.FOCUS_LOST: self.tr(
                "Целевое окно не активно. Ввод остановлен."
            ),
            InputStatus.UNSUPPORTED: self.tr(
                "Операция не поддерживается: проверьте текст, команду и координаты."
            ),
            InputStatus.FAILED: self.tr(
                "Не удалось завершить отправку. Проверьте частичный результат перед повтором."
            ),
            InputStatus.BUSY: self.tr("Другая операция ввода ещё выполняется."),
        }
        status = descriptions[result.status]
        status += " " + self.tr(
            "Передано сообщений: {count}; попыток: {attempted}."
        ).format(count=result.delivered_messages, attempted=result.attempted_messages)
        if result.error_code:
            status += " " + self.tr("Код Windows: {code}.").format(
                code=result.error_code
            )
        if result.cleanup_failed:
            status += " " + self.tr("Отпускание кнопки или клавиши не подтверждено.")
        self.status_label.setText(status)

    def retranslate_ui(self):
        self.help_label.setText(
            self.tr(
                "Отправка оконных сообщений: выберите сам элемент ввода. "
                "Поддержка зависит от приложения. Для аппаратного ввода используйте настройки эмуляции."
            )
        )
        self.text_input.setPlaceholderText(
            self.tr("Введите текст для отправки в выбранное окно")
        )
        self.delay_label.setText(self.tr("Задержка перед отправкой (сек):"))
        self.focus_checkbox.setText(self.tr("Активировать окно перед отправкой"))
        self.clear_after_send.setText(
            self.tr("Очищать поле после передачи всех сообщений")
        )
        self.send_button.setText(self.tr("Отправить текст"))
        self.clipboard_button.setText(self.tr("Отправить из буфера обмена"))
        self.send_command_button.setText(self.tr("Отправить команду"))
        self.coords_label.setText(self.tr("Клик в клиентской области (пиксели):"))
        self.click_button.setText(self.tr("Отправить клик"))
        self.cancel_button.setText(self.tr("Отменить ввод"))
        if not self.busy:
            self._show_status()

    def changeEvent(self, event):
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)
