"""FakerInput native HID protocol, reports and retained transport lifecycle."""
from __future__ import annotations

import ctypes
from hashlib import sha256
import struct
import sys
import threading
from ctypes import wintypes
from dataclasses import dataclass
from typing import Any

FAKER_INPUT_VENDOR_ID = 0xFE0F
FAKER_INPUT_PRODUCT_ID = 0x00FF
FAKER_INPUT_VENDOR_USAGE_PAGE = 0xFF00
FAKER_INPUT_CONTROL_USAGE = 0x0001

REPORT_ID_KEYBOARD = 0x01
REPORT_ID_RELATIVE_MOUSE = 0x03
REPORT_ID_CONTROL = 0x40
CONTROL_REPORT_SIZE = 0x41
MAX_NORMAL_KEYS = 6


class FakerInputError(RuntimeError):
    """Raised when the signed virtual HID backend cannot be used safely."""


_worker_collection = None


def collection_digest(path: str) -> str:
    return sha256(path.casefold().encode("utf-8")).hexdigest()


def pin_worker_collection(identity: str) -> None:
    """Bind the isolated input worker to its observer's already-open control collection."""
    global _worker_collection
    if (not isinstance(identity, str) or len(identity) != 64 or
            any(c not in "0123456789abcdef" for c in identity) or _worker_collection not in (None, identity)):
        raise FakerInputError("Assigned control collection changed")
    _worker_collection = identity


class FakerInputHandleRetainedError(FakerInputError):
    """Adapter proof that close did not run and the exact handle is retained."""


@dataclass(frozen=True)
class FakerInputProbe:
    ready: bool
    detail: str
    device_path: str = ""


@dataclass(frozen=True)
class HidKeySpec:
    usage: int = 0
    required_modifiers: int = 0
    explicit_modifier: int = 0


class _GUID(ctypes.Structure):
    _fields_ = (
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    )


class _SP_DEVICE_INTERFACE_DATA(ctypes.Structure):
    _fields_ = (
        ("cbSize", wintypes.DWORD),
        ("InterfaceClassGuid", _GUID),
        ("Flags", wintypes.DWORD),
        ("Reserved", ctypes.c_void_p),
    )


class _HIDD_ATTRIBUTES(ctypes.Structure):
    _fields_ = (
        ("Size", wintypes.ULONG),
        ("VendorID", wintypes.USHORT),
        ("ProductID", wintypes.USHORT),
        ("VersionNumber", wintypes.USHORT),
    )


class _HIDP_CAPS(ctypes.Structure):
    _fields_ = (
        ("Usage", wintypes.USHORT),
        ("UsagePage", wintypes.USHORT),
        ("InputReportByteLength", wintypes.USHORT),
        ("OutputReportByteLength", wintypes.USHORT),
        ("FeatureReportByteLength", wintypes.USHORT),
        ("Reserved", wintypes.USHORT * 17),
        ("NumberLinkCollectionNodes", wintypes.USHORT),
        ("NumberInputButtonCaps", wintypes.USHORT),
        ("NumberInputValueCaps", wintypes.USHORT),
        ("NumberInputDataIndices", wintypes.USHORT),
        ("NumberOutputButtonCaps", wintypes.USHORT),
        ("NumberOutputValueCaps", wintypes.USHORT),
        ("NumberOutputDataIndices", wintypes.USHORT),
        ("NumberFeatureButtonCaps", wintypes.USHORT),
        ("NumberFeatureValueCaps", wintypes.USHORT),
        ("NumberFeatureDataIndices", wintypes.USHORT),
    )


