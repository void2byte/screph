"""Read-only admission of the active X11 keyboard layout for physical text keys.

A layout name says what was requested, not what a key produces, so the symbols
themselves are compared: every character of the configured layout must come from
the key that ``text_mapping`` will press. The X server copies the keymap of the
keyboard that typed last into the desktop keyboard; a new virtual keyboard can
therefore bring another layout with its first key, and its own keymap is checked
as well. Nothing is switched here.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import string
import struct

from .errors import InputEmulationError
from .linux_desktop import desktop_connection, foreground_identity
from .linux_uinput import physical_keys
from .linux_x11_devices import own_devices
from .text_mapping import _RU_KEYS, text_keys

_CORE_KEYBOARD = 0x100
_SHIFT, _CAPS_LOCK = 1, 2
_LEFT_SHIFT = 42  # evdev
_FIRST_KEYCODE = 2 + 8  # evdev "1"
_LAST_KEYCODE = 57 + 8  # evdev space bar


@dataclass(frozen=True)
class ForegroundTextLayout:
    window: tuple
    group: int


def keysym_text(keysym: int) -> str:
    """The character a keysym stands for, or "" for a function or unknown one."""
    if 0x20 <= keysym <= 0x7E or 0xA0 <= keysym <= 0xFF:
        return chr(keysym)
    if 0x01000100 <= keysym <= 0x0110FFFF:
        return chr(keysym - 0x01000000)
    if keysym == 0x6B0:
        return "№"
    if 0x6A1 <= keysym <= 0x6FF:  # legacy Cyrillic keysyms follow KOI8-R
        return bytes([keysym & 0xFF]).decode("koi8_r")
    return ""


@lru_cache(maxsize=2)
def _expected_keys(layout: str) -> dict[str, tuple[int, bool]]:
    """Character -> (X keycode, with Shift) as the text mapping presses it."""
    characters = (string.printable[:95] if layout == "en_US" else
                  "".join(char for char in _RU_KEYS if char not in "\t\r\n\b"))
    result = {}
    for char in characters:
        codes = physical_keys(ord(text_keys(char, layout)[0]))
        result[char] = codes[-1] + 8, _LEFT_SHIFT in codes
    return result


class Keymap:
    """Symbols of the printable keys of one keyboard, parsed from an XkbGetMap reply."""

    def __init__(self, reply: bytes):
        types, self._keys = [], {}
        type_count, first_key, key_count = reply[15], reply[17], reply[20]
        offset = 40
        for _ in range(type_count):
            mask, _real, _virtual, _levels, entries, preserve = struct.unpack_from("<BBHBBB", reply, offset)
            offset += 8
            levels = {}
            for _ in range(entries):
                active, entry_mask, level = struct.unpack_from("<BBB", reply, offset)
                offset += 8
                if active:
                    levels[entry_mask] = level
            if preserve:
                offset += 4 * entries
            types.append((mask, levels))
        for keycode in range(first_key, first_key + key_count):
            type_index = reply[offset:offset + 4]
            group_info, width, symbols = struct.unpack_from("<BBH", reply, offset + 4)
            offset += 8
            self._keys[keycode] = ([types[index] if index < len(types) else (0, {}) for index in type_index],
                                   group_info, width, struct.unpack_from(f"<{symbols}I", reply, offset))
            offset += 4 * symbols

    def symbol(self, keycode: int, group: int, modifiers: int) -> int:
        types, group_info, width, symbols = self._keys.get(keycode, ((), 0, 0, ()))
        groups = group_info & 0x0F
        if not groups:
            return 0
        if group >= groups:  # the key's own rule for a missing group: redirect, clamp or wrap
            group = ((group_info >> 4) & 3 if group_info & 0x80 else
                     groups - 1 if group_info & 0x40 else group % groups)
            group = group if group < groups else 0
        mask, levels = types[group]
        index = group * width + levels.get(modifiers & mask, 0)
        return symbols[index] if index < len(symbols) else 0

    def mismatch(self, layout: str, group: int) -> str:
        """The first character of the layout this keymap would type differently, or ""."""
        for char, (keycode, shifted) in _expected_keys(layout).items():
            actual = keysym_text(self.symbol(keycode, group, _SHIFT if shifted else 0))
            if actual != char:
                return f"{char!r} would be typed as {actual!r}"
        return ""


def _read_keymap(x11, device: int) -> Keymap:
    # Full key types (bit 0), symbols only for the printable key range (bit 1).
    body = struct.pack("<HHH8BH6BH", device, 1, 2, 0, 0, _FIRST_KEYCODE, _LAST_KEYCODE - _FIRST_KEYCODE + 1,
                       0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0)
    return Keymap(x11.request(x11.extension("XKEYBOARD"), body, data=8))  # XkbGetMap


def capture_text_layout(configured_layout: str) -> ForegroundTextLayout:
    window = foreground_identity()
    if window is None:
        raise InputEmulationError("Cannot determine the foreground window for text input")
    with desktop_connection() as x11:
        keyboard = x11.extension("XKEYBOARD")
        x11.request(keyboard, struct.pack("<HH", 1, 0), data=0)  # XkbUseExtension, required once per client
        state = x11.request(keyboard, struct.pack("<HH", _CORE_KEYBOARD, 0), data=4)  # XkbGetState
        locked, group = state[11], state[12]
        if locked & _CAPS_LOCK:
            raise InputEmulationError("Caps Lock is on; switch it off before text input")
        devices = {_CORE_KEYBOARD: "the desktop keyboard", **own_devices(x11)}
        for device, name in devices.items():
            mismatch = _read_keymap(x11, device).mismatch(configured_layout, group)
            if mismatch:
                raise InputEmulationError(
                    f"Text input layout mismatch: configured={configured_layout}, but on {name} {mismatch}; "
                    "select the matching layout for the desktop and for new keyboards (/etc/default/keyboard)")
    return ForegroundTextLayout(window, group)


def check_text_layout(configured_layout: str, expected: ForegroundTextLayout) -> None:
    """Re-read immediately before each text key; a change stops the text without replaying it."""
    if capture_text_layout(configured_layout) != expected:
        raise InputEmulationError("Foreground window/layout changed during text input; no further keys sent")
