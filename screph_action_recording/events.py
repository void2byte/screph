"""User input events of an action recording and the names of their keys."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class UserActionEvent:
    """One normalized input event on the clock of its recording."""

    event_id: str
    action_id: str
    type: str
    time_ms: int
    time_seconds: float
    source: str = "polling"
    button: str | None = None
    key: str | None = None
    x: int | None = None
    y: int | None = None
    # Wheel rotation in units of 120 per notch, positive away from the user, and its axis.
    delta: int | None = None
    axis: str | None = None
    # Who produced the input: "device" (hardware), "software" (no device behind it)
    # or "automation" (a known input emulator). None when the provider cannot tell.
    origin: str | None = None
    # Ctrl, Shift, Alt and Win held during the event. None when the provider cannot tell.
    modifiers: tuple[str, ...] | None = None
    # A key typed into a password field. Neither the key nor the number of keys is written.
    protected: bool = False

    def to_dict(self) -> dict:
        payload = {
            "event_id": self.event_id,
            "action_id": self.action_id,
            "type": self.type,
            "time_ms": self.time_ms,
            "time_seconds": self.time_seconds,
            "source": self.source,
        }
        for name in ("button", "key", "x", "y", "delta", "axis", "origin"):
            value = getattr(self, name)
            if value is not None:
                payload[name] = value
        if self.modifiers:
            payload["modifiers"] = list(self.modifiers)
        if self.protected:
            payload.pop("key", None)
            payload["protected"] = True
        return payload


MOUSE_BUTTON_VKS = {"left": 0x01, "right": 0x02, "middle": 0x04, "x1": 0x05, "x2": 0x06}

KEY_NAMES = {
    0x08: "Backspace",
    0x09: "Tab",
    0x0D: "Enter",
    0x10: "Shift",
    0x11: "Ctrl",
    0x12: "Alt",
    0x13: "Pause",
    0x14: "CapsLock",
    0x1B: "Esc",
    0x20: "Space",
    0x21: "PageUp",
    0x22: "PageDown",
    0x23: "End",
    0x24: "Home",
    0x25: "Left",
    0x26: "Up",
    0x27: "Right",
    0x28: "Down",
    0x2C: "PrintScreen",
    0x2D: "Insert",
    0x2E: "Delete",
    0x5B: "LeftMeta",
    0x5C: "RightMeta",
    0x5D: "Menu",
    0x6A: "NumMultiply",
    0x6B: "NumAdd",
    0x6D: "NumSubtract",
    0x6E: "NumDecimal",
    0x6F: "NumDivide",
    0x90: "NumLock",
    0x91: "ScrollLock",
    0xA0: "LeftShift",
    0xA1: "RightShift",
    0xA2: "LeftCtrl",
    0xA3: "RightCtrl",
    0xA4: "LeftAlt",
    0xA5: "RightAlt",
}
KEY_NAMES.update({code: chr(code) for code in (*range(0x30, 0x3A), *range(0x41, 0x5B))})
KEY_NAMES.update({0x60 + index: f"Num{index}" for index in range(10)})
KEY_NAMES.update({0x70 + index: f"F{index + 1}" for index in range(24)})


def key_name(vk_code: int) -> str:
    """The stable, layout independent name of a Windows virtual key."""
    return KEY_NAMES.get(vk_code, f"VK_{vk_code:02X}")


def normalize_key_name(key: str | None) -> str:
    return str(key or "").strip().lower().replace("_", "")


def virtual_key_code(key: str | None) -> int | None:
    """The code of an unnamed key: ``VK_A6`` is hexadecimal, ``vk_166`` decimal."""
    raw = str(key or "").strip()
    base = {"VK_": 16, "vk_": 10}.get(raw[:3])
    if base is None:
        return None
    try:
        return int(raw[3:], base)
    except ValueError:
        return None


_COMMAND_MODIFIERS = frozenset({
    "ctrl", "control", "leftctrl", "rightctrl", "alt", "leftalt", "rightalt",
    "meta", "leftmeta", "rightmeta", "win", "leftwin", "rightwin",
})
_MODIFIERS = _COMMAND_MODIFIERS | {"shift", "leftshift", "rightshift", "menu", "capslock"}
_COMMAND_MODIFIER_CODES = frozenset({0x11, 0x12, 0x5B, 0x5C, 0xA2, 0xA3, 0xA4, 0xA5})
_MODIFIER_CODES = _COMMAND_MODIFIER_CODES | {0x10, 0x14, 0x5D, 0xA0, 0xA1}
_TEXT_KEYS = frozenset({
    "backspace", "delete", "space", "tab",
    "numdecimal", "numadd", "numsubtract", "nummultiply", "numdivide",
})


def is_enter_key(key: str | None) -> bool:
    return normalize_key_name(key) in {"enter", "return"} or virtual_key_code(key) == 0x0D


def is_modifier_key(key: str | None) -> bool:
    return normalize_key_name(key) in _MODIFIERS or virtual_key_code(key) in _MODIFIER_CODES


def is_command_modifier_key(key: str | None) -> bool:
    """Ctrl, Alt and Win turn the next key into a command; Shift still types text."""
    return (normalize_key_name(key) in _COMMAND_MODIFIERS
            or virtual_key_code(key) in _COMMAND_MODIFIER_CODES)


def recording_command(key: str | None, held) -> str:
    """The command this key completes while the ``held`` keys are down, or an empty string.

    Screph and a recorder on another machine answer the same combinations: Ctrl+Alt+S adds a frame,
    Ctrl+Alt+P pauses and continues, and Ctrl+Alt+S+T is the pause of Screph's input emulation.
    None of them is an action in the recorded program.
    """
    name = normalize_key_name(key)
    others = {normalize_key_name(other).removeprefix("left").removeprefix("right") for other in held} - {name}
    if others == {"ctrl", "alt"}:
        return {"s": "snapshot", "p": "pause"}.get(name, "")
    return "input_pause" if name == "t" and others == {"ctrl", "alt", "s"} else ""


def is_text_key(key: str | None) -> bool:
    """A key that types or edits text. Enter commits the text and is not part of it."""
    name = normalize_key_name(key)
    if not name or is_enter_key(key) or is_modifier_key(key):
        return False
    if name in _TEXT_KEYS or (len(name) == 1 and name.isprintable()):
        return True
    if name.startswith("num") and name[3:].isdigit():
        return True
    code = virtual_key_code(key)
    return code is not None and (
        0x30 <= code <= 0x39 or 0x41 <= code <= 0x5A or 0x60 <= code <= 0x6F
        or code in {0x08, 0x09, 0x20, 0x2E}
        # Punctuation keys carry no stable name: their characters depend on the layout.
        or 0xBA <= code <= 0xC0 or 0xDB <= code <= 0xDF or code in {0xE2, 0xE7}
    )