class WindowsHidApi:
    """Minimal ctypes wrapper for the inbox Windows HID and SetupAPI APIs."""

    DIGCF_PRESENT = 0x00000002
    DIGCF_DEVICEINTERFACE = 0x00000010
    ERROR_NO_MORE_ITEMS = 259
    GENERIC_READ = 0x80000000
    GENERIC_WRITE = 0x40000000
    FILE_SHARE_READ = 0x00000001
    FILE_SHARE_WRITE = 0x00000002
    OPEN_EXISTING = 3

    def __init__(self) -> None:
        if sys.platform != "win32":
            raise FakerInputError("FakerInput is available only on Windows")
        self.setupapi = ctypes.WinDLL("setupapi", use_last_error=True)
        self.hid = ctypes.WinDLL("hid", use_last_error=True)
        self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._owned_handles: set[int] = set()
        self._close_errors: dict[int, BaseException] = {}
        self._configure_signatures()

    @staticmethod
    def _invalid_handle() -> int:
        return int(ctypes.c_void_p(-1).value)

    @staticmethod
    def _handle_value(handle: Any) -> int:
        return int(handle) if handle is not None else 0

    def _configure_signatures(self) -> None:
        self.hid.HidD_GetHidGuid.argtypes = (ctypes.POINTER(_GUID),)
        self.hid.HidD_GetHidGuid.restype = None
        self.hid.HidD_GetAttributes.argtypes = (
            wintypes.HANDLE,
            ctypes.POINTER(_HIDD_ATTRIBUTES),
        )
        self.hid.HidD_GetAttributes.restype = wintypes.BOOLEAN
        self.hid.HidD_GetPreparsedData.argtypes = (
            wintypes.HANDLE,
            ctypes.POINTER(ctypes.c_void_p),
        )
        self.hid.HidD_GetPreparsedData.restype = wintypes.BOOLEAN
        self.hid.HidD_FreePreparsedData.argtypes = (ctypes.c_void_p,)
        self.hid.HidD_FreePreparsedData.restype = wintypes.BOOLEAN
        self.hid.HidP_GetCaps.argtypes = (
            ctypes.c_void_p,
            ctypes.POINTER(_HIDP_CAPS),
        )
        self.hid.HidP_GetCaps.restype = ctypes.c_long

        self.setupapi.SetupDiGetClassDevsW.argtypes = (
            ctypes.POINTER(_GUID),
            wintypes.LPCWSTR,
            wintypes.HWND,
            wintypes.DWORD,
        )
        self.setupapi.SetupDiGetClassDevsW.restype = wintypes.HANDLE
        self.setupapi.SetupDiEnumDeviceInterfaces.argtypes = (
            wintypes.HANDLE,
            ctypes.c_void_p,
            ctypes.POINTER(_GUID),
            wintypes.DWORD,
            ctypes.POINTER(_SP_DEVICE_INTERFACE_DATA),
        )
        self.setupapi.SetupDiEnumDeviceInterfaces.restype = wintypes.BOOL
        self.setupapi.SetupDiGetDeviceInterfaceDetailW.argtypes = (
            wintypes.HANDLE,
            ctypes.POINTER(_SP_DEVICE_INTERFACE_DATA),
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
            ctypes.c_void_p,
        )
        self.setupapi.SetupDiGetDeviceInterfaceDetailW.restype = wintypes.BOOL
        self.setupapi.SetupDiDestroyDeviceInfoList.argtypes = (wintypes.HANDLE,)
        self.setupapi.SetupDiDestroyDeviceInfoList.restype = wintypes.BOOL

        self.kernel32.CreateFileW.argtypes = (
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            ctypes.c_void_p,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.HANDLE,
        )
        self.kernel32.CreateFileW.restype = wintypes.HANDLE
        self.kernel32.WriteFile.argtypes = (
            wintypes.HANDLE,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
            ctypes.c_void_p,
        )
        self.kernel32.WriteFile.restype = wintypes.BOOL
        self.kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
        self.kernel32.CloseHandle.restype = wintypes.BOOL

    @staticmethod
    def _win_error(operation: str) -> FakerInputError:
        error = ctypes.get_last_error()
        failure = FakerInputError(
            f"{operation} failed: {ctypes.FormatError(error)} ({error})"
        )
        failure.winerror = error
        return failure

    def _all_hid_paths(self) -> list[str]:
        hid_guid = _GUID()
        self.hid.HidD_GetHidGuid(ctypes.byref(hid_guid))
        info_set = self.setupapi.SetupDiGetClassDevsW(
            ctypes.byref(hid_guid),
            None,
            None,
            self.DIGCF_PRESENT | self.DIGCF_DEVICEINTERFACE,
        )
        info_value = self._handle_value(info_set)
        if info_value in (0, self._invalid_handle()):
            raise self._win_error("SetupDiGetClassDevsW")

        paths: list[str] = []
        try:
            index = 0
            while True:
                interface = _SP_DEVICE_INTERFACE_DATA()
                interface.cbSize = ctypes.sizeof(interface)
                if not self.setupapi.SetupDiEnumDeviceInterfaces(
                    info_set,
                    None,
                    ctypes.byref(hid_guid),
                    index,
                    ctypes.byref(interface),
                ):
                    error = ctypes.get_last_error()
                    if error == self.ERROR_NO_MORE_ITEMS:
                        break
                    raise self._win_error("SetupDiEnumDeviceInterfaces")
                index += 1

                required = wintypes.DWORD()
                self.setupapi.SetupDiGetDeviceInterfaceDetailW(
                    info_set,
                    ctypes.byref(interface),
                    None,
                    0,
                    ctypes.byref(required),
                    None,
                )
                if required.value <= ctypes.sizeof(wintypes.DWORD):
                    continue
                detail = ctypes.create_string_buffer(required.value)
                ctypes.c_uint32.from_buffer(detail).value = (
                    8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 6
                )
                if not self.setupapi.SetupDiGetDeviceInterfaceDetailW(
                    info_set,
                    ctypes.byref(interface),
                    detail,
                    required.value,
                    ctypes.byref(required),
                    None,
                ):
                    raise self._win_error("SetupDiGetDeviceInterfaceDetailW")
                paths.append(
                    ctypes.wstring_at(
                        ctypes.addressof(detail) + ctypes.sizeof(wintypes.DWORD)
                    )
                )
        finally:
            self.setupapi.SetupDiDestroyDeviceInfoList(info_set)
        return paths

    def open_path(self, path: str) -> int:
        if self._close_errors:
            raise next(iter(self._close_errors.values()))
        handle = self.kernel32.CreateFileW(
            path,
            self.GENERIC_READ | self.GENERIC_WRITE,
            self.FILE_SHARE_READ | self.FILE_SHARE_WRITE,
            None,
            self.OPEN_EXISTING,
            0,
            None,
        )
        value = self._handle_value(handle)
        if value in (0, self._invalid_handle()):
            raise self._win_error(f"CreateFileW({path})")
        self._owned_handles.add(value)
        return value

    def close(self, handle: int) -> None:
        if handle in self._close_errors:
            raise self._close_errors[handle]
        if not handle:
            return
        if handle not in self._owned_handles:
            raise FakerInputError("Cannot close a FakerInput handle not owned by this API")
        try:
            if not self.kernel32.CloseHandle(handle):
                error = self._win_error("CloseHandle(FakerInput)")
                raise error
        except BaseException as error:
            # FALSE (including INVALID_HANDLE) or an exception cannot establish
            # that another numeric close would target the original object.
            error.cleanup_owner = self
            self._close_errors[handle] = error
            raise
        self._owned_handles.discard(handle)

    def cleanup(self) -> None:
        for handle in tuple(self._owned_handles):
            self.close(handle)

    def _identity_and_caps(self, handle: int) -> tuple[_HIDD_ATTRIBUTES, _HIDP_CAPS]:
        attributes = _HIDD_ATTRIBUTES()
        attributes.Size = ctypes.sizeof(attributes)
        if not self.hid.HidD_GetAttributes(handle, ctypes.byref(attributes)):
            raise self._win_error("HidD_GetAttributes")

        preparsed = ctypes.c_void_p()
        if not self.hid.HidD_GetPreparsedData(handle, ctypes.byref(preparsed)):
            raise self._win_error("HidD_GetPreparsedData")
        try:
            caps = _HIDP_CAPS()
            status = int(self.hid.HidP_GetCaps(preparsed, ctypes.byref(caps)))
            if status < 0:
                raise FakerInputError(
                    f"HidP_GetCaps failed with NTSTATUS 0x{status & 0xFFFFFFFF:08X}"
                )
            return attributes, caps
        finally:
            self.hid.HidD_FreePreparsedData(preparsed)

    def enumerate_control_paths(self) -> list[str]:
        if self._owned_handles:
            error = FakerInputError("FakerInput discovery cleanup is still pending")
            error.cleanup_owner = self
            raise error
        result: list[str] = []
        for path in self._all_hid_paths():
            try:
                handle = self.open_path(path)
            except FakerInputError:
                continue
            try:
                attributes, caps = self._identity_and_caps(handle)
                if (
                    attributes.VendorID == FAKER_INPUT_VENDOR_ID
                    and attributes.ProductID == FAKER_INPUT_PRODUCT_ID
                    and caps.UsagePage == FAKER_INPUT_VENDOR_USAGE_PAGE
                    and caps.Usage == FAKER_INPUT_CONTROL_USAGE
                    and caps.OutputReportByteLength == CONTROL_REPORT_SIZE
                ):
                    result.append(path)
            except FakerInputError:
                continue
            finally:
                self.close(handle)
        return result

    def write(self, handle: int, data: bytes) -> None:
        buffer = ctypes.create_string_buffer(data)
        written = wintypes.DWORD()
        if not self.kernel32.WriteFile(
            handle,
            buffer,
            len(data),
            ctypes.byref(written),
            None,
        ):
            raise self._win_error("WriteFile(FakerInput)")
        if written.value != len(data):
            raise FakerInputError(
                f"FakerInput accepted {written.value} of {len(data)} report bytes"
            )


