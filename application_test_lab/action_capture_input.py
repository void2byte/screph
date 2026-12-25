"""Out-of-process target window and Windows input for ``capture.action-sequence``.

The recorded application is another process, as in real use, and Screph's own
input API refuses effects without an owned input execution. So the scenario
shows its target window and sends OS input from separate processes, like a user
would. Every effect is confined to that window: a click is sent only when the
point's root window is the target, keys only while it is in the foreground.

    action_capture_input.py target X Y      # window at logical X, Y; stdin "quit"
    action_capture_input.py click HWND X Y
    action_capture_input.py keys HWND KEY [KEY ...]

The target prints one JSON line when ready (hwnd, physical centres of its
button and line edit, logical frame) and one with the received clicks and text
after "quit". Click coordinates are physical desktop pixels. Exit code 0 means
every effect was sent; 3 means the target check refused and nothing was sent.
"""
from __future__ import annotations

import ctypes
import os
import sys
import time
from ctypes import wintypes

_INPUT_MOUSE, _INPUT_KEYBOARD = 0, 1
_MOUSEEVENTF_MOVE, _MOUSEEVENTF_LEFTDOWN, _MOUSEEVENTF_LEFTUP = 0x0001, 0x0002, 0x0004
_MOUSEEVENTF_ABSOLUTE, _MOUSEEVENTF_VIRTUALDESK = 0x8000, 0x4000
_KEYEVENTF_KEYUP = 0x0002
_SM_XVIRTUALSCREEN, _SM_YVIRTUALSCREEN, _SM_CXVIRTUALSCREEN, _SM_CYVIRTUALSCREEN = 76, 77, 78, 79
_GA_ROOT = 2
_KEYS = {"enter": 0x0D, **{chr(code): code - 32 for code in range(ord("a"), ord("z") + 1)}}


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]


class _UNION(ctypes.Union):
    _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT), ("hi", _HARDWAREINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _UNION)]


def _user32():
    api = ctypes.WinDLL("user32", use_last_error=True)
    api.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
    api.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
    api.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))  # per-monitor v2: physical pixels
    api.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(_INPUT), ctypes.c_int]
    api.SendInput.restype = wintypes.UINT
    api.WindowFromPoint.argtypes = [wintypes.POINT]
    api.WindowFromPoint.restype = wintypes.HWND
    api.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    api.GetAncestor.restype = wintypes.HWND
    api.GetForegroundWindow.restype = wintypes.HWND
    return api


def _send(api, item: _INPUT) -> None:
    if api.SendInput(1, ctypes.byref(item), ctypes.sizeof(_INPUT)) != 1:
        raise OSError(ctypes.get_last_error(), "SendInput rejected the input")


def _mouse(api, flags: int, dx: int = 0, dy: int = 0) -> None:
    item = _INPUT(type=_INPUT_MOUSE)
    item.u.mi = _MOUSEINPUT(dx, dy, 0, flags, 0, 0)
    _send(api, item)


def _key(api, vk: int, *, up: bool) -> None:
    item = _INPUT(type=_INPUT_KEYBOARD)
    item.u.ki = _KEYBDINPUT(vk, 0, _KEYEVENTF_KEYUP if up else 0, 0, 0)
    _send(api, item)


def _root_at(api, x: int, y: int) -> int:
    window = api.WindowFromPoint(wintypes.POINT(x, y))
    return int(api.GetAncestor(window, _GA_ROOT) or 0) if window else 0


def click(api, hwnd: int, x: int, y: int) -> int:
    if _root_at(api, x, y) != hwnd:
        return 3
    left, top = api.GetSystemMetrics(_SM_XVIRTUALSCREEN), api.GetSystemMetrics(_SM_YVIRTUALSCREEN)
    width, height = api.GetSystemMetrics(_SM_CXVIRTUALSCREEN), api.GetSystemMetrics(_SM_CYVIRTUALSCREEN)
    nx = round((x - left) * 65535 / max(width - 1, 1))
    ny = round((y - top) * 65535 / max(height - 1, 1))
    _mouse(api, _MOUSEEVENTF_MOVE | _MOUSEEVENTF_ABSOLUTE | _MOUSEEVENTF_VIRTUALDESK, nx, ny)
    time.sleep(0.1)
    if _root_at(api, x, y) != hwnd:
        return 3
    _mouse(api, _MOUSEEVENTF_LEFTDOWN)
    time.sleep(0.04)
    _mouse(api, _MOUSEEVENTF_LEFTUP)
    return 0


def keys(api, hwnd: int, names: list[str]) -> int:
    for name in names:
        vk = _KEYS.get(name.lower())
        if vk is None:
            raise ValueError(f"Unsupported key: {name!r}")
        if int(api.GetForegroundWindow() or 0) != hwnd:
            return 3
        _key(api, vk, up=False)
        time.sleep(0.03)
        _key(api, vk, up=True)
        time.sleep(0.08)
    return 0


def run_target(x: int, y: int) -> int:
    import json
    import threading

    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtWidgets import QApplication, QLineEdit, QPushButton, QVBoxLayout, QWidget

    app = QApplication([])
    # An ordinary top-level window: window capture ignores tool windows.
    window = QWidget(None, Qt.WindowType.Window | Qt.WindowType.WindowStaysOnTopHint)
    window.setWindowTitle("Screph Test Lab action target")
    layout = QVBoxLayout(window)
    button = QPushButton("Action target", window)
    button.setMinimumHeight(48)
    edit = QLineEdit(window)
    edit.setMinimumHeight(32)
    layout.addWidget(button)
    layout.addWidget(edit)
    window.resize(360, 160)
    window.move(x, y)
    clicks = [0]
    button.clicked.connect(lambda: clicks.__setitem__(0, clicks[0] + 1))
    quit_requested = threading.Event()

    def read_stdin():
        for line in sys.stdin:
            if line.strip() == "quit":
                break
        quit_requested.set()

    def centre(widget):
        api = ctypes.WinDLL("user32", use_last_error=True)
        api.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
        origin = wintypes.POINT(0, 0)
        api.ClientToScreen(int(window.winId()), ctypes.byref(origin))
        logical = widget.mapTo(window, widget.rect().center())
        ratio = window.devicePixelRatioF()
        return [origin.x + round(logical.x() * ratio), origin.y + round(logical.y() * ratio)]

    def ready():
        frame = window.frameGeometry()
        print(json.dumps({"event": "ready", "hwnd": int(window.winId()), "pid": os.getpid(),
                          "button": centre(button), "edit": centre(edit),
                          "frame_logical": [frame.x(), frame.y(), frame.width(), frame.height()]}),
              flush=True)

    threading.Thread(target=read_stdin, name="target-stdin", daemon=True).start()
    window.show()
    window.raise_()
    QTimer.singleShot(400, ready)
    watcher = QTimer()
    watcher.timeout.connect(lambda: app.quit() if quit_requested.is_set() else None)
    watcher.start(50)
    app.exec()
    print(json.dumps({"event": "result", "clicks": clicks[0], "text": edit.text()}), flush=True)
    return 0


def main(argv: list[str]) -> int:
    if sys.platform != "win32" or len(argv) < 3:
        print(__doc__, file=sys.stderr)
        return 2
    if argv[0] == "target" and len(argv) == 3:
        return run_target(int(argv[1]), int(argv[2]))
    api = _user32()
    command, hwnd = argv[0], int(argv[1])
    if command == "click" and len(argv) == 4:
        return click(api, hwnd, int(argv[2]), int(argv[3]))
    if command == "keys":
        return keys(api, hwnd, argv[2:])
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
