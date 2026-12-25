"""One worker-owned Windows test surface. Never searches for or accepts someone's window."""

from __future__ import annotations

from threading import Event, Thread
from time import monotonic

from . import recipe
from .protocol import Refused, require


class PracticeWindow:
    def __init__(self, *, observe_only):
        self.hwnd = None
        self._observe_only = observe_only
        self._stop, self._ready, self._failed = Event(), Event(), Event()
        self._failure = "practice.surface_unavailable"
        self._held = self._crossed = self._done = False
        self._thread = Thread(target=self._serve, daemon=True, name="practice-surface")

    def __enter__(self):
        self._thread.start()
        if not self._ready.wait(8) or self._failed.is_set():
            self._shutdown()
            raise Refused(self._failure)
        return self

    def _shutdown(self):
        self._stop.set()
        self._thread.join(5)
        require(not self._thread.is_alive(), "practice.surface_cleanup")

    def __exit__(self, error, *_):
        self._shutdown()
        if error is None:
            require(not self._failed.is_set(), self._failure)

    def _serve(self):
        try:
            from screph_input.input_devices.windows_coordinates import physical_coordinates
            with physical_coordinates():
                self._run()
        except Refused as error:
            self._failure = error.code
            self._failed.set()
        except Exception:
            self._failed.set()
        finally:
            self._ready.set()

    def _run(self):
        import win32api as api
        import win32con as c
        import win32gui as gui

        width, height = recipe.SIZE
        tick = 0

        def paint(hwnd, dc):
            def fill(box, color):
                brush = gui.CreateSolidBrush(api.RGB(*color))
                try:
                    gui.FillRect(dc, box, brush)
                finally:
                    gui.DeleteObject(brush)

            fill((0, 0, width, height), recipe.EMPTY)
            x, y = recipe.FOCUS
            fill((x - 55, y - 22, x + 56, y + 23),
                 recipe.ACTIVE if gui.GetForegroundWindow() == hwnd else recipe.INACTIVE)
            fill((200, 237, 600, 243), (88, 98, 122))
            for (x, y), color in ((recipe.START, recipe.EMPTY if self._done else recipe.ORIGIN),
                                  (recipe.END, recipe.DONE if self._done else recipe.TARGET)):
                fill((x - 35, y - 35, x + 36, y + 36), color)
            gui.SetBkMode(dc, c.TRANSPARENT)
            gui.SetTextColor(dc, api.RGB(230, 235, 248))
            gui.DrawText(dc, "Screph input practice    /    Drag test", -1, (0, 66, width, 105), c.DT_CENTER)
            gui.DrawText(dc, "Transferred" if self._done else "Waiting for transfer", -1,
                         (0, 355, width, 410), c.DT_CENTER)
            # Keep WGC delivering current SystemRelativeTime even when no pointer moves.
            fill((8, 8, 16, 16), (tick, 125, 186))

        def event(hwnd, msg, wparam, lparam):
            if msg == c.WM_PAINT:
                dc, data = gui.BeginPaint(hwnd)
                try:
                    paint(hwnd, dc)
                except Exception:
                    self._failure = "practice.paint_failed"
                    self._failed.set()
                finally:
                    gui.EndPaint(hwnd, data)
                return 0
            x, y = lparam & 65535, (lparam >> 16) & 65535

            def inside(point):
                return abs(x - point[0]) <= 35 and abs(y - point[1]) <= 35

            if msg == c.WM_LBUTTONDOWN and inside(recipe.START) and not self._done:
                gui.SetCapture(hwnd)
                self._held, self._crossed = True, False
            elif msg == c.WM_MOUSEMOVE and self._held and wparam & c.MK_LBUTTON and x > width // 2:
                self._crossed = True
            elif msg == c.WM_LBUTTONUP and self._held:
                self._done = self._crossed and inside(recipe.END)
                self._held = False
                gui.ReleaseCapture()
                gui.InvalidateRect(hwnd, None, False)
            elif msg == c.WM_CAPTURECHANGED:
                self._held = False
            elif msg == c.WM_CLOSE:
                self._stop.set()
                return 0
            return gui.DefWindowProc(hwnd, msg, wparam, lparam)

        spec = gui.WNDCLASS()
        spec.hInstance = api.GetModuleHandle(None)
        spec.lpszClassName, spec.lpfnWndProc = "ScrephPractice", event
        self._failure = "practice.registration"
        name = gui.RegisterClass(spec)
        try:
            self._failure = "practice.create_window"
            style = c.WS_EX_APPWINDOW | (c.WS_EX_NOACTIVATE if self._observe_only else c.WS_EX_TOPMOST)
            self.hwnd = gui.CreateWindowEx(style, name, "Screph - Input practice",
                                           c.WS_POPUP, 120, 110, width, height,
                                           0, 0, spec.hInstance, None)
            gui.ShowWindow(self.hwnd, c.SW_SHOWNOACTIVATE if self._observe_only else c.SW_SHOW)
            gui.UpdateWindow(self.hwnd)
            self._failure = "practice.window_loop"
            self._ready.set()
            end, repaint = monotonic() + 180, monotonic()
            while not self._stop.wait(.008) and not self._failed.is_set() and monotonic() < end:
                if gui.PumpWaitingMessages():
                    break
                if monotonic() >= repaint:
                    tick = (tick + 31) % 256
                    gui.InvalidateRect(self.hwnd, None, False)
                    repaint = monotonic() + .10
        finally:
            if self.hwnd and gui.IsWindow(self.hwnd):
                gui.DestroyWindow(self.hwnd)
            gui.UnregisterClass(name, spec.hInstance)
