"""The sign on the screen that a window is recorded: a frame, a badge and a notice.

Every click goes through to the recorded program; only the cross of the notice takes one. The notice
explains the recording, goes away by itself, stays while the pointer rests on it and never takes the
focus. All windows belong to one thread with its own message loop, so the same code serves a recorder
process and a Qt program.

Like the warning of the input emulation it is made of plain Windows windows, without Qt. Both may be on
the screen at once, so this frame is dashed and turquoise, not solid and red.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import logging
import os
import sys
import threading
import time

from .notice import NOTICE_SECONDS

logger = logging.getLogger(__name__)

# Leaving the notice closes it, but not in the first moments: it may appear under the pointer.
_NOTICE_SETTLED_S = 3.0
_SAVED_SECONDS = 1.5
_FOLLOW_MS = 120
_BLINK_MS = 30
# At most two or three soft flashes a second, whatever the user does.
_BLINK_EVERY_S = 0.45

_COLORS = {"recording": (24, 200, 196), "paused": (150, 160, 166)}
_PANEL, _TEXT, _DIM = (18, 28, 34), (244, 248, 249), (176, 192, 198)
# The badge and the notice stand on the interface of the recorded program, which must stay readable
# through them. Only a notice that is being read, with the pointer on it, becomes denser.
_FRAME_ALPHA, _BLINK_ALPHA, _BADGE_ALPHA, _NOTICE_ALPHA, _NOTICE_HOVER_ALPHA = 160, 245, 105, 125, 215
_FRAME_WIDTH, _DASH, _GAP = 4, 16, 10
# The warning of the input emulation: this many pixels in the middle of the top of every monitor.
_INPUT_WARNING = (560, 96)
_FIRST_BUILD = 19041  # Windows 10 2004: the first one that leaves a window out of screen copies.
_NOT_HIDDEN = "this Windows cannot keep the frame out of screen copies"
_CLEAR = (255, 0, 255)  # Pixels of this colour are not drawn: the gaps between the dashes.

_WS_POPUP = 0x80000000
_WS_EX = 0x00080000 | 0x00000008 | 0x00000080 | 0x08000000  # Layered, topmost, tool window, no activation.
_WS_EX_TRANSPARENT = 0x00000020
_WM_PAINT, _WM_ERASEBKGND, _WM_MOUSEACTIVATE, _WM_TIMER, _WM_LBUTTONUP = 0x000F, 0x0014, 0x0021, 0x0113, 0x0202
_WM_CHANGED, _WM_QUIT_OVERLAY = 0x8001, 0x8002
_SWP_SHOW = 0x0010 | 0x0040  # No activation, show.
_TOPMOST = wintypes.HWND(-1)
_DT_WRAP, _DT_CALC, _DT_LINE = 0x0810, 0x0C10, 0x0824  # No prefix characters in any of them.
_LRESULT = wintypes.LPARAM
_WINFUNCTYPE = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)
_WNDPROC = _WINFUNCTYPE(_LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)


class _WNDCLASSEXW(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("style", wintypes.UINT), ("lpfnWndProc", _WNDPROC),
                ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE),
                ("hIcon", wintypes.HANDLE), ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HANDLE),
                ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR), ("hIconSm", wintypes.HANDLE)]


class _PAINTSTRUCT(ctypes.Structure):
    _fields_ = [("hdc", wintypes.HDC), ("fErase", wintypes.BOOL), ("rcPaint", wintypes.RECT),
                ("fRestore", wintypes.BOOL), ("fIncUpdate", wintypes.BOOL), ("rgbReserved", ctypes.c_byte * 32)]


class _MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                ("dwFlags", wintypes.DWORD)]


def _libraries():
    """Private library objects: signatures set here never change another module's calls."""
    user, gdi = ctypes.WinDLL("user32", use_last_error=True), ctypes.WinDLL("gdi32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    handle, integer, rect = wintypes.HANDLE, ctypes.c_int, ctypes.POINTER(wintypes.RECT)
    window, dc, dword, flag = wintypes.HWND, wintypes.HDC, wintypes.DWORD, wintypes.BOOL
    for library, name, result, arguments in (
        (kernel, "GetModuleHandleW", wintypes.HMODULE, (wintypes.LPCWSTR,)),
        (user, "SetThreadDpiAwarenessContext", ctypes.c_void_p, (ctypes.c_void_p,)),
        (user, "RegisterClassExW", wintypes.ATOM, (ctypes.POINTER(_WNDCLASSEXW),)),
        (user, "UnregisterClassW", flag, (wintypes.LPCWSTR, wintypes.HINSTANCE)),
        (user, "CreateWindowExW", window, (dword, wintypes.LPCWSTR, wintypes.LPCWSTR, dword, integer, integer,
                                           integer, integer, window, handle, handle, ctypes.c_void_p)),
        (user, "DestroyWindow", flag, (window,)),
        (user, "DefWindowProcW", _LRESULT, (window, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)),
        (user, "GetMessageW", flag, (ctypes.POINTER(wintypes.MSG), window, wintypes.UINT, wintypes.UINT)),
        (user, "DispatchMessageW", _LRESULT, (ctypes.POINTER(wintypes.MSG),)),
        (user, "PostMessageW", flag, (window, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)),
        (user, "PostQuitMessage", None, (integer,)),
        (user, "SetWindowPos", flag, (window, window, integer, integer, integer, integer, wintypes.UINT)),
        (user, "ShowWindow", flag, (window, integer)),
        (user, "SetWindowTextW", flag, (window, wintypes.LPCWSTR)),
        (user, "SetLayeredWindowAttributes", flag, (window, dword, wintypes.BYTE, dword)),
        (user, "SetWindowDisplayAffinity", flag, (window, dword)),
        (user, "SetWindowRgn", integer, (window, handle, flag)),
        (user, "SetTimer", ctypes.c_size_t, (window, ctypes.c_size_t, wintypes.UINT, ctypes.c_void_p)),
        (user, "KillTimer", flag, (window, ctypes.c_size_t)),
        (user, "BeginPaint", dc, (window, ctypes.POINTER(_PAINTSTRUCT))),
        (user, "EndPaint", flag, (window, ctypes.POINTER(_PAINTSTRUCT))),
        (user, "InvalidateRect", flag, (window, rect, flag)),
        (user, "FillRect", integer, (dc, rect, handle)),
        (user, "DrawTextW", integer, (dc, wintypes.LPCWSTR, integer, rect, wintypes.UINT)),
        (user, "GetDC", dc, (window,)),
        (user, "ReleaseDC", integer, (window, dc)),
        (user, "GetClientRect", flag, (window, rect)),
        (user, "GetWindowRect", flag, (window, rect)),
        (user, "IsWindow", flag, (window,)),
        (user, "IsWindowVisible", flag, (window,)),
        (user, "IsIconic", flag, (window,)),
        (user, "GetForegroundWindow", window, ()),
        (user, "WindowFromPoint", window, (wintypes.POINT,)),
        (user, "GetWindowThreadProcessId", dword, (window, ctypes.POINTER(dword))),
        (user, "GetDpiForWindow", wintypes.UINT, (window,)),
        (user, "GetDpiForSystem", wintypes.UINT, ()),
        (user, "MonitorFromRect", handle, (rect, dword)),
        (user, "GetMonitorInfoW", flag, (handle, ctypes.POINTER(_MONITORINFO))),
        (user, "LoadCursorW", handle, (handle, ctypes.c_void_p)),
        (user, "GetCursorPos", flag, (ctypes.POINTER(wintypes.POINT),)),
        (gdi, "CreateFontW", handle, (*(integer,) * 5, *(dword,) * 8, wintypes.LPCWSTR)),
        (gdi, "CreateSolidBrush", handle, (dword,)),
        (gdi, "CreatePen", handle, (integer, integer, dword)),
        (gdi, "CreateRoundRectRgn", handle, (integer,) * 6),
        (gdi, "SelectObject", handle, (dc, handle)),
        (gdi, "DeleteObject", flag, (handle,)),
        (gdi, "SetBkMode", integer, (dc, integer)),
        (gdi, "SetTextColor", dword, (dc, dword)),
        (gdi, "Ellipse", flag, (dc, integer, integer, integer, integer)),
        (gdi, "MoveToEx", flag, (dc, integer, integer, ctypes.c_void_p)),
        (gdi, "LineTo", flag, (dc, integer, integer)),
    ):
        function = getattr(library, name)
        function.restype, function.argtypes = result, arguments
    return user, gdi, kernel


def _rgb(color) -> int:
    red, green, blue = color
    return red | green << 8 | blue << 16


def dashes(length: int, dash: int, gap: int) -> list[tuple[int, int]]:
    """Evenly spaced dashes. A side begins and ends with one, so the frame keeps its corners."""
    if length <= 2 * dash:
        return [(0, length)]
    steps = max(1, round((length - dash) / (dash + gap)))
    return [(start, start + dash) for start in (round((length - dash) * step / steps) for step in range(steps + 1))]


class RecordingOverlay:
    """Shows that a window or a part of the screen is recorded.

    ``texts`` comes from ``notice_texts`` of the program that started the recording, in the language
    of its user. Every method may be called from any thread and returns at once.

    ``hidden_from_capture`` keeps the overlay out of screen copies. Frames of a window never contain
    it. Without the flag it is also visible to a person who looks at the machine remotely.
    """

    def __init__(self, texts: dict, *, hidden_from_capture: bool = True, notice_seconds: float = NOTICE_SECONDS):
        self._texts = texts
        self._hidden = hidden_from_capture
        self._notice_seconds = notice_seconds
        self._window = 0
        self._rect: tuple[int, int, int, int] | None = None
        self._state = "recording"
        self._blinks = 0
        self._saved_until = 0.0
        self._cross_area, self._cross_until = (0, 0, 0, 0), 0.0  # where the notice takes a click, and until when
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._post_to = 0
        self.error = ""

    # Any thread

    def start(self, timeout: float = 5.0) -> bool:
        """Create the windows. A recording goes on without them, but its status must say so."""
        self._thread = threading.Thread(target=self._run, name="recording-overlay", daemon=True)
        self._thread.start()
        self._ready.wait(timeout)
        return bool(self._post_to) and not self.error

    def follow(self, window: int | None) -> None:
        """Surround this window from now on, or nothing while it is gone."""
        if (window or 0) != self._window or self._rect:
            self._window, self._rect = window or 0, None
            self._changed()

    def surround(self, rect: tuple[int, int, int, int]) -> None:
        """Surround a part of the screen: left, top, width and height in physical pixels."""
        if rect != self._rect:
            self._window, self._rect = 0, tuple(rect)
            self._changed()

    def set_state(self, state: str) -> None:
        if state in _COLORS and state != self._state:
            self._state = state
            self._changed()

    def blink(self) -> None:
        """A frame was taken."""
        self._blinks += 1
        self._changed()

    def saved(self) -> None:
        """A frame the user asked for was added."""
        self._saved_until = time.monotonic() + _SAVED_SECONDS
        self.blink()

    def close(self) -> None:
        if self._post_to:
            self._user.PostMessageW(self._post_to, _WM_QUIT_OVERLAY, 0, 0)
        if self._thread is not None:
            self._thread.join(2.0)

    def _changed(self) -> None:
        if self._post_to:
            self._user.PostMessageW(self._post_to, _WM_CHANGED, 0, 0)

    # The overlay thread

    def _run(self) -> None:
        try:
            self._show()
        except Exception as exc:
            logger.exception("The recording overlay failed")
            self.error = str(exc) or type(exc).__name__
        finally:
            self._post_to = 0
            self._ready.set()

    def _show(self) -> None:
        # An older Windows accepts the wish to stay out of screen copies and puts a black box there.
        if self._hidden and sys.getwindowsversion().build < _FIRST_BUILD:
            raise RuntimeError(_NOT_HIDDEN)
        self._user, self._gdi, kernel = _libraries()
        user, instance = self._user, kernel.GetModuleHandleW(None)
        name = f"ScrephRecordingOverlay_{os.getpid()}_{id(self):x}"
        self._procedure = _WNDPROC(self._on_message)
        self._objects: dict = {}
        self._shapes: dict = {}
        self._edges, self._badge, self._notice, self._cross = [], None, None, None
        try:
            user.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
            hand = user.LoadCursorW(None, ctypes.c_void_p(32649))  # Only the cross gets the pointer.
            window_class = _WNDCLASSEXW(cbSize=ctypes.sizeof(_WNDCLASSEXW), lpfnWndProc=self._procedure,
                                        hInstance=instance, hCursor=hand, lpszClassName=name)
            if not user.RegisterClassExW(ctypes.byref(window_class)):
                raise ctypes.WinError(ctypes.get_last_error())

            def create(alpha: int, extra: int = _WS_EX_TRANSPARENT):
                window = user.CreateWindowExW(_WS_EX | extra, name, None, _WS_POPUP, 0, 0, 1, 1, None, None,
                                              instance, None)
                if not window:
                    raise ctypes.WinError(ctypes.get_last_error())
                self._set_alpha(window, alpha)
                if self._hidden and not user.SetWindowDisplayAffinity(window, 0x11):
                    raise RuntimeError(_NOT_HIDDEN)
                return window

            self._edges = [create(_FRAME_ALPHA) for _side in range(4)]
            self._badge = create(_BADGE_ALPHA)
            self._notice = create(_NOTICE_ALPHA)
            self._cross = create(_NOTICE_ALPHA, extra=0)
            user.SetWindowTextW(self._notice, self._texts["title"])
            self._placed = self._shown_badge = None
            self._visible = False
            self._seen_blinks = self._blink_at = 0
            self._notice_at: float | None = None
            self._hovered = self._notice_closed = False
            self._scale = 1.0
            user.SetTimer(self._badge, 1, _FOLLOW_MS, None)
            self._post_to = self._badge
            self._ready.set()
            self._update()
            message = wintypes.MSG()
            while user.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
                user.DispatchMessageW(ctypes.byref(message))
        finally:
            self._post_to = 0
            for window in (*self._edges, self._badge, self._cross, self._notice):
                if window:
                    user.DestroyWindow(window)
            for item in self._objects.values():
                self._gdi.DeleteObject(item)
            user.UnregisterClassW(name, instance)

    def _on_message(self, window, message, w_param, l_param):
        try:
            if message == _WM_PAINT:
                self._paint(window)
                return 0
            if message == _WM_ERASEBKGND:
                return 1
            if message == _WM_MOUSEACTIVATE:
                return 3  # MA_NOACTIVATE
            if message == _WM_TIMER and w_param == 2:
                self._animate()
                return 0
            if message in (_WM_CHANGED, _WM_TIMER):
                self._update()
                return 0
            if message == _WM_QUIT_OVERLAY:
                self._user.PostQuitMessage(0)
                return 0
            if message == _WM_LBUTTONUP and window == self._cross:
                self._close_notice()
                return 0
        except Exception:
            logger.exception("The recording overlay failed to draw")
        return self._user.DefWindowProcW(window, message, w_param, l_param)

    # Place

    def _update(self) -> None:
        place = self._place()
        if place is None:
            self._hide()
            return
        if place != self._placed or not self._visible:
            self._placed, self._visible = place, True
            self._arrange(place)
        self._update_badge()
        self._update_notice()
        if self._blinks != self._seen_blinks and time.monotonic() - self._blink_at >= _BLINK_EVERY_S:
            self._seen_blinks, self._blink_at = self._blinks, time.monotonic()
            self._user.SetTimer(self._badge, 2, _BLINK_MS, None)
            self._animate()

    def _place(self) -> tuple | None:
        """The surrounded rectangle, or None while nobody can see the window."""
        user = self._user
        if self._rect:
            self._scale = user.GetDpiForSystem() / 96
            left, top, width, height = self._rect
            return left, top, left + width, top + height, self._state
        window = self._window
        if not window or not user.IsWindow(window) or user.IsIconic(window) or not user.IsWindowVisible(window):
            return None
        rect = wintypes.RECT()
        # The visible bounds: the window rectangle also has invisible resize borders.
        if ctypes.windll.dwmapi.DwmGetWindowAttribute(
                wintypes.HWND(window), 9, ctypes.byref(rect), ctypes.sizeof(rect)):
            user.GetWindowRect(window, ctypes.byref(rect))
        if rect.right - rect.left < 60 or rect.bottom - rect.top < 60 or not self._in_view(window, rect):
            return None
        self._scale = (user.GetDpiForWindow(window) or 96) / 96
        return rect.left, rect.top, rect.right, rect.bottom, self._state

    def _in_view(self, window, rect) -> bool:
        """The frame stays above everything, so it must go when another window covers the recorded one."""
        owner = self._process(window)
        if self._process(self._user.GetForegroundWindow()) == owner:
            return True
        width, height = rect.right - rect.left, rect.bottom - rect.top
        points = ((2, 2), (1, 2), (3, 2), (2, 1), (2, 3))
        seen = [self._process(self._user.WindowFromPoint(wintypes.POINT(
            rect.left + width * x // 4, rect.top + height * y // 4))) for x, y in points]
        return sum(process in (owner, os.getpid()) for process in seen) >= 3

    def _process(self, window) -> int:
        process = wintypes.DWORD()
        if window:
            self._user.GetWindowThreadProcessId(window, ctypes.byref(process))
        return process.value

    def _hide(self) -> None:
        if self._visible:
            self._visible = False
            for window in (*self._edges, self._badge, self._cross, self._notice):
                self._user.ShowWindow(window, 0)

    def _arrange(self, place) -> None:
        left, top, right, bottom, _state = place
        user, thick = self._user, max(2, round(_FRAME_WIDTH * self._scale))
        sides = ((left, top, right - left, thick), (left, bottom - thick, right - left, thick),
                 (left, top + thick, thick, bottom - top - 2 * thick),
                 (right - thick, top + thick, thick, bottom - top - 2 * thick))
        for window, (x, y, width, height) in zip(self._edges, sides):
            user.SetWindowPos(window, _TOPMOST, x, y, width, height, _SWP_SHOW)
            user.InvalidateRect(window, None, False)
        self._shown_badge = None

    # Badge

    def _badge_text(self) -> str:
        if time.monotonic() < self._saved_until:
            return self._texts["saved"]
        return self._texts[self._state]

    def _update_badge(self) -> None:
        text = self._badge_text()
        if (text, self._state) == self._shown_badge:
            return
        self._shown_badge = (text, self._state)
        left, _top, right, bottom, _state = self._placed
        # In the middle of the bottom: the warning of the input emulation has the top of the screen.
        width = min(self._measure(text, self._font(9, 600), 2000)[0] + self._px(38), right - left)
        height = self._px(24)
        self._shape(self._badge, left + (right - left - width) // 2, bottom - height, width, height, radius=8,
                    stand=True)
        self._user.SetWindowTextW(self._badge, text)
        self._user.InvalidateRect(self._badge, None, False)

    def _input_warning(self) -> tuple[int, int, int, int]:
        """The place of the other sign on this monitor, whether it is shown now or not."""
        monitor = self._monitor(wintypes.RECT(*self._placed[:4])).rcMonitor
        width, height = _INPUT_WARNING
        left = (monitor.left + monitor.right - width) // 2
        return left, monitor.top, left + width, monitor.top + height

    def _paint_badge(self, dc, area) -> None:
        self._fill(dc, area, _PANEL)
        middle, radius = area.bottom // 2, self._px(4)
        color, x = _COLORS[self._state], self._px(16)
        if self._state == "paused":
            for shift in (-3, 2):
                self._fill(dc, wintypes.RECT(x + self._px(shift), middle - radius, x + self._px(shift + 2),
                                             middle + radius), color)
        else:
            self._gdi.SelectObject(dc, self._object("brush", color))
            self._gdi.SelectObject(dc, self._object("pen", color))
            self._gdi.Ellipse(dc, x - radius, middle - radius, x + radius + 1, middle + radius + 1)
        self._draw(dc, self._badge_text(), wintypes.RECT(self._px(28), 0, area.right, area.bottom),
                   self._font(9, 600), _TEXT, _DT_LINE)

    # Notice

    def _update_notice(self) -> None:
        if self._notice_closed:
            return
        now = time.monotonic()
        if self._notice_at is None:
            self._notice_at = now
        shown, hovered = now - self._notice_at, self._pointer_over(self._notice)
        left_it = self._hovered and not hovered and shown >= _NOTICE_SETTLED_S
        if left_it or not hovered and shown >= self._notice_seconds:
            self._close_notice()
            return
        if hovered != self._hovered:
            self._hovered = hovered
            for window in (self._notice, self._cross):
                self._set_alpha(window, _NOTICE_HOVER_ALPHA if hovered else _NOTICE_ALPHA)
        left, top, right, bottom, _state = self._placed
        width = min(self._px(500), right - left - self._px(24))
        height, cross = self._lay_notice(None, width), self._px(34)
        x, y = (left + right - width) // 2, top + self._px(36)
        warning = self._input_warning()
        if x < warning[2] and x + width > warning[0] and y < warning[3]:
            y = warning[3] + self._px(8)
        x, y = self._inside_screen(x, y, width, height)
        self._shape(self._notice, x, y, width, height, radius=14)
        cross_left, cross_top = x + width - cross - self._px(4), y + self._px(4)
        self._shape(self._cross, cross_left, cross_top, cross, cross, radius=14)
        self._cross_area = (cross_left, cross_top, cross_left + cross, cross_top + cross)
        self._cross_until = float("inf")

    def _pointer_over(self, window) -> bool:
        """The notice lets clicks through, so it gets no mouse messages and looks at the pointer itself."""
        point, area = wintypes.POINT(), wintypes.RECT()
        return bool(self._user.IsWindowVisible(window) and self._user.GetCursorPos(ctypes.byref(point))
                    and self._user.GetWindowRect(window, ctypes.byref(area))
                    and area.left <= point.x < area.right and area.top <= point.y < area.bottom)

    def takes_click(self, x: int, y: int) -> bool:
        """Whether a click here goes to the notice. Asked a moment later, it still answers for the click."""
        left, top, right, bottom = self._cross_area
        return time.monotonic() < self._cross_until and left <= x < right and top <= y < bottom

    def _close_notice(self) -> None:
        self._notice_closed = True
        self._cross_until = min(self._cross_until, time.monotonic() + 1.0)
        for window in (self._cross, self._notice):
            self._user.ShowWindow(window, 0)

    def _lay_notice(self, dc, width: int) -> int:
        """Draw the notice, or only measure it without ``dc``. Returns its height."""
        margin = self._px(18)
        y = self._px(14)
        title, body = self._font(11, 600), self._font(10, 400)

        def text(content, x, font, color, right=margin):
            nonlocal y
            height = self._measure(content, font, width - x - right)[1]
            if dc is not None:
                self._draw(dc, content, wintypes.RECT(x, y, width - right, y + height), font, color, _DT_WRAP)
            y += height

        text(self._texts["title"], margin, title, _TEXT, right=self._px(42))
        y += self._px(6)
        for line in self._texts["lines"]:
            y += self._px(5)
            if dc is not None:
                dot = self._px(4)
                middle = y + self._measure("0", body, width)[1] // 2
                self._fill(dc, wintypes.RECT(margin, middle - dot // 2, margin + dot, middle - dot // 2 + dot),
                           _COLORS["recording"])
            text(line, margin + self._px(14), body, _TEXT)
        y += self._px(10)
        text(self._texts["footer"], margin, self._font(9, 400), _DIM)
        return y + self._px(14)

    def _paint_notice(self, dc, area) -> None:
        self._fill(dc, area, _PANEL)
        self._fill(dc, wintypes.RECT(0, 0, area.right, self._px(3)), _COLORS["recording"])
        self._lay_notice(dc, area.right)

    def _paint_cross(self, dc, area) -> None:
        self._fill(dc, area, _PANEL)
        self._gdi.SelectObject(dc, self._object("pen", _TEXT))
        near, far = self._px(12), area.right - self._px(12)
        for start, end in (((near, near), (far + 1, far + 1)), ((near, far), (far + 1, near - 1))):
            self._gdi.MoveToEx(dc, *start, None)
            self._gdi.LineTo(dc, *end)

    # Blinking

    def _animate(self) -> None:
        passed = time.monotonic() - self._blink_at
        share = 1.0 if passed < 0.09 else max(0.0, 1.0 - (passed - 0.09) / 0.28)
        alpha = round(_FRAME_ALPHA + (_BLINK_ALPHA - _FRAME_ALPHA) * share)
        for window in self._edges:
            self._set_alpha(window, alpha)
        if not share:
            self._user.KillTimer(self._badge, 2)

    def _set_alpha(self, window, alpha: int) -> None:
        self._user.SetLayeredWindowAttributes(window, _rgb(_CLEAR), alpha, 3)

    # Drawing

    def _paint(self, window) -> None:
        paint = _PAINTSTRUCT()
        dc = self._user.BeginPaint(window, ctypes.byref(paint))
        try:
            area = wintypes.RECT()
            self._user.GetClientRect(window, ctypes.byref(area))
            if window == self._badge:
                self._paint_badge(dc, area)
            elif window == self._notice:
                self._paint_notice(dc, area)
            elif window == self._cross:
                self._paint_cross(dc, area)
            else:
                self._paint_edge(dc, area)
        finally:
            self._user.EndPaint(window, ctypes.byref(paint))

    def _paint_edge(self, dc, area) -> None:
        self._fill(dc, area, _CLEAR)
        across = area.right > area.bottom
        for start, end in dashes(area.right if across else area.bottom, self._px(_DASH), self._px(_GAP)):
            part = (start, 0, end, area.bottom) if across else (0, start, area.right, end)
            self._fill(dc, wintypes.RECT(*part), _COLORS[self._state])

    def _px(self, size: float) -> int:
        return round(size * self._scale)

    def _object(self, kind: str, *key):
        """GDI objects live as long as the overlay: there are only a few of them."""
        known = self._objects.get((kind, *key))
        if known is None:
            if kind == "brush":
                known = self._gdi.CreateSolidBrush(_rgb(*key))
            elif kind == "pen":
                known = self._gdi.CreatePen(0, 1, _rgb(*key))
            else:
                height, weight = key
                known = self._gdi.CreateFontW(-height, 0, 0, 0, weight, 0, 0, 0, 1, 0, 0, 5, 0, "Segoe UI")
            self._objects[(kind, *key)] = known
        return known

    def _font(self, points: float, weight: int):
        return self._object("font", self._px(points * 96 / 72), weight)

    def _fill(self, dc, area, color) -> None:
        self._user.FillRect(dc, ctypes.byref(area), self._object("brush", color))

    def _draw(self, dc, text, area, font, color, flags) -> None:
        old = self._gdi.SelectObject(dc, font)
        self._gdi.SetBkMode(dc, 1)
        self._gdi.SetTextColor(dc, _rgb(color))
        self._user.DrawTextW(dc, text, -1, ctypes.byref(area), flags)
        self._gdi.SelectObject(dc, old)

    def _measure(self, text, font, width: int) -> tuple[int, int]:
        dc = self._user.GetDC(None)
        old = self._gdi.SelectObject(dc, font)
        area = wintypes.RECT(0, 0, max(1, width), 0)
        self._user.DrawTextW(dc, text, -1, ctypes.byref(area), _DT_CALC)
        self._gdi.SelectObject(dc, old)
        self._user.ReleaseDC(None, dc)
        return area.right, area.bottom

    def _shape(self, window, x, y, width, height, *, radius, stand=False) -> None:
        """Place a window with round corners; a standing one is straight at the bottom."""
        shape = (x, y, width, height)
        if self._shapes.get(window) != shape or not self._user.IsWindowVisible(window):
            self._shapes[window] = shape
            corner = self._px(radius)
            region = self._gdi.CreateRoundRectRgn(0, 0, width + 1, height + 1 + (corner if stand else 0), corner, corner)
            self._user.SetWindowRgn(window, region, False)  # The system owns the region from here.
            self._user.SetWindowPos(window, _TOPMOST, x, y, width, height, _SWP_SHOW)
            self._user.InvalidateRect(window, None, False)

    def _monitor(self, area):
        monitor = _MONITORINFO(cbSize=ctypes.sizeof(_MONITORINFO))
        self._user.GetMonitorInfoW(self._user.MonitorFromRect(ctypes.byref(area), 2), ctypes.byref(monitor))
        return monitor

    def _inside_screen(self, x, y, width, height) -> tuple[int, int]:
        work = self._monitor(wintypes.RECT(x, y, x + width, y + height)).rcWork
        return (max(work.left, min(x, work.right - width)), max(work.top, min(y, work.bottom - height)))
