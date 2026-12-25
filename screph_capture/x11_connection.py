"""Private-worker X11 window claims and occluded client-surface acquisition.

This module never imports Qt.  Xlib's process-wide error handlers and fatal I/O
behavior are permitted only in the trusted acquisition worker.  A display
connection owns the claim epoch, client event subscriptions and frame pixmaps;
native XIDs and advisory EWMH PIDs do not constitute a live window claim.  A
frame is the selected client rectangle rendered in its nearest redirected
hierarchy, decoded with that provider's visual.  It does not promise isolated
raw client alpha or include unrelated root-level windows.

A compositing window manager redirects windows itself, except one that covers
the whole screen. Such a window, or any window without a compositor, is
redirected here for as long as it is captured; its first frame waits until the
client has drawn again, since what other windows covered was not kept.

The time of a frame is the time of a drawing it contains, as reported by the
DAMAGE extension on the server's monotonic clock. Reading an unchanged window
again keeps the old time, so a frame newer than a boundary proves that the
client has drawn after it.
"""

from __future__ import annotations

import ctypes as C
import os
import re
import select
import sys
import threading
import time
import uuid
from dataclasses import dataclass, replace
from functools import wraps
from typing import Callable

from .contracts import (CaptureBackendError, CaptureBackendUnavailableError,
                        CaptureFramePendingError, CaptureTargetUnavailableError)
from .shared_frame import SharedPixels
from .window_contracts import (MAX_WINDOW_FRAME_BYTES, MAX_WINDOW_TEXT_BYTES, validate_frame_boundary,
                               validate_frame_metadata)
from .x11_pixels import (MAX_CURSOR_PIXELS, CursorImage,
                         X11PixelsError, XImageLayout, convert_ximage,
                         is_opaque_bgrx, make_opaque, overlay_cursor, validate_layout)

MAX_WINDOWS = 2048
MAX_PROPERTY_BYTES = 16384
MAX_QUEUED_EVENTS = 4096
MAX_WINDOW_ANCESTORS = 32
PENDING_RETRY_SECONDS = 0.005

X11_ERROR_CODES = frozenset({
    "x11_worker_required", "x11_worker_thread_required", "x11_native_library_missing",
    "x11_display_unavailable", "x11_composite_unavailable", "x11_damage_unavailable", "x11_cursor_unavailable",
    "x11_window_hierarchy_unsupported",
    "x11_window_list_unavailable", "x11_property_invalid", "x11_reference_invalid",
    "x11_reference_stale", "x11_window_unavailable", "x11_connection_closed",
    "x11_frame_pending", "x11_frame_generation_changed", "x11_frame_budget_exceeded", "x11_frame_not_newer",
    "x11_pixel_format_unsupported", "x11_pixel_buffer_invalid", "x11_cursor_image_invalid",
    "x11_protocol_error", "x11_native_failed", "x11_native_cleanup_failed",
})


def _failure(kind: type[CaptureBackendError], code: str) -> CaptureBackendError:
    if code not in X11_ERROR_CODES:
        code = "x11_native_failed"
    error = kind(code)
    error.code = code
    return error


def _label(text: str) -> str:
    return text.replace("\x00", "").encode("utf-8", errors="replace")[:MAX_WINDOW_TEXT_BYTES].decode("utf-8", errors="ignore")


def _bounded_errors(operation):
    @wraps(operation)
    def bounded(*args, **kwargs):
        try:
            return operation(*args, **kwargs)
        except CaptureBackendError:
            raise
        except _NativeProtocolError:
            raise _failure(CaptureBackendError, "x11_protocol_error") from None
        except X11PixelsError as error:
            raise _failure(CaptureBackendError, error.code) from None
        except Exception:
            raise _failure(CaptureBackendError, "x11_native_failed") from None
    return bounded


def server_time_ns(timestamp: int) -> int:
    """A server timestamp (32-bit monotonic milliseconds) on this process's monotonic clock.

    Cutting the fraction of a millisecond makes the time a lower bound.
    """
    now = time.monotonic_ns() // 1_000_000
    age = (now - timestamp) & 0xFFFFFFFF
    return (now - age if age < 1 << 31 else now) * 1_000_000


class _NotRedirected(Exception):
    """No ancestor of the window keeps its own surface; the caller redirects the window."""


class _NativeProtocolError(Exception):
    def __init__(self, error_code: int, resource_id: int) -> None:
        self.error_code = error_code
        self.resource_id = resource_id
        super().__init__("x11_protocol_error")


@dataclass(frozen=True, slots=True)
class _NativeWindow:
    process_id: int
    title: str
    class_name: str
    mapped: bool
    minimized: bool
    left: int
    top: int
    width: int
    height: int
    depth: int = 24
    visual: int = 0
    border_width: int = 0
    red_mask: int = 0xFF0000
    green_mask: int = 0xFF00
    blue_mask: int = 0xFF
    visual_class: int = 4

    @property
    def geometry(self) -> tuple:
        return (self.left, self.top, self.width, self.height, self.mapped, self.minimized,
                self.depth, self.visual, self.border_width)


@dataclass(frozen=True, slots=True)
class _NativeEvent:
    kind: str
    window: int
    frame_changed: bool = False
    drawn_at_ns: int = 0


@dataclass(slots=True)
class _Claim:
    window: int
    token: str
    snapshot: _NativeWindow | None = None
    geometry_revision: int = 1
    frame_generation: int = 1
    event_revision: int = 0
    backing_signature: tuple | None = None
    # DAMAGE object of a captured window, whether it waits for the next drawing,
    # and the newest drawing it reported.
    damage: int = 0
    armed: bool = False
    drawn_at_ns: int = 0
    # Set while this connection keeps the window redirected.
    redirected_at_ns: int = 0


@dataclass(frozen=True, slots=True)
class _Backing:
    pixmap: int
    provider_id: int
    surface: _NativeWindow
    source_x: int
    source_y: int
    signature: tuple


# Xlib ABI: Window/Atom/Pixmap/Time are unsigned long, Bool is int.  An XEvent
# occupies 24 native longs.  These are public protocol ABI declarations, not a
# dependency on a Python Xlib wrapper.
class _XWindowAttributes(C.Structure):
    _fields_ = [
        ("x", C.c_int), ("y", C.c_int), ("width", C.c_int), ("height", C.c_int),
        ("border_width", C.c_int), ("depth", C.c_int), ("visual", C.c_void_p),
        ("root", C.c_ulong), ("window_class", C.c_int), ("bit_gravity", C.c_int),
        ("win_gravity", C.c_int), ("backing_store", C.c_int),
        ("backing_planes", C.c_ulong), ("backing_pixel", C.c_ulong),
        ("save_under", C.c_int), ("colormap", C.c_ulong), ("map_installed", C.c_int),
        ("map_state", C.c_int), ("all_event_masks", C.c_long),
        ("your_event_mask", C.c_long), ("do_not_propagate_mask", C.c_long),
        ("override_redirect", C.c_int), ("screen", C.c_void_p),
    ]


class _XVisual(C.Structure):
    _fields_ = [("ext_data", C.c_void_p), ("visualid", C.c_ulong), ("visual_class", C.c_int),
                ("red_mask", C.c_ulong), ("green_mask", C.c_ulong), ("blue_mask", C.c_ulong),
                ("bits_per_rgb", C.c_int), ("map_entries", C.c_int)]


