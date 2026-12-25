"""Read-only WinAPI queries about one window, the cursor, the keyboard and the clipboard.

No input is sent. The only state change in this module is ``set_clipboard_text``, an
explicit write that execution control admits only as a guarded command. Coordinates
are physical screen pixels; the caller runs these functions inside ``physical_coordinates()``.
"""

from __future__ import annotations

import ctypes as c
from ctypes import wintypes as w
import time

# Standard system cursors. An application that draws its own cursor reports "custom".
STANDARD_CURSORS = {
    "arrow": 32512, "ibeam": 32513, "wait": 32514, "cross": 32515, "uparrow": 32516,
    "sizenwse": 32642, "sizenesw": 32643, "sizewe": 32644, "sizens": 32645, "sizeall": 32646,
    "no": 32648, "hand": 32649, "appstarting": 32650, "help": 32651,
}
MODIFIERS = {"shift": 0x10, "ctrl": 0x11, "alt": 0x12, "lwin": 0x5B, "rwin": 0x5C,
             "capslock_on": 0x14, "numlock_on": 0x90}
CLIPBOARD_LIMIT = 65_536
_CF_UNICODETEXT = 13
_GA_ROOT = 2


class _CursorInfo(c.Structure):
    _fields_ = [("size", w.DWORD), ("flags", w.DWORD), ("cursor", w.HANDLE), ("point", w.POINT)]


def _user():
    user = c.WinDLL("user32", use_last_error=True)
    user.GetCursorInfo.argtypes = (c.POINTER(_CursorInfo),)
    user.LoadCursorW.argtypes, user.LoadCursorW.restype = (w.HINSTANCE, c.c_void_p), w.HANDLE
    user.GetWindowRect.argtypes = user.GetClientRect.argtypes = (w.HWND, c.POINTER(w.RECT))
    user.ClientToScreen.argtypes = (w.HWND, c.POINTER(w.POINT))
    user.GetForegroundWindow.restype = w.HWND
    user.WindowFromPoint.argtypes, user.WindowFromPoint.restype = (w.POINT,), w.HWND
    user.GetAncestor.argtypes, user.GetAncestor.restype = (w.HWND, w.UINT), w.HWND
    user.GetWindowThreadProcessId.argtypes = (w.HWND, c.POINTER(w.DWORD))
    user.GetWindowThreadProcessId.restype = w.DWORD
    user.GetKeyboardLayout.argtypes, user.GetKeyboardLayout.restype = (w.DWORD,), w.HANDLE
    user.GetAsyncKeyState.argtypes, user.GetAsyncKeyState.restype = (c.c_int,), c.c_short
    user.GetKeyState.argtypes, user.GetKeyState.restype = (c.c_int,), c.c_short
    user.GetClipboardData.argtypes, user.GetClipboardData.restype = (w.UINT,), w.HANDLE
    user.SetClipboardData.argtypes, user.SetClipboardData.restype = (w.UINT, w.HANDLE), w.HANDLE
    user.OpenClipboard.argtypes = (w.HWND,)
    for name in ("IsIconic", "IsZoomed", "IsWindowVisible", "IsWindow"):
        getattr(user, name).argtypes = (w.HWND,)
    return user


def _kernel():
    kernel = c.WinDLL("kernel32", use_last_error=True)
    kernel.GlobalLock.argtypes, kernel.GlobalLock.restype = (w.HGLOBAL,), c.c_void_p
    kernel.GlobalUnlock.argtypes = (w.HGLOBAL,)
    kernel.GlobalAlloc.argtypes, kernel.GlobalAlloc.restype = (w.UINT, c.c_size_t), w.HGLOBAL
    kernel.GlobalFree.argtypes, kernel.GlobalFree.restype = (w.HGLOBAL,), w.HGLOBAL
    return kernel


def _require(condition, message):
    if not condition:
        raise RuntimeError(message)


def _handle(value):
    return int(value or 0)


def cursor_position():
    point = w.POINT()
    _require(c.windll.user32.GetCursorPos(c.byref(point)), "Cursor position unavailable")
    return point.x, point.y


def cursor_info():
    """Visibility, the cursor handle and its standard shape name (``custom`` if not standard)."""
    user = _user()
    info = _CursorInfo(c.sizeof(_CursorInfo))
    _require(user.GetCursorInfo(c.byref(info)), "Cursor information unavailable")
    handle = _handle(info.cursor)
    shape = "hidden" if not handle else "custom"
    for name, ident in STANDARD_CURSORS.items():
        if handle and handle == _handle(user.LoadCursorW(None, c.c_void_p(ident))):
            shape = name
            break
    return dict(visible=bool(info.flags & 1), suppressed=bool(info.flags & 2), handle=handle,
                shape=shape, x=info.point.x, y=info.point.y)


