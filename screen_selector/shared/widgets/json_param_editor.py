"""Bounded JSON parameter editing with an explicit valid-value commit boundary."""

from __future__ import annotations

from copy import deepcopy
import json
import math

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtWidgets import QLabel, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget


MAX_JSON_BYTES = 64 * 1024
MAX_JSON_DEPTH = 16
MAX_JSON_NODES = 4096


def _validate_json_value(value) -> None:
    pending, nodes = [(value, 0)], 0
    while pending:
        current, depth = pending.pop()
        nodes += 1
        if depth > MAX_JSON_DEPTH or nodes > MAX_JSON_NODES:
            raise ValueError("complexity")
        if type(current) is dict:
            if any(type(key) is not str for key in current):
                raise ValueError("invalid")
            pending.extend((item, depth + 1) for item in current.values())
        elif type(current) is list:
            pending.extend((item, depth + 1) for item in current)
        elif current is not None and type(current) not in {str, int, float, bool}:
            raise ValueError("invalid")
        elif type(current) is float and not math.isfinite(current):
            raise ValueError("invalid")


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("invalid")
        result[key] = value
    return result


def _reject_constant(_value):
    raise ValueError("invalid")


def _value_text(value) -> str:
    _validate_json_value(value)
    text = json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2)
    if len(text.encode("utf-8")) > MAX_JSON_BYTES:
        text = json.dumps(value, ensure_ascii=False, allow_nan=False)
        if len(text.encode("utf-8")) > MAX_JSON_BYTES:
            raise ValueError("JSON parameter exceeds its byte limit")
    return text


class _JsonTextEdit(QPlainTextEdit):
    editingFinished = Signal()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.editingFinished.emit()

    def keyPressEvent(self, event):
        if event.key() in {Qt.Key.Key_Return, Qt.Key.Key_Enter} and event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.editingFinished.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class JsonParamEditor(QWidget):
    """Keep invalid text as a draft while owners retain the last committed value."""

    valueCommitted = Signal(object)

    def __init__(self, value, parent=None):
        super().__init__(parent)
        initial = _value_text(value)
        self._value = deepcopy(value)
        self._error = ""
        self._valid = True
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(4)
        self.editor = _JsonTextEdit(self)
        self.editor.setObjectName("cv_json_parameter_input")
        self.editor.setTabChangesFocus(True)
        root.addWidget(self.editor)
        self.error_label = QLabel(self)
        self.error_label.setObjectName("cv_json_parameter_error")
        self.error_label.setWordWrap(True)
        self.error_label.setTextFormat(Qt.TextFormat.PlainText)
        root.addWidget(self.error_label)
        self.apply_button = QPushButton(self)
        self.apply_button.setObjectName("cv_json_parameter_apply")
        root.addWidget(self.apply_button, alignment=Qt.AlignmentFlag.AlignLeft)
        self.setFocusProxy(self.editor)
        self.editor.setPlainText(initial)
        self.editor.textChanged.connect(self._validate_draft)
        self.editor.editingFinished.connect(self.commit)
        self.apply_button.clicked.connect(self.commit)
        self.retranslate_ui()

    def value(self):
        return deepcopy(self._value)

    def text(self) -> str:
        return self.editor.toPlainText()

    def is_valid(self) -> bool:
        return self._valid

    def set_draft_text(self, text: str) -> None:
        self.editor.setPlainText(text)

    def set_value(self, value) -> None:
        """An explicit owner reset/update replaces the draft without user signals."""
        text = _value_text(value)
        self._value = deepcopy(value)
        self.editor.setPlainText(text)
        self._validate_draft()

    def _parse_draft(self):
        if self.editor.document().characterCount() - 1 > MAX_JSON_BYTES:
            raise ValueError("bytes")
        text = self.text()
        if len(text.encode("utf-8")) > MAX_JSON_BYTES:
            raise ValueError("bytes")
        try:
            value = json.loads(text, object_pairs_hook=_unique_object,
                               parse_constant=_reject_constant)
        except (json.JSONDecodeError, RecursionError):
            raise ValueError("invalid") from None
        _validate_json_value(value)
        return value

    def _validate_draft(self) -> None:
        try:
            self._parse_draft()
        except (ValueError, UnicodeError) as error:
            self._valid = False
            self._error = str(error) if str(error) in {"bytes", "complexity"} else "invalid"
        else:
            self._valid = True
            self._error = ""
        self._refresh_validation()

    def commit(self) -> None:
        self._validate_draft()
        if not self._valid:
            return
        value = self._parse_draft()
        if json.dumps(value, sort_keys=True, allow_nan=False) == json.dumps(self._value, sort_keys=True, allow_nan=False):
            return
        self._value = deepcopy(value)
        self.valueCommitted.emit(deepcopy(value))

    def _refresh_validation(self) -> None:
        messages = {"invalid": self.tr("Некорректный JSON."),
                    "bytes": self.tr("JSON превышает допустимый размер."),
                    "complexity": self.tr("JSON превышает допустимую вложенность или число значений.")}
        self.error_label.setText(messages.get(self._error, ""))
        self.error_label.setVisible(bool(self._error))
        self.apply_button.setEnabled(self._valid)

    def retranslate_ui(self) -> None:
        self.editor.setAccessibleName(self.accessibleName() or self.tr("Параметр JSON"))
        self.editor.setAccessibleDescription(self.tr("Введите JSON. Применение: Ctrl+Enter или выход из поля."))
        self.apply_button.setText(self.tr("Применить JSON"))
        self._refresh_validation()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange and hasattr(self, "editor"):
            self.retranslate_ui()