class _XErrorEvent(C.Structure):
    _fields_ = [("type", C.c_int), ("display", C.c_void_p), ("resourceid", C.c_ulong),
                ("serial", C.c_ulong), ("error_code", C.c_ubyte),
                ("request_code", C.c_ubyte), ("minor_code", C.c_ubyte)]


class _XAnyEvent(C.Structure):
    _fields_ = [("type", C.c_int), ("serial", C.c_ulong), ("send_event", C.c_int),
                ("display", C.c_void_p), ("window", C.c_ulong)]


class _XStructureEvent(C.Structure):
    _fields_ = _XAnyEvent._fields_[:-1] + [("event", C.c_ulong), ("window", C.c_ulong)]


class _XPropertyEvent(C.Structure):
    _fields_ = _XAnyEvent._fields_ + [("atom", C.c_ulong), ("time", C.c_ulong), ("state", C.c_int)]


class _XDamageNotifyEvent(C.Structure):
    _fields_ = _XAnyEvent._fields_ + [("damage", C.c_ulong), ("level", C.c_int), ("more", C.c_int),
                                      ("timestamp", C.c_ulong), ("area", C.c_short * 4), ("geometry", C.c_short * 4)]


class _XEvent(C.Union):
    _fields_ = [("type", C.c_int), ("any", _XAnyEvent), ("structure", _XStructureEvent),
                ("property", _XPropertyEvent), ("damage", _XDamageNotifyEvent), ("pad", C.c_long * 24)]


class _XShmSegmentInfo(C.Structure):
    _fields_ = [("segment", C.c_ulong), ("shm_id", C.c_int), ("address", C.c_void_p), ("read_only", C.c_int)]


class _XImageFunctions(C.Structure):
    _fields_ = [(name, C.c_void_p) for name in
                ("create_image", "destroy_image", "get_pixel", "put_pixel", "sub_image", "add_pixel")]


class _XImage(C.Structure):
    _fields_ = [
        ("width", C.c_int), ("height", C.c_int), ("xoffset", C.c_int), ("format", C.c_int),
        ("data", C.c_void_p), ("byte_order", C.c_int), ("bitmap_unit", C.c_int),
        ("bitmap_bit_order", C.c_int), ("bitmap_pad", C.c_int), ("depth", C.c_int),
        ("bytes_per_line", C.c_int), ("bits_per_pixel", C.c_int),
        ("red_mask", C.c_ulong), ("green_mask", C.c_ulong), ("blue_mask", C.c_ulong),
        ("obdata", C.c_void_p), ("functions", _XImageFunctions),
    ]


class _XFixesCursorImage(C.Structure):
    _fields_ = [("x", C.c_short), ("y", C.c_short), ("width", C.c_ushort),
                ("height", C.c_ushort), ("xhot", C.c_ushort), ("yhot", C.c_ushort),
                ("cursor_serial", C.c_ulong), ("pixels", C.POINTER(C.c_ulong)),
                ("atom", C.c_ulong), ("name", C.c_char_p)]


class _XResClientIdSpec(C.Structure):
    _fields_ = [("client", C.c_ulong), ("mask", C.c_uint)]


class _XResClientIdValue(C.Structure):
    _fields_ = [("spec", _XResClientIdSpec), ("length", C.c_long), ("value", C.c_void_p)]


class _XRenderDirectFormat(C.Structure):
    _fields_ = [(name, C.c_short) for name in
                ("red", "red_mask", "green", "green_mask", "blue", "blue_mask", "alpha", "alpha_mask")]


class _XRenderPictFormat(C.Structure):
    _fields_ = [("id", C.c_ulong), ("type", C.c_int), ("depth", C.c_int),
                ("direct", _XRenderDirectFormat), ("colormap", C.c_ulong)]


_HANDLER_LOCK = threading.Lock()
_HANDLER_OWNER = None


def _bind(library, name: str, arguments: list, result):
    function = getattr(library, name)
    function.argtypes = arguments
    function.restype = result
    return function


