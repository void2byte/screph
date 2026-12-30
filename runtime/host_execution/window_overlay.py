"""Recognition overlay over the assigned window on the node. It draws, it never reads or sends input.

The application sends ``overlay.draw`` events in frame coordinates (the capture rectangle of the
bound window). One renderer thread per owner process keeps a transparent, click-through, topmost
layered window over that rectangle, follows the window when it moves and hides while it is
minimized or hidden. The window is excluded from capture (WDA_EXCLUDEFROMCAPTURE), so frames and
recognition never see the labels. Events are fire-and-forget: a lost or malformed event is dropped.

Event format (without host window handles):
  start   {"id", "target": [width, height], "region": [x, y, w, h], "text", "pointer", "result_text", "caption"}
  finish  {"id", "status": "found"|"miss"|"info"|"error"|..., "details", "found": [[x, y, w, h], ...]}
  more    {"id", "found": [[x, y, w, h], ...]}
"""

from __future__ import annotations

from dataclasses import dataclass, field
import queue
import threading
import time

RESULT_SECONDS = 3.0
PENDING_SECONDS = 30.0
MAX_EVENTS = 256
MAX_LABELS = 64
MAX_BOXES = 256
MAX_TEXT = 160
FRAME_S = 0.1
WDA_EXCLUDEFROMCAPTURE = 0x11
COLORS = {"pending": (255, 210, 0), "found": (40, 220, 90), "miss": (255, 70, 60), "info": (120, 190, 255)}


def _rect(value):
    if not (isinstance(value, (list, tuple)) and len(value) == 4
            and all(type(v) is int and -(2**31) < v < 2**31 for v in value)):
        return None
    return tuple(value) if value[2] > 0 and value[3] > 0 else None


def _text(value):
    return value[:MAX_TEXT] if isinstance(value, str) else ""


@dataclass
class Label:
    region: tuple
    text: str
    pointer: bool
    caption: bool
    result_text: str
    expires: float
    status: str = "pending"
    details: str = ""
    found: list = field(default_factory=list)


class Labels:
    """The labels on screen: a result stays visible for three seconds."""

    def __init__(self):
        self.actions = {}

    def receive(self, event, now):
        if not isinstance(event, dict) or not isinstance(event.get("id"), str) or len(event["id"]) > 64:
            return
        action = event["id"]
        if "target" in event:
            region = _rect(event.get("region"))
            if region is None:
                return
            if len(self.actions) >= MAX_LABELS:
                self.actions.pop(next(iter(self.actions)))
            self.actions[action] = Label(region, _text(event.get("text")), event.get("pointer") is True,
                                         event.get("caption") is True, _text(event.get("result_text")),
                                         now + PENDING_SECONDS)
            return
        label = self.actions.get(action)
        if label is None:
            return
        if "status" in event:
            label.status = _text(event.get("status")) or "unknown"
            label.details = _text(event.get("details"))
            label.expires = now + RESULT_SECONDS
        boxes = event.get("found")
        if isinstance(boxes, list):
            for box in boxes[:MAX_BOXES]:
                if (rect := _rect(box)) is not None and len(label.found) < MAX_BOXES:
                    label.found.append(rect)

    def visible(self, now):
        self.actions = {key: label for key, label in self.actions.items() if now < label.expires}
        return list(self.actions.values())


def render(labels, size):
    """((x, y, width, height), BGRA premultiplied pixels) of the part of the frame that the labels cover, or None."""
    from PIL import Image, ImageDraw, ImageFont

    width, height = size
    image = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    try:
        font = ImageFont.truetype("segoeui.ttf", 14)
    except OSError:
        font = ImageFont.load_default()
    for label in labels:
        color = COLORS.get(label.status, (200, 200, 200))
        x, y, w, h = label.region
        if not label.caption:
            draw.rectangle((x, y, x + w - 1, y + h - 1), outline=(*color, 230), width=2)
        for fx, fy, fw, fh in label.found:
            draw.rectangle((fx, fy, fx + fw - 1, fy + fh - 1), outline=(*COLORS["found"], 255), width=2)
        parts = [label.text, label.result_text if label.status == "found" else "", label.details]
        caption = " · ".join(part for part in parts if part)
        if caption:
            tx, ty = x, max(0, y - 20)
            box = draw.textbbox((tx, ty), caption, font=font)
            draw.rectangle((box[0] - 3, box[1] - 2, box[2] + 3, box[3] + 2), fill=(0, 0, 0, 170))
            draw.text((tx, ty), caption, font=font, fill=(*color, 255))
    box = image.getbbox()
    if box is None:
        return None
    import numpy as np

    rgba = np.asarray(image.crop(box))
    pixels = rgba.reshape(-1, 4)
    # Two distant labels can span the whole screen. Transparent pixels already have
    # the correct premultiplied value in the cleared output, including their RGB.
    bgra = np.zeros_like(pixels)
    visible = np.flatnonzero(pixels[:, 3])
    colors = pixels[visible].astype(np.uint16)
    bgra[visible, :3] = colors[:, 2::-1] * colors[:, 3:4] // 255
    bgra[visible, 3] = colors[:, 3]
    return (box[0], box[1], box[2] - box[0], box[3] - box[1]), bgra.reshape(rgba.shape)


