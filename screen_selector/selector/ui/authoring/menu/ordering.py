"""Stable subject-label ordering for menu choices."""


def _subject_sort_key(value: object) -> tuple[int, str]:
    text = str(value or "").strip()
    if text.isdigit():
        return (int(text), text)
    return (10**9, text)
