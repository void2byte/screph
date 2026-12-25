"""Small, explicit Windows SDK ABI for the isolated window capture worker.

Declarations were checked against the public Windows SDK 10.0.26100.0:
``windows.graphics.capture.idl/.h``, ``windows.graphics.capture.interop.h``,
``windows.graphics.directx.direct3d11.interop.h``, ``d3d11.h``, ``d3d11_4.h``,
``dxgi.h``, ``objidl.h`` and ``WinUser.h``. No SDK, generated COM bindings,
compiler or third party DLL is required at runtime. Importing this module
neither loads a Windows library nor initializes a COM apartment.
"""

from __future__ import annotations

import ctypes as C
import threading
import uuid

from .contracts import CaptureBackendError


WIN32_ERROR_CODES = frozenset({
    "win32_worker_required", "win32_worker_thread_required",
    "win32_native_library_missing", "win32_wgc_unavailable",
    "win32_com_unavailable", "win32_d3d_unavailable", "win32_d3d_driver_invalid",
    "win32_cursor_unavailable", "win32_window_list_unavailable",
    "win32_reference_invalid", "win32_reference_stale",
    "win32_window_unavailable", "win32_connection_closed",
    "win32_claim_limit_exceeded", "win32_geometry_unavailable",
    "win32_frame_pending", "win32_frame_generation_changed", "win32_frame_not_newer",
    "win32_frame_budget_exceeded", "win32_pixel_format_unsupported",
    "win32_pixel_buffer_invalid", "win32_timestamp_invalid", "win32_frame_incomplete",
    "win32_native_failed", "win32_native_cleanup_failed",
})


def failure(kind: type[CaptureBackendError], code: str) -> CaptureBackendError:
    if code not in WIN32_ERROR_CODES:
        code = "win32_native_failed"
    error = kind(code)
    error.code = code
    return error


# Windows LONG/ULONG/HRESULT remain 32 bit on every host; c_long on Unix does
# not. Fixed-width declarations also make the import-only ABI tests portable.
HRESULT = C.c_int32
UINT = ULONG = DWORD = C.c_uint32
INT = BOOL = LONG = C.c_int32
BOOLEAN = C.c_ubyte
PVOID = C.c_void_p
PPVOID = C.POINTER(PVOID)
STDCALL = getattr(C, "WINFUNCTYPE", C.CFUNCTYPE)


class GUID(C.Structure):
    _fields_ = [("Data1", DWORD), ("Data2", C.c_uint16),
                ("Data3", C.c_uint16), ("Data4", C.c_ubyte * 8)]

    def __init__(self, value: str):
        super().__init__()
        C.memmove(C.byref(self), uuid.UUID(value).bytes_le, 16)


IID_UNKNOWN = GUID("00000000-0000-0000-c000-000000000046")
IID_AGILE = GUID("94ea2b94-e9cc-49e0-c0ff-ee64ca8f5b90")
IID_CLOSABLE = GUID("30d5a829-7fa4-4026-83bb-d75bae4ea99e")
IID_ITEM = GUID("79c3f95b-31f7-4ec2-a464-632ef5d30760")
IID_ITEM_INTEROP = GUID("3628e81b-3cac-4c60-b7f4-23ce0e0c3356")
# SDK's instantiated TypedEventHandler<GraphicsCaptureItem, IInspectable>.
IID_ITEM_CLOSED = GUID("e9c610c0-a68c-5bd9-8021-8589346eeee2")
IID_FRAMEPOOL_STATICS2 = GUID("589b103f-6bbc-5df5-a991-02e28b3b66d5")
IID_SESSION_STATICS = GUID("2224a540-5974-49aa-b232-0882536f4cb5")
IID_SESSION2 = GUID("2c39ae40-7d2e-5044-804e-8b6799d4cf9e")
IID_DXGI_DEVICE = GUID("54ec77fa-1377-44e6-8c32-88fd5f44c84c")
IID_DIRECT3D_DEVICE = GUID("a37624ab-8d5f-4650-9d3e-9eae3d9bc670")
IID_DXGI_ACCESS = GUID("a9b3d012-3df2-4ee3-b8d1-8695f457d3c1")
IID_TEXTURE2D = GUID("6f15aaf2-d208-4e89-9ab4-489535d34f9c")
IID_MULTITHREAD = GUID("9b7e4e00-342c-4106-a19f-4f2704f689f0")

E_NOINTERFACE = 0x80004002
RO_E_CLOSED = 0x80000013
TARGET_HRESULTS = frozenset({RO_E_CLOSED, 0x80070005, 0x80070057, 0x80070578})
DEVICE_HRESULTS = frozenset({0x887A0005, 0x887A0006, 0x887A0007})

DXGI_FORMAT_BGRA8 = 87
D3D_DRIVER_TYPE_HARDWARE = 1
D3D_DRIVER_TYPE_WARP = 5
D3D11_CREATE_DEVICE_BGRA_SUPPORT = 0x20
D3D11_SDK_VERSION = 7
D3D11_USAGE_STAGING = 3
D3D11_CPU_ACCESS_READ = 0x20000
D3D11_MAP_READ = 1
DWMWA_EXTENDED_FRAME_BOUNDS = 9
DWMWA_CLOAKED = 14
GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_NOREDIRECTIONBITMAP = 0x00200000
EVENT_OBJECT_DESTROY = 0x8001
OBJID_WINDOW = CHILDID_SELF = 0


class SizeInt32(C.Structure):
    _fields_ = [("Width", INT), ("Height", INT)]


class Rect(C.Structure):
    _fields_ = [("left", LONG), ("top", LONG), ("right", LONG), ("bottom", LONG)]


