"""
Settings search index.

Uses the built-in data from data.py (extracted from the UI and the translation catalogs).
The module is fully self-contained — it neither imports nor modifies
the rest of the project code.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable, List

from gui.search.target_data import PAGE_TARGETS, TARGET_CONTEXTS
from gui.search.data import ENTRIES, PAGE_NAMES, EXTRA_TRANSLATIONS
from optional_features.codegen import is_codegen_mode_available


_CODEGEN_SEARCH_ENTRY_KEYS: set[tuple[str, int]] = {
    ("Интеграция Screph Code", 8),
    ("Папка проектов:", 8),
    ("Выходная папка:", 8),
    ("Шаблон промпта:", 8),
    ("Включить интеграцию Screph Code", 8),
    ("Модель для Screph Code (генерация кода)", 3),
    ("Лучше всего работает с OpenAI и Gemini", 3),
    ("LiteLLM base URL:", 3),
    ("Например: http://localhost:4000", 3),
    ("LiteLLM API key:", 3),
    ("Опционально", 3),
}


_WORD = re.compile(r"[^\W_]+")


def _normalized(text: str) -> str:
    """Form for comparison: case-insensitive and without distinguishing "е" from "ё"."""
    return text.lower().replace("ё", "е")


def _label(text: str) -> str:
    """The label without the marks it ends with in the interface."""
    return text.strip().rstrip(":….").rstrip()


def _match_score(text: str, words: tuple[str, ...], query: str,
                 query_words: tuple[str, ...], is_label: bool) -> int:
    """Score of one text variant; both texts are already normalized."""
    label = _label(query)
    if text == query or (label and _label(text) == label):
        return 100
    if text.startswith(query):
        return 80
    if not query_words:
        return 20 if query in text else 0
    inside = [part in text for part in query_words]
    if not any(inside):
        return 0
    at_word_start = [any(word.startswith(part) for word in words) for part in query_words]
    if all(at_word_start):
        return 60 if is_label else 40
    if all(inside):
        # Part of the query was found only inside a word ("пересчёт" in "автопересчёт").
        return 35 if is_label else 25
    if any(at_word_start):
        return 30 if is_label else 20
    return 15 if is_label else 10


@dataclass
class SearchEntry:
    """One indexed entry."""
    source_text: str            # Current source text of the interface
    translation: str            # Translation (translation from .ts)
    page_index: int             # Index of the main page in the navigation
    page_name: str              # Name of the main page
    display_page: str           # Full name with the sub-tab (e.g. "Computer vision settings > OmniParser models")
    is_label: bool = False      # This is a setting "label" (short text)
    translations: tuple[str, ...] = ()
    target_contexts: tuple[str, ...] = ()


@dataclass
class SearchResult:
    """Search result with priority."""
    entry: SearchEntry
    score: int = 0              # The higher, the better the match


class SettingsSearchIndex:
    """
    Index for searching the texts of the settings interface.

    Usage:
        idx = SettingsSearchIndex()
        results = idx.search("горячие клавиши")
    """

    def __init__(self):
        self._entries: list[SearchEntry] = []
        self._build()

    def _build(self):
        """Builds the index from the built-in data."""
        seen: set[tuple[str, int]] = set()
        codegen_enabled = is_codegen_mode_available()
        for src, tr, page_idx, is_label, display_page in ENTRIES:
            if not codegen_enabled and (src, page_idx) in _CODEGEN_SEARCH_ENTRY_KEYS:
                continue
            key = (src, page_idx)
            if key not in TARGET_CONTEXTS and key not in PAGE_TARGETS:
                continue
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
                translations=EXTRA_TRANSLATIONS.get(key, ()),
                target_contexts=TARGET_CONTEXTS.get(key, ()),
            ))
    # ── Search ───────────────────────────────────────────────────────────

    def search(
        self,
        query: str,
        *,
        max_results: int = 30,
        shown: Callable[[SearchEntry], str] | None = None,
    ) -> list[SearchResult]:
        """Finds matches for the query.

        Case and the difference between "е" and "ё" are ignored. Priorities:
            100 — the query equals the label (marks at the end of the label are ignored)
             80 — the text starts with the query
             60 / 40 — every query word starts a word of the label / description
             35 / 25 — all words are found, some only inside a word
             30 / 20 — some words are found, at least one from the start of a word
             15 / 10 — some words are found, only inside a word

        ``shown`` returns the entry text in the interface language. A match
        found only in the text of another language gets half the score:
        the user sees a label that does not contain the query.

        The results are sorted by score (desc), then by text length (asc).
        """
        if not query or not query.strip():
            return []

        q = _normalized(query.strip())
        q_words = tuple(_WORD.findall(q))
        results: list[SearchResult] = []

        seen: set[tuple[str, int]] = set()

        for entry in self._entries:
            key = (entry.source_text, entry.page_index)
            if key in seen:
                continue

            variants = [entry.source_text, entry.translation, *entry.translations]
            visible = shown(entry) if shown is not None else None
            score = 0
            for text in variants:
                if not text:
                    continue
                normalized = _normalized(text)
                found = _match_score(normalized, tuple(_WORD.findall(normalized)), q, q_words, entry.is_label)
                if visible is not None and text != visible:
                    found //= 2
                score = max(score, found)
            if visible is not None and visible not in variants:
                normalized = _normalized(visible)
                score = max(score, _match_score(
                    normalized, tuple(_WORD.findall(normalized)), q, q_words, entry.is_label))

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
        """Number of entries per page."""
        counts: dict[int, int] = {}
        for e in self._entries:
            counts[e.page_index] = counts.get(e.page_index, 0) + 1
        return counts
