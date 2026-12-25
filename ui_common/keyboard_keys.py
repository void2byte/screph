"""Single-key commands that do not depend on the keyboard layout.

Commands are bound to Latin letters, digits and US punctuation (S, Ctrl+D,
Alt+V, [ and ]). Under a non-Latin layout, Russian for example, the same
physical key reaches Qt as another letter: S arrives as Ы, [ as Х. ``QShortcut`` maps that back through the
platform key mapper. Code that matches ``event.key()`` or
``event.keyCombination()`` itself must do the same, or the command never fires
for such a user.

The Latin key comes from the physical key:
- Windows: for letters and digits, the virtual key, which is the Latin
  character in every layout; for punctuation, the scan code of the key's
  place (OEM virtual keys differ between layouts: German Ü is VK_OEM_1);
- xcb and Wayland: the xkb keycode of the key's position on a US keyboard.

A layout that already produces Latin letters (AZERTY, Dvorak) keeps its own
letters, as Qt shortcuts do.
"""

from __future__ import annotations

from PySide6.QtCore import QKeyCombination, Qt
from PySide6.QtGui import QGuiApplication

# US punctuation keys that carry letters in other layouts (Russian Х Ъ Ж Э Б Ю Ё).
_PUNCTUATION = {
    "[": Qt.Key.Key_BracketLeft, "]": Qt.Key.Key_BracketRight, ";": Qt.Key.Key_Semicolon,
    "'": Qt.Key.Key_Apostrophe, ",": Qt.Key.Key_Comma, ".": Qt.Key.Key_Period, "/": Qt.Key.Key_Slash,
    "`": Qt.Key.Key_QuoteLeft, "\\": Qt.Key.Key_Backslash,
}
# Windows scan codes of those positions.
_WINDOWS_SCAN = {0x1A: "[", 0x1B: "]", 0x27: ";", 0x28: "'", 0x29: "`", 0x2B: "\\", 0x33: ",", 0x34: ".", 0x35: "/"}
# xkb keycodes (evdev + 8) of the Latin letters, digits and punctuation on a US keyboard.
_XKB_KEYCODES = {
    **{code: ord(letter) for code, letter in zip(range(24, 34), "QWERTYUIOP")},
    **{code: ord(letter) for code, letter in zip(range(38, 47), "ASDFGHJKL")},
    **{code: ord(letter) for code, letter in zip(range(52, 59), "ZXCVBNM")},
    **{code: ord(digit) for code, digit in zip(range(10, 20), "1234567890")},
    **{code: int(_PUNCTUATION[mark]) for code, mark in
       ((34, "["), (35, "]"), (47, ";"), (48, "'"), (49, "`"), (51, "\\"), (59, ","), (60, "."), (61, "/"))},
}


def _is_latin(key: int) -> bool:
    return ord("A") <= key <= ord("Z") or ord("0") <= key <= ord("9")


def _is_foreign_letter(key: int) -> bool:
    # Qt reports a printable character as its upper-case code point; keys
    # without one (F1, Escape, Control) live at 0x01000000 and above.
    return 0x80 <= key < 0x01000000 and chr(key).isalpha()


def _platform() -> str:
    return QGuiApplication.platformName()


def latin_key(event) -> Qt.Key | None:
    """The Latin letter or digit of the physical key when the layout produced another letter."""
    key = event.key()
    if _is_latin(key) or not (_is_foreign_letter(key) or key == Qt.Key.Key_unknown):
        return None
    platform = _platform()
    if platform == "windows":
        code = event.nativeVirtualKey()
        if _is_latin(code):
            return Qt.Key(code)
        mark = _WINDOWS_SCAN.get(event.nativeScanCode())
        return _PUNCTUATION[mark] if mark is not None else None
    if platform in {"xcb", "wayland"}:
        code = _XKB_KEYCODES.get(event.nativeScanCode())
        return Qt.Key(code) if code is not None else None
    return None


def command_key(event) -> int:
    """``event.key()``, or the Latin key of the same physical key under a non-Latin layout."""
    latin = latin_key(event)
    return latin if latin is not None else event.key()


def key_combinations(event) -> tuple[QKeyCombination, ...]:
    """The layout's own key first, then the Latin fallback, both with the event's modifiers."""
    combinations = [event.keyCombination()]
    latin = latin_key(event)
    if latin is not None:
        combinations.append(QKeyCombination(event.modifiers(), latin))
    return tuple(combinations)
