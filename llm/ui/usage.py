"""Shared, provider-neutral presentation of LLM usage."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtWidgets import QDialog, QLabel, QPushButton, QVBoxLayout


def _value(payload: Mapping[str, Any], key: str) -> int | None:
    value = payload.get(key)
    if value in (None, ""):
        return None
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return None


@dataclass(frozen=True)
class UsageSnapshot:
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    cache_read_tokens: int | None = None
    cache_write_tokens: int | None = None
    cost_usd: float | None = None
    scope: str = "turn"
    source: str = ""
    usage_complete: bool = False

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any] | None) -> "UsageSnapshot":
        raw = dict(payload or {})
        cost = raw.get("cost_usd")
        try:
            cost_value = None if cost in (None, "") else float(cost)
        except (TypeError, ValueError):
            cost_value = None
        return cls(
            prompt_tokens=_value(raw, "prompt_tokens"),
            completion_tokens=_value(raw, "completion_tokens"),
            total_tokens=_value(raw, "total_tokens")
            if raw.get("total_tokens") not in (None, "")
            else _value(raw, "native_conversation_total_tokens"),
            cache_read_tokens=_value(raw, "cache_read_tokens"),
            cache_write_tokens=_value(raw, "cache_write_tokens"),
            cost_usd=cost_value,
            scope=str(raw.get("scope") or "turn"),
            source=str(raw.get("source") or ""),
            usage_complete=bool(raw.get("usage_complete", False)),
        )

    def counter_text(self, prefix: str = "") -> str:
        prefix = prefix or QCoreApplication.translate("LLMUsage", "Токены чата")
        value = "—" if self.total_tokens is None else f"{self.total_tokens:,}".replace(",", " ")
        return f"{prefix}: {value}"

    def lines(self) -> list[str]:
        def shown(value):
            return "—" if value is None else f"{value:,}".replace(",", " ")

        cost = "—" if self.cost_usd is None else f"${self.cost_usd:.6f}"
        total_line = QCoreApplication.translate("LLMUsage", "Всего токенов: {value}").format(value=shown(self.total_tokens))
        if not self.usage_complete and self.total_tokens is not None:
            total_line += " " + QCoreApplication.translate("LLMUsage", "(неполные данные)")
        scope = {"turn": QCoreApplication.translate("LLMUsage", "Текущий запрос"), "session": QCoreApplication.translate("LLMUsage", "Чат"),
                 "conversation": QCoreApplication.translate("LLMUsage", "Разговор Codex"),
                 "profile history": QCoreApplication.translate("LLMUsage", "История подключения")}.get(self.scope, self.scope or "—")
        return [
            QCoreApplication.translate("LLMUsage", "Область: {value}").format(value=scope),
            QCoreApplication.translate("LLMUsage", "Источник: {value}").format(value=self.source or "—"),
            QCoreApplication.translate("LLMUsage", "Входные токены: {value}").format(value=shown(self.prompt_tokens)),
            QCoreApplication.translate("LLMUsage", "Выходные токены: {value}").format(value=shown(self.completion_tokens)),
            total_line,
            QCoreApplication.translate("LLMUsage", "Кэш чтения: {value}").format(value=shown(self.cache_read_tokens)),
            QCoreApplication.translate("LLMUsage", "Кэш записи: {value}").format(value=shown(self.cache_write_tokens)),
            QCoreApplication.translate("LLMUsage", "Стоимость: {value}").format(value=cost),
            QCoreApplication.translate("LLMUsage", "Полные данные о расходе: {value}").format(value=QCoreApplication.translate("LLMUsage", "да") if self.usage_complete else QCoreApplication.translate("LLMUsage", "нет")),
        ]


class UsageDetailsDialog(QDialog):
    """Non-modal details shared by LLM settings and Agent workspace."""

    def __init__(self, snapshot: UsageSnapshot, *, title: str, parent=None) -> None:
        super().__init__(parent)
        self.snapshot = snapshot
        self.setModal(False)
        self.setWindowFlag(Qt.WindowType.Window, True)
        self.setWindowTitle(title)
        layout = QVBoxLayout(self)
        self.details_label = QLabel(self)
        self.details_label.setTextFormat(Qt.TextFormat.PlainText)
        self.details_label.setWordWrap(True)
        self.details_label.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(self.details_label, 0, Qt.AlignmentFlag.AlignTop)
        layout.addStretch(1)
        close = QPushButton(self.tr("Закрыть"), self)
        close.clicked.connect(self.close)
        layout.addWidget(close)
        self._close_button = close
        self._retranslate()

    def _retranslate(self) -> None:
        self.details_label.setText("\n".join(self.snapshot.lines()))
        self._close_button.setText(self.tr("Закрыть"))

    def changeEvent(self, event) -> None:
        if event.type() == QEvent.Type.LanguageChange:
            self._retranslate()
        super().changeEvent(event)


def format_usage_lines(snapshot: UsageSnapshot) -> list[str]:
    """Format the same token/cost fields for an existing settings text view."""
    return snapshot.lines()
