"""Global mouse and keyboard events on Windows: a native thread that only reports what it sees.

``Win32RawInput`` observes input without taking part in its delivery and knows the device behind
each event. ``Win32HookInput`` sits inside the delivery of every event, so a slow callback would
slow the whole desktop down; it exists for systems where Raw Input cannot be registered.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import logging
import os
import re
import threading
import time

from .events import key_name

logger = logging.getLogger(__name__)

# Input emulators of Screph. Their events are automation, not the user's actions:
# FakerInput, Arduino Leonardo with the Screph firmware, and its private test identity.
AUTOMATION_DEVICES = frozenset({(0xFE0F, 0x00FF), (0x2341, 0x8036), (0x1209, 0x0002)})

_HC_ACTION = 0
_WH_KEYBOARD_LL = 13
_WH_MOUSE_LL = 14
_WM_QUIT = 0x0012
_WM_INPUT = 0x00FF
_LLKHF_INJECTED = 0x10
_LLMHF_INJECTED = 0x01

_MOUSE_MESSAGES = {
    0x0200: ("mouse_move", None),
    0x0201: ("mouse_button_down", "left"),
    0x0202: ("mouse_button_up", "left"),
    0x0204: ("mouse_button_down", "right"),
    0x0205: ("mouse_button_up", "right"),
    0x0207: ("mouse_button_down", "middle"),
    0x0208: ("mouse_button_up", "middle"),
}
_WHEEL_MESSAGES = {0x020A: "vertical", 0x020E: "horizontal"}
_KEY_MESSAGES = {0x0100: "key_down", 0x0104: "key_down", 0x0101: "key_up", 0x0105: "key_up"}

_RID_INPUT = 0x10000003
_RIDI_DEVICENAME = 0x20000007
_RIM_TYPEMOUSE = 0
_RIM_TYPEKEYBOARD = 1
_RIDEV_INPUTSINK = 0x00000100
_RAW_BUTTONS = (
    (0x0001, "mouse_button_down", "left"),
    (0x0002, "mouse_button_up", "left"),
    (0x0004, "mouse_button_down", "right"),
    (0x0008, "mouse_button_up", "right"),
    (0x0010, "mouse_button_down", "middle"),
    (0x0020, "mouse_button_up", "middle"),
)
_RAW_WHEELS = ((0x0400, "vertical"), (0x0800, "horizontal"))
_DEVICE_ID = re.compile(r"VID_([0-9A-F]{4})&PID_([0-9A-F]{4})", re.IGNORECASE)

_LRESULT = wintypes.LPARAM
_WINFUNCTYPE = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)
_HOOKPROC = _WINFUNCTYPE(_LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
_WNDPROC = _WINFUNCTYPE(_LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)


class _MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("pt", wintypes.POINT),
        ("mouseData", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("style", wintypes.UINT),
        ("lpfnWndProc", _WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HANDLE),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HANDLE),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
        ("hIconSm", wintypes.HANDLE),
    ]


class _RAWINPUTDEVICE(ctypes.Structure):
    _fields_ = [
        ("usUsagePage", wintypes.WORD),
        ("usUsage", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("hwndTarget", wintypes.HWND),
    ]


class _RAWINPUTHEADER(ctypes.Structure):
    _fields_ = [
        ("dwType", wintypes.DWORD),
        ("dwSize", wintypes.DWORD),
        ("hDevice", wintypes.HANDLE),
        ("wParam", wintypes.WPARAM),
    ]


class _RAWMOUSE_BUTTONS(ctypes.Structure):
    _fields_ = [("usButtonFlags", wintypes.WORD), ("usButtonData", wintypes.WORD)]


class _RAWMOUSE_BUTTON_UNION(ctypes.Union):
    _fields_ = [("ulButtons", wintypes.DWORD), ("buttons", _RAWMOUSE_BUTTONS)]


class _RAWMOUSE(ctypes.Structure):
    _fields_ = [
        ("usFlags", wintypes.WORD),
        ("button_union", _RAWMOUSE_BUTTON_UNION),
        ("ulRawButtons", wintypes.DWORD),
        ("lLastX", wintypes.LONG),
        ("lLastY", wintypes.LONG),
        ("ulExtraInformation", wintypes.DWORD),
    ]


class _RAWKEYBOARD(ctypes.Structure):
    _fields_ = [
        ("MakeCode", wintypes.WORD),
        ("Flags", wintypes.WORD),
        ("Reserved", wintypes.WORD),
        ("VKey", wintypes.WORD),
        ("Message", wintypes.UINT),
        ("ExtraInformation", wintypes.DWORD),
    ]


class _RAWDATA(ctypes.Union):
    _fields_ = [("mouse", _RAWMOUSE), ("keyboard", _RAWKEYBOARD)]


class _RAWINPUT(ctypes.Structure):
    _fields_ = [("header", _RAWINPUTHEADER), ("data", _RAWDATA)]


def _signature(function, result, *arguments):
    function.restype, function.argtypes = result, arguments


def _libraries():
    """Private library objects: signatures set here never change another module's calls."""
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    message = ctypes.POINTER(wintypes.MSG)
    _signature(user32.GetMessageW, wintypes.BOOL, message, wintypes.HWND, wintypes.UINT, wintypes.UINT)
    _signature(user32.PeekMessageW, wintypes.BOOL, message, wintypes.HWND, wintypes.UINT, wintypes.UINT,
               wintypes.UINT)
    _signature(user32.TranslateMessage, wintypes.BOOL, message)
    _signature(user32.DispatchMessageW, _LRESULT, message)
    _signature(user32.PostThreadMessageW, wintypes.BOOL, wintypes.DWORD, wintypes.UINT, wintypes.WPARAM,
               wintypes.LPARAM)
    _signature(user32.SetWindowsHookExW, wintypes.HANDLE, ctypes.c_int, _HOOKPROC, wintypes.HINSTANCE,
               wintypes.DWORD)
    _signature(user32.CallNextHookEx, _LRESULT, wintypes.HANDLE, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
    _signature(user32.UnhookWindowsHookEx, wintypes.BOOL, wintypes.HANDLE)
    _signature(user32.RegisterClassExW, wintypes.ATOM, ctypes.POINTER(_WNDCLASSEXW))
    _signature(user32.UnregisterClassW, wintypes.BOOL, wintypes.LPCWSTR, wintypes.HINSTANCE)
    _signature(user32.CreateWindowExW, wintypes.HWND, wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR,
               wintypes.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND,
               wintypes.HMENU, wintypes.HINSTANCE, ctypes.c_void_p)
    _signature(user32.DestroyWindow, wintypes.BOOL, wintypes.HWND)
    _signature(user32.DefWindowProcW, _LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    _signature(user32.RegisterRawInputDevices, wintypes.BOOL, ctypes.POINTER(_RAWINPUTDEVICE), wintypes.UINT,
               wintypes.UINT)
    _signature(user32.GetRawInputData, wintypes.UINT, wintypes.HANDLE, wintypes.UINT, ctypes.c_void_p,
               ctypes.POINTER(wintypes.UINT), wintypes.UINT)
    _signature(user32.GetRawInputDeviceInfoW, wintypes.UINT, wintypes.HANDLE, wintypes.UINT, ctypes.c_void_p,
               ctypes.POINTER(wintypes.UINT))
    _signature(user32.GetCursorPos, wintypes.BOOL, ctypes.POINTER(wintypes.POINT))
    _signature(kernel32.GetModuleHandleW, wintypes.HMODULE, wintypes.LPCWSTR)
    _signature(kernel32.GetCurrentThreadId, wintypes.DWORD)
    _signature(kernel32.GetCurrentThread, wintypes.HANDLE)
    _signature(kernel32.SetThreadPriority, wintypes.BOOL, wintypes.HANDLE, ctypes.c_int)
    return user32, kernel32


def is_supported() -> bool:
    return os.name == "nt" and hasattr(ctypes, "WinDLL")


class InputSourceError(RuntimeError):
    """The input thread did not start. ``code``: unsupported, stopping, timeout or failed."""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(detail or code)
        self.code = code
        self.detail = detail


class Win32InputThread:
    """Owns one native message loop and hands every event to ``deliver`` as a plain dict.

    ``deliver`` runs on the native thread and must only queue the event. Its time field ``event_ns``
    is the performance counter. ``observe`` may add fields that are true only at that moment, such
    as the window under the pointer.
    """

    provider = ""
    thread_name = ""

    def __init__(self, deliver, *, include_mouse_moves=False, include_wheel=False, observe=None):
        self._deliver = deliver
        self._observe = observe
        self.include_mouse_moves = bool(include_mouse_moves)
        self.include_wheel = bool(include_wheel)
        self.enabled = False
        self.error = ""
        self.unread_events = 0
        self.started_ns = self.ready_ns = self.last_message_ns = self.last_event_ns = 0
        # The last sign of a person at the devices, a pointer movement included.
        self.last_user_ns = 0
        self._thread: threading.Thread | None = None
        self._thread_id = 0
        self._ready = threading.Event()
        self._stop = threading.Event()
        self._user32 = self._kernel32 = None

    @staticmethod
    def is_supported() -> bool:
        return is_supported()

    @property
    def alive(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @property
    def thread_id(self) -> int:
        return self._thread_id

    def start(self, timeout: float = 2.0) -> None:
        if self.alive:
            # The old worker still owns its native handles: a restart must not revive it.
            raise InputSourceError("stopping", "previous input thread is still stopping")
        if not self.is_supported():
            raise InputSourceError("unsupported")
        self.error = ""
        self.unread_events = 0
        self._thread_id = 0
        self.ready_ns = self.last_message_ns = self.last_event_ns = self.last_user_ns = 0
        self.started_ns = time.perf_counter_ns()
        self._stop.clear()
        self._ready.clear()
        self.enabled = True
        self._thread = threading.Thread(target=self._run, name=self.thread_name, daemon=True)
        self._thread.start()
        if not self._ready.wait(timeout):
            self.error = "timeout waiting for the input thread"
            self.stop()
            raise InputSourceError("timeout", self.error)
        if self.error:
            error = self.error
            self.stop()
            raise InputSourceError("failed", error)

    def stop(self, timeout: float = 1.0) -> None:
        self.enabled = False
        self._stop.set()
        thread = self._thread
        if thread is None:
            return
        if thread.is_alive():
            if self._thread_id:
                user32, _kernel32 = _libraries()
                user32.PostThreadMessageW(self._thread_id, _WM_QUIT, 0, 0)
            thread.join(timeout)
        if not thread.is_alive():
            self._thread, self._thread_id = None, 0

    # Native thread

    def _run(self) -> None:
        try:
            self._user32, self._kernel32 = user32, kernel32 = _libraries()
            self._thread_id = int(kernel32.GetCurrentThreadId())
            # A recorder often runs below normal priority; its event times must stay exact.
            kernel32.SetThreadPriority(kernel32.GetCurrentThread(), 2)
            message = wintypes.MSG()
            user32.PeekMessageW(ctypes.byref(message), None, 0, 0, 0)
            self._open()
            self._mark_ready()
            while not self._stop.is_set():
                result = user32.GetMessageW(ctypes.byref(message), None, 0, 0)
                if result == 0:
                    break
                if result == -1:
                    raise OSError(f"GetMessageW failed ({ctypes.get_last_error()})")
                self.last_message_ns = time.perf_counter_ns()
                user32.TranslateMessage(ctypes.byref(message))
                user32.DispatchMessageW(ctypes.byref(message))
        except Exception as exc:
            logger.exception("Native input thread failed")
            self.error = str(exc) or type(exc).__name__
        finally:
            try:
                if self._user32 is not None:
                    self._close()
            except Exception:
                logger.debug("Closing native input failed", exc_info=True)
            self._user32 = self._kernel32 = None
            self._ready.set()

    def _mark_ready(self) -> None:
        self.ready_ns = self.last_event_ns = time.perf_counter_ns()
        self._ready.set()

    def _open(self) -> None:
        raise NotImplementedError

    def _close(self) -> None:
        raise NotImplementedError

    def _report(self, event: dict) -> None:
        event.setdefault("event_ns", time.perf_counter_ns())
        self.last_event_ns = event["event_ns"]
        if self._observe is not None:
            self._observe(event)
        self._deliver(event)


class Win32HookInput(Win32InputThread):
    """Mouse and keyboard events from low-level hooks."""

    provider = "win32_ll_hooks"
    thread_name = "screph-win32-input-hooks"

    def __init__(self, deliver, **options):
        super().__init__(deliver, **options)
        self._mouse_hook = self._keyboard_hook = None
        self._mouse_callback = self._keyboard_callback = None

    def _open(self) -> None:
        self._mouse_callback = _HOOKPROC(self._on_mouse)
        self._keyboard_callback = _HOOKPROC(self._on_keyboard)
        module = self._kernel32.GetModuleHandleW(None)
        self._mouse_hook = self._user32.SetWindowsHookExW(_WH_MOUSE_LL, self._mouse_callback, module, 0)
        self._keyboard_hook = self._user32.SetWindowsHookExW(
            _WH_KEYBOARD_LL, self._keyboard_callback, module, 0)
        if not self._mouse_hook or not self._keyboard_hook:
            raise OSError(f"SetWindowsHookExW failed ({ctypes.get_last_error()})")

    def _close(self) -> None:
        for hook in (self._mouse_hook, self._keyboard_hook):
            if hook:
                self._user32.UnhookWindowsHookEx(hook)
        self._mouse_hook = self._keyboard_hook = None
        self._mouse_callback = self._keyboard_callback = None

    def _on_mouse(self, code, message, address):
        try:
            self.last_user_ns = time.perf_counter_ns()
            if code == _HC_ACTION and self.enabled:
                self._read_mouse(int(message), address)
        except Exception:
            logger.debug("Mouse hook callback failed", exc_info=True)
        return self._user32.CallNextHookEx(None, code, message, address)

    def _read_mouse(self, message, address) -> None:
        wheel = _WHEEL_MESSAGES.get(message)
        event_type, button = _MOUSE_MESSAGES.get(message, ("", None))
        if wheel:
            if not self.include_wheel:
                return
            event_type = "mouse_wheel"
        if not event_type or (event_type == "mouse_move" and not self.include_mouse_moves):
            return
        native = ctypes.cast(address, ctypes.POINTER(_MSLLHOOKSTRUCT)).contents
        event = {"type": event_type, "x": int(native.pt.x), "y": int(native.pt.y),
                 "origin": "software" if native.flags & _LLMHF_INJECTED else "device"}
        if wheel:
            event.update(axis=wheel, delta=ctypes.c_short(native.mouseData >> 16).value)
        else:
            event["button"] = button
        self._report(event)

    def _on_keyboard(self, code, message, address):
        try:
            self.last_user_ns = time.perf_counter_ns()
            event_type = _KEY_MESSAGES.get(int(message), "")
            if code == _HC_ACTION and self.enabled and event_type:
                native = ctypes.cast(address, ctypes.POINTER(_KBDLLHOOKSTRUCT)).contents
                self._report({
                    "type": event_type, "key": key_name(int(native.vkCode)),
                    "origin": "software" if native.flags & _LLKHF_INJECTED else "device",
                })
        except Exception:
            logger.debug("Keyboard hook callback failed", exc_info=True)
        return self._user32.CallNextHookEx(None, code, message, address)


class Win32RawInput(Win32InputThread):
    """Mouse and keyboard events from Raw Input, with the kind of device that produced them."""

    provider = "win32_raw_input"
    thread_name = "screph-win32-raw-input"

    def __init__(self, deliver, *, automation_devices=(), **options):
        super().__init__(deliver, **options)
        self._automation = AUTOMATION_DEVICES | {(int(vendor), int(product)) for vendor, product in automation_devices}
        self._origins: dict[int, str] = {}
        self._window = None
        self._window_proc = None
        self._window_class = f"ScrephRawInputWindow_{os.getpid()}_{id(self):x}"
        self._registered = False

    def _open(self) -> None:
        user32 = self._user32
        instance = self._kernel32.GetModuleHandleW(None)
        self._window_proc = _WNDPROC(self._on_message)
        window_class = _WNDCLASSEXW()
        window_class.cbSize = ctypes.sizeof(_WNDCLASSEXW)
        window_class.lpfnWndProc = self._window_proc
        window_class.hInstance = instance
        window_class.lpszClassName = self._window_class
        if not user32.RegisterClassExW(ctypes.byref(window_class)):
            raise OSError(f"RegisterClassExW failed ({ctypes.get_last_error()})")
        self._registered = True
        self._window = user32.CreateWindowExW(
            0, self._window_class, self._window_class, 0, 0, 0, 0, 0, None, None, instance, None)
        if not self._window:
            raise OSError(f"CreateWindowExW failed ({ctypes.get_last_error()})")
        devices = (_RAWINPUTDEVICE * 2)()
        for device, usage in zip(devices, (0x02, 0x06)):  # Mouse and keyboard of the generic desktop page.
            device.usUsagePage, device.usUsage = 0x01, usage
            device.dwFlags, device.hwndTarget = _RIDEV_INPUTSINK, self._window
        if not user32.RegisterRawInputDevices(devices, len(devices), ctypes.sizeof(_RAWINPUTDEVICE)):
            raise OSError(f"RegisterRawInputDevices failed ({ctypes.get_last_error()})")

    def _close(self) -> None:
        if self._window:
            self._user32.DestroyWindow(self._window)
        if self._registered:
            self._user32.UnregisterClassW(self._window_class, None)
        self._window, self._window_proc, self._registered = None, None, False

    def _on_message(self, window, message, w_param, l_param):
        if int(message) == _WM_INPUT:
            self.last_message_ns = time.perf_counter_ns()
            try:
                if self.enabled:
                    self._read(l_param)
            except Exception:
                logger.debug("Reading Raw Input failed", exc_info=True)
        # DefWindowProc also releases the memory of the input message.
        return self._user32.DefWindowProcW(window, message, w_param, l_param)

    def _read(self, handle) -> None:
        event_ns = time.perf_counter_ns()
        raw = _RAWINPUT()
        size = wintypes.UINT(ctypes.sizeof(raw))
        copied = self._user32.GetRawInputData(
            wintypes.HANDLE(handle), _RID_INPUT, ctypes.byref(raw), ctypes.byref(size),
            ctypes.sizeof(_RAWINPUTHEADER))
        if copied == 0xFFFFFFFF:
            self.unread_events += 1
            return
        origin = self._origin(raw.header.hDevice)
        if origin != "automation":
            self.last_user_ns = event_ns
        if raw.header.dwType == _RIM_TYPEMOUSE:
            self._read_mouse(raw.data.mouse, origin, event_ns)
        elif raw.header.dwType == _RIM_TYPEKEYBOARD:
            self._read_keyboard(raw.data.keyboard, origin, event_ns)

    def _read_mouse(self, mouse, origin, event_ns) -> None:
        flags = int(mouse.button_union.buttons.usButtonFlags)
        moved = self.include_mouse_moves and (mouse.lLastX or mouse.lLastY)
        if not flags and not moved:
            return
        point = wintypes.POINT()
        known = self._user32.GetCursorPos(ctypes.byref(point))
        place = {"x": int(point.x) if known else None, "y": int(point.y) if known else None,
                 "origin": origin, "event_ns": event_ns}
        for flag, event_type, button in _RAW_BUTTONS:
            if flags & flag:
                self._report({"type": event_type, "button": button, **place})
        if self.include_wheel:
            for flag, axis in _RAW_WHEELS:
                if flags & flag:
                    delta = ctypes.c_short(mouse.button_union.buttons.usButtonData).value
                    self._report({"type": "mouse_wheel", "axis": axis, "delta": delta, **place})
        if moved:
            self._report({"type": "mouse_move", **place})

    def _read_keyboard(self, keyboard, origin, event_ns) -> None:
        event_type = _KEY_MESSAGES.get(int(keyboard.Message), "")
        code = int(keyboard.VKey)
        if not event_type or code == 0xFF:
            return
        self._report({"type": event_type, "key": key_name(_sided_key(code, keyboard)),
                      "origin": origin, "event_ns": event_ns})

    def _origin(self, device) -> str:
        """SendInput, remote desktops and software keyboard sharing have no device handle."""
        if not device:
            return "software"
        origin = self._origins.get(device)
        if origin is None:
            identity = _DEVICE_ID.search(self._device_name(device))
            known = identity and (int(identity[1], 16), int(identity[2], 16)) in self._automation
            origin = self._origins[device] = "automation" if known else "device"
        return origin

    def _device_name(self, device) -> str:
        size = wintypes.UINT(0)
        self._user32.GetRawInputDeviceInfoW(device, _RIDI_DEVICENAME, None, ctypes.byref(size))
        if not 0 < size.value < 4096:
            return ""
        name = ctypes.create_unicode_buffer(size.value + 1)
        copied = self._user32.GetRawInputDeviceInfoW(device, _RIDI_DEVICENAME, name, ctypes.byref(size))
        return "" if copied in (0, 0xFFFFFFFF) else name.value


def _sided_key(code: int, keyboard) -> int:
    """Raw Input reports Shift, Ctrl and Alt without a side; the scan code and its prefix tell it."""
    extended = bool(keyboard.Flags & 0x02)
    if code == 0x10:
        return 0xA1 if keyboard.MakeCode == 0x36 else 0xA0
    if code in (0x11, 0x12):
        return {0x11: 0xA2, 0x12: 0xA4}[code] + extended
    return code
