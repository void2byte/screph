"""Pure action planning helpers; no input is emitted from this module."""

from __future__ import annotations

import random


_KEY_NEIGHBORS = {
    "q": ["w", "a", "s"],
    "w": ["q", "e", "a", "s", "d"],
    "e": ["w", "r", "s", "d", "f"],
    "r": ["e", "t", "d", "f", "g"],
    "t": ["r", "y", "f", "g", "h"],
    "y": ["t", "u", "g", "h", "j"],
    "u": ["y", "i", "h", "j", "k"],
    "i": ["u", "o", "j", "k", "l"],
    "o": ["i", "p", "k", "l", ";"],
    "p": ["o", "[", "l", ";", "'"],
    "a": ["q", "w", "s", "z", "x"],
    "s": ["w", "e", "a", "d", "z", "x", "c"],
    "d": ["e", "r", "s", "f", "x", "c", "v"],
    "f": ["r", "t", "d", "g", "c", "v", "b"],
    "g": ["t", "y", "f", "h", "v", "b", "n"],
    "h": ["y", "u", "g", "j", "b", "n", "m"],
    "j": ["u", "i", "h", "k", "n", "m", ","],
    "k": ["i", "o", "j", "l", "m", ",", "."],
    "l": ["o", "p", "k", ";", ",", ".", "/"],
    "z": ["a", "x", "s"],
}


def _get_typing_speed_for_char(char: str) -> float:
    base_delay = 0.05
    if char in '@#$%^&*()_+{}|:"<>?~`\\':
        return base_delay + random.uniform(0.05, 0.15)
    if char.isdigit():
        return base_delay + random.uniform(0.02, 0.07)
    if char.isupper():
        return base_delay + random.uniform(0.03, 0.08)
    if char == " ":
        return base_delay + random.uniform(0.005, 0.02)
    return base_delay + random.uniform(0.01, 0.04)


def _should_make_typo() -> bool:
    return random.random() < 0.02


def _get_typo_for_char(char: str) -> str:
    lower_char = char.lower()
    if lower_char not in _KEY_NEIGHBORS:
        return char
    typo_char = random.choice(_KEY_NEIGHBORS[lower_char])
    return typo_char.upper() if char.isupper() else typo_char
