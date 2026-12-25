"""X11 safety presentation: the input warning, its stop dialog and the emergency keys.

The warning is four thin red edges and a caption on the monitor. They take no
focus and no pointer events. X11 has no counterpart of the Windows "exclude from
capture" flag: ``screph_capture`` reads a window from its own surface, where
windows lying above it never appear, while a frame of the whole desktop shows
the warning as the operator sees it.
"""
from __future__ import annotations

import select
import struct
import subprocess
import time

from screph_process.linux_x11 import ATOM, CARDINAL, WINDOW, X11Connection, X11Error

from .input_devices.linux_desktop import foreground_identity, list_monitors, require_x11_session, window_monitor
from .safety_overlay import COLOR_KEYED_EDGE_WIDTH, PILL_HEIGHT, PILL_TOP, PILL_WIDTH
from .safety_ui import InputSafetyHost, indicator_label
from screph_process.messages import translate

_EDGE_COLOR, _CAPTION_COLOR = 0xEB2322, 0x481C21
_DIALOG_SIZE = 480, 170
_CONTINUE_BOX, _FINISH_BOX = (12, 72, 254, 102), (260, 72, 460, 102)
_REFRESH_SECONDS = 0.05
# A window mapped later is placed above ours; putting ours on top again changes nothing otherwise.
_RAISE_SECONDS = 1.0
_VIEWABLE = 2
_BUTTON_RELEASE, _CLIENT_MESSAGE = 5, 33


def warning_monitor_info(device=None) -> dict:
    """The requested monitor exactly, or the one with the active window, or the primary one."""
    monitors = list_monitors()
    if device is None:
        active = foreground_identity()
        device = window_monitor(active[0]) if active else None
        chosen = next((item for item in monitors if item["id"] == device), None) or next(
            (item for item in monitors if item["is_primary"]), monitors[0])
    else:
        chosen = next((item for item in monitors if item["id"] == device), None)
        if chosen is None:
            raise RuntimeError(f"The requested warning monitor is unavailable: {device}")
    return {"Device": chosen["id"], "Monitor": chosen["rect"], "Work": chosen["rect"]}


def _font(size: int):
    from PIL import ImageFont
    try:
        path = subprocess.run(["fc-match", "-f", "%{file}", "sans:lang=ru"], capture_output=True, text=True,
                              timeout=5, check=True).stdout
        return ImageFont.truetype(path, size)
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError("The input warning needs fontconfig and a font with Cyrillic letters "
                           "(Debian/Ubuntu packages fontconfig and fonts-dejavu-core)") from exc


