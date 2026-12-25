"""Native identity/hit-testing and clipboard only. No input emulation or UIA."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
from pathlib import Path
import subprocess
import sys
import time

from .core import ExplorerBlocked, OwnedWindow


class WindowsDesktop:
    def __init__(self):
        if sys.platform != "win32":
            raise ExplorerBlocked("windows_required")
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        signatures = {
            "IsWindow": ([wintypes.HWND], wintypes.BOOL),
            "IsWindowVisible": ([wintypes.HWND], wintypes.BOOL),
            "IsIconic": ([wintypes.HWND], wintypes.BOOL),
            "GetWindowThreadProcessId": ([wintypes.HWND, ctypes.POINTER(wintypes.DWORD)], wintypes.DWORD),
            "GetClassNameW": ([wintypes.HWND, wintypes.LPWSTR, ctypes.c_int], ctypes.c_int),
            "GetWindowTextW": ([wintypes.HWND, wintypes.LPWSTR, ctypes.c_int], ctypes.c_int),
            "GetForegroundWindow": ([], wintypes.HWND),
            "GetAncestor": ([wintypes.HWND, wintypes.UINT], wintypes.HWND),
            "WindowFromPhysicalPoint": ([wintypes.POINT], wintypes.HWND),
            "PostMessageW": ([wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM], wintypes.BOOL),
            "GetClipboardSequenceNumber": ([], wintypes.DWORD),
            "OpenClipboard": ([wintypes.HWND], wintypes.BOOL),
            "CloseClipboard": ([], wintypes.BOOL),
            "GetClipboardData": ([wintypes.UINT], wintypes.HANDLE),
        }
        for name, (args, result) in signatures.items():
            method = getattr(self.user32, name)
            method.argtypes, method.restype = args, result
        for name, (args, result) in {
            "GlobalLock": ([wintypes.HGLOBAL], ctypes.c_void_p),
            "GlobalUnlock": ([wintypes.HGLOBAL], wintypes.BOOL),
            "GlobalSize": ([wintypes.HGLOBAL], ctypes.c_size_t),
            "GetWindowsDirectoryW": ([wintypes.LPWSTR, wintypes.UINT], wintypes.UINT),
            "OpenProcess": ([wintypes.DWORD, wintypes.BOOL, wintypes.DWORD], wintypes.HANDLE),
            "QueryFullProcessImageNameW": ([wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)], wintypes.BOOL),
            "CloseHandle": ([wintypes.HANDLE], wintypes.BOOL),
        }.items():
            method = getattr(self.kernel32, name)
            method.argtypes, method.restype = args, result
        self.enum_callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        self.user32.EnumWindows.argtypes = [self.enum_callback, wintypes.LPARAM]
        self.user32.EnumWindows.restype = wintypes.BOOL

    def _label(self, hwnd, *, title=False):
        buffer = ctypes.create_unicode_buffer(1024)
        method = self.user32.GetWindowTextW if title else self.user32.GetClassNameW
        count = method(hwnd, buffer, len(buffer))
        if count >= len(buffer) - 1:
            raise ExplorerBlocked("native_window_label_truncated")
        return buffer.value

    def identity(self, hwnd):
        pid = wintypes.DWORD()
        thread_id = self.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if not thread_id or not pid.value:
            raise ExplorerBlocked("native_window_unavailable")
        return OwnedWindow(int(hwnd), int(pid.value), int(thread_id))

    def explorer_windows(self):
        windows = set()
        errors = []

        @self.enum_callback
        def collect(hwnd, _):
            try:
                if self._label(hwnd) == "CabinetWClass":
                    windows.add(int(hwnd))
            except Exception as exc:
                errors.append(exc)
                return False
            return True

        succeeded = self.user32.EnumWindows(collect, 0)
        if errors:
            raise ExplorerBlocked("native_window_snapshot_failed") from errors[0]
        if not succeeded:
            raise ExplorerBlocked("native_window_snapshot_failed")
        return windows

    def assert_owned(self, owned, *, foreground):
        if (not self.user32.IsWindow(owned.hwnd) or self.identity(owned.hwnd) != owned
                or self._label(owned.hwnd) != "CabinetWClass"):
            raise ExplorerBlocked("owned_window_identity_changed")
        if foreground:
            if not self.user32.IsWindowVisible(owned.hwnd) or self.user32.IsIconic(owned.hwnd):
                raise ExplorerBlocked("owned_window_not_visible")
            current = self.user32.GetForegroundWindow()
            if not current or int(self.user32.GetAncestor(current, 3) or current) != owned.hwnd:
                raise ExplorerBlocked("foreground_changed")
            if self.identity(current).process_id != owned.process_id:
                raise ExplorerBlocked("foreground_process_changed")

    def assert_point(self, owned, point):
        self.assert_owned(owned, foreground=True)
        target = self.user32.WindowFromPhysicalPoint(wintypes.POINT(*point))
        if (not target or int(self.user32.GetAncestor(target, 3) or target) != owned.hwnd
                or self.identity(target).process_id != owned.process_id):
            raise ExplorerBlocked("target_point_occluded_or_foreign")

    def title(self, owned):
        self.assert_owned(owned, foreground=True)
        return self._label(owned.hwnd, title=True)

    def launch_owned(self, folder, *, timeout=15):
        before = self.explorer_windows()
        directory = ctypes.create_unicode_buffer(32768)
        length = self.kernel32.GetWindowsDirectoryW(directory, len(directory))
        if not length or length >= len(directory):
            raise ExplorerBlocked("windows_directory_unavailable")
        executable = Path(directory.value) / "explorer.exe"
        # This opens the requested folder; it does not enumerate or discover files.
        launcher = subprocess.Popen([str(executable), "/n," + folder], stdin=subprocess.DEVNULL,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                    creationflags=subprocess.CREATE_NO_WINDOW)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            created = self.explorer_windows() - before
            if len(created) > 1:
                raise ExplorerBlocked("new_explorer_window_ambiguous")
            if created:
                owned = self.identity(next(iter(created)))
                self.assert_owned(owned, foreground=True)
                process = self.kernel32.OpenProcess(0x1000, False, owned.process_id)
                if not process:
                    raise ExplorerBlocked("explorer_process_identity_unavailable")
                try:
                    image, capacity = ctypes.create_unicode_buffer(32768), wintypes.DWORD(32768)
                    if (not self.kernel32.QueryFullProcessImageNameW(process, 0, image, ctypes.byref(capacity))
                            or Path(image.value).name.casefold() != "explorer.exe"):
                        raise ExplorerBlocked("new_window_is_not_explorer")
                finally:
                    self.kernel32.CloseHandle(process)
                return owned, {"preexisting_hwnds": sorted(before), "new_hwnd": owned.hwnd,
                               "launcher_pid": launcher.pid, "launch_arguments": [str(executable), "/n," + folder]}
            time.sleep(.1)
        raise ExplorerBlocked("explorer_did_not_create_a_new_window")

    def close_owned(self, owned, *, timeout=5):
        if not self.user32.IsWindow(owned.hwnd):
            return True
        # Cleanup is limited to the acquired window, never terminate Explorer's
        # shared process and never close any HWND from the pre-launch snapshot.
        self.assert_owned(owned, foreground=False)
        if not self.user32.PostMessageW(owned.hwnd, 0x0010, 0, 0):
            return False
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if not self.user32.IsWindow(owned.hwnd):
                return True
            if self.identity(owned.hwnd) != owned:
                return False
            time.sleep(.05)
        return False

    def clipboard_sequence(self):
        return int(self.user32.GetClipboardSequenceNumber())

    def read_clipboard_text(self):
        if not self.user32.OpenClipboard(None):
            raise ExplorerBlocked("clipboard_busy")
        try:
            handle = self.user32.GetClipboardData(13)  # CF_UNICODETEXT only
            if not handle:
                raise ExplorerBlocked("clipboard_unicode_text_unavailable")
            size = self.kernel32.GlobalSize(handle)
            if not 2 <= size <= 65536 or size % 2:
                raise ExplorerBlocked("clipboard_text_size_invalid")
            pointer = self.kernel32.GlobalLock(handle)
            if not pointer:
                raise ExplorerBlocked("clipboard_lock_failed")
            try:
                raw = ctypes.string_at(pointer, size)
            finally:
                self.kernel32.GlobalUnlock(handle)
            terminator = next((index for index in range(0, size, 2) if raw[index:index+2] == b"\x00\x00"), None)
            if terminator is None:
                raise ExplorerBlocked("clipboard_text_not_terminated")
            return raw[:terminator].decode("utf-16-le", errors="strict")
        finally:
            self.user32.CloseClipboard()
