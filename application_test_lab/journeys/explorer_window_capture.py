"""Exact-HWND PrintWindow capture with thread-local native GDI resources.

No MFC/win32ui initialization, callbacks, desktop fallback or Qt objects.
"""

import ctypes
from ctypes import wintypes


class _BitmapInfoHeader(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("width", wintypes.LONG), ("height", wintypes.LONG),
                ("planes", wintypes.WORD), ("bits", wintypes.WORD), ("compression", wintypes.DWORD),
                ("image_size", wintypes.DWORD), ("x_density", wintypes.LONG), ("y_density", wintypes.LONG),
                ("colors", wintypes.DWORD), ("important_colors", wintypes.DWORD)]


class _BitmapInfo(ctypes.Structure):
    _fields_ = [("header", _BitmapInfoHeader), ("color", wintypes.DWORD)]


def capture_window_bgra(hwnd, width, height):
    """Return detached, top-down 32-bit pixels, releasing every acquired handle."""
    if (type(hwnd) is not int or not hwnd or type(width) is not int or type(height) is not int
            or not 1 <= width <= 8192 or not 1 <= height <= 8192 or width * height > 32_000_000):
        raise ValueError("Native capture requires a finite exact window and dimensions")
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    pointer = ctypes.c_void_p
    signatures = (
        (user32.GetWindowDC, [pointer], pointer),
        (user32.ReleaseDC, [pointer, pointer], ctypes.c_int),
        (user32.PrintWindow, [pointer, pointer, wintypes.UINT], wintypes.BOOL),
        (gdi32.CreateCompatibleDC, [pointer], pointer),
        (gdi32.CreateDIBSection, [pointer, ctypes.POINTER(_BitmapInfo), wintypes.UINT,
                               ctypes.POINTER(pointer), pointer, wintypes.DWORD], pointer),
        (gdi32.SelectObject, [pointer, pointer], pointer),
        (gdi32.DeleteObject, [pointer], wintypes.BOOL),
        (gdi32.DeleteDC, [pointer], wintypes.BOOL),
        (gdi32.GdiFlush, [], wintypes.BOOL),
    )
    for function, args, result in signatures:
        function.argtypes, function.restype = args, result
    window_dc = user32.GetWindowDC(hwnd)
    if not window_dc:
        raise ctypes.WinError(ctypes.get_last_error())
    memory_dc = bitmap = previous = None
    try:
        memory_dc = gdi32.CreateCompatibleDC(window_dc)
        if not memory_dc:
            raise ctypes.WinError(ctypes.get_last_error())
        info = _BitmapInfo()
        info.header.size = ctypes.sizeof(_BitmapInfoHeader)
        info.header.width, info.header.height = width, -height
        info.header.planes, info.header.bits = 1, 32
        info.header.image_size = width * height * 4
        bits = pointer()
        bitmap = gdi32.CreateDIBSection(window_dc, ctypes.byref(info), 0, ctypes.byref(bits), None, 0)
        if not bitmap or not bits.value:
            raise ctypes.WinError(ctypes.get_last_error())
        previous = gdi32.SelectObject(memory_dc, bitmap)
        if not previous or previous == pointer(-1).value:
            previous = None
            raise RuntimeError("Native capture could not select its bitmap")
        if not user32.PrintWindow(hwnd, memory_dc, 2):
            raise RuntimeError("PrintWindow failed for owned native window")
        # Direct DIB memory access must follow GdiFlush, per the Win32 contract:
        # https://learn.microsoft.com/windows/win32/api/wingdi/nf-wingdi-createdibsection
        if not gdi32.GdiFlush():
            raise RuntimeError("Native capture drawing did not complete")
        return ctypes.string_at(bits, width * height * 4)
    finally:
        if previous is not None:
            gdi32.SelectObject(memory_dc, previous)
        if bitmap:
            gdi32.DeleteObject(bitmap)
        if memory_dc:
            gdi32.DeleteDC(memory_dc)
        # A GetWindowDC handle is borrowed: ReleaseDC, never DeleteDC.
        # https://learn.microsoft.com/windows/win32/api/winuser/nf-winuser-getwindowdc
        user32.ReleaseDC(hwnd, window_dc)
