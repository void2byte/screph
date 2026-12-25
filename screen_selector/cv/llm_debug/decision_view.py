"""Reusable debug view for LLM CV decisions."""

from __future__ import annotations

import json
from typing import Any, Mapping

from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QTabWidget, QTextEdit, QVBoxLayout, QWidget
from screph_process.messages import translate


class LlmCvDecisionDebugView(QWidget):
    """Show the request, LLM response and runtime artifacts for one CV decision."""

    SECTION_KEYS = ("request", "response", "plan", "runtime_trace", "candidates")

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._editors: dict[str, QTextEdit] = {}
        self._empty_message = self.tr("Нет данных")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.tabs = QTabWidget(self)
        for key in self.SECTION_KEYS:
            editor = QTextEdit(self.tabs)
            editor.setReadOnly(True)
            editor.setLineWrapMode(QTextEdit.LineWrapMode.NoWrap)
            self._editors[key] = editor
            self.tabs.addTab(editor, key)
        layout.addWidget(self.tabs, 1)
        self.retranslate_ui()
        self.clear_debug()

    def retranslate_ui(self) -> None:
        labels = {
            "request": self.tr("Запрос"),
            "response": self.tr("Ответ VLM"),
            "plan": self.tr("План"),
            "runtime_trace": self.tr("Execution trace"),
            "candidates": self.tr("Кандидаты"),
        }
        for key in self.SECTION_KEYS:
            editor = self._editors.get(key)
            if editor is not None:
                editor.setPlaceholderText(self._empty_message)
            index = self.SECTION_KEYS.index(key)
            if 0 <= index < self.tabs.count():
                self.tabs.setTabText(index, labels[key])

    def clear_debug(self) -> None:
        for editor in self._editors.values():
            editor.setPlainText(self._empty_message)

    def set_empty_message(self, message: str) -> None:
        self._empty_message = str(message or self.tr("Нет данных"))
        self.clear_debug()

    def set_payload(self, payload: Mapping[str, Any] | None, *, append: bool = False) -> None:
        data = dict(payload or {})
        for key in self.SECTION_KEYS:
            editor = self._editors[key]
            rendered = _format_section(data.get(key), empty_message=self._empty_message)
            if append and editor.toPlainText().strip() not in {"", self._empty_message}:
                editor.setPlainText(f"{editor.toPlainText()}\n\n---\n\n{rendered}")
            else:
                editor.setPlainText(rendered)
            editor.moveCursor(QTextCursor.MoveOperation.Start)

    def section_text(self, key: str) -> str:
        editor = self._editors.get(str(key or ""))
        return editor.toPlainText() if editor is not None else ""


def _format_section(value: Any, *, empty_message: str) -> str:
    if value in (None, "", {}, []):
        return empty_message
    if isinstance(value, Mapping):
        parts: list[str] = []
        title = str(value.get("title") or "").strip()
        path = str(value.get("path") or "").strip()
        text = str(value.get("text") or "").strip()
        payload = value.get("payload", None)
        if title:
            parts.append(title)
        if path:
            parts.append(translate("CVMessages", "Файл: {path}").format(path=path))
        if text:
            parts.append(text)
        if payload not in (None, "", {}, []):
            parts.append(_json_text(payload))
        elif not parts:
            parts.append(_json_text(dict(value)))
        return "\n\n".join(parts).strip() or empty_message
    if isinstance(value, (list, tuple)):
        return _json_text(value)
    return str(value)


def _json_text(value: Any) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, indent=2, default=str)
    except Exception:
        return str(value)
