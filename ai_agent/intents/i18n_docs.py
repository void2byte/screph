"""I18N Docs task parsing and response construction."""

from __future__ import annotations


def _looks_like_i18n_docs_open_doc_task(text: str) -> bool:
    if not text:
        return False
    return any(
        marker in text
        for marker in (
            "open doc",
            "open docs",
            "open manual",
            "open documentation",
            "док вклад",
            "вкладка документации",
        )
    )


def _looks_like_open_language_settings_task(text: str) -> bool:
    if not text:
        return False
    return any(marker in text for marker in ("язык", "language")) and any(
        marker in text for marker in ("настрой", "settings", "открой", "open")
    )


def _parse_docs_summary_doc_id(text: str) -> str:
    if not text:
        return ""
    if not any(
        marker in text for marker in ("summary", "summarize", "сводк", "кратко")
    ):
        return ""
    if "user_manual" in text or "manual" in text or "руковод" in text:
        return "user_manual"
    if "codegen" in text:
        return "codegen"
    return ""


def _parse_i18n_untranslated_query(text: str) -> str:
    if not text:
        return ""
    if not any(
        marker in text for marker in ("неперев", "untranslated", "перевод", "translate")
    ):
        return ""
    query = text
    for marker in (
        "объясни",
        "поясни",
        "непереведенную",
        "непереведенный",
        "непереведённую",
        "непереведённый",
        "untranslated",
        "text",
        "строку",
        "строка",
        "перевод",
        "translate",
    ):
        query = query.replace(marker, " ")
    return " ".join(query.split()).strip()


def _parse_docs_search_query(text: str) -> str:
    search_markers = ("найди", "поиск", "search", "найти")
    if not any(marker in text for marker in search_markers):
        return ""
    if not any(
        marker in text for marker in ("докум", "docs", "documentation", "manual")
    ):
        return ""
    query = text
    for marker in (
        "найди",
        "найти",
        "поиск",
        "search",
        "в документации",
        "документации",
        "документация",
        "docs",
        "documentation",
        "manual",
    ):
        query = query.replace(marker, " ")
    return " ".join(query.split()).strip()


def _parse_docs_page_target(text: str) -> str:
    if not any(marker in text for marker in ("открой", "open")):
        return ""
    if not any(
        marker in text for marker in ("докум", "docs", "documentation", "manual")
    ):
        return ""
    blocked_tokens = {
        "открой",
        "open",
        "страницу",
        "page",
        "документации",
        "документация",
        "docs",
        "documentation",
        "manual",
        "doc",
        "вкладка",
        "вкладку",
        "tab",
    }
    tokens = [
        token for token in text.replace(",", " ").split() if token not in blocked_tokens
    ]
    return " ".join(tokens).strip()


def _looks_like_docs_current_page_task(text: str) -> bool:
    if not text:
        return False
    return any(marker in text for marker in ("докум", "docs", "documentation")) and any(
        marker in text for marker in ("текущ", "current", "открыт", "сейчас", "страниц")
    )


def _looks_like_language_explain_task(text: str) -> bool:
    if not text:
        return False
    return any(marker in text for marker in ("язык", "language", "локал")) and any(
        marker in text for marker in ("объяс", "поясн", "состоя", "статус", "какой")
    )
