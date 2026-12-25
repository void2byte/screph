"""The ``keyboard`` library with its global Windows hook removed before Python exits.

The library installs one low-level hook in a daemon thread and asks ``atexit`` to remove
it, but passes the callback instead of the hook handle, so Windows keeps the hook. Python
frees the callback's machine code as soon as the ``atexit`` calls are over: a key pressed
in any program during the rest of the exit ran freed memory and ended Screph with
0xC000041D after all data had been saved.

Take the library only from here: ``import keyboard`` elsewhere can install the hook first.
"""
from __future__ import annotations

import atexit
import ctypes
import threading
from ctypes import wintypes

from screph_process import platform_support

_WM_QUIT = 0x0012
_STOP_TIMEOUT_S = 2.0
_hook: dict = {}  # The callback stays referenced, so its code outlives the hook.


def global_keyboard():
    """The library, or ``None`` where it is not used: Linux must not import it,
    because there it can inspect raw input devices."""
    if platform_support.current_platform() != "windows" or not platform_support.supports_global_hotkeys():
        return None
    import keyboard
    from keyboard import _winkeyboard as library

    if library.listen is not _listen:
        install = library.SetWindowsHookEx

        def set_windows_hook(kind, callback, module, thread_id):
            handle = install(kind, callback, module, thread_id)
            _hook.update(handle=handle, callback=callback, thread=threading.current_thread())
            return handle

        library.SetWindowsHookEx = set_windows_hook
        library.listen = _listen
        atexit.register(_stop_listening)
    return keyboard


def _listen(callback) -> None:
    """The library's loop in its daemon thread, but WM_QUIT ends it and the hook goes with it.

    Windows calls the hook inside GetMessage of this thread, so no call can be
    in progress when this same thread removes the hook.
    """
    from keyboard import _winkeyboard as library

    library.prepare_intercept(callback)
    message = wintypes.MSG()
    while library.GetMessage(ctypes.byref(message), 0, 0, 0) > 0:
        pass
    library.UnhookWindowsHookEx(_hook["handle"])


def _stop_listening() -> None:
    thread = _hook.get("thread")
    if thread is not None and thread.is_alive():
        ctypes.WinDLL("user32").PostThreadMessageW(thread.native_id, _WM_QUIT, 0, 0)
        thread.join(_STOP_TIMEOUT_S)
