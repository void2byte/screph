"""One explicitly typed Win32 boundary, with no clipboard or device fallback."""

import ctypes
import sys
import uuid
from ctypes import wintypes as w

from .input_contract import InputFailure, InputStatus, WindowTarget


class NativeWindows:
    def __init__(self):
        if sys.platform != "win32":
            raise OSError("WindowCommander requires Windows")
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        signatures = {
            "IsWindow": ([w.HWND], w.BOOL),
            "IsWindowUnicode": ([w.HWND], w.BOOL),
            "GetWindowThreadProcessId": ([w.HWND, ctypes.POINTER(w.DWORD)], w.DWORD),
            "GetClassNameW": ([w.HWND, w.LPWSTR, ctypes.c_int], ctypes.c_int),
            "GetWindowTextW": ([w.HWND, w.LPWSTR, ctypes.c_int], ctypes.c_int),
            "GetWindowRect": ([w.HWND, ctypes.POINTER(w.RECT)], w.BOOL),
            "GetClientRect": ([w.HWND, ctypes.POINTER(w.RECT)], w.BOOL),
            "GetCursorPos": ([ctypes.POINTER(w.POINT)], w.BOOL),
            "WindowFromPoint": ([w.POINT], w.HWND),
            "GetAncestor": ([w.HWND, w.UINT], w.HWND),
            "GetForegroundWindow": ([], w.HWND),
            "SetForegroundWindow": ([w.HWND], w.BOOL),
            "GetKeyboardLayout": ([w.DWORD], w.HANDLE),
            "MapVirtualKeyExW": ([w.UINT, w.UINT, w.HANDLE], w.UINT),
            "SetPropW": ([w.HWND, w.LPCWSTR, w.HANDLE], w.BOOL),
            "GetPropW": ([w.HWND, w.LPCWSTR], w.HANDLE),
            "RemovePropW": ([w.HWND, w.LPCWSTR], w.HANDLE),
            "SendMessageTimeoutW": (
                [
                    w.HWND,
                    w.UINT,
                    ctypes.c_size_t,
                    ctypes.c_ssize_t,
                    w.UINT,
                    w.UINT,
                    ctypes.POINTER(ctypes.c_size_t),
                ],
                ctypes.c_ssize_t,
            ),
        }
        for name, (args, result) in signatures.items():
            function = getattr(self.user32, name)
            function.argtypes, function.restype = args, result
        self.kernel32.GetCurrentThreadId.argtypes = []
        self.kernel32.GetCurrentThreadId.restype = w.DWORD

    def window_exists(self, hwnd):
        return (
            type(hwnd) is int
            and 0 < hwnd < 2 ** (ctypes.sizeof(w.HWND) * 8)
            and bool(self.user32.IsWindow(hwnd))
        )

    def identity(self, hwnd):
        if not self.window_exists(hwnd):
            raise InputFailure(InputStatus.TARGET_CHANGED)
        pid, name = w.DWORD(), ctypes.create_unicode_buffer(256)
        thread_id = self.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if not thread_id or not self.user32.GetClassNameW(hwnd, name, len(name)):
            raise InputFailure(InputStatus.TARGET_CHANGED)
        return pid.value, thread_id, name.value

    def bind(self, hwnd):
        identity = self.identity(hwnd)
        # A per-selection window property disappears when the HWND is destroyed.
        # PID/TID/class alone would accept a reused handle in the same process.
        marker = "Screph.WindowCommander." + uuid.uuid4().hex
        if not self.user32.SetPropW(hwnd, marker, 1):
            raise InputFailure(InputStatus.FAILED, ctypes.get_last_error())
        target = WindowTarget(hwnd, *identity, marker)
        try:
            self.check_target(target)
        except Exception:
            self.unbind(target)
            raise
        return target

    def check_target(self, target):
        if (
            self.identity(target.hwnd)
            != (target.pid, target.thread_id, target.class_name)
            or self.user32.GetPropW(target.hwnd, target.marker) != 1
        ):
            raise InputFailure(InputStatus.TARGET_CHANGED)

    def unbind(self, target):
        if self.user32.GetPropW(target.hwnd, target.marker) == 1:
            self.user32.RemovePropW(target.hwnd, target.marker)

    def is_unicode(self, target):
        return bool(self.user32.IsWindowUnicode(target.hwnd))

    def activate(self, target):
        self.check_target(target)
        root = self.user32.GetAncestor(target.hwnd, 2)
        return bool(root and self.user32.SetForegroundWindow(root))

    def has_focus(self, target):
        root = self.user32.GetAncestor(target.hwnd, 2)
        return bool(root and self.user32.GetForegroundWindow() == root)

    def client_size(self, target):
        rect = w.RECT()
        if not self.user32.GetClientRect(target.hwnd, ctypes.byref(rect)):
            raise InputFailure(InputStatus.TARGET_CHANGED)
        return rect.right - rect.left, rect.bottom - rect.top

    def key_lparam(self, target, key, *, released=False):
        layout = self.user32.GetKeyboardLayout(target.thread_id)
        scan = self.user32.MapVirtualKeyExW(key, 4, layout)
        return (
            1
            | ((scan & 0xFF) << 16)
            | (0x01000000 if scan & 0xFF00 else 0)
            | (0xC0000000 if released else 0)
        )

    def send(self, target, message, wparam, lparam, timeout_ms):
        # Same-queue SendMessageTimeout ignores its timeout. Never attach queues.
        if target.thread_id == self.kernel32.GetCurrentThreadId():
            raise InputFailure(InputStatus.UNSUPPORTED)
        result = ctypes.c_size_t()
        ctypes.set_last_error(0)
        sent = self.user32.SendMessageTimeoutW(
            target.hwnd,
            message,
            wparam,
            lparam,
            0x0001 | 0x0002 | 0x0020,
            timeout_ms,
            ctypes.byref(result),
        )
        if not sent:
            error = ctypes.get_last_error()
            raise InputFailure(
                InputStatus.TIMED_OUT if error == 1460 else InputStatus.FAILED, error
            )
        # LRESULT zero is a normal WM_CHAR acknowledgement, not a retry trigger.
        return result.value

    def window_info(self, hwnd):
        pid, thread_id, class_name = self.identity(hwnd)
        title, rect = ctypes.create_unicode_buffer(512), w.RECT()
        self.user32.GetWindowTextW(hwnd, title, len(title))
        if not self.user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            raise InputFailure(InputStatus.TARGET_CHANGED)
        return {
            "hwnd": hwnd,
            "pid": pid,
            "thread_id": thread_id,
            "title": title.value,
            "class_name": class_name,
            "rect": (rect.left, rect.top, rect.right, rect.bottom),
        }

    def window_at_point(self, x, y):
        return int(self.user32.WindowFromPoint(w.POINT(x, y)) or 0)

    def window_under_cursor(self):
        point = w.POINT()
        if not self.user32.GetCursorPos(ctypes.byref(point)):
            return 0
        return int(self.user32.WindowFromPoint(point) or 0)