_SPECIAL_KEY_CODES: dict[str, int] = {
    "ctrl": 128,
    "control": 128,
    "shift": 129,
    "alt": 130,
    "win": 131,
    "windows": 131,
    "enter": 176,
    "return": 176,
    "esc": 177,
    "escape": 177,
    "backspace": 178,
    "tab": 179,
    "space": 32,
    "up": 218,
    "down": 217,
    "left": 216,
    "right": 215,
    "insert": 209,
    "delete": 212,
    "home": 210,
    "end": 213,
    "pageup": 211,
    "pagedown": 214,
    "capslock": 193,
    **{f"f{index}": 193 + index for index in range(1, 13)},
}

_SPECIAL_HID_SPECS: dict[int, HidKeySpec] = {
    128: HidKeySpec(explicit_modifier=0x01),
    129: HidKeySpec(explicit_modifier=0x02),
    130: HidKeySpec(explicit_modifier=0x04),
    131: HidKeySpec(explicit_modifier=0x08),
    176: HidKeySpec(0x28),
    177: HidKeySpec(0x29),
    178: HidKeySpec(0x2A),
    179: HidKeySpec(0x2B),
    193: HidKeySpec(0x39),
    209: HidKeySpec(0x49),
    210: HidKeySpec(0x4A),
    211: HidKeySpec(0x4B),
    212: HidKeySpec(0x4C),
    213: HidKeySpec(0x4D),
    214: HidKeySpec(0x4E),
    215: HidKeySpec(0x4F),
    216: HidKeySpec(0x50),
    217: HidKeySpec(0x51),
    218: HidKeySpec(0x52),
    **{193 + index: HidKeySpec(0x39 + index) for index in range(1, 13)},
}