def window_rect(hwnd):
    rect = w.RECT()
    _require(_user().GetWindowRect(hwnd, c.byref(rect)), "Window rectangle unavailable")
    return rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top


def client_rect(hwnd):
    user = _user()
    rect, origin = w.RECT(), w.POINT(0, 0)
    _require(user.GetClientRect(hwnd, c.byref(rect)) and user.ClientToScreen(hwnd, c.byref(origin)),
             "Client rectangle unavailable")
    return origin.x, origin.y, rect.right - rect.left, rect.bottom - rect.top


def window_state(hwnd):
    user = _user()
    return dict(minimized=bool(user.IsIconic(hwnd)), maximized=bool(user.IsZoomed(hwnd)),
                visible=bool(user.IsWindowVisible(hwnd)))


def foreground_window(hwnd):
    """Only whether the bound window or its process is in front. Never another window's identity."""
    user = _user()
    front = _handle(user.GetForegroundWindow())
    return dict(assigned=front == hwnd, same_process=bool(front) and _pid(user, front) == _pid(user, hwnd),
                known=bool(front))


def window_from_point(hwnd, x, y):
    user = _user()
    hit = _handle(user.WindowFromPoint(w.POINT(x, y)))
    root = _handle(user.GetAncestor(hit, _GA_ROOT)) if hit else 0
    return dict(assigned=root == hwnd, child=bool(hit) and hit != hwnd and root == hwnd,
                same_process=bool(hit) and _pid(user, hit) == _pid(user, hwnd))


def _pid(user, hwnd):
    pid = w.DWORD()
    user.GetWindowThreadProcessId(hwnd, c.byref(pid))
    return pid.value


def keyboard_layout(hwnd):
    """The HKL of the window's thread. It is the one used when this window has focus."""
    user = _user()
    thread = user.GetWindowThreadProcessId(hwnd, None)
    _require(thread, "Window thread unavailable")
    return _handle(user.GetKeyboardLayout(thread)) & 0xFFFFFFFF


def modifiers_state():
    user = _user()
    state = {name: bool(user.GetAsyncKeyState(vk) & 0x8000)
             for name, vk in MODIFIERS.items() if not name.endswith("_on")}
    state.update({name: bool(user.GetKeyState(vk) & 1) for name, vk in MODIFIERS.items() if name.endswith("_on")})
    return state


def dpi(hwnd):
    user = c.WinDLL("user32", use_last_error=True)
    user.GetDpiForWindow.argtypes, user.GetDpiForWindow.restype = (w.HWND,), w.UINT
    value = int(user.GetDpiForWindow(hwnd))
    _require(value, "Window DPI unavailable")
    return dict(dpi=value, scale=round(value / 96, 4))


def _open_clipboard(user):
    # Another process can hold the clipboard briefly. Never wait long on the read lane.
    for _ in range(20):
        if user.OpenClipboard(None):
            return
        time.sleep(.01)
    raise RuntimeError("Clipboard is busy")


def clipboard_text():
    """Unicode text or None. Large content is refused rather than truncated."""
    user, kernel = _user(), _kernel()
    _open_clipboard(user)
    try:
        handle = user.GetClipboardData(_CF_UNICODETEXT)
        if not handle:
            return None
        pointer = kernel.GlobalLock(handle)
        _require(pointer, "Clipboard text unavailable")
        try:
            text = c.wstring_at(pointer)
        finally:
            kernel.GlobalUnlock(handle)
    finally:
        user.CloseClipboard()
    _require(len(text) <= CLIPBOARD_LIMIT, "Clipboard text is too large")
    return text


def set_clipboard_text(text):
    """Replace the clipboard with Unicode text. This changes state and is never a read."""
    _require(type(text) is str and len(text) <= CLIPBOARD_LIMIT and "\0" not in text, "Invalid clipboard text")
    user, kernel = _user(), _kernel()
    data = text.encode("utf-16-le") + b"\0\0"
    memory = kernel.GlobalAlloc(0x0002, len(data))  # GMEM_MOVEABLE
    _require(memory, "Clipboard memory unavailable")
    owned = True
    try:
        pointer = kernel.GlobalLock(memory)
        _require(pointer, "Clipboard memory unavailable")
        try:
            c.memmove(pointer, data, len(data))
        finally:
            kernel.GlobalUnlock(memory)
        _open_clipboard(user)
        try:
            _require(user.EmptyClipboard(), "Clipboard cannot be emptied")
            _require(user.SetClipboardData(_CF_UNICODETEXT, memory), "Clipboard text was not set")
            owned = False  # The system owns the memory after a successful SetClipboardData.
        finally:
            user.CloseClipboard()
    finally:
        if owned:
            kernel.GlobalFree(memory)
    return True
