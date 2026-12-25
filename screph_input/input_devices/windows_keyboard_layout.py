"""Read-only, fail-closed foreground layout admission for physical text keys.

HKL is not a KLID and LANGID alone does not identify a physical key map. This
finite Windows contract admits only the standard US/Russian full handles below;
variants, IMEs, remote/custom handles and unknown values need separate support.
No thread attachment, activation, layout loading or keyboard-state mutation.
"""
from dataclasses import dataclass
import ctypes
from ctypes import wintypes
from functools import lru_cache
import sys
import threading

from .errors import InputEmulationError


_SUPPORTED_HKL = {"en_US": 0x04090409, "ru_RU": 0x04190419}
_VK_CAPITAL = 0x14
_CAPS_LOCK_READ_SECONDS = 1.0


@dataclass(frozen=True)
class ForegroundTextLayout:
    hwnd: int
    thread_id: int
    process_id: int
    hkl: int


@lru_cache(maxsize=1)
def _user32():
    api = ctypes.WinDLL("user32", use_last_error=True)
    api.GetForegroundWindow.argtypes = []
    api.GetForegroundWindow.restype = wintypes.HWND
    api.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    api.GetWindowThreadProcessId.restype = wintypes.DWORD
    api.GetKeyboardLayout.argtypes = [wintypes.DWORD]
    api.GetKeyboardLayout.restype = wintypes.HKL
    api.GetKeyState.argtypes = [ctypes.c_int]
    api.GetKeyState.restype = ctypes.c_short
    return api


def _read_once(api):
    hwnd = api.GetForegroundWindow()
    if type(hwnd) is not int or hwnd <= 0:
        raise InputEmulationError("Cannot determine the foreground window for text input")
    process_id = wintypes.DWORD()
    thread_id = api.GetWindowThreadProcessId(hwnd, ctypes.byref(process_id))
    if type(thread_id) is not int or thread_id <= 0 or process_id.value == 0:
        raise InputEmulationError("Cannot determine the foreground thread/process for text input")
    hkl = api.GetKeyboardLayout(thread_id)
    if type(hkl) is not int or hkl <= 0:
        raise InputEmulationError("Cannot determine the foreground keyboard layout for text input")
    return ForegroundTextLayout(hwnd, thread_id, int(process_id.value), hkl)


def _read_foreground():
    try:
        api = _user32()
        first, second = _read_once(api), _read_once(api)
    except (AttributeError, OSError, ValueError) as exc:
        raise InputEmulationError("Cannot inspect the Windows foreground keyboard layout") from exc
    if first != second:
        raise InputEmulationError("Foreground window/thread/layout changed while inspecting text input")
    return second


def foreground_hkl(hwnd: int, pid: int) -> int:
    """Read the layout only if both observations still belong to the requested foreground window."""
    current = _read_foreground()
    if (current.hwnd, current.process_id) != (hwnd, pid):
        raise InputEmulationError("Foreground window changed during layout inspection")
    return current.hkl


def _require_layout(snapshot, configured_layout):
    if snapshot.hkl not in _SUPPORTED_HKL.values():
        raise InputEmulationError(
            f"Unsupported foreground keyboard layout HKL=0x{snapshot.hkl:08X}; "
            "only standard US and Russian layouts are admitted for text input"
        )
    if snapshot.hkl != _SUPPORTED_HKL.get(configured_layout):
        raise InputEmulationError(
            f"Text input layout mismatch: configured={configured_layout}, "
            f"foreground HKL=0x{snapshot.hkl:08X}; select the matching layout explicitly"
        )


def _require_caps_lock_off():
    """Physical keys type the opposite letter case while Caps Lock is on.

    GetKeyState answers from the key table of the calling thread, and that table
    follows the keyboard only while the thread reads window messages. A new thread
    starts with the current one, so the state is read there.
    """
    state = []

    def read():
        try:
            state.append(int(_user32().GetKeyState(_VK_CAPITAL)))
        except (AttributeError, OSError, ValueError):
            pass

    reader = threading.Thread(target=read, name="ScrephCapsLockRead", daemon=True)
    reader.start()
    reader.join(_CAPS_LOCK_READ_SECONDS)
    if not state:
        raise InputEmulationError("Cannot determine the Caps Lock state for text input")
    if state[0] & 1:
        raise InputEmulationError("Caps Lock is on; switch it off before text input")


def capture_text_layout(configured_layout):
    """Capture the immutable text-operation context of the current desktop."""
    if sys.platform.startswith("linux"):
        from . import linux_keyboard_layout
        return linux_keyboard_layout.capture_text_layout(configured_layout)
    if sys.platform != "win32":
        return None
    snapshot = _read_foreground()
    _require_layout(snapshot, configured_layout)
    _require_caps_lock_off()
    return snapshot


def check_text_layout(configured_layout, expected):
    """Re-read after the caller's late guard, immediately before each text key.

    Win32 observation and hardware dispatch cannot be atomic; this rejects
    observed changes and never claims to eliminate that remaining race.
    """
    if sys.platform.startswith("linux"):
        from . import linux_keyboard_layout
        linux_keyboard_layout.check_text_layout(configured_layout, expected)
        return
    if sys.platform != "win32":
        return
    current = _read_foreground()
    _require_layout(current, configured_layout)
    if expected is None or current != expected:
        raise InputEmulationError("Foreground window/thread/layout changed during text input; no further keys sent")
    _require_caps_lock_off()