_ASCII_PUNCTUATION: dict[str, tuple[int, int]] = {
    " ": (0x2C, 0),
    "!": (0x1E, 0x02),
    '"': (0x34, 0x02),
    "#": (0x20, 0x02),
    "$": (0x21, 0x02),
    "%": (0x22, 0x02),
    "&": (0x24, 0x02),
    "'": (0x34, 0),
    "(": (0x26, 0x02),
    ")": (0x27, 0x02),
    "*": (0x25, 0x02),
    "+": (0x2E, 0x02),
    ",": (0x36, 0),
    "-": (0x2D, 0),
    ".": (0x37, 0),
    "/": (0x38, 0),
    ":": (0x33, 0x02),
    ";": (0x33, 0),
    "<": (0x36, 0x02),
    "=": (0x2E, 0),
    ">": (0x37, 0x02),
    "?": (0x38, 0x02),
    "@": (0x1F, 0x02),
    "[": (0x2F, 0),
    "\\": (0x31, 0),
    "]": (0x30, 0),
    "^": (0x23, 0x02),
    "_": (0x2D, 0x02),
    "`": (0x35, 0),
    "{": (0x2F, 0x02),
    "|": (0x31, 0x02),
    "}": (0x30, 0x02),
    "~": (0x35, 0x02),
}


def arduino_key_code(key: int | str) -> int:
    if isinstance(key, int):
        if not 0 <= key <= 255:
            raise FakerInputError(f"HID key code must be in range 0..255: {key}")
        return key
    if key == "\b":
        return 178
    if key in ("\r", "\n"):
        return 176
    if key == "\t":
        return 179
    if len(key) == 1 and 32 <= ord(key) <= 126:
        return ord(key)
    try:
        return _SPECIAL_KEY_CODES[key.lower()]
    except (AttributeError, KeyError) as exc:
        raise FakerInputError(f"Unsupported keyboard key: {key!r}") from exc