class _Surfaces:
    """The presentation's own windows; every X11 resource dies with the connection."""

    def __init__(self, x11: X11Connection):
        screen = x11.screen
        visual = screen.root_visual
        if (screen.formats.get(screen.root_depth) != (32, 32) or not screen.lsb_first
                or (visual.red_mask, visual.green_mask, visual.blue_mask) != (0xFF0000, 0xFF00, 0xFF)):
            raise RuntimeError("The input warning supports a 24-bit TrueColor desktop only")
        self.x11, self._depth = x11, screen.root_depth
        self._small, self._normal = _font(12), _font(13)
        self._gc = x11.generate_id()
        x11.request(55, struct.pack("<III", self._gc, x11.root, 0), reply=False)  # CreateGC
        self._shape = x11.extension("SHAPE")
        self.edges = [self._window(_EDGE_COLOR) for _ in range(4)]
        self.caption = self._window(_CAPTION_COLOR)
        self.dialog = self._dialog()
        self.mapped: set[int] = set()
        self._pictures: dict[int, tuple] = {}
        self._raised_at = 0.0

    def _window(self, color: int) -> int:
        """An unmanaged window: no frame, no focus, no place in the window list."""
        window = self.x11.generate_id()
        self.x11.request(1, struct.pack("<IIhhHHHHIIII", window, self.x11.root, 0, 0, 1, 1, 0, 1, 0,
                                        0x2 | 0x200, color, 1), reply=False)  # back pixel, override redirect
        self._property(window, "_NET_WM_WINDOW_TYPE", ATOM, [self.x11.atom("_NET_WM_WINDOW_TYPE_NOTIFICATION")])
        # An empty input shape lets every click through to the window below.
        self.x11.request(self._shape, struct.pack("<BBBBIhh", 0, 2, 0, 0, window, 0, 0), data=1, reply=False)
        return window

    def _dialog(self) -> int:
        window = self.x11.generate_id()
        self.x11.request(1, struct.pack("<IIhhHHHHIIII", window, self.x11.root, 0, 0, *_DIALOG_SIZE, 0, 1, 0,
                                        0x2 | 0x800, 0xF0F0F0, 1 << 2 | 1 << 3), reply=False)  # back pixel, buttons
        self._property(window, "WM_PROTOCOLS", ATOM, [self.x11.atom("WM_DELETE_WINDOW")])
        self._property(window, "_NET_WM_STATE", ATOM, [self.x11.atom("_NET_WM_STATE_ABOVE")])
        self._property(window, "_NET_WM_WINDOW_TYPE", ATOM, [self.x11.atom("_NET_WM_WINDOW_TYPE_DIALOG")])
        # Like a Windows no-activate window: it never asks for the focus of the application.
        self._property(window, "_NET_WM_USER_TIME", CARDINAL, [0])
        self._property(window, "WM_HINTS", self.x11.atom("WM_HINTS"), [1, 0, 0, 0, 0, 0, 0, 0, 0])
        return window

    def _property(self, window, name, kind, values) -> None:
        if isinstance(values, str):
            data, width, count = values.encode("utf-8"), 8, len(values.encode("utf-8"))
        else:
            data, width, count = struct.pack(f"<{len(values)}I", *values), 32, len(values)
        self.x11.request(18, struct.pack("<IIIB3xI", window, self.x11.atom(name), kind, width, count) + data,
                         reply=False)  # ChangeProperty

    def title(self, window: int, text: str) -> None:
        self._property(window, "_NET_WM_NAME", self.x11.atom("UTF8_STRING"), text)

    def place(self, window: int, left: int, top: int, width: int, height: int) -> None:
        self.x11.request(12, struct.pack("<IH2xiiII", window, 0xF, left, top, width, height), reply=False)

    def show(self, window: int) -> None:
        if window not in self.mapped:
            self.x11.request(8, struct.pack("<I", window), reply=False)  # MapWindow
            self.mapped.add(window)

    def hide(self, window: int) -> None:
        if window in self.mapped:
            if window == self.dialog:
                # ICCCM withdrawal, so the window manager forgets the managed window at once.
                event = struct.pack("<BBHII", 18, 0, 0, self.x11.root, window) + bytes(20)
                self.x11.request(25, struct.pack("<II", self.x11.root, 1 << 19 | 1 << 20) + event[:32], reply=False)
            self.x11.request(10, struct.pack("<I", window), reply=False)  # UnmapWindow
            self.mapped.discard(window)

    def raise_indicator(self) -> None:
        now = time.monotonic()
        if now - self._raised_at >= _RAISE_SECONDS:
            self._raised_at = now
            for window in (*self.edges, self.caption):
                self.x11.request(12, struct.pack("<IH2xI", window, 0x40, 0), reply=False)  # stack above all

    def viewable(self) -> bool:
        return all(self.x11.request(3, struct.pack("<I", window))[26] == _VIEWABLE
                   for window in (*self.edges, self.caption))

    def _picture(self, window: int, key: tuple, size: tuple, draw) -> bool:
        """Keep the drawing as the window's background: the server repaints it by itself."""
        if self._pictures.get(window) == key:
            return False
        from PIL import Image, ImageDraw
        width, height = size
        image = Image.new("RGB", size)
        draw(ImageDraw.Draw(image))
        pixmap = self.x11.generate_id()
        self.x11.request(53, struct.pack("<IIHH", pixmap, self.x11.root, width, height), data=self._depth, reply=False)
        self.x11.request(72, struct.pack("<IIHHhhBB2x", pixmap, self._gc, width, height, 0, 0, 0, self._depth)
                         + image.tobytes("raw", "BGRX"), data=2, reply=False)  # PutImage, ZPixmap
        self.x11.request(2, struct.pack("<III", window, 0x1, pixmap), reply=False)  # background pixmap
        self.x11.request(54, struct.pack("<I", pixmap), reply=False)  # FreePixmap: the window keeps its copy
        self.x11.request(61, struct.pack("<IhhHH", window, 0, 0, 0, 0), reply=False)  # ClearArea: the whole window
        self._pictures[window] = key
        return True

    def draw_caption(self, label: str, controls: str) -> None:
        def draw(canvas):
            canvas.rectangle((0, 0, PILL_WIDTH, PILL_HEIGHT), fill="#481c21")
            for y, text in ((11, label), (28, controls)):
                canvas.text((PILL_WIDTH // 2, y), text, font=self._small, fill="white", anchor="mm")
        if self._picture(self.caption, (label, controls), (PILL_WIDTH, PILL_HEIGHT), draw):
            self.title(self.caption, label + " · " + controls)

    def draw_dialog(self, detail: str, buttons: list[tuple[tuple, str, bool]]) -> None:
        def draw(canvas):
            canvas.rectangle((0, 0, *_DIALOG_SIZE), fill="#f0f0f0")
            canvas.multiline_text((12, 12), detail, font=self._normal, fill="black")
            for box, label, enabled in buttons:
                canvas.rectangle(box, fill="#ffffff" if enabled else "#e4e4e4", outline="#808080")
                canvas.text(((box[0] + box[2]) // 2, (box[1] + box[3]) // 2), label, font=self._small,
                            fill="black" if enabled else "#909090", anchor="mm")
        self._picture(self.dialog, (detail, *buttons), _DIALOG_SIZE, draw)


class X11InputSafetyHost(InputSafetyHost):
    def _play_tone(self):
        # The server's bell. Like a successful Beep on Windows, it does not prove a sound was heard.
        self._x11.request(104, data=0, reply=False)

    def _run(self):
        from .input_devices.emergency_x11 import X11EscapeObserver
        self._x11 = self._surfaces = None
        try:
            require_x11_session()
            self._x11 = X11Connection()
            self._surfaces = _Surfaces(self._x11)
            self.indicator_hwnd, self.dialog_hwnd = self._surfaces.caption, self._surfaces.dialog
            self._observer = X11EscapeObserver(self.coordinator.latch_by_keys, self.coordinator.toggle_pause)
            if self._stop.is_set():
                return
            self._observer.start()
            self._refresh()
            self._ready.set()
            while not self._stop.is_set():
                event = self._x11.poll_event()
                if event is None:
                    select.select([self._x11], [], [], _REFRESH_SECONDS)
                    self._refresh()
                else:
                    self._handle(event)
        except BaseException as exc:
            self._error = exc
            self.coordinator.platform_failed(str(exc))
            self._ready.set()
        finally:
            self.coordinator.platform_failed("Input safety presentation stopped")
            self.coordinator.service_latch()
            if self._observer is not None:
                self._observer.close()
            if self._x11 is not None:
                self._x11.close()

    def _place(self, rect):
        left, top, right, bottom = rect
        width, height, edge = right - left, bottom - top, COLOR_KEYED_EDGE_WIDTH
        surfaces = self._surfaces
        for window, box in zip(surfaces.edges, (
                (left, top, width, edge), (left, bottom - edge, width, edge),
                (left, top, edge, height), (right - edge, top, edge, height))):
            surfaces.place(window, *box)
        surfaces.place(surfaces.caption, left + (width - PILL_WIDTH) // 2, top + PILL_TOP, PILL_WIDTH, PILL_HEIGHT)
        surfaces.place(surfaces.dialog, right - 500, top + 62, *_DIALOG_SIZE)

    def _refresh(self):
        self.coordinator.service_latch()
        if not self._observer.running:
            self.coordinator.platform_failed("Emergency keyboard observer stopped")
        status, surfaces = self.coordinator.status(), self._surfaces
        indicator = (*surfaces.edges, surfaces.caption)
        label_idle, device = self._session_view() if self._session_view else (None, self._monitor_device)
        if status.phase == "idle" and label_idle is None:
            for window in indicator:
                surfaces.hide(window)
        else:
            if (self.monitor_rect is None or device != self._presented_device or
                    (status.state == "ready" and self._presentation_generation != status.generation)):
                self.monitor_rect = warning_monitor_info(device)["Monitor"]
                self._place(self.monitor_rect)
                self._presentation_generation = status.generation
                self._presented_device = device
            surfaces.draw_caption(indicator_label(status, label_idle), translate("InputEmergencySafety", "Пауза Ctrl+Alt+S+T · Стоп Esc ×3"))
            for window in indicator:
                surfaces.show(window)
            surfaces.raise_indicator()
            if status.state == "ready" and status.phase == "preparing":
                if not surfaces.viewable():
                    raise RuntimeError("The X server did not show the input warning")
                self._announce_warning(status.generation)
        self._refresh_dialog(status)

    def _refresh_dialog(self, status):
        surfaces = self._surfaces
        if status.state not in {"latched", "finished"}:
            surfaces.hide(surfaces.dialog)
            self.coordinator.publish_dialog_visibility(status.generation, False)
            return
        description = self.coordinator.describe_dialog()
        if not description["presentation_requested"]:
            surfaces.hide(surfaces.dialog)
            self.coordinator.publish_dialog_visibility(status.generation, False)
            return
        self._description = description
        detail = (translate("InputEmergencySafety", "Esc ×3 или Ctrl+Alt+Pause. Освобождение ввода:") + " " + status.release_status
                  + "\n" + status.finish_status)
        surfaces.draw_dialog(detail, [(box, button["label"], button["enabled"]) for box, button in
                                      zip((_CONTINUE_BOX, _FINISH_BOX), description["buttons"])])
        if self._dialog_generation != status.generation:
            self._dialog_generation = status.generation
            surfaces.title(surfaces.dialog, translate("InputEmergencySafety", "Аварийная остановка ввода") + " — " + status.execution_name)
            surfaces.show(surfaces.dialog)
            self.coordinator.publish_dialog_visibility(status.generation, True)

    def _handle(self, event):
        kind = event[0] & 0x7F
        if kind == _CLIENT_MESSAGE:
            window, message, protocol = struct.unpack_from("<III", event, 4)
            if (window == self._surfaces.dialog and message == self._x11.atom("WM_PROTOCOLS")
                    and protocol == self._x11.atom("WM_DELETE_WINDOW")):
                self._decide("close")  # Dismissal is not Continue.
        elif kind == _BUTTON_RELEASE and event[1] == 1:
            window, = struct.unpack_from("<I", event, 12)
            x, y = struct.unpack_from("<hh", event, 24)
            if window == self._surfaces.dialog:
                for box, button in ((_CONTINUE_BOX, "continue"), (_FINISH_BOX, "finish")):
                    if box[0] <= x < box[2] and box[1] <= y < box[3]:
                        self._decide(button)

    def _decide(self, button):
        description = getattr(self, "_description", None)
        if description is None:
            return
        try:
            self.coordinator.resolve_dialog(dialog_id=description["dialog_id"],
                                            generation=description["generation"], button=button)
        except Exception as exc:
            # A blocked or stale decision: the dialog keeps showing the current state.
            from .input_log import note
            note("input safety dialog decision %s was refused: %s", button, exc, level=30)

    def request_warning(self, generation):
        if self._error is not None or (self._ready.is_set() and not self._thread.is_alive()):
            raise RuntimeError("Input warning native owner is unavailable")

    def assert_dispatch_ready(self):
        if self._error is not None or self._thread is None or not self._thread.is_alive() or self._observer is None:
            raise RuntimeError("Input safety native presentation is unavailable")
        self._observer.assert_registration_owned()
        try:
            if self._x11.request(3, struct.pack("<I", self.indicator_hwnd))[26] != _VIEWABLE:
                raise RuntimeError("Input warning is not visible")
        except X11Error as exc:
            raise RuntimeError(f"Input warning state is unknown: {exc}") from exc

    def close(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(3)
            if self._thread.is_alive():
                raise RuntimeError("Input safety presentation is still stopping")
