"""
Виджет поиска по настройкам.

Автономный QWidget. Не импортирует и не модифицирует компоненты проекта.
Общение с окном настроек — через сигнал ``navigate_to_page(int)``.
"""

from __future__ import annotations

import logging
from typing import Optional

from PySide6.QtCore import Qt, Signal, QTimer
from PySide6.QtGui import QFont, QColor
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QLabel,
)

from gui.search.index import SettingsSearchIndex, SearchResult

logger = logging.getLogger(__name__)


class SettingsSearchWidget(QWidget):
    """
    Виджет поиска: поле ввода + список результатов.

    Сигналы:
        navigate_to_page(int)  — при двойном клике или Enter → индекс страницы
    """

    navigate_to_page = Signal(int)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._index: Optional[SettingsSearchIndex] = None
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(200)
        self._debounce.timeout.connect(self._do_search)
        self._setup_ui()
        self._build_index()

    # ── UI ──────────────────────────────────────────────────────────────

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        # Поле ввода
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("🔍  Поиск настроек…")
        self.search_input.setClearButtonEnabled(True)
        self.search_input.textChanged.connect(self._on_text_changed)
        layout.addWidget(self.search_input)

        # Список результатов (скрыт по умолчанию)
        self.results_list = QListWidget()
        self.results_list.setAlternatingRowColors(True)
        self.results_list.itemDoubleClicked.connect(self._on_item_activated)
        self.results_list.itemActivated.connect(self._on_item_activated)
        self.results_list.hide()
        layout.addWidget(self.results_list)

        # Подсказка (скрыта по умолчанию)
        self._hint_label = QLabel()
        self._hint_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hint_font = QFont()
        hint_font.setPointSize(8)
        self._hint_label.setFont(hint_font)
        self._hint_label.setStyleSheet("color: #888;")
        self._hint_label.hide()
        layout.addWidget(self._hint_label)

    # ── Индекс ──────────────────────────────────────────────────────────

    def _build_index(self):
        """Строит поисковый индекс из встроенных данных."""
        try:
            self._index = SettingsSearchIndex()
            logger.info("Индекс поиска: %d записей", self._index.entry_count)
        except Exception as exc:
            logger.error("Ошибка создания индекса: %s", exc)
            self._show_hint(f"Ошибка загрузки: {exc}")

    # ── Поиск ───────────────────────────────────────────────────────────

    def _on_text_changed(self, text: str):
        self._debounce.start()

    def _do_search(self):
        query = self.search_input.text().strip()
        self.results_list.clear()

        if not query:
            self.results_list.hide()
            self._hint_label.hide()
            return

        if self._index is None:
            self._show_hint("Индекс не загружен")
            return

        results = self._index.search(query)

        if not results:
            self.results_list.hide()
            self._show_hint("Ничего не найдено")
            return

        self._hint_label.hide()
        self.results_list.show()

        for res in results:
            entry = res.entry
            display_text = entry.source_text
            if len(display_text) > 80:
                display_text = display_text[:77] + "…"

            item = QListWidgetItem()
            item.setText(f"[{entry.display_page}]  {display_text}")
            item.setData(Qt.ItemDataRole.UserRole, entry.page_index)

            # Подсказка при наведении
            tooltip_parts = [
                f"Страница: {entry.display_page}",
                f"Текст: {entry.source_text}",
            ]
            if entry.translation:
                tooltip_parts.append(f"EN: {entry.translation}")
            item.setToolTip("\n".join(tooltip_parts))

            # Цветовая кодировка по приоритету
            if res.score >= 80:
                item.setForeground(QColor("#4fc3f7"))  # Голубой
            elif res.score >= 40:
                item.setForeground(QColor("#b0bec5"))  # Серо-голубой

            self.results_list.addItem(item)

        self._hint_label.setText(f"Найдено: {len(results)}")
        self._hint_label.show()

    # ── Навигация ───────────────────────────────────────────────────────

    def _on_item_activated(self, item: QListWidgetItem):
        page_index = item.data(Qt.ItemDataRole.UserRole)
        if page_index is not None and page_index >= 0:
            self.navigate_to_page.emit(page_index)

    # ── Утилиты ─────────────────────────────────────────────────────────

    def _show_hint(self, text: str):
        self._hint_label.setText(text)
        self._hint_label.show()

    def focus_search(self):
        """Установить фокус на поле ввода (для горячей клавиши)."""
        self.search_input.setFocus()
        self.search_input.selectAll()
