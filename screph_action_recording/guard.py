"""What an action recording may write down: only input that belongs to the chosen window."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import os

from .events import KEY_NAMES, is_text_key, normalize_key_name

_GA_ROOTOWNER = 3
_GWL_STYLE = -16
_ES_PASSWORD = 0x0020
_MODIFIER_VKS = (0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5, 0x5B, 0x5C)


class _GUITHREADINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("hwndActive", wintypes.HWND),
        ("hwndFocus", wintypes.HWND),
        ("hwndCapture", wintypes.HWND),
        ("hwndMenuOwner", wintypes.HWND),
        ("hwndMoveSize", wintypes.HWND),
        ("hwndCaret", wintypes.HWND),
        ("rcCaret", wintypes.RECT),
    ]


def keys_held(*codes: int) -> bool:
    """Whether all these virtual keys are down now."""
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetAsyncKeyState.restype, user32.GetAsyncKeyState.argtypes = wintypes.SHORT, (ctypes.c_int,)
    return all(user32.GetAsyncKeyState(code) & 0x8000 for code in codes)


class InputObserver:
    """Adds what is true only at the moment of an event. Runs on the native input thread."""

    def __init__(self):
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        for name, result, arguments in (
            ("GetForegroundWindow", wintypes.HWND, ()),
            ("WindowFromPoint", wintypes.HWND, (wintypes.POINT,)),
            ("GetAncestor", wintypes.HWND, (wintypes.HWND, wintypes.UINT)),
            ("GetWindowThreadProcessId", wintypes.DWORD, (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))),
            ("GetGUIThreadInfo", wintypes.BOOL, (wintypes.DWORD, ctypes.POINTER(_GUITHREADINFO))),
            ("GetClassNameW", ctypes.c_int, (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)),
            ("GetWindowLongW", wintypes.LONG, (wintypes.HWND, ctypes.c_int)),
            ("GetAsyncKeyState", wintypes.SHORT, (ctypes.c_int,)),
        ):
            function = getattr(user32, name)
            function.restype, function.argtypes = result, arguments
        self._user32 = user32

    def __call__(self, event: dict) -> None:
        user32 = self._user32
        if event["type"].startswith("mouse"):
            if event.get("x") is None:
                return
            window = user32.WindowFromPoint(wintypes.POINT(event["x"], event["y"]))
        else:
            window = user32.GetForegroundWindow()
            event["modifiers"] = tuple(
                KEY_NAMES[code] for code in _MODIFIER_VKS
                if user32.GetAsyncKeyState(code) & 0x8000 and KEY_NAMES[code] != event.get("key"))
            if event["type"] == "key_down" and is_text_key(event.get("key")):
                event["protected"] = self._password_field(window)
        process = wintypes.DWORD()
        if window:
            user32.GetWindowThreadProcessId(window, ctypes.byref(process))
        event["target"] = {"window": int(user32.GetAncestor(window, _GA_ROOTOWNER) or window or 0) if window else 0,
                           "pid": int(process.value)}

    def _password_field(self, foreground) -> bool:
        """A standard Windows password field has the focus."""
        if not foreground:
            return False
        info = _GUITHREADINFO(cbSize=ctypes.sizeof(_GUITHREADINFO))
        thread = self._user32.GetWindowThreadProcessId(foreground, None)
        if not self._user32.GetGUIThreadInfo(thread, ctypes.byref(info)) or not info.hwndFocus:
            return False
        name = ctypes.create_unicode_buffer(64)
        self._user32.GetClassNameW(info.hwndFocus, name, len(name))
        return ("edit" in name.value.casefold()
                and bool(self._user32.GetWindowLongW(info.hwndFocus, _GWL_STYLE) & _ES_PASSWORD))


class RecordingGuard:
    """Decides which events belong to the recording and counts the rest without keeping them."""

    def __init__(self, *, include_automation: bool = False):
        self.include_automation = bool(include_automation)
        self.skipped: dict[str, int] = {}
        self._held: set[tuple[str, str]] = set()

    def accept(self, event: dict, *, window) -> dict | None:
        """``window`` is the recorded window or None while it cannot be recorded."""
        target = event.pop("target", None)
        kind = event["type"]
        name = (kind.split("_")[0], str(event.get("button") or normalize_key_name(event.get("key"))))
        if kind.endswith("_up") and name in self._held:
            # A release follows its press wherever the pointer or the focus is by then. Without it
            # an accepted key would look held forever.
            self._held.discard(name)
            return event
        if target is not None and target["pid"] == os.getpid():
            return None  # The notice of the recording itself.
        if kind.endswith("_up"):
            return self._skip("release_without_press")
        if event.get("origin") == "automation" and not self.include_automation:
            return self._skip("automation")
        if window is None:
            return self._skip("window_unavailable")
        if (target is not None and target["pid"] != window.process_id
                and target["window"] != window.reference.native_id):
            return self._skip("other_window")
        if kind.endswith("_down"):
            self._held.add(name)
        return event

    def release_all(self) -> None:
        self._held.clear()

    def _skip(self, reason: str) -> None:
        self.skipped[reason] = self.skipped.get(reason, 0) + 1
        return None
