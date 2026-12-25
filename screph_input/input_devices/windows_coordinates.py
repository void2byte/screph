"""Thread-owned physical Windows coordinates, independent of Qt and input IO."""
from contextlib import contextmanager
import ctypes
from ctypes import wintypes

from .errors import InputEmulationError


_API_CACHE = (None, None)


def _coordinate_api():
    """One prototyped user32 handle per process; rebuilt if the loader is replaced.

    Cursor feedback runs once per trajectory sample. Loading the library and
    assigning prototypes for every read cost more than the read itself.
    """
    global _API_CACHE
    try:
        factory = ctypes.WinDLL
        cached_factory, user = _API_CACHE
        if cached_factory is factory:
            return user
        user = factory("user32", use_last_error=True)
        for name, args, result in (
            ("SetThreadDpiAwarenessContext", [wintypes.HANDLE], wintypes.HANDLE),
            ("GetThreadDpiAwarenessContext", [], wintypes.HANDLE),
            ("GetAwarenessFromDpiAwarenessContext", [wintypes.HANDLE], ctypes.c_int),
            ("AreDpiAwarenessContextsEqual", [wintypes.HANDLE, wintypes.HANDLE], wintypes.BOOL),
            ("GetPhysicalCursorPos", [ctypes.POINTER(wintypes.POINT)], wintypes.BOOL),
        ):
            function = getattr(user, name)
            function.argtypes, function.restype = args, result
        _API_CACHE = (factory, user)
        return user
    except (AttributeError, OSError) as exc:
        raise InputEmulationError("Physical input coordinates require Windows thread DPI context support") from exc


@contextmanager
def physical_coordinates():
    """Pin PMv2 for this scope and restore the exact previous thread context.

    GetPhysicalCursorPos alone is DPI-virtualized in an unaware generated
    process on the qualified mixed-DPI desktop. No process-wide switch or
    guessed scale factor can replace this read boundary.
    """
    user = _coordinate_api()
    physical = ctypes.c_void_p(-4)
    previous = user.SetThreadDpiAwarenessContext(physical)
    if not previous:
        raise InputEmulationError("Cannot enter physical input coordinate context: " + str(ctypes.get_last_error()))
    receipt = {"before_awareness": None,
               "active_awareness": None, "restored": False}
    try:
        receipt["before_awareness"] = user.GetAwarenessFromDpiAwarenessContext(previous)
        current = user.GetThreadDpiAwarenessContext()
        if not current or not user.AreDpiAwarenessContextsEqual(current, physical):
            raise InputEmulationError("Physical input coordinate context was not confirmed")
        receipt["active_awareness"] = user.GetAwarenessFromDpiAwarenessContext(current)
        yield receipt
    finally:
        if not user.SetThreadDpiAwarenessContext(previous):
            raise InputEmulationError("Cannot restore input thread DPI context: " + str(ctypes.get_last_error()))
        receipt["restored"] = bool(user.AreDpiAwarenessContextsEqual(user.GetThreadDpiAwarenessContext(), previous))
        if not receipt["restored"]:
            raise InputEmulationError("Input thread DPI context could not be restored exactly")
