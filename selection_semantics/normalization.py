"""Text normalization helpers for semantic command matching."""

from __future__ import annotations

import re


_PUNCT_RE = re.compile(r"[^\w\s+\-_]", re.UNICODE)
_SPACE_RE = re.compile(r"\s+", re.UNICODE)


def normalize_text(text: str) -> str:
    normalized = str(text or "").lower().replace("ё", "е")
    normalized = _PUNCT_RE.sub(" ", normalized)
    return _SPACE_RE.sub(" ", normalized).strip()


def tokenize(text: str) -> tuple[str, ...]:
    normalized = normalize_text(text)
    return tuple(part for part in normalized.split(" ") if part)


def contains_phrase(normalized_text: str, normalized_phrase: str) -> bool:
    text = f" {normalize_text(normalized_text)} "
    phrase = f" {normalize_text(normalized_phrase)} "
    return phrase in text