class OverlayWindow:
    """One layered, click-through, topmost tool window. Created and used only on the renderer thread."""

    def __init__(self, user=None, gdi=None):
        import ctypes as c

        self.c = c
        self.user = user or c.WinDLL("user32", use_last_error=True)
        self.gdi = gdi or c.WinDLL("gdi32", use_last_error=True)
        self.hwnd = None
        self.excluded = False

    def create(self):
        import win32api
        import win32con
        import win32gui

        name = "ScrephRecognitionOverlay"
        instance = win32api.GetModuleHandle(None)
        cls = win32gui.WNDCLASS()
        cls.hInstance, cls.lpszClassName, cls.lpfnWndProc = instance, name, win32gui.DefWindowProc
        try:
            win32gui.RegisterClass(cls)
        except win32gui.error:
            pass  # Registered by an earlier renderer of this process.
        style = (win32con.WS_EX_LAYERED | win32con.WS_EX_TRANSPARENT | win32con.WS_EX_TOPMOST
                 | win32con.WS_EX_TOOLWINDOW | win32con.WS_EX_NOACTIVATE)
        self.hwnd = win32gui.CreateWindowEx(style, name, "", win32con.WS_POPUP, 0, 0, 1, 1, 0, 0, instance, None)
        # Never in a frame: Windows Graphics Capture and screen copies skip this window.
        self.user.SetWindowDisplayAffinity.argtypes = (self.c.c_void_p, self.c.c_uint32)
        self.excluded = bool(self.user.SetWindowDisplayAffinity(self.c.c_void_p(self.hwnd), WDA_EXCLUDEFROMCAPTURE))
        return self.hwnd

    def affinity(self):
        value = self.c.c_uint32()
        self.user.GetWindowDisplayAffinity.argtypes = (self.c.c_void_p, self.c.POINTER(self.c.c_uint32))
        self.user.GetWindowDisplayAffinity(self.c.c_void_p(self.hwnd), self.c.byref(value))
        return value.value

    def show(self, rect, bgra):
        import win32con
        import win32gui

        c, user, gdi = self.c, self.user, self.gdi
        x, y, width, height = rect

        class BitmapInfo(c.Structure):
            _fields_ = [("size", c.c_uint32), ("width", c.c_int32), ("height", c.c_int32), ("planes", c.c_uint16),
                        ("bits", c.c_uint16), ("compression", c.c_uint32), ("image", c.c_uint32),
                        ("xppm", c.c_int32), ("yppm", c.c_int32), ("used", c.c_uint32), ("important", c.c_uint32)]

        class Blend(c.Structure):
            _fields_ = [("op", c.c_ubyte), ("flags", c.c_ubyte), ("alpha", c.c_ubyte), ("format", c.c_ubyte)]

        class Point(c.Structure):
            _fields_ = [("x", c.c_long), ("y", c.c_long)]

        class Size(c.Structure):
            _fields_ = [("cx", c.c_long), ("cy", c.c_long)]

        screen = user.GetDC(None)
        memory = gdi.CreateCompatibleDC(screen)
        info = BitmapInfo(c.sizeof(BitmapInfo), width, -height, 1, 32, 0, 0, 0, 0, 0, 0)
        bits = c.c_void_p()
        gdi.CreateDIBSection.restype = c.c_void_p
        gdi.CreateDIBSection.argtypes = (c.c_void_p, c.c_void_p, c.c_uint, c.POINTER(c.c_void_p), c.c_void_p,
                                         c.c_uint32)
        bitmap = gdi.CreateDIBSection(memory, c.byref(info), 0, c.byref(bits), None, 0)
        try:
            c.memmove(bits, bgra.ctypes.data, width * height * 4)
            gdi.SelectObject.argtypes = (c.c_void_p, c.c_void_p)
            old = gdi.SelectObject(memory, bitmap)
            user.UpdateLayeredWindow.argtypes = (c.c_void_p, c.c_void_p, c.c_void_p, c.c_void_p, c.c_void_p,
                                                 c.c_void_p, c.c_uint32, c.c_void_p, c.c_uint32)
            user.UpdateLayeredWindow(c.c_void_p(self.hwnd), screen, c.byref(Point(x, y)),
                                     c.byref(Size(width, height)), memory, c.byref(Point(0, 0)), 0,
                                     c.byref(Blend(0, 0, 255, 1)), 2)  # ULW_ALPHA
            gdi.SelectObject(memory, old)
        finally:
            gdi.DeleteObject.argtypes = (c.c_void_p,)
            gdi.DeleteObject(bitmap)
            gdi.DeleteDC.argtypes = (c.c_void_p,)
            gdi.DeleteDC(memory)
            user.ReleaseDC(None, screen)
        win32gui.SetWindowPos(self.hwnd, win32con.HWND_TOPMOST, x, y, width, height,
                              win32con.SWP_NOACTIVATE | win32con.SWP_SHOWWINDOW)

    def hide(self):
        import win32con
        import win32gui

        if self.hwnd:
            win32gui.ShowWindow(self.hwnd, win32con.SW_HIDE)

    def destroy(self):
        import win32gui

        if self.hwnd:
            win32gui.DestroyWindow(self.hwnd)
            self.hwnd = None