class Point(C.Structure):
    _fields_ = [("x", LONG), ("y", LONG)]


class Message(C.Structure):
    _fields_ = [("hwnd", PVOID), ("message", UINT), ("wParam", C.c_size_t),
                ("lParam", C.c_ssize_t), ("time", DWORD), ("pt", Point)]


class SampleDescription(C.Structure):
    _fields_ = [("Count", UINT), ("Quality", UINT)]


class TextureDescription(C.Structure):
    _fields_ = [("Width", UINT), ("Height", UINT), ("MipLevels", UINT),
                ("ArraySize", UINT), ("Format", UINT),
                ("SampleDesc", SampleDescription), ("Usage", UINT),
                ("BindFlags", UINT), ("CPUAccessFlags", UINT), ("MiscFlags", UINT)]


class MappedResource(C.Structure):
    _fields_ = [("pData", PVOID), ("RowPitch", UINT), ("DepthPitch", UINT)]


class Box(C.Structure):
    _fields_ = [(name, UINT) for name in ("left", "top", "front", "right", "bottom", "back")]


class HResultError(Exception):
    """Private numeric error; public worker failures never serialize native text."""

    def __init__(self, value: int):
        self.value = int(value) & 0xFFFFFFFF
        super().__init__("win32_native_failed")


def check(result: int) -> None:
    if int(result) & 0x80000000:
        raise HResultError(result)


def bind(library, name: str, arguments: list, result):
    function = getattr(library, name)
    function.argtypes = arguments
    function.restype = result
    return function


class ComPointer:
    """Owns exactly one COM reference and releases it on the owner thread.

    There is deliberately no destructor doing apartment-sensitive native work.
    The native worker closes every pointer explicitly, including rollback.
    """

    def __init__(self, pointer):
        address = pointer.value if isinstance(pointer, PVOID) else pointer
        if not address:
            raise HResultError(0x80004003)  # E_POINTER
        self.pointer = PVOID(address)
        self._methods = {}

    def call(self, slot: int, result, arguments: list, *values):
        if not self.pointer:
            raise HResultError(RO_E_CLOSED)
        key = (slot, result, *arguments)
        function = self._methods.get(key)
        if function is None:
            vtable = C.cast(self.pointer, C.POINTER(C.POINTER(PVOID))).contents
            function = STDCALL(result, PVOID, *arguments)(vtable[slot])
            self._methods[key] = function
        return function(self.pointer, *values)

    def hresult(self, slot: int, arguments: list, *values):
        check(self.call(slot, HRESULT, arguments, *values))

    def query(self, iid: GUID) -> ComPointer:
        pointer = PVOID()
        self.hresult(0, [C.POINTER(GUID), PPVOID], C.byref(iid), C.byref(pointer))
        return ComPointer(pointer)

    def close_object(self) -> None:
        closable = self.query(IID_CLOSABLE)
        try:
            closable.hresult(6, [])
        finally:
            closable.release()

    def release(self) -> None:
        if self.pointer:
            try:
                self.call(2, ULONG, [])
            finally:
                self.pointer = PVOID()
                self._methods.clear()


_QUERY = STDCALL(HRESULT, PVOID, C.POINTER(GUID), PPVOID)
_REFCOUNT = STDCALL(ULONG, PVOID)
_INVOKE = STDCALL(HRESULT, PVOID, PVOID, PVOID)


class _DelegateVtable(C.Structure):
    _fields_ = [("QueryInterface", _QUERY), ("AddRef", _REFCOUNT),
                ("Release", _REFCOUNT), ("Invoke", _INVOKE)]


class _DelegateInstance(C.Structure):
    _fields_ = [("vtable", C.POINTER(_DelegateVtable))]


# An event source can retain a delegate after Python's item reference has been
# dropped. Keep its executable ctypes callbacks alive until native Release(0).
_LIVE_DELEGATES: dict[int, ClosedDelegate] = {}
_DELEGATE_LOCK = threading.RLock()


class ClosedDelegate:
    """Agile Closed handler; Invoke only sets a Python event, never calls COM."""

    def __init__(self, closed: threading.Event):
        self._closed = closed
        self._references = 1  # Python owner's COM reference.
        self._owner_released = False
        self._callbacks = (_QUERY(self._query), _REFCOUNT(self._add_ref),
                           _REFCOUNT(self._release), _INVOKE(self._invoke))
        self._vtable = _DelegateVtable(*self._callbacks)
        self._instance = _DelegateInstance(C.pointer(self._vtable))
        self.pointer = C.cast(C.pointer(self._instance), PVOID)
        self._iids = {bytes(iid) for iid in (IID_UNKNOWN, IID_AGILE, IID_ITEM_CLOSED)}
        with _DELEGATE_LOCK:
            _LIVE_DELEGATES[self.pointer.value] = self

    def _query(self, _this, iid, output):
        if not output:
            return C.c_int32(0x80004003).value
        output[0] = None
        if iid and bytes(iid.contents) in self._iids:
            output[0] = self.pointer.value
            self._add_ref(_this)
            return 0
        return C.c_int32(E_NOINTERFACE).value

    def _add_ref(self, _this):
        with _DELEGATE_LOCK:
            self._references += 1
            return self._references

    def _release(self, _this):
        with _DELEGATE_LOCK:
            self._references -= 1
            if self._references == 0:
                _LIVE_DELEGATES.pop(self.pointer.value, None)
            return self._references

    def _invoke(self, _this, _sender, _arguments):
        self._closed.set()
        return 0

    def release_owner(self) -> None:
        if not self._owner_released:
            self._owner_released = True
            self._release(self.pointer)
