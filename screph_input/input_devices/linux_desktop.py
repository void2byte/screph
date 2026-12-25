"""X11 desktop observation for input: pointer, monitors, windows, held controls and the keyboard.

Everything is read through one connection per process; only ``activate_window``
asks the window manager for something. XWayland is not a global desktop API.
"""

from __future__ import annotations

from contextlib import contextmanager
import os
import re
import struct
import threading
import time

from screph_process.linux_x11 import BAD_WINDOW, WINDOW, X11Connection, X11Error, X11RequestError, monitors
from screph_process.platform_support import is_linux_x11_session

from .errors import InputEmulationError

# Local Xlib/Xtrans address forms only. A nested server or Unix relay can still
# use one of these addresses; target/seat acceptance needs separate qualification.
_LOCAL_DISPLAY = re.compile(r"(?:unix/?)?:[0-9]+(?:\.[0-9]+)?")
# The server counts milliseconds since the last input; the moment derived from it
# jitters by the time the answer travels. A smaller shift is not a new input.
_ACTIVITY_JITTER_MS = 40
_VIRTUAL_CORE_POINTER = 2
_BUTTON_NUMBERS = {"left": 1, "middle": 2, "right": 3, "x1": 8, "x2": 9}
_MODIFIER_MASK = 1 | 4 | 8  # Shift, Control, Mod1 (Alt)

_lock = threading.Lock()
_connection: X11Connection | None = None
_connection_key = None
_last_activity: int | None = None


def require_x11_session() -> None:
    if os.environ.get("WAYLAND_DISPLAY") or os.environ.get("XDG_SESSION_TYPE", "").lower() == "wayland":
        raise InputEmulationError("Wayland global input coordinates are unavailable; XWayland cannot locate the full desktop")
    if not is_linux_x11_session():
        raise InputEmulationError("Linux desktop input coordinates require an active X11 DISPLAY")
    if _LOCAL_DISPLAY.fullmatch(os.environ.get("DISPLAY", "")) is None:
        raise InputEmulationError(
            "Linux input requires a local Unix X11 DISPLAY; network and SSH-forwarded "
            "display addresses cannot target local input devices"
        )


@contextmanager
def desktop_connection():
    """The process's X11 connection. A lost one is dropped, so a restarted server can be used again."""
    global _connection, _connection_key
    require_x11_session()
    key = os.getpid(), os.environ["DISPLAY"], os.environ.get("XAUTHORITY")
    with _lock:
        if _connection is None or _connection_key != key:
            # A connection inherited through fork belongs to the parent: never close it here.
            if _connection is not None and _connection_key[0] == key[0]:
                _connection.close()
            _connection = None
            try:
                _connection = X11Connection()
            except X11Error as exc:
                raise InputEmulationError(str(exc)) from exc
            _connection_key = key
        connection = _connection
    try:
        yield connection
    except X11RequestError as exc:
        raise InputEmulationError(str(exc)) from exc
    except X11Error as exc:
        with _lock:
            if _connection is connection:
                _connection = None
        raise InputEmulationError(f"X11 desktop observation failed: {exc}") from exc


def cursor_position() -> tuple[int, int]:
    with desktop_connection() as x11:
        reply = x11.request(38, struct.pack("<I", x11.root))  # QueryPointer
        if not reply[1]:
            raise InputEmulationError("Cursor belongs to another X11 screen; global coordinates are ambiguous")
        return struct.unpack_from("<hh", reply, 16)


def _pointer_state(x11) -> tuple[int, int]:
    """(held buttons as a mask with bit N for button N, effective modifiers) of the desktop pointer."""
    reply = x11.request(x11.extension("XInputExtension"),
                        struct.pack("<IHH", x11.root, _VIRTUAL_CORE_POINTER, 0), data=40)  # XIQueryPointer
    words, = struct.unpack_from("<H", reply, 34)
    modifiers, = struct.unpack_from("<I", reply, 48)
    return int.from_bytes(reply[56:56 + 4 * words], "little"), modifiers


def _input_activity(x11) -> int:
    """Desktop clock value (ms) of the last keyboard or mouse input, stable while there is none."""
    global _last_activity
    reply = x11.request(x11.extension("MIT-SCREEN-SAVER"), struct.pack("<I", x11.root), data=1)  # QueryInfo
    idle, = struct.unpack_from("<I", reply, 16)
    moment = time.monotonic_ns() // 1_000_000 - idle
    with _lock:
        if _last_activity is None or abs(moment - _last_activity) > _ACTIVITY_JITTER_MS:
            _last_activity = moment
        return _last_activity


def idle_seconds() -> float:
    with desktop_connection() as x11:
        return max(0.0, time.monotonic_ns() / 1e9 - _input_activity(x11) / 1000.0)


def input_activity() -> tuple[int, bool]:
    """(opaque last-input moment, whether a mouse button, Shift, Ctrl or Alt is held)."""
    with desktop_connection() as x11:
        activity = _input_activity(x11)
        buttons, modifiers = _pointer_state(x11)
        return activity, bool(buttons or modifiers & _MODIFIER_MASK)