class OverlayRenderer:
    """Fire-and-forget queue into one renderer thread. ``push`` never blocks the command lane."""

    def __init__(self, hwnd, *, window_factory=OverlayWindow, geometry=None):
        self.hwnd = hwnd
        self._queue = queue.Queue(maxsize=MAX_EVENTS)
        self._closed = threading.Event()
        self._window_factory = window_factory
        self._geometry = geometry or _geometry
        self.labels = Labels()
        self.dropped = 0
        self.excluded = None
        self._thread = threading.Thread(target=self._run, name="screph-recognition-overlay", daemon=True)
        self._thread.start()

    def push(self, events):
        for event in events:
            try:
                self._queue.put_nowait(event)
            except queue.Full:
                self.dropped += 1

    def close(self):
        self._closed.set()
        self._thread.join(2)

    def _run(self):
        from screph_input.input_devices.windows_coordinates import physical_coordinates

        try:
            with physical_coordinates():
                window = self._window_factory()
                window.create()
                self.excluded = window.excluded
                try:
                    self._loop(window)
                finally:
                    window.destroy()
        except Exception:
            # The overlay is optional. A renderer failure never reaches the owner or the application.
            self._closed.set()

    def _loop(self, window):
        # Drawing costs a busy computer most of a core at ten frames a second: redraw only what changed.
        shown = None
        while not self._closed.is_set():
            now = time.monotonic()
            try:
                while True:
                    self.labels.receive(self._queue.get_nowait(), now)
            except queue.Empty:
                pass
            visible = self.labels.visible(now)
            rect = self._geometry(self.hwnd) if visible else None
            if rect is None:
                if shown is not None:
                    window.hide()
                    shown = None
            elif (wanted := (rect, repr(visible))) != shown:
                drawn = render(visible, rect[2:])
                if drawn is None:
                    window.hide()
                else:
                    (x, y, width, height), pixels = drawn
                    window.show((rect[0] + x, rect[1] + y, width, height), pixels)
                shown = wanted
            _pump()
            self._closed.wait(FRAME_S)


def _pump():
    try:
        import win32gui
        win32gui.PumpWaitingMessages()
    except Exception:
        pass


def _geometry(hwnd):
    """The capture rectangle in physical screen pixels, or None while minimized or hidden."""
    import win32gui
    from screph_capture.win32_targets import get_window_capture_rect

    if not win32gui.IsWindow(hwnd) or win32gui.IsIconic(hwnd) or not win32gui.IsWindowVisible(hwnd):
        return None
    rect = get_window_capture_rect(hwnd)
    return (rect.left, rect.top, rect.width, rect.height) if rect.width > 0 and rect.height > 0 else None


_renderers = {}
_lock = threading.Lock()


def renderer(hwnd):
    with _lock:
        current = _renderers.get(hwnd)
        if current is None or current._closed.is_set():
            current = _renderers[hwnd] = OverlayRenderer(hwnd)
        return current


def close(hwnd):
    with _lock:
        current = _renderers.pop(hwnd, None)
    if current is not None:
        current.close()


def check_events(events):
    """Shape only. Content is validated by the renderer and dropped when it does not fit."""
    return isinstance(events, list) and 0 < len(events) <= MAX_EVENTS and all(isinstance(e, dict) for e in events)