def hid_key_spec(key: int | str) -> tuple[int, HidKeySpec]:
    code = arduino_key_code(key)
    special = _SPECIAL_HID_SPECS.get(code)
    if special is not None:
        return code, special
    character = chr(code)
    if "a" <= character <= "z":
        return code, HidKeySpec(0x04 + ord(character) - ord("a"))
    if "A" <= character <= "Z":
        return code, HidKeySpec(
            0x04 + ord(character) - ord("A"), required_modifiers=0x02
        )
    if "1" <= character <= "9":
        return code, HidKeySpec(0x1E + ord(character) - ord("1"))
    if character == "0":
        return code, HidKeySpec(0x27)
    try:
        usage, modifiers = _ASCII_PUNCTUATION[character]
    except KeyError as exc:
        raise FakerInputError(f"Unsupported HID key code: {code}") from exc
    return code, HidKeySpec(usage, required_modifiers=modifiers)


class FakerInputTransport:
    """Stateful writer for the FakerInput vendor-defined HID collection."""

    _BUTTONS = {"left": 0x01, "right": 0x02, "middle": 0x04, "x1": 0x08, "x2": 0x10}

    def __init__(self, api: Any | None = None) -> None:
        self.api = api
        self.handle: int | None = None
        self.device_path = ""
        self._pressed_keys: dict[int, HidKeySpec] = {}
        self._buttons = 0
        self._lock = threading.RLock()
        self._admission_lock = threading.RLock()
        self._closing = False
        self._closed_proven = False
        self._close_epoch = 0
        self._native_close_error: BaseException | None = None
        self._discovery_cleanup_owner = None
        self._release_required = False
        self._close_release_decided = False
        self._keyboard_released = False
        self._mouse_released = False
        self._opening = False
        self._writing = False

    def _ensure_api(self) -> Any:
        if self.api is None:
            self.api = WindowsHidApi()
        return self.api

    @property
    def is_open(self) -> bool:
        return self.handle is not None and not self._closing

    @property
    def cleanup_complete(self) -> bool:
        return (self._closed_proven and self._closing and self.handle is None
                and not self._opening and not self._writing
                and self._discovery_cleanup_owner is None and self._native_close_error is None)

    def require_cleanup_complete(self) -> None:
        """Allow initial/proven-closed preparation, reject an unfinished close."""
        with self._lock:
            with self._admission_lock:
                if self._closing and not self.cleanup_complete:
                    raise FakerInputError("FakerInput cleanup is still pending")

    def _require_open(self) -> None:
        if not self.is_open or self._writing:
            raise FakerInputError("FakerInput transport is closed or cleanup is still pending")

    def _retain_discovery_failure(self, error: BaseException) -> None:
        owner = getattr(error, "cleanup_owner", None)
        if owner is not None:
            self._closing = True
            self._discovery_cleanup_owner = owner
            error.cleanup_owner = self

    def open(self) -> None:
        with self._lock:
            with self._admission_lock:
                self.require_cleanup_complete()
                if self._closing:
                    self._closing = False
                    self._closed_proven = False
                    self._release_required = False
                    self._close_release_decided = False
                    self._keyboard_released = self._mouse_released = False
                if self.handle is not None:
                    return
                self._opening = True
            try:
                self._open_connection()
                with self._admission_lock:
                    if self._closing:
                        error = FakerInputError("FakerInput close was requested during open")
                        error.cleanup_owner = self
                        raise error
            finally:
                self._opening = False

    def _open_connection(self) -> None:
        api = self._ensure_api()
        try:
            paths = api.enumerate_control_paths()
        except BaseException as error:
            self._retain_discovery_failure(error)
            raise
        if not paths:
            raise FakerInputError(
                "Signed FakerInput Virtual HID device is not installed or not ready"
            )
        if _worker_collection is not None and (
                len(paths) != 1 or collection_digest(paths[0]) != _worker_collection):
            raise FakerInputError("Assigned control collection unavailable or ambiguous")
        failures: list[str] = []
        for path in paths:
            with self._admission_lock:
                if self._closing:
                    error = FakerInputError("FakerInput close was requested during open")
                    error.cleanup_owner = self
                    raise error
            try:
                self.handle = int(api.open_path(path))
                self.device_path = path
                return
            except BaseException as exc:
                if getattr(exc, "cleanup_owner", None) is not None:
                    self._retain_discovery_failure(exc)
                    raise
                if not isinstance(exc, Exception):
                    raise
                failures.append(f"{path}: {exc}")
        raise FakerInputError(
            "Cannot open FakerInput control collection: " + "; ".join(failures)
        )

    def close(self, *, send_release: bool = True) -> None:
        # Revoke admission even while another thread owns the I/O lock.
        with self._admission_lock:
            self._closing = True
            self._closed_proven = False
            self._close_epoch += 1
            epoch = self._close_epoch
        with self._lock:
            if self._opening or self._writing:
                error = FakerInputError("FakerInput cleanup is pending while native I/O is active")
                error.cleanup_owner = self
                raise error
            if self._discovery_cleanup_owner is not None:
                try:
                    self._discovery_cleanup_owner.cleanup()
                except BaseException as error:
                    error.cleanup_owner = self
                    raise
                self._discovery_cleanup_owner = None
            if self._native_close_error is not None:
                raise self._native_close_error
            handle = self.handle
            if handle is None:
                self._confirm_close(epoch)
                return
            if not self._close_release_decided:
                # Retrying a no-input discovery close must not introduce input.
                # Conversely, a retry cannot downgrade already required release.
                self._release_required = send_release or bool(self._pressed_keys or self._buttons)
                self._close_release_decided = True
            if self._release_required:
                self._release_for_close()
            try:
                result = self._ensure_api().close(handle)
                if result is False:
                    raise FakerInputError("FakerInput close returned FALSE without retained-handle proof")
            except FakerInputHandleRetainedError as error:
                error.cleanup_owner = self
                raise
            except BaseException as error:
                error.cleanup_owner = self
                self._native_close_error = error
                raise
            self.handle, self.device_path = None, ""
            self._clear_state()
            self._confirm_close(epoch)

    def _confirm_close(self, epoch: int) -> None:
        with self._admission_lock:
            if self._close_epoch == epoch:
                self._closed_proven = True

    def _release_for_close(self) -> None:
        errors = []
        for kind, report in (
            ("keyboard", struct.pack("<BBB6B", REPORT_ID_KEYBOARD, 0, 0, *([0] * 6))),
            ("mouse", struct.pack("<BBhhbb", REPORT_ID_RELATIVE_MOUSE, 0, 0, 0, 0, 0)),
        ):
            field = "_keyboard_released" if kind == "keyboard" else "_mouse_released"
            if getattr(self, field):
                continue
            try:
                self._write_inner_report(report, cleanup=True)
            except Exception as error:
                errors.append(f"{kind}: {error}")
            else:
                setattr(self, field, True)
        if errors:
            self._closing = True
            error = FakerInputError("Cannot release FakerInput state: " + "; ".join(errors))
            error.cleanup_owner = self
            raise error
        self._clear_state()

    def _clear_state(self) -> None:
        self._pressed_keys.clear()
        self._buttons = 0

    def probe(self) -> FakerInputProbe:
        with self._lock:
            temporary = not self.is_open
            try:
                self.open()
                return FakerInputProbe(
                    True,
                    "Signed FakerInput 0.1.1 Virtual HID control collection is ready",
                    self.device_path,
                )
            except BaseException as exc:
                if getattr(exc, "cleanup_owner", None) is not None or self._closing:
                    exc.cleanup_owner = self
                    raise
                if not isinstance(exc, Exception):
                    raise
                return FakerInputProbe(False, str(exc))
            finally:
                if temporary and self.is_open:
                    try:
                        self.close(send_release=False)
                    except BaseException as error:
                        error.cleanup_owner = self
                        raise

    def _write_inner_report(self, report: bytes, *, cleanup: bool = False, release_only: bool = False) -> None:
        if not cleanup:
            self._require_open()
            if report[0] == REPORT_ID_KEYBOARD:
                self._keyboard_released = False
            elif report[0] == REPORT_ID_RELATIVE_MOUSE:
                self._mouse_released = False
        elif self.handle is None:
            raise FakerInputError("FakerInput cleanup has no original handle")
        if len(report) > CONTROL_REPORT_SIZE - 2:
            raise FakerInputError(
                f"FakerInput inner report is too large: {len(report)} bytes"
            )
        packet = bytearray(CONTROL_REPORT_SIZE)
        packet[0] = REPORT_ID_CONTROL
        packet[1] = len(report)
        packet[2 : 2 + len(report)] = report
        if not cleanup and not release_only:
            from screph_input.input_devices.emergency import check_input_dispatch
            check_input_dispatch()
        try:
            self._writing = True
            self._ensure_api().write(int(self.handle), bytes(packet))
        except BaseException as error:
            self._closing = True
            error.cleanup_owner = self
            raise
        finally:
            self._writing = False

    def _keyboard_report(self) -> bytes:
        modifiers = 0
        usages: list[int] = []
        for spec in self._pressed_keys.values():
            modifiers |= spec.required_modifiers | spec.explicit_modifier
            if spec.usage and spec.usage not in usages:
                usages.append(spec.usage)
        if len(usages) > MAX_NORMAL_KEYS:
            raise FakerInputError(
                f"FakerInput supports at most {MAX_NORMAL_KEYS} simultaneous normal keys"
            )
        usages.extend([0] * (MAX_NORMAL_KEYS - len(usages)))
        return struct.pack(
            "<BBB6B",
            REPORT_ID_KEYBOARD,
            modifiers & 0xFF,
            0,
            *usages,
        )

    def key_down(self, key: int | str) -> None:
        with self._lock:
            self._require_open()
            code, spec = hid_key_spec(key)
            previous = self._pressed_keys.get(code)
            self._pressed_keys[code] = spec
            try:
                report = self._keyboard_report()
            except Exception:
                if previous is None:
                    self._pressed_keys.pop(code, None)
                else:
                    self._pressed_keys[code] = previous
                raise
            # An uncertain write may have pressed the key; retain the attempt.
            self._write_inner_report(report)

    def key_up(self, key: int | str) -> None:
        with self._lock:
            self._require_open()
            code, _spec = hid_key_spec(key)
            previous = self._pressed_keys.pop(code, None)
            try:
                self._write_inner_report(self._keyboard_report(), release_only=True)
            except Exception:
                if previous is not None:
                    self._pressed_keys[code] = previous
                raise

    def _mouse_report(
        self,
        *,
        x: int = 0,
        y: int = 0,
        wheel: int = 0,
        horizontal_wheel: int = 0,
    ) -> bytes:
        if not -32767 <= int(x) <= 32767 or not -32767 <= int(y) <= 32767:
            raise FakerInputError(f"FakerInput relative move is outside int16: {(x, y)}")
        if not -127 <= int(wheel) <= 127 or not -127 <= int(horizontal_wheel) <= 127:
            raise FakerInputError(
                f"FakerInput wheel report is outside int8: {(wheel, horizontal_wheel)}"
            )
        return struct.pack(
            "<BBhhbb",
            REPORT_ID_RELATIVE_MOUSE,
            self._buttons,
            int(x),
            int(y),
            int(wheel),
            int(horizontal_wheel),
        )

    def move_relative(self, x: int, y: int) -> None:
        with self._lock:
            self._write_inner_report(self._mouse_report(x=x, y=y))

    def mouse_button(self, button: int | str, pressed: bool) -> None:
        with self._lock:
            self._require_open()
            if isinstance(button, str):
                try:
                    mask = self._BUTTONS[button.lower()]
                except KeyError as exc:
                    raise FakerInputError(f"Unsupported mouse button: {button!r}") from exc
            else:
                mask = int(button)
                if mask not in self._BUTTONS.values():
                    raise FakerInputError(f"Unsupported mouse button mask: {button!r}")
            previous = self._buttons
            if pressed:
                self._buttons |= mask
            else:
                self._buttons &= ~mask
            try:
                self._write_inner_report(self._mouse_report(), release_only=not pressed)
            except Exception:
                self._buttons |= previous
                raise

    def scroll(self, vertical: int = 0, horizontal: int = 0) -> None:
        vertical_remaining = int(vertical)
        horizontal_remaining = int(horizontal)
        while vertical_remaining or horizontal_remaining:
            vertical_step = max(-127, min(127, vertical_remaining))
            horizontal_step = max(-127, min(127, horizontal_remaining))
            with self._lock:
                self._write_inner_report(
                    self._mouse_report(
                        wheel=vertical_step,
                        horizontal_wheel=horizontal_step,
                    )
                )
            vertical_remaining -= vertical_step
            horizontal_remaining -= horizontal_step

    def release_all(self) -> None:
        with self._lock:
            self._require_open()
            self._keyboard_released = self._mouse_released = False
            self._release_for_close()