class _NativeX11:
    """Single-thread Xlib adapter with worker-local protocol error trapping."""

    def __init__(self, display_name: str | None) -> None:
        if sys.platform != "linux":
            raise _failure(CaptureBackendUnavailableError, "x11_native_library_missing")
        self._display = None
        self._grabbed = False
        self._errors: list[tuple[int, int]] = []
        self._old_error = self._old_io = None
        self._handlers_installed = False
        self._xfixes = self._xres = self._xrender = self._xshm = None
        self._segment = None
        global _HANDLER_OWNER
        with _HANDLER_LOCK:
            if _HANDLER_OWNER is not None:
                raise _failure(CaptureBackendUnavailableError, "x11_worker_required")
            _HANDLER_OWNER = self
        try:
            self._xlib = C.CDLL("libX11.so.6")
            self._composite = C.CDLL("libXcomposite.so.1")
            self._bind_core()
            error_type = C.CFUNCTYPE(C.c_int, C.c_void_p, C.POINTER(_XErrorEvent))
            io_type = C.CFUNCTYPE(C.c_int, C.c_void_p)

            def protocol_error(_display, event):
                # Xlib forbids X requests/event I/O from this callback.
                if len(self._errors) < 16:
                    self._errors.append((int(event.contents.error_code), int(event.contents.resourceid)))
                return 0

            def io_error(_display):
                # X I/O failure cannot return to Xlib.  Only this private worker exits.
                os._exit(74)

            self._error_callback = error_type(protocol_error)
            self._io_callback = io_type(io_error)
            self._old_error = self._xlib.XSetErrorHandler(C.cast(self._error_callback, C.c_void_p))
            self._old_io = self._xlib.XSetIOErrorHandler(C.cast(self._io_callback, C.c_void_p))
            self._handlers_installed = True
            if display_name is not None and (not isinstance(display_name, str) or "\x00" in display_name
                                             or len(display_name) > 1024):
                raise _failure(CaptureBackendUnavailableError, "x11_display_unavailable")
            self._display = self._xlib.XOpenDisplay(display_name.encode("utf-8") if display_name else None)
            if not self._display:
                raise _failure(CaptureBackendUnavailableError, "x11_display_unavailable")
            self._root = int(self._xlib.XDefaultRootWindow(self._display))
            event, error = C.c_int(), C.c_int()
            if not self._request(lambda: self._composite.XCompositeQueryExtension(
                    self._display, C.byref(event), C.byref(error))):
                raise _failure(CaptureBackendUnavailableError, "x11_composite_unavailable")
            major, minor = C.c_int(), C.c_int()
            if (not self._request(lambda: self._composite.XCompositeQueryVersion(
                    self._display, C.byref(major), C.byref(minor)))
                    or (major.value, minor.value) < (0, 2)):
                raise _failure(CaptureBackendUnavailableError, "x11_composite_unavailable")
            self._damage_event = self._open_damage()
            self._atoms = {}
            for name in ("WINDOW", "ATOM", "CARDINAL", "STRING", "UTF8_STRING", "WM_NAME", "WM_CLASS",
                         "WM_STATE", "_NET_CLIENT_LIST_STACKING", "_NET_CLIENT_LIST", "_NET_ACTIVE_WINDOW",
                         "_NET_WM_NAME", "_NET_WM_STATE", "_NET_WM_STATE_HIDDEN"):
                self._atoms[name] = int(self._request(lambda name=name: self._xlib.XInternAtom(
                    self._display, name.encode("ascii"), 0)))
            self._request(lambda: self._xlib.XSelectInput(self._display, self._root, (1 << 22) | (1 << 19)))
            self._optional_extensions()
        except (OSError, AttributeError):
            self.close()
            raise _failure(CaptureBackendUnavailableError, "x11_native_library_missing") from None
        except BaseException:
            self.close()
            raise

    def _bind_core(self) -> None:
        d, u, i, p = C.c_void_p, C.c_ulong, C.c_int, C.POINTER
        functions = {
            "XOpenDisplay": ([C.c_char_p], d), "XCloseDisplay": ([d], i),
            "XDefaultRootWindow": ([d], u), "XSetErrorHandler": ([d], d),
            "XSetIOErrorHandler": ([d], d), "XSync": ([d, i], i),
            "XFlush": ([d], i), "XConnectionNumber": ([d], i),
            "XInternAtom": ([d, C.c_char_p, i], u), "XSelectInput": ([d, u, C.c_long], i),
            "XGetWindowProperty": ([d, u, u, C.c_long, C.c_long, i, u,
                                    p(u), p(i), p(u), p(u), p(p(C.c_ubyte))], i),
            "XGetWindowAttributes": ([d, u, p(_XWindowAttributes)], i),
            "XTranslateCoordinates": ([d, u, u, i, i, p(i), p(i), p(u)], i),
            "XQueryTree": ([d, u, p(u), p(u), p(p(u)), p(C.c_uint)], i),
            "XEventsQueued": ([d, i], i), "XNextEvent": ([d, p(_XEvent)], i),
            "XFree": ([d], i), "XFreePixmap": ([d, u], i),
            "XGetImage": ([d, u, i, i, C.c_uint, C.c_uint, u, i], p(_XImage)),
            "XDestroyImage": ([p(_XImage)], i), "XGrabServer": ([d], i),
            "XUngrabServer": ([d], i),
            "XGetGeometry": ([d, u, p(u), p(i), p(i), p(C.c_uint), p(C.c_uint),
                              p(C.c_uint), p(C.c_uint)], i),
            "XCreatePixmap": ([d, u, C.c_uint, C.c_uint, C.c_uint], u),
            "XCreateGC": ([d, u, u, d], d), "XFreeGC": ([d, d], i),
            "XSetGraphicsExposures": ([d, d, i], i),
            "XCopyArea": ([d, u, u, d, i, i, C.c_uint, C.c_uint, i, i], i),
        }
        for name, (arguments, result) in functions.items():
            _bind(self._xlib, name, arguments, result)
        for name, arguments, result in (
            ("XCompositeQueryExtension", [d, p(i), p(i)], i),
            ("XCompositeQueryVersion", [d, p(i), p(i)], i),
            ("XCompositeNameWindowPixmap", [d, u], u),
            ("XCompositeRedirectWindow", [d, u, i], None),
            ("XCompositeUnredirectWindow", [d, u, i], None),
        ):
            _bind(self._composite, name, arguments, result)

    def _open_damage(self) -> int:
        """First event number of DAMAGE, which tells when a window was drawn."""
        d, u, i, p = C.c_void_p, C.c_ulong, C.c_int, C.POINTER
        try:
            self._xdamage = C.CDLL("libXdamage.so.1")
        except OSError:
            raise _failure(CaptureBackendUnavailableError, "x11_damage_unavailable") from None
        for name, arguments, result in (
            ("XDamageQueryExtension", [d, p(i), p(i)], i), ("XDamageQueryVersion", [d, p(i), p(i)], i),
            ("XDamageCreate", [d, u, i], u), ("XDamageSubtract", [d, u, u, u], None), ("XDamageDestroy", [d, u], None),
        ):
            _bind(self._xdamage, name, arguments, result)
        event, error, major, minor = i(), i(), i(), i()
        if (not self._request(lambda: self._xdamage.XDamageQueryExtension(self._display, C.byref(event), C.byref(error)))
                or not self._request(lambda: self._xdamage.XDamageQueryVersion(
                    self._display, C.byref(major), C.byref(minor)))):
            raise _failure(CaptureBackendUnavailableError, "x11_damage_unavailable")
        return event.value

    def _optional_extensions(self) -> None:
        d, i, p = C.c_void_p, C.c_int, C.POINTER
        try:
            library = C.CDLL("libXfixes.so.3")
            _bind(library, "XFixesQueryExtension", [d, p(i), p(i)], i)
            _bind(library, "XFixesQueryVersion", [d, p(i), p(i)], i)
            _bind(library, "XFixesGetCursorImage", [d], p(_XFixesCursorImage))
            event, error, major, minor = i(), i(), i(), i()
            if (self._request(lambda: library.XFixesQueryExtension(self._display, C.byref(event), C.byref(error)))
                    and self._request(lambda: library.XFixesQueryVersion(self._display, C.byref(major), C.byref(minor)))
                    and major.value >= 1):
                self._xfixes = library
        except (OSError, AttributeError):
            pass
        try:
            library = C.CDLL("libXRes.so.1")
            _bind(library, "XResQueryExtension", [d, p(i), p(i)], i)
            _bind(library, "XResQueryVersion", [d, p(i), p(i)], i)
            _bind(library, "XResQueryClientIds", [d, C.c_long, p(_XResClientIdSpec),
                                                p(C.c_long), p(p(_XResClientIdValue))], i)
            _bind(library, "XResGetClientPid", [p(_XResClientIdValue)], i)
            _bind(library, "XResClientIdsDestroy", [C.c_long, p(_XResClientIdValue)], None)
            event, error, major, minor = i(), i(), i(), i()
            if (self._request(lambda: library.XResQueryExtension(self._display, C.byref(event), C.byref(error)))
                    and self._request(lambda: library.XResQueryVersion(self._display, C.byref(major), C.byref(minor)))
                    and (major.value, minor.value) >= (1, 2)):
                self._xres = library
        except (OSError, AttributeError):
            pass
        try:
            library = C.CDLL("libXrender.so.1")
            _bind(library, "XRenderQueryExtension", [d, p(i), p(i)], i)
            _bind(library, "XRenderQueryVersion", [d, p(i), p(i)], i)
            _bind(library, "XRenderFindVisualFormat", [d, d], p(_XRenderPictFormat))
            event, error, major, minor = i(), i(), i(), i()
            if (self._request(lambda: library.XRenderQueryExtension(self._display, C.byref(event), C.byref(error)))
                    and self._request(lambda: library.XRenderQueryVersion(self._display, C.byref(major), C.byref(minor)))):
                self._xrender = library
        except (OSError, AttributeError):
            pass
        try:
            library = C.CDLL("libXext.so.6")
            _bind(library, "XShmQueryExtension", [d], i)
            _bind(library, "XShmAttach", [d, p(_XShmSegmentInfo)], i)
            _bind(library, "XShmDetach", [d, p(_XShmSegmentInfo)], i)
            _bind(library, "XShmCreateImage", [d, d, C.c_uint, i, d, p(_XShmSegmentInfo), C.c_uint, C.c_uint], p(_XImage))
            _bind(library, "XShmGetImage", [d, C.c_ulong, p(_XImage), i, i, C.c_ulong], i)
            if self._request(lambda: library.XShmQueryExtension(self._display)):
                self._xshm = library
        except (OSError, AttributeError):
            pass

    def _check_errors(self) -> None:
        if self._errors:
            code, resource = self._errors[0]
            self._errors.clear()
            raise _NativeProtocolError(code, resource)

    def _request(self, operation: Callable):
        if self._grabbed:
            # Bounded geometry replies may receive errors; asynchronous snapshot
            # requests are checked by sync() only after the server is ungrabbed.
            result = operation()
            self._check_errors()
            return result
        self._xlib.XSync(self._display, 0)
        self._check_errors()
        result = operation()
        self._xlib.XSync(self._display, 0)
        self._check_errors()
        return result

    def sync(self) -> None:
        self._xlib.XSync(self._display, 0)
        self._check_errors()

    def _property(self, window: int, name: str, *, format: int, type_name: str,
                  maximum: int = MAX_PROPERTY_BYTES, label_prefix: bool = False):
        actual_type, actual_format, count, remaining = C.c_ulong(), C.c_int(), C.c_ulong(), C.c_ulong()
        pointer = C.POINTER(C.c_ubyte)()
        # XGetWindowProperty lengths are protocol 32-bit units even on LP64.
        try:
            status = self._request(lambda: self._xlib.XGetWindowProperty(
                self._display, window, self._atoms[name], 0, (maximum + 3) // 4,
                0, self._atoms[type_name], C.byref(actual_type), C.byref(actual_format),
                C.byref(count), C.byref(remaining), C.byref(pointer)))
            if status != 0:
                raise _failure(CaptureBackendError, "x11_property_invalid")
            if actual_type.value == 0:
                return None
            if (actual_type.value != self._atoms[type_name] or actual_format.value != format
                    or (remaining.value != 0 and not label_prefix) or count.value * (format // 8) > maximum
                    or (count.value and not pointer)):
                raise _failure(CaptureBackendError, "x11_property_invalid")
            if format == 32:
                values = C.cast(pointer, C.POINTER(C.c_ulong))
                return tuple(int(values[index]) & 0xFFFFFFFF for index in range(count.value))
            return C.string_at(pointer, count.value) if count.value else b""
        finally:
            if pointer:
                self._xlib.XFree(C.cast(pointer, C.c_void_p))

    def client_windows(self) -> list[int]:
        value = self._property(self._root, "_NET_CLIENT_LIST_STACKING", format=32,
                               type_name="WINDOW", maximum=MAX_WINDOWS * 4)
        if value is None:
            value = self._property(self._root, "_NET_CLIENT_LIST", format=32,
                                   type_name="WINDOW", maximum=MAX_WINDOWS * 4)
        if value is None:
            raise _failure(CaptureBackendUnavailableError, "x11_window_list_unavailable")
        return list(dict.fromkeys(window for window in value if window > 0))

    def active_window(self) -> int:
        value = self._property(self._root, "_NET_ACTIVE_WINDOW", format=32, type_name="WINDOW", maximum=4)
        return int(value[0]) if value else 0

    def select_window(self, window: int) -> None:
        self._request(lambda: self._xlib.XSelectInput(self._display, window, (1 << 17) | (1 << 22)))

    def _verified_pid(self, window: int) -> int:
        if self._xres is None:
            return 0
        specification = _XResClientIdSpec(window, 2)  # XRES_CLIENT_ID_PID_MASK
        count, values = C.c_long(), C.POINTER(_XResClientIdValue)()
        try:
            status = self._request(lambda: self._xres.XResQueryClientIds(
                self._display, 1, C.byref(specification), C.byref(count), C.byref(values)))
            if status != 0 or not 0 <= count.value <= 16 or (count.value and not values):
                return 0
            for index in range(count.value):
                value = values[index]
                if value.spec.mask & 2:
                    pid = int(self._xres.XResGetClientPid(C.byref(values[index])))
                    if 0 < pid <= 0x7FFFFFFF:
                        return pid
            return 0
        finally:
            if values:
                self._xres.XResClientIdsDestroy(count.value, values)

    def geometry(self, window: int, previous: _NativeWindow | None = None) -> _NativeWindow:
        if window == self._root:
            raise _failure(CaptureTargetUnavailableError, "x11_window_unavailable")
        attributes = _XWindowAttributes()
        if not self._request(lambda: self._xlib.XGetWindowAttributes(self._display, window, C.byref(attributes))):
            raise _NativeProtocolError(3, window)
        if (attributes.window_class != 1 or attributes.root != self._root
                or attributes.width <= 0 or attributes.height <= 0):
            raise _failure(CaptureTargetUnavailableError, "x11_window_unavailable")
        x, y, child = C.c_int(), C.c_int(), C.c_ulong()
        if not self._request(lambda: self._xlib.XTranslateCoordinates(
                self._display, window, self._root, 0, 0, C.byref(x), C.byref(y), C.byref(child))):
            raise _failure(CaptureTargetUnavailableError, "x11_window_unavailable")
        if not attributes.visual or attributes.border_width < 0:
            raise _failure(CaptureTargetUnavailableError, "x11_window_unavailable")
        visual = C.cast(attributes.visual, C.POINTER(_XVisual)).contents
        return _NativeWindow(previous.process_id if previous else 0, previous.title if previous else "",
                             previous.class_name if previous else "", attributes.map_state == 2,
                             previous.minimized if previous else False,
                             x.value, y.value, attributes.width, attributes.height,
                             attributes.depth, int(attributes.visual), attributes.border_width,
                             int(visual.red_mask), int(visual.green_mask), int(visual.blue_mask), visual.visual_class)

    def window_info(self, window: int) -> _NativeWindow:
        geometry = self.geometry(window)
        title = self._property(window, "_NET_WM_NAME", format=8, type_name="UTF8_STRING", label_prefix=True)
        if title is None:
            title = self._property(window, "WM_NAME", format=8, type_name="STRING", label_prefix=True)
            title_text = (title or b"").decode("latin-1", errors="replace")
        else:
            title_text = title.decode("utf-8", errors="replace")
        window_class = self._property(window, "WM_CLASS", format=8, type_name="STRING", label_prefix=True) or b""
        class_parts = window_class.split(b"\x00", 2)
        class_text = (class_parts[1] if len(class_parts) > 1 else class_parts[0]).decode("latin-1", errors="replace")
        state = self._property(window, "_NET_WM_STATE", format=32, type_name="ATOM")
        wm_state = self._property(window, "WM_STATE", format=32, type_name="WM_STATE", maximum=8)
        minimized = self._atoms["_NET_WM_STATE_HIDDEN"] in (state or ()) or bool(wm_state and wm_state[0] == 3)
        return _NativeWindow(self._verified_pid(window), _label(title_text), _label(class_text),
                             geometry.mapped, minimized, geometry.left, geometry.top, geometry.width, geometry.height,
                             geometry.depth, geometry.visual, geometry.border_width,
                             geometry.red_mask, geometry.green_mask, geometry.blue_mask, geometry.visual_class)

    def drain_events(self) -> list[_NativeEvent]:
        self._xlib.XSync(self._display, 0)
        self._check_errors()
        return self.drain_queued_events()

    def drain_queued_events(self) -> list[_NativeEvent]:
        """Consume only Xlib's already received queue, with no socket/event I/O."""
        result = []
        while self._xlib.XEventsQueued(self._display, 0) > 0:  # QueuedAlready, never blocks
            if len(result) >= MAX_QUEUED_EVENTS:
                raise _failure(CaptureBackendError, "x11_protocol_error")
            event = _XEvent()
            self._xlib.XNextEvent(self._display, C.byref(event))
            if event.type == 28:  # PropertyNotify
                atom = int(event.property.atom)
                result.append(_NativeEvent("property", int(event.property.window),
                                            atom in (self._atoms["_NET_WM_STATE"], self._atoms["WM_STATE"])))
            elif event.type in (17, 18, 19, 21, 22):
                kind = {17: "destroy", 18: "unmap", 19: "map", 21: "reparent", 22: "configure"}[event.type]
                result.append(_NativeEvent(kind, int(event.structure.window), True))
            elif event.type == self._damage_event:
                result.append(_NativeEvent("draw", int(event.any.window),
                                           drawn_at_ns=server_time_ns(int(event.damage.timestamp))))
            else:
                # Count all native events to keep draining bounded.
                result.append(_NativeEvent("other", int(event.any.window)))
        self._check_errors()
        return result

    def wait_events(self, timeout: float) -> None:
        select.select([self._xlib.XConnectionNumber(self._display)], [], [], timeout)

    def watch_drawing(self, window: int) -> int:
        """Report the next drawing in the window once; the present contents count as the first."""
        return int(self._request(lambda: self._xdamage.XDamageCreate(self._display, window, 3)))  # ReportNonEmpty

    def rearm_drawing(self, damage: int) -> None:
        self._request(lambda: self._xdamage.XDamageSubtract(self._display, damage, 0, 0))

    def stop_watching(self, damage: int) -> None:
        self._request(lambda: self._xdamage.XDamageDestroy(self._display, damage))

    def redirect(self, window: int) -> None:
        """Give the window its own surface; the server keeps showing it on the screen (automatic update)."""
        self._request(lambda: self._composite.XCompositeRedirectWindow(self._display, window, 0))

    def unredirect(self, window: int) -> None:
        self._request(lambda: self._composite.XCompositeUnredirectWindow(self._display, window, 0))

    def grab(self) -> None:
        self.sync()
        self._grabbed = True
        try:
            self._xlib.XGrabServer(self._display)
            self._xlib.XSync(self._display, 0)
            self._check_errors()
        except BaseException:
            self.ungrab()
            raise

    def ungrab(self) -> None:
        # Never wait for a reply before releasing a global server grab.
        try:
            self._xlib.XUngrabServer(self._display)
            self._xlib.XFlush(self._display)
        finally:
            self._grabbed = False

    def _name_existing_pixmap(self, window: int) -> int | None:
        # An asynchronously allocated XID is not proof that naming succeeded.
        try:
            pixmap = int(self._request(lambda: self._composite.XCompositeNameWindowPixmap(self._display, window)))
            self.sync()
        except _NativeProtocolError as error:
            if error.error_code == 8:
                return None
            raise
        if not pixmap:
            raise _failure(CaptureFramePendingError, "x11_frame_pending")
        return pixmap

    def free_pixmap(self, pixmap: int) -> None:
        self._request(lambda: self._xlib.XFreePixmap(self._display, pixmap))

    def validate_backing(self, pixmap: int, window: _NativeWindow) -> None:
        root, x, y = C.c_ulong(), C.c_int(), C.c_int()
        width, height, border, depth = C.c_uint(), C.c_uint(), C.c_uint(), C.c_uint()
        if not self._request(lambda: self._xlib.XGetGeometry(
                self._display, pixmap, C.byref(root), C.byref(x), C.byref(y), C.byref(width),
                C.byref(height), C.byref(border), C.byref(depth))):
            raise _failure(CaptureFramePendingError, "x11_frame_pending")
        # Composite backing includes borders.  A partial source copy would leave
        # uninitialized destination pixels, so require the exact backing geometry.
        if (root.value != self._root or depth.value != window.depth or border.value != 0
                or width.value != window.width + 2 * window.border_width
                or height.value != window.height + 2 * window.border_width):
            raise _failure(CaptureFramePendingError, "x11_frame_generation_changed")

    def _parent(self, window: int) -> int:
        root, parent, count = C.c_ulong(), C.c_ulong(), C.c_uint()
        children = C.POINTER(C.c_ulong)()
        try:
            if not self._request(lambda: self._xlib.XQueryTree(
                    self._display, window, C.byref(root), C.byref(parent), C.byref(children), C.byref(count))):
                raise _NativeProtocolError(3, window)
            if (root.value != self._root or not parent.value or parent.value == window
                    or count.value > 65535 or (count.value and not children)):
                raise _failure(CaptureBackendUnavailableError, "x11_window_hierarchy_unsupported")
            return int(parent.value)
        finally:
            if children:
                self._xlib.XFree(C.cast(children, C.c_void_p))

    def _projection(self, client: int, provider: int) -> tuple[int, int]:
        x, y, child = C.c_int(), C.c_int(), C.c_ulong()
        if not self._request(lambda: self._xlib.XTranslateCoordinates(
                self._display, client, provider, 0, 0, C.byref(x), C.byref(y), C.byref(child))):
            raise _failure(CaptureBackendUnavailableError, "x11_window_hierarchy_unsupported")
        return x.value, y.value

    def acquire_backing(self, client: int, window: _NativeWindow) -> _Backing:
        """Fresh nearest named hierarchy, never a root screenshot."""
        current = client
        seen = set()
        signature = []
        for _ in range(MAX_WINDOW_ANCESTORS):
            if current == self._root:
                raise _NotRedirected
            if current in seen:
                raise _failure(CaptureBackendUnavailableError, "x11_window_hierarchy_unsupported")
            seen.add(current)
            try:
                surface = window if current == client else self.geometry(current)
            except CaptureTargetUnavailableError:
                raise _failure(CaptureBackendUnavailableError, "x11_window_hierarchy_unsupported") from None
            if not surface.mapped:
                raise _failure(CaptureFramePendingError, "x11_frame_pending")
            x, y = (0, 0) if current == client else self._projection(client, current)
            # Every intermediate interior must contain the whole selected client.
            # A clipped copy would mix missing/foreign/background pixels into it.
            if x < 0 or y < 0 or x + window.width > surface.width or y + window.height > surface.height:
                raise _failure(CaptureBackendUnavailableError, "x11_window_hierarchy_unsupported")
            signature.append((current, surface.geometry, surface.red_mask, surface.green_mask,
                              surface.blue_mask, surface.visual_class, x, y))
            pixmap = self._name_existing_pixmap(current)
            if pixmap is not None:
                try:
                    self.validate_backing(pixmap, surface)
                    return _Backing(pixmap, current, surface, x + surface.border_width,
                                    y + surface.border_width, tuple(signature))
                except BaseException:
                    self.free_pixmap(pixmap)
                    raise
            current = self._parent(current)
        raise _failure(CaptureBackendUnavailableError, "x11_window_hierarchy_unsupported")

    def copy_snapshot(self, backing: _Backing, window: _NativeWindow) -> int:
        """Queue a full client-area GXcopy under the brief server grab."""
        self.validate_backing(backing.pixmap, backing.surface)
        snapshot = 0
        gc = None
        try:
            snapshot = int(self._request(lambda: self._xlib.XCreatePixmap(
                self._display, self._root, window.width, window.height, backing.surface.depth)))
            if not snapshot:
                raise _failure(CaptureFramePendingError, "x11_frame_pending")
            # Default GC = GXcopy, AllPlanes, no clip mask.  Disable exposure
            # notifications; both drawables are pixmaps, with no window clipping.
            gc = self._request(lambda: self._xlib.XCreateGC(self._display, snapshot, 0, None))
            if not gc:
                raise _failure(CaptureFramePendingError, "x11_frame_pending")
            self._request(lambda: self._xlib.XSetGraphicsExposures(self._display, gc, 0))
            self._request(lambda: self._xlib.XCopyArea(
                self._display, backing.pixmap, snapshot, gc, backing.source_x, backing.source_y,
                window.width, window.height, 0, 0))
            return snapshot
        except BaseException:
            if snapshot:
                self._xlib.XFreePixmap(self._display, snapshot)
            raise
        finally:
            if gc:
                self._xlib.XFreeGC(self._display, gc)

    def _alpha_mask(self, window: _NativeWindow) -> int:
        if window.depth != 32:
            return 0
        if self._xrender is None:
            raise X11PixelsError("x11_pixel_format_unsupported")
        value = self._request(lambda: self._xrender.XRenderFindVisualFormat(self._display, window.visual))
        if not value or value.contents.type != 1 or value.contents.depth != 32:
            raise X11PixelsError("x11_pixel_format_unsupported")
        direct = value.contents.direct
        shift, mask = int(direct.alpha), int(direct.alpha_mask) & 0xFFFF
        if not 0 <= shift < 32:
            raise X11PixelsError("x11_pixel_format_unsupported")
        return mask << shift

    def _layout(self, image: _XImage, window: _NativeWindow) -> tuple[XImageLayout, int]:
        """Validated description of a native image and its exact byte count."""
        if (image.format != 2 or image.width != window.width or image.height != window.height
                or image.depth != window.depth):
            raise _failure(CaptureFramePendingError, "x11_frame_generation_changed")
        if window.visual_class != 4:  # DirectColor/PseudoColor need a colormap decoder.
            raise X11PixelsError("x11_pixel_format_unsupported")
        alpha_mask = self._alpha_mask(window)
        # A pixmap has no visual; XGetImage may leave its color masks zero.
        masks = (window.red_mask, window.green_mask, window.blue_mask)
        for actual, expected in zip((image.red_mask, image.green_mask, image.blue_mask), masks):
            if actual and int(actual) != expected:
                raise X11PixelsError("x11_pixel_format_unsupported")
        layout = XImageLayout(image.width, image.height, image.bits_per_pixel, image.bytes_per_line,
                              image.byte_order, *masks,
                              image.depth, alpha_mask, bool(alpha_mask), image.xoffset)
        return layout, validate_layout(layout)

    def image(self, pixmap: int, window: _NativeWindow) -> tuple[XImageLayout, bytes]:
        if window.width * window.height * 4 > MAX_WINDOW_FRAME_BYTES:
            raise X11PixelsError("x11_frame_budget_exceeded")
        pointer = None
        try:
            pointer = self._request(lambda: self._xlib.XGetImage(
                self._display, pixmap, 0, 0, window.width, window.height, C.c_ulong(-1).value, 2))
            if not pointer or not pointer.contents.data:
                raise _failure(CaptureFramePendingError, "x11_frame_pending")
            layout, required = self._layout(pointer.contents, window)
            return layout, C.string_at(pointer.contents.data, required)
        finally:
            if pointer:
                self._xlib.XDestroyImage(pointer)

    def _attach_segment(self, block) -> bool:
        """Let the server write into the frame store's block; False when it cannot share memory with us."""
        if self._segment is not None and self._segment.shm_id == block.shm_id:
            return True
        self._detach_segment()
        segment = _XShmSegmentInfo(0, block.shm_id, block.address, 0)
        try:
            attached = self._request(lambda: self._xshm.XShmAttach(self._display, C.byref(segment)))
        except _NativeProtocolError:
            attached = False  # Another machine or IPC namespace: pixels travel through the connection.
        if not attached:
            self._xshm = None
            return False
        self._segment = segment
        return True

    def _detach_segment(self) -> None:
        segment, self._segment = self._segment, None
        if segment is not None:
            self._request(lambda: self._xshm.XShmDetach(self._display, C.byref(segment)))

    def shared_image(self, pixmap: int, window: _NativeWindow, frames) -> SharedPixels | None:
        """The frame as opaque BGRA8 in the store's block, written by the server itself (MIT-SHM).

        None when shared memory or this pixel format is not available; ``image``
        then reads the same pixmap through the connection.
        """
        size = window.width * window.height * 4
        if self._xshm is None or window.depth != 24 or size > MAX_WINDOW_FRAME_BYTES:
            return None
        pixels = frames.allocate(size)
        block = frames.block(pixels)
        if not self._attach_segment(block):
            return None
        pointer = None
        try:
            pointer = self._request(lambda: self._xshm.XShmCreateImage(
                self._display, window.visual, window.depth, 2, block.address, C.byref(self._segment),
                window.width, window.height))
            if not pointer:
                return None
            layout, required = self._layout(pointer.contents, window)
            if required != size or not is_opaque_bgrx(layout):
                return None
            if not self._request(lambda: self._xshm.XShmGetImage(
                    self._display, pixmap, pointer, 0, 0, C.c_ulong(-1).value)):
                raise _failure(CaptureFramePendingError, "x11_frame_pending")
        finally:
            if pointer:
                self._xlib.XDestroyImage(pointer)
        make_opaque(pixels.array)
        return pixels

    def cursor_image(self) -> CursorImage:
        if self._xfixes is None:
            raise _failure(CaptureBackendUnavailableError, "x11_cursor_unavailable")
        pointer = None
        try:
            pointer = self._request(lambda: self._xfixes.XFixesGetCursorImage(self._display))
            if not pointer:
                raise _failure(CaptureBackendUnavailableError, "x11_cursor_unavailable")
            image = pointer.contents
            count = int(image.width) * int(image.height)
            if (not 0 < count <= MAX_CURSOR_PIXELS or not image.pixels
                    or image.xhot >= image.width or image.yhot >= image.height):
                raise X11PixelsError("x11_cursor_image_invalid")
            return CursorImage(int(image.x), int(image.y), int(image.width), int(image.height),
                               int(image.xhot), int(image.yhot),
                               tuple(int(image.pixels[index]) & 0xFFFFFFFF for index in range(count)))
        finally:
            if pointer:
                self._xlib.XFree(C.cast(pointer, C.c_void_p))

    def close(self) -> None:
        global _HANDLER_OWNER
        try:
            if self._display:
                display, self._display = self._display, None
                self._xlib.XCloseDisplay(display)
                self._check_errors()
        finally:
            if self._handlers_installed:
                self._xlib.XSetErrorHandler(self._old_error)
                self._xlib.XSetIOErrorHandler(self._old_io)
                self._handlers_installed = False
            with _HANDLER_LOCK:
                if _HANDLER_OWNER is self:
                    _HANDLER_OWNER = None


class X11WindowConnection:
    """Live window authority owned by one private, single-thread acquisition worker."""

    @_bounded_errors
    def __init__(self, *, worker_process: bool = False, display_name: str | None = None, frame_store=None,
                 _native=None) -> None:
        if worker_process is not True:
            raise _failure(CaptureBackendUnavailableError, "x11_worker_required")
        self._thread = threading.get_ident()
        self._authority = uuid.uuid4().hex
        self._closed = False
        self._claims: dict[int, _Claim] = {}
        self._sequence = 0
        # With a frame store the returned pixels are that store's shared-memory
        # token whenever the server could write them there.
        self._frame_store = frame_store
        self._native = _native if _native is not None else _NativeX11(display_name)

    @property
    def authority(self) -> str:
        return self._authority

    def _check_open(self) -> None:
        if threading.get_ident() != self._thread:
            raise _failure(CaptureBackendUnavailableError, "x11_worker_thread_required")
        if self._closed:
            raise _failure(CaptureTargetUnavailableError, "x11_connection_closed")

    def _translate_native_error(self, error: _NativeProtocolError, claim: _Claim | None = None):
        if error.error_code == 3:  # BadWindow also retires the old token.
            if claim is not None and error.resource_id == claim.window:
                self._retire(claim)
                raise _failure(CaptureTargetUnavailableError, "x11_window_unavailable") from None
            if claim is not None:
                self._invalidate_frame(claim)
                raise _failure(CaptureFramePendingError, "x11_frame_generation_changed") from None
            raise _failure(CaptureBackendError, "x11_protocol_error") from None
        if error.error_code in (4, 9) and claim is not None:  # BadPixmap / BadDrawable
            self._invalidate_frame(claim)
            raise _failure(CaptureFramePendingError, "x11_frame_pending") from None
        if error.error_code == 8 and claim is not None:  # Unsettled backing: BadMatch
            self._invalidate_frame(claim)
            raise _failure(CaptureFramePendingError, "x11_frame_generation_changed") from None
        raise _failure(CaptureBackendError, "x11_protocol_error") from None

    def _invalidate_frame(self, claim: _Claim) -> None:
        claim.frame_generation += 1
        claim.geometry_revision += 1

    def _retire(self, claim: _Claim) -> None:
        if self._claims.get(claim.window) is claim:
            del self._claims[claim.window]

    def _apply_events(self, events: list[_NativeEvent]) -> None:
        for event in events:
            claim = self._claims.get(event.window)
            if claim is None:
                continue
            if event.kind == "destroy":
                self._retire(claim)
            elif event.kind == "draw":
                claim.drawn_at_ns = max(claim.drawn_at_ns, event.drawn_at_ns)
                claim.armed = False
            elif event.kind != "other":
                claim.event_revision += 1
                if event.frame_changed:
                    self._invalidate_frame(claim)

    def _drain(self) -> None:
        self._apply_events(self._native.drain_events())

    def _drain_queued(self) -> None:
        self._apply_events(self._native.drain_queued_events())

    def _assert_claim(self, claim: _Claim) -> None:
        if self._claims.get(claim.window) is not claim:
            raise _failure(CaptureTargetUnavailableError, "x11_reference_stale")

    def _update_snapshot(self, claim: _Claim, snapshot: _NativeWindow) -> None:
        if claim.snapshot is not None and claim.snapshot.geometry != snapshot.geometry:
            self._invalidate_frame(claim)
        claim.snapshot = snapshot

    def _snapshot(self, claim: _Claim) -> _NativeWindow:
        for _ in range(3):
            self._drain()
            self._assert_claim(claim)
            revision = claim.event_revision
            try:
                snapshot = self._native.window_info(claim.window)
            except _NativeProtocolError as error:
                self._translate_native_error(error, claim)
            self._drain()
            self._assert_claim(claim)
            if revision == claim.event_revision:
                self._update_snapshot(claim, snapshot)
                return snapshot
        raise _failure(CaptureFramePendingError, "x11_frame_generation_changed")

    def _adopt(self, window: int) -> _Claim:
        self._drain()
        claim = self._claims.get(window)
        if claim is None:
            if len(self._claims) >= MAX_WINDOWS:
                raise _failure(CaptureBackendError, "x11_property_invalid")
            claim = _Claim(window, uuid.uuid4().hex)
            self._claims[window] = claim
            try:
                self._native.select_window(window)
            except _NativeProtocolError as error:
                self._translate_native_error(error, claim)
            except BaseException:
                self._claims.pop(window, None)
                raise
        self._snapshot(claim)
        return claim

    def _reference(self, claim: _Claim) -> dict:
        return {"provider": "x11", "authority": self.authority, "token": claim.token, "native_id": claim.window}

    def _public(self, claim: _Claim, snapshot: _NativeWindow | None = None) -> dict:
        snapshot = snapshot or claim.snapshot
        assert snapshot is not None
        return {"reference": self._reference(claim), "process_id": snapshot.process_id,
                "title": _label(snapshot.title), "class_name": _label(snapshot.class_name),
                "mapped": snapshot.mapped, "minimized": snapshot.minimized,
                "rect": {"left": snapshot.left, "top": snapshot.top, "width": snapshot.width, "height": snapshot.height},
                "geometry_revision": claim.geometry_revision}

    @staticmethod
    def _exclude(value: int | None) -> int | None:
        if value is not None and (type(value) is not int or value <= 0):
            raise _failure(CaptureTargetUnavailableError, "x11_reference_invalid")
        return value

    @_bounded_errors
    def enumerate_windows(self, exclude_process_id: int | None = None) -> list[dict]:
        self._check_open()
        excluded = self._exclude(exclude_process_id)
        self._drain()
        try:
            windows = self._native.client_windows()
            self._drain()
            if len(windows) > MAX_WINDOWS:
                raise _failure(CaptureBackendError, "x11_property_invalid")
            result = []
            for window in dict.fromkeys(windows):
                if type(window) is not int or not 0 < window <= 0xFFFFFFFF:
                    raise _failure(CaptureBackendError, "x11_property_invalid")
                try:
                    claim = self._adopt(window)
                except (CaptureTargetUnavailableError, CaptureFramePendingError):
                    continue  # The EWMH snapshot can race a normal DestroyNotify.
                if excluded is None or (claim.snapshot.process_id > 0 and claim.snapshot.process_id != excluded):
                    result.append(self._public(claim))
            return result
        except _NativeProtocolError as error:
            self._translate_native_error(error)

    @_bounded_errors
    def foreground_window(self, exclude_process_id: int | None = None) -> dict | None:
        self._check_open()
        excluded = self._exclude(exclude_process_id)
        self._drain()
        try:
            window = self._native.active_window()
            self._drain()
            if not window:
                return None
            if type(window) is not int or not 0 < window <= 0xFFFFFFFF:
                raise _failure(CaptureBackendError, "x11_property_invalid")
            claim = self._adopt(window)
            return (None if excluded is not None and claim.snapshot.process_id in (0, excluded)
                    else self._public(claim))
        except _NativeProtocolError as error:
            self._translate_native_error(error)

    def _claim_for_reference(self, reference: dict) -> _Claim:
        self._drain()
        if (not isinstance(reference, dict)
                or set(reference) != {"provider", "authority", "token", "native_id"}
                or reference["provider"] != "x11"
                or not isinstance(reference["authority"], str)
                or re.fullmatch(r"[0-9a-f]{32}", reference["authority"]) is None
                or not isinstance(reference["token"], str)
                or re.fullmatch(r"[0-9a-f]{32}", reference["token"]) is None
                or type(reference["native_id"]) is not int
                or not 0 < reference["native_id"] <= 0xFFFFFFFF):
            raise _failure(CaptureTargetUnavailableError, "x11_reference_invalid")
        claim = self._claims.get(reference["native_id"])
        if reference["authority"] != self.authority or claim is None or reference["token"] != claim.token:
            raise _failure(CaptureTargetUnavailableError, "x11_reference_stale")
        return claim

    @_bounded_errors
    def resolve(self, reference: dict) -> dict:
        self._check_open()
        claim = self._claim_for_reference(reference)
        self._snapshot(claim)
        return self._public(claim)

    @staticmethod
    def _capturable(snapshot: _NativeWindow) -> None:
        if not snapshot.mapped or snapshot.minimized:
            raise _failure(CaptureFramePendingError, "x11_frame_pending")
        if snapshot.width * snapshot.height * 4 > MAX_WINDOW_FRAME_BYTES:
            raise _failure(CaptureBackendError, "x11_frame_budget_exceeded")

    def _release_claim(self, claim: _Claim) -> None:
        """Give up what capturing the window acquired on the server; a vanished window released it itself."""
        releases = []
        if claim.damage:
            releases.append((self._native.stop_watching, claim.damage))
        if claim.redirected_at_ns:
            releases.append((self._native.unredirect, claim.window))
        claim.damage, claim.armed, claim.redirected_at_ns = 0, False, 0
        for release, resource in releases:
            try:
                release(resource)
            except _NativeProtocolError:
                pass

    def _await_drawing(self, claim: _Claim, after_ns: int) -> None:
        """Ask for the next drawing before reading the present one, so none passes unnoticed."""
        try:
            if not claim.damage:
                claim.damage, claim.armed = self._native.watch_drawing(claim.window), True
            elif not claim.armed:
                claim.armed = True  # A report that arrives from here on clears it again.
                self._native.rearm_drawing(claim.damage)
        except _NativeProtocolError:
            self._drain()
            self._assert_claim(claim)  # A window destroyed just now took its DAMAGE object along.
            raise
        self._drain()
        self._assert_claim(claim)
        if claim.drawn_at_ns <= claim.redirected_at_ns:
            raise _failure(CaptureFramePendingError, "x11_frame_pending")
        if claim.drawn_at_ns <= after_ns:
            raise _failure(CaptureFramePendingError, "x11_frame_not_newer")

    def _redirect(self, claim: _Claim) -> None:
        self._native.redirect(claim.window)
        claim.redirected_at_ns = time.monotonic_ns()

    @_bounded_errors
    def capture(self, reference: dict, *, cursor_capture: bool, after_ns=0, wait_ms=0):
        """One frame drawn after ``after_ns``; a pending one is retried for at most ``wait_ms``."""
        self._check_open()
        validate_frame_boundary(after_ns)
        if type(cursor_capture) is not bool:
            raise _failure(CaptureTargetUnavailableError, "x11_reference_invalid")
        claim = self._claim_for_reference(reference)
        deadline = time.monotonic() + wait_ms / 1000
        while True:
            try:
                return self._capture(claim, cursor_capture, after_ns)
            except CaptureFramePendingError as error:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise
                if error.code == "x11_frame_not_newer":
                    self._native.wait_events(remaining)
                else:
                    time.sleep(min(remaining, PENDING_RETRY_SECONDS))

    def _read_pixels(self, pixmap: int, surface: _NativeWindow, snapshot: _NativeWindow, cursor_capture: bool):
        """BGRA8 of a frozen pixmap: the frame store's token, or owned bytes."""
        if self._frame_store is not None and not cursor_capture:
            pixels = self._native.shared_image(pixmap, surface, self._frame_store)
            if pixels is not None:
                return pixels
        layout, data = self._native.image(pixmap, surface)
        # XFixes is an explicitly requested, separate current-pointer sample.
        cursor = self._native.cursor_image() if cursor_capture else None
        pixels = convert_ximage(data, layout)
        if cursor is not None:
            pixels = overlay_cursor(pixels, width=snapshot.width, height=snapshot.height,
                                    left=snapshot.left, top=snapshot.top, cursor=cursor)
        return pixels

    def _capture(self, claim: _Claim, cursor_capture: bool, after_ns: int):
        self._assert_claim(claim)
        self._capturable(self._snapshot(claim))
        grabbed = redirect = False
        native_snapshot = 0
        backing = None
        try:
            self._await_drawing(claim, after_ns)
            drawn_at_ns = claim.drawn_at_ns
            try:
                # Freeze client/WM geometry only while making a server-side copy.
                # No GetImage, cursor reply, event drain or Python conversion here.
                self._native.grab()
                grabbed = True
                # grab()'s final XSync has received preceding DestroyNotify,
                # including destruction followed by reuse of the numeric XID.
                self._drain_queued()
                self._assert_claim(claim)
                snapshot = self._native.geometry(claim.window, claim.snapshot)
                self._update_snapshot(claim, snapshot)
                self._capturable(snapshot)
                backing = self._native.acquire_backing(claim.window, snapshot)
                if claim.backing_signature is not None and claim.backing_signature != backing.signature:
                    self._invalidate_frame(claim)
                claim.backing_signature = backing.signature
                generation = claim.frame_generation
                geometry_revision = claim.geometry_revision
                native_snapshot = self._native.copy_snapshot(backing, snapshot)
            except _NotRedirected:
                redirect = True
            finally:
                if grabbed:
                    self._native.ungrab()  # UngrabServer + XFlush, with no preceding XSync.
                    grabbed = False
            if redirect:
                self._redirect(claim)
                raise _failure(CaptureFramePendingError, "x11_frame_pending")
            self._native.sync()  # Confirm the async snapshot copy only after ungrab.
            surface = replace(backing.surface, width=snapshot.width, height=snapshot.height)
            pixels = self._read_pixels(native_snapshot, surface, snapshot, cursor_capture)
            # A move or resize during the read arrives as an event; an ancestor's
            # move shows only in the geometry. Labels cannot invalidate pixels.
            self._drain()
            self._assert_claim(claim)
            self._update_snapshot(claim, self._native.geometry(claim.window, claim.snapshot))
            if claim.frame_generation != generation or claim.geometry_revision != geometry_revision:
                raise _failure(CaptureFramePendingError, "x11_frame_generation_changed")
        except _NativeProtocolError as error:
            self._translate_native_error(error, claim)
        except X11PixelsError as error:
            raise _failure(CaptureBackendError, error.code) from None
        finally:
            if grabbed:
                self._native.ungrab()
            cleanup_error = None
            for pixmap in (native_snapshot, backing.pixmap if backing is not None else 0):
                if not pixmap:
                    continue
                try:
                    self._native.free_pixmap(pixmap)
                except _NativeProtocolError as error:
                    if error.error_code != 4 and cleanup_error is None:
                        cleanup_error = error
                except Exception as error:
                    if cleanup_error is None:
                        cleanup_error = error
            if isinstance(cleanup_error, _NativeProtocolError):
                self._translate_native_error(cleanup_error, claim)
            if cleanup_error is not None:
                raise _failure(CaptureBackendError, "x11_native_cleanup_failed") from None
        self._sequence += 1
        metadata = {"window": self._public(claim, snapshot), "sequence": self._sequence,
                    "captured_at_ns": drawn_at_ns, "width": snapshot.width, "height": snapshot.height,
                    "stride": snapshot.width * 4, "pixel_format": "bgra8"}
        validate_frame_metadata(metadata, len(pixels))
        return metadata, pixels

    @_bounded_errors
    def suspend_capture(self) -> None:
        """Keep live claims; give back the drawing reports and own redirections of captured windows."""
        self._check_open()
        for claim in self._claims.values():
            self._release_claim(claim)

    def close(self) -> None:
        if threading.get_ident() != self._thread:
            raise _failure(CaptureBackendUnavailableError, "x11_worker_thread_required")
        if self._closed:
            return
        self._closed = True
        failed = False
        try:
            self._drain()
        except Exception:
            failed = True
        finally:
            self._claims.clear()
            try:
                # Closing Display also releases any pixmap whose rollback failed.
                self._native.close()
            except Exception:
                failed = True
        if failed:
            raise _failure(CaptureBackendError, "x11_native_cleanup_failed")
