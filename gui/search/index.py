"""
Индекс поиска настроек.

Использует встроенные данные из data.py (извлечённые из .ts файла).
Модуль полностью автономен — не импортирует и не модифицирует
остальной код проекта.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List

from gui.search.data import ENTRIES, PAGE_NAMES
from optional_features.codegen import is_codegen_mode_available


_CODEGEN_SEARCH_ENTRY_KEYS: set[tuple[str, int]] = {
    ("Интеграция Screph Code", 8),
    ("Папка проектов:", 8),
    ("Выходная папка:", 8),
    ("Шаблон промпта:", 8),
    ("Включить интеграцию Screph Code", 8),
    ("Модель для Screph Code (генерация кода)", 3),
    ("⚠️ стабильно работает с gemini и openaiGemini", 3),
    ("LiteLLM base URL:", 3),
    ("Например: http://localhost:4000", 3),
    ("LiteLLM API key:", 3),
    ("Опционально", 3),
}


@dataclass
class SearchEntry:
    """Одна индексируемая запись."""
    source_text: str            # Исходный текст (source из .ts)
    translation: str            # Перевод (translation из .ts)
    page_index: int             # Индекс основной страницы в навигации
    page_name: str              # Имя основной страницы
    display_page: str           # Полное имя с подвкладкой (напр. «Настройки CV > Модели OmniParser»)
    is_label: bool = False      # Это «ярлык» настройки (короткий текст)


@dataclass
class SearchResult:
    """Результат поиска с приоритетом."""
    entry: SearchEntry
    score: int = 0              # Чем выше — тем лучше совпадение


class SettingsSearchIndex:
    """
    Индекс для поиска по текстам интерфейса настроек.

    Использование:
        idx = SettingsSearchIndex()
        results = idx.search("горячие клавиши")
    """

    def __init__(self):
        self._entries: list[SearchEntry] = []
        self._build()

    def _build(self):
        """Строит индекс из встроенных данных."""
        seen: set[tuple[str, int]] = set()
        codegen_enabled = is_codegen_mode_available()
        for src, tr, page_idx, is_label, display_page in ENTRIES:
            if not codegen_enabled and (src, page_idx) in _CODEGEN_SEARCH_ENTRY_KEYS:
                continue
            key = (src, page_idx)
            if key in seen:
                continue
            seen.add(key)
            self._entries.append(SearchEntry(
                source_text=src,
                translation=tr,
                page_index=page_idx,
                page_name=PAGE_NAMES.get(page_idx, ""),
                display_page=display_page,
                is_label=is_label,
            ))

    # ── Поиск ───────────────────────────────────────────────────────────

    def search(
        self,
        query: str,
        *,
        max_results: int = 30,
    ) -> list[SearchResult]:
        """Ищет совпадения по запросу.

        Приоритеты:
            100 — точное совпадение в source/translation (целый label)
             80 — начинается на запрос
             60 — все слова найдены в label (is_label=True)
             40 — все слова найдены в полном тексте
             20 — частичное совпадение (подстрока)

        Результаты сортируются по score (desc), затем по длине текста (asc).
        """
        if not query or not query.strip():
            return []

        q = query.strip().lower()
        q_words = q.split()
        results: list[SearchResult] = []

        seen: set[tuple[str, int]] = set()

        for entry in self._entries:
            key = (entry.source_text, entry.page_index)
            if key in seen:
                continue

            src_lower = entry.source_text.lower()
            tr_lower = entry.translation.lower()

            score = 0

            # Точное совпадение
            if src_lower == q or tr_lower == q:
                score = 100
            # Начинается на запрос
            elif src_lower.startswith(q) or tr_lower.startswith(q):
                score = 80
            # Слова запроса — все найдены
            elif all(w in src_lower or w in tr_lower for w in q_words):
                score = 60 if entry.is_label else 40
            # Хотя бы одно слово
            elif any(w in src_lower or w in tr_lower for w in q_words):
                score = 30 if entry.is_label else 20
            # Подстрока
            elif q in src_lower or q in tr_lower:
                score = 20

            if score > 0:
                seen.add(key)
                results.append(SearchResult(entry=entry, score=score))

        results.sort(key=lambda r: (-r.score, len(r.entry.source_text)))
        return results[:max_results]

    @property
    def entry_count(self) -> int:
        return len(self._entries)

    @property
    def page_counts(self) -> dict[int, int]:
        """Количество записей по страницам."""
        counts: dict[int, int] = {}
        for e in self._entries:
            counts[e.page_index] = counts.get(e.page_index, 0) + 1
        return counts
