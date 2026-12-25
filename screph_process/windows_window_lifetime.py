"""Retained process birth plus irreversible HWND-destroy revocation. No input."""
from __future__ import annotations

import ctypes
from ctypes import wintypes as w
import os
import threading
import time


class WindowGeneration:
    """Irreversible identity revocation, independently testable without native UI."""
    def __init__(self, identity):
        self.identity = identity
        self.revoked = False

    def destroy(self, hwnd):
        if hwnd == self.identity.hwnd:
            self.revoked = True

    def observe(self, *, hwnd, pid, created_at, exists=True, process_running=True):
        if (not exists or not process_running or (hwnd, pid, created_at) !=
                (self.identity.hwnd, self.identity.pid, self.identity.created_at)):
            self.revoked = True
        return not self.revoked


class WindowsWindowLifetime:
    """Own a read-only handle/event subscription until confirmed unhook/close.

    A destroyed HWND never revives this object, even if Windows reuses its value.
    The hook is installed before admission, then birth/window are revalidated.
    """
    def __init__(self, identity, *, startup_timeout=15.0):
        if os.name != 'nt':
            raise OSError('Exact window lifetime requires Windows')
        self.identity = identity
        self.generation = WindowGeneration(identity)
        self.revoked = threading.Event()
        self._stop = threading.Event()
        self._ready = threading.Event()
        self.error = None
        self.cleanup_complete = False
        self.reason = None
        self.thread = threading.Thread(target=self._watch, name='ocr-window-lifetime', daemon=False)
        self.thread.start()
        if not self._ready.wait(startup_timeout):
            self.revoked.set(); self._stop.set()
            raise TimeoutError('Window lifetime subscription did not confirm startup')
        if self.error:
            raise RuntimeError(self.error)

    def alive(self):
        return not self.revoked.is_set() and self.thread.is_alive()

    def close(self):
        self.revoked.set(); self._stop.set()
        self.thread.join(3)
        if self.thread.is_alive() or not self.cleanup_complete:
            raise RuntimeError('Window lifetime native cleanup is incomplete')

    def _watch(self):
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        user = ctypes.WinDLL('user32', use_last_error=True)
        kernel.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]; kernel.OpenProcess.restype = w.HANDLE
        kernel.GetProcessTimes.argtypes = [w.HANDLE] + [ctypes.POINTER(w.FILETIME)] * 4
        kernel.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
        kernel.CloseHandle.argtypes = [w.HANDLE]
        user.IsWindow.argtypes = [w.HWND]
        user.GetWindowThreadProcessId.argtypes = [w.HWND, ctypes.POINTER(w.DWORD)]
        callback_type = ctypes.WINFUNCTYPE(None, w.HANDLE, w.DWORD, w.HWND, w.LONG, w.LONG, w.DWORD, w.DWORD)
        user.SetWinEventHook.argtypes = [w.DWORD, w.DWORD, w.HMODULE, callback_type, w.DWORD, w.DWORD, w.DWORD]
        user.SetWinEventHook.restype = w.HANDLE
        user.UnhookWinEvent.argtypes = [w.HANDLE]
        user.PeekMessageW.argtypes = [ctypes.POINTER(w.MSG), w.HWND, w.UINT, w.UINT, w.UINT]
        handle = hook = None
        try:
            handle = kernel.OpenProcess(0x100000 | 0x1000, False, self.identity.pid)
            if not handle:
                raise ctypes.WinError(ctypes.get_last_error())
            def matches():
                fields = [w.FILETIME() for _ in range(4)]
                if not kernel.GetProcessTimes(handle, *(ctypes.byref(f) for f in fields)):
                    return False
                birth = fields[0].dwLowDateTime | fields[0].dwHighDateTime << 32
                pid = w.DWORD()
                user.GetWindowThreadProcessId(self.identity.hwnd, ctypes.byref(pid))
                return self.generation.observe(hwnd=self.identity.hwnd, pid=pid.value, created_at=birth,
                    process_running=kernel.WaitForSingleObject(handle, 0) == 258,
                    exists=bool(user.IsWindow(self.identity.hwnd)))
            @callback_type
            def destroyed(_hook, event, hwnd, object_id, child_id, _thread, _time):
                if event == 0x8001 and hwnd == self.identity.hwnd and object_id == 0 and child_id == 0:
                    self.generation.destroy(hwnd)
                    self.reason = 'exact_window_destroyed'
                    self.revoked.set()
            hook = user.SetWinEventHook(0x8001, 0x8001, None, destroyed, self.identity.pid, 0, 0)
            if not hook:
                raise ctypes.WinError(ctypes.get_last_error())
            if not matches():
                raise ValueError('Window HWND/PID/creation FILETIME no longer match')
            self._ready.set()
            msg = w.MSG()
            while not self._stop.is_set() and not self.revoked.is_set():
                while user.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
                    user.TranslateMessage(ctypes.byref(msg)); user.DispatchMessageW(ctypes.byref(msg))
                if not matches():
                    self.reason = 'exact_window_or_process_ended'
                    self.revoked.set()
                self._stop.wait(.1)
        except BaseException as error:
            self.error = f'Window lifetime observation failed ({type(error).__name__})'
            self.reason = 'lifetime_observation_failed'
            self.revoked.set()
        finally:
            # Release authority only after both native resources confirm disposal.
            self._ready.set()
            while hook or handle:
                if hook and user.UnhookWinEvent(hook):
                    hook = None
                if handle and kernel.CloseHandle(handle):
                    handle = None
                if hook or handle:
                    # Keep this thread/callback/native handles as the owner.
                    time.sleep(.2)
            self.cleanup_complete = True
