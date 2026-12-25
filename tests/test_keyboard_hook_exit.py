"""A key pressed while Python exits must not run the freed callback of the keyboard hook."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="the hook exists only on Windows")

# The child uses the library's own thread, message loop and callback. Only the hook kind
# differs: WH_CALLWNDPROC of that one thread instead of the global keyboard hook, so the
# test neither reads nor sends real input. Windows calls both from inside GetMessage.
_CHILD = r'''
import atexit, ctypes, subprocess, sys, time, types
from ctypes import wintypes

kernel, user = ctypes.WinDLL("kernel32"), ctypes.WinDLL("user32")
kernel.SetErrorMode(3)  # a crash of this child opens no system dialog
install, create = user.SetWindowsHookExW, user.CreateWindowExW
install.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD]
install.restype = create.restype = ctypes.c_void_p
create.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                   *[ctypes.c_int] * 4, *[ctypes.c_void_p] * 4]
state, calls = {}, []


def thread_hook(_kind, callback, _module, _thread_id):
    message_only = ctypes.c_void_p(-3).value
    state["window"] = create(0, "STATIC", "", 0, 0, 0, 0, 0, message_only, None, None, None)
    state["hook"] = install(4, ctypes.cast(callback, ctypes.c_void_p), None, kernel.GetCurrentThreadId())
    return state["hook"]


from keyboard import _winkeyboard
_winkeyboard.SetWindowsHookEx = thread_hook
_winkeyboard.CallNextHookEx = lambda *_args: calls.append(1) or 0
_winkeyboard.traceback = types.SimpleNamespace(print_exc=lambda: None)
_winkeyboard.print = lambda *_args: None  # the message is not a key: the library reports it

from ui_common.keyboard_hook import global_keyboard
global_keyboard().add_hotkey("ctrl+shift+f12", lambda: None)
deadline = time.monotonic() + 20
while not state.get("hook"):
    assert time.monotonic() < deadline, "the library installed no hook"
    time.sleep(0.01)

SENDER = f"""
import ctypes, time
user = ctypes.WinDLL("user32")
send = user.SendMessageTimeoutW
send.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t,
                 ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p]
window, result, end = {state["window"]}, ctypes.c_size_t(), time.monotonic() + 20
while time.monotonic() < end and user.IsWindow(ctypes.c_void_p(window)):
    send(window, 0x8001, 0, 0, 2, 200, ctypes.byref(result))
    time.sleep(0.05)
"""
subprocess.Popen([sys.executable, "-I", "-c", SENDER], creationflags=subprocess.CREATE_NO_WINDOW)
while len(calls) < 3:
    assert time.monotonic() < deadline, "the hook callback was never called"
    time.sleep(0.01)


class LongTeardown:
    """The modules of the program are torn down for about as long after the atexit calls."""

    def __del__(self, sleep=kernel.Sleep, write=sys.stdout.buffer.raw.write):
        sleep(1000)
        write(b"torn down\n")


sys.modules["long_teardown"] = types.ModuleType("long_teardown")
sys.modules["long_teardown"].held = LongTeardown()
'''


def test_calls_of_the_keyboard_hook_during_exit_do_not_crash_the_process():
    root = Path(__file__).resolve().parents[1]
    completed = subprocess.run(
        [sys.executable, "-c", _CHILD], cwd=root, capture_output=True, text=True, timeout=90,
        env={**os.environ, "PYTHONPATH": str(root)}, creationflags=subprocess.CREATE_NO_WINDOW,
    )
    assert completed.returncode == 0, (hex(completed.returncode & 0xFFFFFFFF), completed.stderr[-2000:])
    assert completed.stdout.split("\n")[0] == "torn down", completed.stderr[-2000:]
