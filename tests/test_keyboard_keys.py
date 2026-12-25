"""Single-key commands under a non-Latin keyboard layout."""

import pytest
from PySide6.QtCore import QEvent, QKeyCombination, Qt
from PySide6.QtGui import QKeyEvent

from ui_common import keyboard_keys
from ui_common.shortcut_service import event_sequences

RUSSIAN_YERU = 0x42B  # "Ы": the S key under the Russian layout
RUSSIAN_VE = 0x412  # "В": the D key


def _event(key, *, vk=0, scan=0, modifiers=Qt.KeyboardModifier.NoModifier, text=""):
    return QKeyEvent(QEvent.Type.KeyPress, key, modifiers, scan, vk, 0, text)


@pytest.fixture
def windows(monkeypatch):
    monkeypatch.setattr(keyboard_keys, "_platform", lambda: "windows")


def test_russian_letter_maps_to_the_latin_key_of_the_same_physical_key(windows):
    event = _event(RUSSIAN_YERU, vk=0x53, scan=0x1F, text="ы")
    assert keyboard_keys.command_key(event) == Qt.Key.Key_S
    assert event_sequences(event) == ("Ы", "S")


def test_modifiers_are_kept_with_the_latin_fallback(windows):
    event = _event(RUSSIAN_VE, vk=0x44, modifiers=Qt.KeyboardModifier.ControlModifier)
    assert keyboard_keys.key_combinations(event)[-1] == QKeyCombination(
        Qt.KeyboardModifier.ControlModifier, Qt.Key.Key_D)
    assert event_sequences(event)[-1] == "Ctrl+D"


def test_latin_layouts_and_non_letters_keep_their_own_keys(windows):
    # AZERTY: the physical Q key types A, and A is what Qt shortcuts match too.
    assert keyboard_keys.command_key(_event(Qt.Key.Key_A, vk=0x51)) == Qt.Key.Key_A
    assert keyboard_keys.latin_key(_event(Qt.Key.Key_Escape, vk=0x1B)) is None
    assert keyboard_keys.latin_key(_event(Qt.Key.Key_F6, vk=0x75)) is None


def test_punctuation_keys_follow_their_place_on_the_keyboard(windows):
    # Russian: [ and ] type Х and Ъ; the scan code keeps the place of the key.
    assert keyboard_keys.command_key(_event(0x425, vk=0xDB, scan=0x1A, text="х")) == Qt.Key.Key_BracketLeft
    assert keyboard_keys.command_key(_event(0x42A, vk=0xDD, scan=0x1B, text="ъ")) == Qt.Key.Key_BracketRight
    # German Ü sits where [ is, although its virtual key is VK_OEM_1.
    assert keyboard_keys.command_key(_event(0xDC, vk=0xBA, scan=0x1A, text="ü")) == Qt.Key.Key_BracketLeft
    # A layout's own punctuation is not remapped.
    assert keyboard_keys.latin_key(_event(Qt.Key.Key_Period, vk=0xBF, scan=0x35, text=".")) is None


def test_xkb_keycode_gives_the_latin_key_on_linux(monkeypatch):
    monkeypatch.setattr(keyboard_keys, "_platform", lambda: "xcb")
    assert keyboard_keys.command_key(_event(RUSSIAN_YERU, scan=39)) == Qt.Key.Key_S
    assert keyboard_keys.command_key(_event(0x419, scan=24)) == Qt.Key.Key_Q  # "Й"
    assert keyboard_keys.command_key(_event(0x425, scan=34)) == Qt.Key.Key_BracketLeft  # "Х"