def focus_controls_held() -> bool:
    with desktop_connection() as x11:
        return bool(_pointer_state(x11)[0] or any(x11.request(44)[8:40]))  # QueryKeymap


def mouse_button_held(button: str) -> bool:
    with desktop_connection() as x11:
        return bool(_pointer_state(x11)[0] >> _BUTTON_NUMBERS[button] & 1)


def list_monitors() -> list[dict]:
    with desktop_connection() as x11:
        found = monitors(x11)
    return sorted(({"id": name, "handle": name, "name": name, "rect": (x, y, x + width, y + height),
                    "width": width, "height": height, "is_primary": primary}
                   for name, (x, y, width, height), primary in found),
                  key=lambda item: (*item["rect"][:2], item["id"]))


def window_monitor(window: int) -> str | None:
    """Identity of the monitor holding the largest part of a window; None when it is gone or off-screen."""
    with desktop_connection() as x11:
        try:
            width, height = struct.unpack_from("<HH", x11.request(14, struct.pack("<I", window)), 16)  # GetGeometry
            left, top = struct.unpack_from("<hh", x11.request(
                40, struct.pack("<IIhh", window, x11.root, 0, 0)), 12)  # TranslateCoordinates
        except X11RequestError:
            return None

    def visible(rect):
        return (max(0, min(left + width, rect[2]) - max(left, rect[0]))
                * max(0, min(top + height, rect[3]) - max(top, rect[1])))

    best = max(list_monitors(), key=lambda item: visible(item["rect"]))
    return best["id"] if visible(best["rect"]) else None


def _process_start(pid: int) -> int:
    """Start time of a process in kernel ticks: tells a reused process number apart."""
    try:
        with open(f"/proc/{pid}/stat", encoding="ascii", errors="replace") as stream:
            return int(stream.read().rpartition(")")[2].split()[19])
    except (OSError, ValueError, IndexError):
        return 0


def _window_identity(x11, window: int):
    try:
        x11.request(3, struct.pack("<I", window))  # GetWindowAttributes: BadWindow when it is gone
        reply = x11.request(x11.extension("X-Resource"), struct.pack("<III", 1, window, 2), data=4)  # QueryClientIds
    except X11RequestError as exc:
        if exc.code == BAD_WINDOW:
            return None
        raise
    # The server's own record of the client, also for a program inside a Proton
    # container. _NET_WM_PID is only what the program says about itself.
    count, = struct.unpack_from("<I", reply, 8)
    offset, pid = 32, 0
    for _ in range(count):
        _client, mask, length = struct.unpack_from("<III", reply, offset)
        if mask & 2 and length >= 4:
            pid, = struct.unpack_from("<I", reply, offset + 12)
        offset += 12 + (length + 3) // 4 * 4
    start = _process_start(pid) if pid else 0
    return (window, pid, start) if start else None


def window_identity(window):
    """(window, process, process start) or None when the window vanished or its process is unknown."""
    if not window:
        return None
    with desktop_connection() as x11:
        return _window_identity(x11, int(window))


def _active_window(x11) -> int:
    value = x11.get_property(x11.root, "_NET_ACTIVE_WINDOW", WINDOW, maximum=4)
    return value[0] if value else 0


def foreground_identity():
    """Identity of the window the window manager reports as active (EWMH)."""
    with desktop_connection() as x11:
        window = _active_window(x11)
        return _window_identity(x11, window) if window else None


def activate_window(identity, *, timeout: float = 3.0, checkpoint=None) -> bool:
    """Ask the window manager to activate exactly this window; True once it reports it active.

    ``identity`` is a ``window_identity`` value: a reused window or process number
    is refused. The request is sent once; Wine and Proton windows take the focus
    through the window manager like any other managed window.
    """
    with desktop_connection() as x11:
        window = identity[0]
        if _window_identity(x11, window) != tuple(identity):
            raise InputEmulationError(f"Window 0x{window:x} no longer belongs to the selected process")
        supported = x11.get_property(x11.root, "_NET_SUPPORTED") or ()
        if x11.atom("_NET_ACTIVE_WINDOW") not in supported:
            raise InputEmulationError("The window manager cannot activate windows on request (_NET_ACTIVE_WINDOW)")
        active = _active_window(x11)
        if active == window:
            return True
        # Source indication 2: the request comes from a tool the user controls.
        event = struct.pack("<BBHII5I", 33, 32, 0, window, x11.atom("_NET_ACTIVE_WINDOW"), 2, 0, active, 0, 0)
        x11.request(25, struct.pack("<II", x11.root, 1 << 19 | 1 << 20) + event, reply=False)  # SendEvent
        deadline = time.monotonic() + timeout
        while True:
            if checkpoint is not None:
                checkpoint()
            if _active_window(x11) == window:
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.02)
