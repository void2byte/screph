"""Qt-free WGC item lifetime and D3D11 readback in a private MTA worker.

``GraphicsCaptureItem`` is acquired once, subscribed to ``Closed`` once, and
passed itself to every ``CreateCaptureSession``. An HWND is used only to mint
that item and sample advisory window metadata. Stopping/recreating a frame
pipeline never recreates an item from its HWND.

The native timestamp is WGC ``SystemRelativeTime``: QPC time represented as
WinRT TimeSpan's signed count of 100 ns units, converted to nanoseconds. It is
neither UTC nor callback receipt time. Microsoft's screen-capture contract
also requires cropping the texture to ``ContentSize`` because the remainder
is undefined: https://learn.microsoft.com/en-us/windows/apps/develop/media-authoring-processing/screen-capture

BGRA8 follows the premultiplied interpretation used by Microsoft's WGC Win2D
sample and CanvasBitmap.CreateFromDirect3D11Surface. Readback validates that
interpretation and converts to the shared contract's straight-alpha BGRA8:
https://microsoft.github.io/Win2D/WinUI3/html/M_Microsoft_Graphics_Canvas_CanvasBitmap_CreateFromDirect3D11Surface.htm
HDR tone mapping is not provided by this SDR BGRA8 path.

WGC may deliver no new frame for static content. Exactly one last owned frame
can be reused by its unchanged active pipeline, keeping its original native
timestamp. There is no synthetic freshness and no retained native frame or
surface. Full physical geometry, visibility and cursor policy are part of the
pipeline key; stopping, switching, changing that key or any acquisition error
discards the owned cache. The connection samples current metadata and checks
item lifetime before and after both fresh-frame acquisition and such reuse.
"""

from __future__ import annotations

import ctypes as C
import os
import sys
import threading
import time
from dataclasses import dataclass

from . import win32_capture_abi as A
from .contracts import (CaptureBackendError, CaptureBackendUnavailableError,
                        CaptureFramePendingError, CaptureTargetUnavailableError)
from .window_contracts import MAX_WINDOW_FRAME_BYTES, MAX_WINDOW_TEXT_BYTES, validate_frame_boundary

MAX_WINDOWS = 2048
MAX_PUMP_MESSAGES = 4096
FRAMEPOOL_BUFFERS = 2
MAX_WINDOW_DIMENSION = 32768
# A capture request that waits for a newer frame looks at the frame pool this often.
FRAME_WAIT_POLL_SECONDS = .001
MAX_FRAME_WAIT_MS = 1000
# GPU-PV failures included whole zero scanlines and a partially filled tile
# row. Ignore thin transparent borders, never classify a frame by brightness.
_ZERO_BAND_ROWS = 8
_STRAIGHTEN_BLOCK_PIXELS = 65536


@dataclass(frozen=True, slots=True)
class NativeWindow:
    process_id: int
    thread_id: int
    title: str
    class_name: str
    mapped: bool
    minimized: bool
    left: int
    top: int
    width: int
    height: int

    @property
    def geometry(self) -> tuple:
        return (self.left, self.top, self.width, self.height, self.mapped, self.minimized)

    @property
    def identity_hint(self) -> tuple:
        # This can disprove continuity, but never proves HWND lifetime.
        return self.process_id, self.thread_id, self.class_name


@dataclass(frozen=True, slots=True)
class NativeFrame:
    width: int
    height: int
    captured_at_ns: int
    generation: int
    # ``bytes``, or the worker's shared-memory pixels when a frame store is attached.
    pixels: object
    pixel_format: str = "bgra8"


@dataclass(eq=False, slots=True)
class NativeItem:
    hwnd: int
    pointer: A.ComPointer
    closed: threading.Event
    delegate: A.ClosedDelegate
    closed_token: C.c_int64
    identity_hint: tuple
    released: bool = False


@dataclass(slots=True)
class _Pipeline:
    item: NativeItem
    pool: A.ComPointer
    session: A.ComPointer
    width: int
    height: int
    cursor_capture: bool
    generation: int
    geometry: tuple
    staging: A.ComPointer | None = None
    latest: NativeFrame | None = None
    rejected_at_ns: int = 0


def validate_dimensions(width: int, height: int) -> int:
    if (type(width) is not int or type(height) is not int
            or not 0 < width <= MAX_WINDOW_DIMENSION or not 0 < height <= MAX_WINDOW_DIMENSION
            or width * height * 4 > MAX_WINDOW_FRAME_BYTES):
        raise A.failure(CaptureBackendError, "win32_frame_budget_exceeded")
    return width * height * 4


def native_timestamp_ns(duration: int) -> int:
    if type(duration) is not int or not 0 < duration < (2**63 + 99) // 100:
        raise A.failure(CaptureBackendError, "win32_timestamp_invalid")
    return duration * 100


def _pixel_words(flat):
    """Little-endian BGRA pixels as 32-bit words: alpha is the top byte."""
    import numpy as np

    if sys.byteorder != "little" or not flat.flags.c_contiguous or not flat.flags.aligned:
        return None
    return flat.view(np.uint32)


