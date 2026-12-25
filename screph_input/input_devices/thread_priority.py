"""Scheduling of the thread that paces input; no device, cursor or process-wide change.

A trajectory is a train of 3-8 ms waits. On a loaded machine a thread of normal
priority is given the processor tens of milliseconds after such a wait ends, so
the cursor moves in jerks and a two-second recording takes ten. Only the calling
thread is raised, only while it paces input, and its exact previous priority is
restored. The process class is left alone: other work of the host keeps its share.
"""
from contextlib import contextmanager
import ctypes
import sys
import threading

_THREAD_PRIORITY_HIGHEST = 2
_THREAD_PRIORITY_ERROR_RETURN = 0x7FFFFFFF
_local = threading.local()
_API_CACHE = (None, None)


def _api():
    global _API_CACHE
    factory = ctypes.WinDLL
    cached_factory, kernel = _API_CACHE
    if cached_factory is factory:
        return kernel
    kernel = factory("kernel32", use_last_error=True)
    kernel.GetCurrentThread.argtypes, kernel.GetCurrentThread.restype = [], ctypes.c_void_p
    kernel.GetThreadPriority.argtypes, kernel.GetThreadPriority.restype = [ctypes.c_void_p], ctypes.c_int
    kernel.SetThreadPriority.argtypes = [ctypes.c_void_p, ctypes.c_int]
    kernel.SetThreadPriority.restype = ctypes.c_int
    _API_CACHE = (factory, kernel)
    return kernel


@contextmanager
def input_pacing_priority():
    """Raise the calling thread for one paced input stretch; nests without effect.

    Best effort: a platform or thread that refuses the change paces as before.
    Input admission, cancellation and every safety check are unaffected.
    """
    depth = getattr(_local, "depth", 0)
    if depth or sys.platform != "win32":
        _local.depth = depth + 1
        try:
            yield False
        finally:
            _local.depth -= 1
        return
    previous = None
    try:
        kernel = _api()
        thread = kernel.GetCurrentThread()
        before = kernel.GetThreadPriority(thread)
        if (before != _THREAD_PRIORITY_ERROR_RETURN and before < _THREAD_PRIORITY_HIGHEST
                and kernel.SetThreadPriority(thread, _THREAD_PRIORITY_HIGHEST)):
            previous = before
    except (AttributeError, OSError):
        previous = None
    _local.depth = 1
    try:
        yield previous is not None
    finally:
        _local.depth = 0
        if previous is not None:
            kernel.SetThreadPriority(kernel.GetCurrentThread(), previous)