def bgra_is_opaque(flat) -> bool:
    """True when every pixel of a flat ``uint8`` BGRA array has alpha 255."""
    import numpy as np

    words = _pixel_words(flat)
    if words is not None:
        # One contiguous AND over the frame, no scratch: all alphas are 255
        # exactly when the top byte of the reduction is still 255.
        return int(np.bitwise_and.reduce(words)) >> 24 == 255
    return bool((flat[3::4] == 255).all())


def _has_zero_band(flat, width: int) -> bool:
    """Look for consecutive full-width BGRA=0 rows anywhere in packed content."""
    import numpy as np

    # One value per row. Padding has already been removed. OR across all
    # channels keeps black with alpha intact and invalid nonzero RGB visible.
    rows = flat.view(np.uint32).reshape(-1, width)
    length = min(_ZERO_BAND_ROWS, len(rows))
    # Every candidate run intersects this column at least once. Rounded
    # corners and transparent side borders need no second full-frame pass.
    if rows[length // 2::length, width // 2].all():
        return False
    empty = np.bitwise_or.reduce(rows, axis=1) == 0
    return bool(np.lib.stride_tricks.sliding_window_view(empty, length).all(axis=1).any())


def straighten_bgra_array(flat) -> None:
    """Unpremultiply a writable flat ``uint8`` BGRA array in place.

    Opaque pixels are left untouched. Blocks are scanned as 32-bit words, and
    only the partially transparent pixels are widened, at most 65k at a time:
    there are no frame-sized floats and no copy of the frame.
    """
    import numpy as np

    pixels = flat.reshape(-1, 4)
    words = _pixel_words(flat)
    for start in range(0, len(pixels), _STRAIGHTEN_BLOCK_PIXELS):
        block = pixels[start:start + _STRAIGHTEN_BLOCK_PIXELS]
        if words is not None:
            packed = words[start:start + _STRAIGHTEN_BLOCK_PIXELS]
            # Skip whole blocks before allocating indices. Transparent black
            # is already straight, but alpha zero with nonzero RGB is invalid.
            low = int(packed.min())
            if low >= 0xFF000000 or (low == 0 and not packed.max()):
                continue
            mask = packed < np.uint32(0xFF000000)
            if low == 0:
                mask &= packed != 0
        else:
            mask = (block[:, 3] != 255) & block.any(axis=1)
        selected = np.flatnonzero(mask)
        if not len(selected):
            continue
        values = block[selected].astype(np.uint16)
        opacity = values[:, 3:]
        colors = values[:, :3]
        if np.any(colors > opacity):
            raise A.failure(CaptureBackendError, "win32_pixel_format_unsupported")
        block[selected, :3] = ((colors * 255 + opacity // 2) // opacity).astype(np.uint8)


def straight_bgra(pixels: bytes) -> bytes:
    """Unpremultiply only owned, bounded BGRA8 pixels, with bounded scratch space."""
    if (not isinstance(pixels, bytes) or not pixels or len(pixels) % 4
            or len(pixels) > MAX_WINDOW_FRAME_BYTES):
        raise A.failure(CaptureBackendError, "win32_pixel_buffer_invalid")
    # NumPy is already an application dependency, as in the X11 pixel path.
    import numpy as np

    if bgra_is_opaque(np.frombuffer(pixels, dtype=np.uint8)):
        return pixels
    output = bytearray(pixels)
    straighten_bgra_array(np.frombuffer(output, dtype=np.uint8))
    return bytes(output)


def _mapped_rows(mapped: A.MappedResource, width: int, height: int) -> tuple[int, int, int]:
    required = validate_dimensions(width, height)
    pitch = int(mapped.RowPitch)
    if (not mapped.pData or pitch < width * 4
            or pitch * height > MAX_WINDOW_FRAME_BYTES):
        raise A.failure(CaptureBackendError, "win32_pixel_buffer_invalid")
    address = int(mapped.pData)
    # Check pointer arithmetic before crossing into native memory.
    if address + pitch * height > 1 << (C.sizeof(A.PVOID) * 8):
        raise A.failure(CaptureBackendError, "win32_pixel_buffer_invalid")
    return required, pitch, address


def copy_mapped_rows(mapped: A.MappedResource, width: int, height: int) -> bytes:
    required, pitch, address = _mapped_rows(mapped, width, height)
    row_bytes = width * 4
    if pitch == row_bytes:
        return C.string_at(address, required)
    import numpy as np

    # Treat a scanline as one opaque record. Skip pitch padding while
    # copying straight into the final bytes, without a frame-sized bytearray.
    source = (C.c_ubyte * (pitch * height)).from_address(address)
    return np.ndarray((height,), dtype=("V", row_bytes), buffer=source, strides=(pitch,)).tobytes()


def copy_mapped_rows_into(mapped: A.MappedResource, width: int, height: int, target) -> None:
    """Copy the mapped texture once into a writable flat ``uint8`` array of the frame size."""
    import numpy as np

    required, pitch, address = _mapped_rows(mapped, width, height)
    if (target.dtype != np.uint8 or target.ndim != 1 or target.size != required
            or not target.flags.c_contiguous or not target.flags.writeable):
        raise A.failure(CaptureBackendError, "win32_pixel_buffer_invalid")
    row_bytes = width * 4
    if pitch == row_bytes:
        C.memmove(target.ctypes.data, address, required)
        return
    source = np.ctypeslib.as_array((C.c_ubyte * (pitch * height)).from_address(address))
    target.reshape(height, row_bytes)[:] = source.reshape(height, pitch)[:, :row_bytes]


def _release_closed_object(pointer: A.ComPointer | None) -> None:
    if pointer is not None:
        try:
            pointer.close_object()
        except A.HResultError as error:
            if error.value != A.RO_E_CLOSED:
                raise
        finally:
            pointer.release()


class NativeWin32:
    """One thread owns MTA, lifetime hook, retained items and one capture pipeline."""

    def __init__(self, *, frame_store=None):
        if sys.platform != "win32":
            raise A.failure(CaptureBackendUnavailableError, "win32_native_library_missing")
        # Optional worker-owned store: readback then writes pixels straight
        # into its shared block instead of building an owned bytes object.
        self._frame_store = frame_store
        self._thread = threading.get_ident()
        self._apartment = False
        self._closed = False
        self._hook = None
        self._items: dict[int, NativeItem] = {}
        self._active: _Pipeline | None = None
        self._generation = 0
        self._item_factory = self._pool_factory = None
        self._device = self._context = self._winrt_device = None
        try:
            # All names below are Windows system DLLs, loaded by the system-only
            # search path. Neither cwd nor a wheel's native loader is consulted.
            self._combase = C.WinDLL("combase.dll", winmode=0x800)
            self._user32 = C.WinDLL("user32.dll", winmode=0x800)
            self._dwmapi = C.WinDLL("dwmapi.dll", winmode=0x800)
            self._d3d11 = C.WinDLL("d3d11.dll", winmode=0x800)
            self._bind()
            try:
                A.check(self._combase.RoInitialize(1))  # RO_INIT_MULTITHREADED
                self._apartment = True  # S_FALSE still requires RoUninitialize.
            except A.HResultError:
                raise A.failure(CaptureBackendUnavailableError, "win32_com_unavailable") from None
            try:
                supported = self._factory("Windows.Graphics.Capture.GraphicsCaptureSession", A.IID_SESSION_STATICS)
                try:
                    value = A.BOOLEAN()
                    supported.hresult(6, [C.POINTER(A.BOOLEAN)], C.byref(value))
                    if not value.value:
                        raise A.failure(CaptureBackendUnavailableError, "win32_wgc_unavailable")
                finally:
                    supported.release()
                self._item_factory = self._factory("Windows.Graphics.Capture.GraphicsCaptureItem", A.IID_ITEM_INTEROP)
                self._pool_factory = self._factory("Windows.Graphics.Capture.Direct3D11CaptureFramePool", A.IID_FRAMEPOOL_STATICS2)
            except A.HResultError:
                raise A.failure(CaptureBackendUnavailableError, "win32_wgc_unavailable") from None
            self._install_lifetime_hook()
        except (OSError, AttributeError):
            self.close()
            raise A.failure(CaptureBackendUnavailableError, "win32_native_library_missing") from None
        except BaseException:
            self.close()
            raise

    def _bind(self):
        p = C.POINTER
        for library, name, arguments, result in (
            (self._combase, "RoInitialize", [A.UINT], A.HRESULT),
            (self._combase, "RoUninitialize", [], None),
            (self._combase, "WindowsCreateString", [C.c_wchar_p, A.UINT, A.PPVOID], A.HRESULT),
            (self._combase, "WindowsDeleteString", [A.PVOID], A.HRESULT),
            (self._combase, "RoGetActivationFactory", [A.PVOID, p(A.GUID), A.PPVOID], A.HRESULT),
            (self._user32, "IsWindow", [A.PVOID], A.BOOL),
            (self._user32, "IsWindowVisible", [A.PVOID], A.BOOL),
            (self._user32, "IsIconic", [A.PVOID], A.BOOL),
            (self._user32, "GetAncestor", [A.PVOID, A.UINT], A.PVOID),
            (self._user32, "GetWindowLongW", [A.PVOID, A.INT], A.LONG),
            (self._user32, "GetWindowThreadProcessId", [A.PVOID, p(A.DWORD)], A.DWORD),
            (self._user32, "GetWindowTextW", [A.PVOID, C.c_wchar_p, A.INT], A.INT),
            (self._user32, "GetClassNameW", [A.PVOID, C.c_wchar_p, A.INT], A.INT),
            (self._user32, "GetForegroundWindow", [], A.PVOID),
            (self._user32, "EnumWindows", [A.PVOID, C.c_ssize_t], A.BOOL),
            (self._user32, "SetWinEventHook", [A.DWORD, A.DWORD, A.PVOID, A.PVOID,
                                              A.DWORD, A.DWORD, A.DWORD], A.PVOID),
            (self._user32, "UnhookWinEvent", [A.PVOID], A.BOOL),
            (self._user32, "PeekMessageW", [p(A.Message), A.PVOID, A.UINT, A.UINT, A.UINT], A.BOOL),
            (self._user32, "TranslateMessage", [p(A.Message)], A.BOOL),
            (self._user32, "DispatchMessageW", [p(A.Message)], C.c_ssize_t),
            (self._dwmapi, "DwmGetWindowAttribute", [A.PVOID, A.DWORD, A.PVOID, A.DWORD], A.HRESULT),
            (self._d3d11, "D3D11CreateDevice", [A.PVOID, A.UINT, A.PVOID, A.UINT,
                                               p(A.UINT), A.UINT, A.UINT, A.PPVOID,
                                               p(A.UINT), A.PPVOID], A.HRESULT),
            (self._d3d11, "CreateDirect3D11DeviceFromDXGIDevice", [A.PVOID, A.PPVOID], A.HRESULT),
        ):
            A.bind(library, name, arguments, result)

    def _assert_thread(self):
        if threading.get_ident() != self._thread:
            raise A.failure(CaptureBackendUnavailableError, "win32_worker_thread_required")
        if self._closed:
            raise A.failure(CaptureTargetUnavailableError, "win32_connection_closed")

    def _factory(self, name: str, iid: A.GUID) -> A.ComPointer:
        string, pointer = A.PVOID(), A.PVOID()
        A.check(self._combase.WindowsCreateString(name, len(name), C.byref(string)))
        try:
            A.check(self._combase.RoGetActivationFactory(string, C.byref(iid), C.byref(pointer)))
        finally:
            A.check(self._combase.WindowsDeleteString(string))
        return A.ComPointer(pointer)

    def _install_lifetime_hook(self):
        callback_type = A.STDCALL(None, A.PVOID, A.DWORD, A.PVOID,
                                 A.LONG, A.LONG, A.DWORD, A.DWORD)

        def destroyed(_hook, _event, hwnd, object_id, child_id, _thread, _time):
            if object_id == A.OBJID_WINDOW and child_id == A.CHILDID_SELF:
                item = self._items.get(int(hwnd or 0))
                if item is not None:
                    item.closed.set()

        self._hook_callback = callback_type(destroyed)
        # OUTOFCONTEXT=0: callback stays in this worker, with no DLL injection.
        self._hook = self._user32.SetWinEventHook(A.EVENT_OBJECT_DESTROY, A.EVENT_OBJECT_DESTROY,
                                                 None, C.cast(self._hook_callback, A.PVOID), 0, 0, 0)
        if not self._hook:
            raise A.failure(CaptureBackendUnavailableError, "win32_wgc_unavailable")

    def pump_events(self):
        self._assert_thread()
        message = A.Message()
        for _ in range(MAX_PUMP_MESSAGES):
            if not self._user32.PeekMessageW(C.byref(message), None, 0, 0, 1):
                return
            self._user32.TranslateMessage(C.byref(message))
            self._user32.DispatchMessageW(C.byref(message))
        # A bounded pump must not accept a possibly unobserved destruction.
        raise A.failure(CaptureFramePendingError, "win32_frame_pending")

    def client_windows(self) -> list[int]:
        self.pump_events()
        windows = []
        overflow = False
        callback_type = A.STDCALL(A.BOOL, A.PVOID, C.c_ssize_t)

        def collect(hwnd, _parameter):
            nonlocal overflow
            if self._user32.IsWindowVisible(hwnd) and self._user32.GetAncestor(hwnd, 2) == hwnd:
                if len(windows) >= MAX_WINDOWS:
                    overflow = True
                    return 0
                windows.append(int(hwnd))
            return 1

        callback = callback_type(collect)
        if not self._user32.EnumWindows(C.cast(callback, A.PVOID), 0) or overflow:
            raise A.failure(CaptureBackendError, "win32_window_list_unavailable")
        self.pump_events()
        return windows

    def active_window(self) -> int:
        self.pump_events()
        handle = self._user32.GetForegroundWindow()
        return int(self._user32.GetAncestor(handle, 2) or 0) if handle else 0

    def window_info(self, hwnd: int) -> NativeWindow:
        self._assert_thread()
        if not self._user32.IsWindow(hwnd) or self._user32.GetAncestor(hwnd, 2) != hwnd:
            raise A.failure(CaptureTargetUnavailableError, "win32_window_unavailable")
        process = A.DWORD()
        thread = int(self._user32.GetWindowThreadProcessId(hwnd, C.byref(process)))
        if not process.value or not thread:
            raise A.failure(CaptureTargetUnavailableError, "win32_window_unavailable")
        rect, cloaked = A.Rect(), A.DWORD()
        try:
            A.check(self._dwmapi.DwmGetWindowAttribute(hwnd, A.DWMWA_EXTENDED_FRAME_BOUNDS,
                                                       C.byref(rect), C.sizeof(rect)))
            A.check(self._dwmapi.DwmGetWindowAttribute(hwnd, A.DWMWA_CLOAKED,
                                                       C.byref(cloaked), C.sizeof(cloaked)))
        except A.HResultError:
            raise A.failure(CaptureFramePendingError, "win32_geometry_unavailable") from None
        width, height = int(rect.right - rect.left), int(rect.bottom - rect.top)
        if width <= 0 or height <= 0:
            raise A.failure(CaptureFramePendingError, "win32_geometry_unavailable")
        validate_dimensions(width, height)
        # Bounded native reads, followed by the UTF-8 wire-label bound above us.
        title, class_name = C.create_unicode_buffer(MAX_WINDOW_TEXT_BYTES + 1), C.create_unicode_buffer(256)
        self._user32.GetWindowTextW(hwnd, title, len(title))
        self._user32.GetClassNameW(hwnd, class_name, len(class_name))
        return NativeWindow(int(process.value), thread, title.value, class_name.value,
                            bool(self._user32.IsWindowVisible(hwnd)) and not bool(cloaked.value),
                            bool(self._user32.IsIconic(hwnd)), int(rect.left), int(rect.top), width, height)

    def create_item(self, hwnd: int, snapshot: NativeWindow) -> NativeItem:
        self.pump_events()
        if hwnd in self._items:
            raise A.failure(CaptureBackendError, "win32_native_failed")
        pointer = A.PVOID()
        try:
            # This is the only CreateForWindow call in the entire capture path.
            self._item_factory.hresult(3, [A.PVOID, C.POINTER(A.GUID), A.PPVOID],
                                       hwnd, C.byref(A.IID_ITEM), C.byref(pointer))
        except A.HResultError as error:
            if error.value in A.TARGET_HRESULTS:
                raise A.failure(CaptureTargetUnavailableError, "win32_window_unavailable") from None
            raise
        owned = A.ComPointer(pointer)
        closed = threading.Event()
        delegate = A.ClosedDelegate(closed)
        token = C.c_int64()
        subscribed = False
        item = NativeItem(hwnd, owned, closed, delegate, token, snapshot.identity_hint)
        try:
            owned.hresult(8, [A.PVOID, C.POINTER(C.c_int64)], delegate.pointer, C.byref(token))
            subscribed = True
            self._items[hwnd] = item
            self.pump_events()
            self.assert_item(item)
            if self.window_info(hwnd).identity_hint != item.identity_hint:
                raise A.failure(CaptureTargetUnavailableError, "win32_reference_stale")
            return item
        except BaseException:
            self._items.pop(hwnd, None)
            try:
                if subscribed:
                    owned.hresult(9, [C.c_int64], token)
            finally:
                owned.release()
                delegate.release_owner()
                item.released = True
            raise

    def assert_item(self, item: NativeItem):
        self.pump_events()
        if item.released or item.closed.is_set() or self._items.get(item.hwnd) is not item:
            raise A.failure(CaptureTargetUnavailableError, "win32_reference_stale")

    def item_closed(self, item: NativeItem) -> bool:
        # Connection._drain pumps once before checking its bounded claim table.
        # Closed's agile callback can set this event independently at any time.
        self._assert_thread()
        return item.released or item.closed.is_set()

    def release_item(self, item: NativeItem):
        self._assert_thread()
        if item.released:
            return
        failed = False
        try:
            self.suspend_item(item)
        except Exception:
            failed = True
        item.released = True
        item.closed.set()
        if self._items.get(item.hwnd) is item:
            del self._items[item.hwnd]
        try:
            item.pointer.hresult(9, [C.c_int64], item.closed_token)
        except A.HResultError as error:
            if error.value != A.RO_E_CLOSED:
                failed = True
        except Exception:
            failed = True
        finally:
            try:
                item.pointer.release()
            finally:
                item.delegate.release_owner()
        if failed:
            raise A.failure(CaptureBackendError, "win32_native_cleanup_failed")

    def _ensure_device(self):
        if self._device is not None:
            return
        # A guest can explicitly use software D3D11 for the WGC frame pool.
        # Keep the same window claim, frame timestamps and validation in both modes.
        driver = {"hardware": A.D3D_DRIVER_TYPE_HARDWARE, "warp": A.D3D_DRIVER_TYPE_WARP}.get(
            os.environ.get("SCREPH_WGC_D3D_DRIVER", "hardware"))
        if driver is None:
            raise A.failure(CaptureBackendUnavailableError, "win32_d3d_driver_invalid")
        device, context, level = A.PVOID(), A.PVOID(), A.UINT()
        levels = (A.UINT * 3)(0xB000, 0xA100, 0xA000)
        try:
            result = self._d3d11.D3D11CreateDevice(None, driver, None, A.D3D11_CREATE_DEVICE_BGRA_SUPPORT,
                                                  levels, len(levels), A.D3D11_SDK_VERSION,
                                                  C.byref(device), C.byref(level), C.byref(context))
            # Take ownership of every returned interface before testing HRESULT
            # or validating the second output, so partial creation rolls back.
            if device:
                self._device = A.ComPointer(device)
            if context:
                self._context = A.ComPointer(context)
            A.check(result)
            if self._device is None or self._context is None:
                raise A.HResultError(0x80004003)
            multithread = self._context.query(A.IID_MULTITHREAD)
            try:
                multithread.call(5, A.BOOL, [A.BOOL], 1)
                if not multithread.call(6, A.BOOL, []):
                    raise A.HResultError(0x80004005)
            finally:
                multithread.release()
            dxgi = self._device.query(A.IID_DXGI_DEVICE)
            inspectable = None
            try:
                pointer = A.PVOID()
                A.check(self._d3d11.CreateDirect3D11DeviceFromDXGIDevice(dxgi.pointer, C.byref(pointer)))
                inspectable = A.ComPointer(pointer)
                self._winrt_device = inspectable.query(A.IID_DIRECT3D_DEVICE)
            finally:
                dxgi.release()
                if inspectable is not None:
                    inspectable.release()
        except BaseException as error:
            failed = False
            for name in ("_winrt_device", "_context", "_device"):
                owned = getattr(self, name)
                setattr(self, name, None)
                if owned is not None:
                    try:
                        if name == "_winrt_device":
                            _release_closed_object(owned)
                        else:
                            owned.release()
                    except Exception:
                        failed = True
            if failed:
                raise A.failure(CaptureBackendError, "win32_native_cleanup_failed") from None
            if isinstance(error, A.HResultError):
                raise A.failure(CaptureBackendUnavailableError, "win32_d3d_unavailable") from None
            raise

    @staticmethod
    def _set_cursor(session: A.ComPointer, enabled: bool):
        cursor = None
        try:
            cursor = session.query(A.IID_SESSION2)
            cursor.hresult(7, [A.BOOLEAN], int(enabled))
            actual = A.BOOLEAN()
            cursor.hresult(6, [C.POINTER(A.BOOLEAN)], C.byref(actual))
            if bool(actual.value) != enabled:
                raise A.HResultError(0x80004005)
        except A.HResultError:
            raise A.failure(CaptureBackendUnavailableError, "win32_cursor_unavailable") from None
        finally:
            if cursor is not None:
                cursor.release()

    def _start_pipeline(self, item: NativeItem, width: int, height: int, cursor_capture: bool, geometry: tuple):
        self._stop_pipeline()
        self.assert_item(item)
        self._ensure_device()
        # On Windows 10 the item's initial Size can include invisible resize
        # borders. Use the visible DWM bounds, then verify every frame's
        # ContentSize before copying any pixels.
        size = A.SizeInt32(width, height)
        pool = session = None
        try:
            pointer = A.PVOID()
            self._pool_factory.hresult(6, [A.PVOID, A.INT, A.INT, A.SizeInt32, A.PPVOID],
                                        self._winrt_device.pointer, A.DXGI_FORMAT_BGRA8,
                                        FRAMEPOOL_BUFFERS, size, C.byref(pointer))
            pool = A.ComPointer(pointer)
            pointer = A.PVOID()
            # Retained item is the session authority, NEVER a resolved HWND.
            pool.hresult(10, [A.PVOID, A.PPVOID], item.pointer.pointer, C.byref(pointer))
            session = A.ComPointer(pointer)
            self._set_cursor(session, cursor_capture)
            # Preserve the OS default capture border; no borderless access grant.
            self.assert_item(item)
            session.hresult(6, [])
            self._generation += 1
            self._active = _Pipeline(item, pool, session, width, height, cursor_capture,
                                     self._generation, geometry)
        except BaseException:
            try:
                _release_closed_object(session)
            finally:
                _release_closed_object(pool)
            raise

    def _stop_pipeline(self):
        pipeline, self._active = self._active, None
        if pipeline is None:
            return
        pipeline.latest = None
        failed = False
        for owned in (pipeline.session, pipeline.pool):
            try:
                _release_closed_object(owned)
            except A.HResultError as error:
                if error.value != A.RO_E_CLOSED:
                    failed = True
            except Exception:
                failed = True
        if pipeline.staging is not None:
            pipeline.staging.release()
        if failed:
            raise A.failure(CaptureBackendError, "win32_native_cleanup_failed")

    def suspend_item(self, item: NativeItem):
        self._assert_thread()
        if self._active is not None and self._active.item is item:
            self._stop_pipeline()

    def suspend_capture(self):
        """Stop native acquisition/border and drop pixels while retaining items."""
        self._assert_thread()
        self._stop_pipeline()

    def _copy_texture(self, texture, pipeline, width, height, target):
        # A blocking Map synchronizes access to staging, not the contents of
        # a separately produced WGC surface. Always unmap before a recopy.
        box = A.Box(0, 0, 0, width, height, 1)
        staging = pipeline.staging.pointer
        self._context.call(46, None, [A.PVOID, A.UINT, A.UINT, A.UINT, A.UINT,
                                      A.PVOID, A.UINT, C.POINTER(A.Box)],
                           staging, 0, 0, 0, 0, texture.pointer, 0, C.byref(box))
        mapped = A.MappedResource()
        # The parent watchdog owns cancellation and the hard native I/O deadline.
        self._context.hresult(14, [A.PVOID, A.UINT, A.UINT, A.UINT, C.POINTER(A.MappedResource)],
                              staging, 0, A.D3D11_MAP_READ, 0, C.byref(mapped))
        try:
            if target is None:
                return copy_mapped_rows(mapped, width, height)
            copy_mapped_rows_into(mapped, width, height, target)
        finally:
            self._context.call(15, None, [A.PVOID, A.UINT], staging, 0)

    def _read_texture(self, surface: A.ComPointer, width: int, height: int, *, retry_until: float | None):
        """Read a held surface. None means no trustworthy copy could be obtained."""
        import numpy as np

        required = validate_dimensions(width, height)
        access = surface.query(A.IID_DXGI_ACCESS)
        texture = None
        try:
            pointer = A.PVOID()
            access.hresult(3, [C.POINTER(A.GUID), A.PPVOID], C.byref(A.IID_TEXTURE2D), C.byref(pointer))
            texture = A.ComPointer(pointer)
            description = A.TextureDescription()
            texture.call(10, None, [C.POINTER(A.TextureDescription)], C.byref(description))
            if (description.Format != A.DXGI_FORMAT_BGRA8 or description.MipLevels != 1
                    or description.ArraySize != 1 or description.SampleDesc.Count != 1
                    or description.SampleDesc.Quality != 0):
                raise A.failure(CaptureBackendError, "win32_pixel_format_unsupported")
            if description.Width < width or description.Height < height:
                raise A.failure(CaptureFramePendingError, "win32_frame_generation_changed")
            validate_dimensions(int(description.Width), int(description.Height))
            pipeline = self._active
            if pipeline.staging is None:
                target = A.TextureDescription(width, height, 1, 1, A.DXGI_FORMAT_BGRA8,
                                               A.SampleDescription(1, 0), A.D3D11_USAGE_STAGING,
                                               0, A.D3D11_CPU_ACCESS_READ, 0)
                pointer = A.PVOID()
                self._device.hresult(5, [C.POINTER(A.TextureDescription), A.PVOID, A.PPVOID],
                                     C.byref(target), None, C.byref(pointer))
                pipeline.staging = A.ComPointer(pointer)
            # The previous frame can alias the destination. Publish only after
            # validation, and reuse both allocations for the entire readback.
            pipeline.latest = None
            shared = self._frame_store.allocate(required) if self._frame_store is not None else None
            target = shared.array if shared is not None else None
            for attempt in range(2):
                owned = self._copy_texture(texture, pipeline, width, height, target)
                flat = target if target is not None else np.frombuffer(owned, dtype=np.uint8)
                if bgra_is_opaque(flat):
                    return shared if shared is not None else owned
                if not _has_zero_band(flat, width):
                    break
                # Full rows of transparency can be intentional in these windows.
                style = self._user32.GetWindowLongW(pipeline.item.hwnd, A.GWL_EXSTYLE)
                if style & (A.WS_EX_LAYERED | A.WS_EX_NOREDIRECTIONBITMAP):
                    break
                self.assert_item(pipeline.item)
                if attempt or (retry_until is not None and time.perf_counter() >= retry_until):
                    return None
            if shared is None:
                return straight_bgra(owned)
            straighten_bgra_array(flat)
            return shared
        finally:
            if texture is not None:
                texture.release()
            access.release()

    def capture_item(self, item: NativeItem, *, width: int, height: int,
                     cursor_capture: bool, geometry: tuple, after_ns=0, wait_ms=0) -> NativeFrame | None:
        """Acquire one frame; ``wait_ms`` lets the request wait for one newer than ``after_ns``.

        Without a wait, a missing newer frame is reported at once and the caller
        repeats the whole request. With it, the frame pool is polled here until
        the bounded wait ends; the first frame of a new pipeline is awaited too.
        """
        validate_frame_boundary(after_ns)
        if type(wait_ms) is not int or not 0 <= wait_ms <= MAX_FRAME_WAIT_MS:
            raise A.failure(CaptureTargetUnavailableError, "win32_reference_invalid")
        deadline = time.perf_counter() + wait_ms / 1000
        try:
            self.assert_item(item)
            validate_dimensions(width, height)
            if (type(geometry) is not tuple or len(geometry) != 6
                    or any(type(value) is not int for value in geometry[:4])
                    or any(type(value) is not bool for value in geometry[4:])
                    or geometry[2:4] != (width, height) or geometry[4:] != (True, False)):
                raise A.failure(CaptureFramePendingError, "win32_frame_generation_changed")
            active = self._active
            if (active is None or active.item is not item or active.geometry != geometry
                    or active.cursor_capture != cursor_capture):
                self._start_pipeline(item, width, height, cursor_capture, geometry)
                active = self._active
            # At most two surfaces, each copied at most twice. A zero frame
            # wait permits an immediate recopy but no sleep or further poll.
            rejected = False
            while True:
                pending = None
                try:
                    acquired = self._capture_active(active, item, after_ns,
                                                    retry_until=deadline if wait_ms else None)
                except CaptureFramePendingError as error:
                    pending = getattr(error, "code", None)
                    if pending == "win32_frame_incomplete":
                        if rejected or time.perf_counter() >= deadline:
                            raise
                        rejected = True
                        continue
                    if pending != "win32_frame_not_newer":
                        raise
                else:
                    if acquired is not None:
                        active.latest = acquired
                        return acquired
                remaining = deadline - time.perf_counter()
                if remaining > 0:
                    time.sleep(min(FRAME_WAIT_POLL_SECONDS, remaining))
                    if time.perf_counter() < deadline:
                        continue
                if rejected:
                    raise A.failure(CaptureFramePendingError, "win32_frame_incomplete")
                if pending:
                    raise A.failure(CaptureFramePendingError, pending)
                return None
        except BaseException as error:
            if self._active is not None and getattr(error, "code", None) != "win32_frame_not_newer":
                self._active.latest = None
            if isinstance(error, A.HResultError):
                if error.value == A.RO_E_CLOSED:
                    item.closed.set()
                    raise A.failure(CaptureTargetUnavailableError, "win32_reference_stale") from None
                if error.value in A.DEVICE_HRESULTS:
                    raise A.failure(CaptureBackendUnavailableError, "win32_d3d_unavailable") from None
            raise

    def _capture_active(self, active: _Pipeline, item: NativeItem, after_ns, *, retry_until) -> NativeFrame | None:
        frame = surface = None
        try:
            pointer = A.PVOID()
            active.pool.hresult(7, [A.PPVOID], C.byref(pointer))
            if not pointer:
                self.assert_item(item)
                if active.latest is None:
                    # Initial absence is expected asynchronous acquisition, not
                    # an error that should tear down/restart this live pipeline.
                    return None
                if active.latest.captured_at_ns <= after_ns:
                    raise A.failure(CaptureFramePendingError, "win32_frame_not_newer")
                # Static content is an owned previous native image, with its
                # unchanged QPC timestamp. It is not newly captured evidence.
                return active.latest
            frame = A.ComPointer(pointer)
            # Consume at most the fixed pool capacity. Close old frames before
            # readback and keep only the newest checked-out native frame.
            for _ in range(FRAMEPOOL_BUFFERS - 1):
                pointer = A.PVOID()
                active.pool.hresult(7, [A.PPVOID], C.byref(pointer))
                if not pointer:
                    break
                newer = A.ComPointer(pointer)
                try:
                    _release_closed_object(frame)
                finally:
                    frame = newer
            size, duration = A.SizeInt32(), C.c_int64()
            frame.hresult(8, [C.POINTER(A.SizeInt32)], C.byref(size))
            if (size.Width, size.Height) != (active.width, active.height):
                raise A.failure(CaptureFramePendingError, "win32_frame_generation_changed")
            frame.hresult(7, [C.POINTER(C.c_int64)], C.byref(duration))
            captured_at = native_timestamp_ns(int(duration.value))
            if captured_at <= max(after_ns, active.rejected_at_ns):
                self.assert_item(item)
                raise A.failure(CaptureFramePendingError, "win32_frame_not_newer")
            pointer = A.PVOID()
            frame.hresult(6, [A.PPVOID], C.byref(pointer))
            surface = A.ComPointer(pointer)
            pixels = self._read_texture(surface, active.width, active.height, retry_until=retry_until)
            self.assert_item(item)
            if pixels is None:
                active.latest = None
                active.rejected_at_ns = captured_at
                raise A.failure(CaptureFramePendingError, "win32_frame_incomplete")
            return NativeFrame(active.width, active.height, captured_at, active.generation, pixels)
        finally:
            # Surface may reference framepool storage, so release it BEFORE
            # returning the checked-out frame to its pool.
            try:
                if surface is not None:
                    surface.release()
            finally:
                if frame is not None:
                    _release_closed_object(frame)

    def close(self):
        if threading.get_ident() != self._thread:
            raise A.failure(CaptureBackendUnavailableError, "win32_worker_thread_required")
        if self._closed:
            return
        failed = False
        try:
            self._stop_pipeline()
        except Exception:
            failed = True
        for item in list(self._items.values()):
            try:
                self.release_item(item)
            except Exception:
                failed = True
        if self._hook:
            hook, self._hook = self._hook, None
            if not self._user32.UnhookWinEvent(hook):
                failed = True
        for name in ("_winrt_device", "_context", "_device", "_pool_factory", "_item_factory"):
            owned = getattr(self, name)
            setattr(self, name, None)
            if owned is not None:
                try:
                    if name == "_winrt_device":
                        _release_closed_object(owned)
                    else:
                        owned.release()
                except Exception:
                    failed = True
        self._closed = True
        if self._apartment:
            self._apartment = False
            self._combase.RoUninitialize()
        if failed:
            raise A.failure(CaptureBackendError, "win32_native_cleanup_failed")
