"""Finite premultiplied warning pixels and an owned native layered surface."""
from __future__ import annotations

import ctypes
from ctypes import wintypes


EDGE_WIDTH = 18
COLOR_KEYED_EDGE_WIDTH = 2
PILL_WIDTH, PILL_HEIGHT, PILL_TOP = 280, 40, 12
TEXT_WIDTH, TEXT_HEIGHT = 264, 32
WARNING_COLOR_KEY = 0xFF00FF


def overlay_pixels(width, height, text_mask=None, *, color_keyed=False, edge=True):
    """Render the warning into a premultiplied or a color-keyed BGRA surface."""
    if type(width) is not int or type(height) is not int or width < 320 or height < 96 or width * height > 16_777_216:
        raise ValueError("Unsupported input warning monitor dimensions")
    pixels = bytearray(b"\xff\0\xff\0") * (width * height) if color_keyed else bytearray(width * height * 4)
    # The edge marks a monitor-sized layer. A small plaque is drawn without it.
    edge_width = 0 if not edge else COLOR_KEYED_EDGE_WIDTH if color_keyed else EDGE_WIDTH
    for depth in range(edge_width):
        if color_keyed:
            color = bytes((34, 35, 235, 255))
        else:
            alpha = round(36 * (1 - depth / edge_width) ** 2)
            color = bytes((round(34 * alpha / 255), round(35 * alpha / 255), round(235 * alpha / 255), alpha))
        start, length = depth * width + depth, width - depth * 2
        pixels[start * 4:(start + length) * 4] = color * length
        start = (height - depth - 1) * width + depth
        pixels[start * 4:(start + length) * 4] = color * length
        for y in range(depth + 1, height - depth - 1):
            offset = (y * width + depth) * 4
            pixels[offset:offset + 4] = color
            offset = (y * width + width - depth - 1) * 4
            pixels[offset:offset + 4] = color
    pill_left = (width - PILL_WIDTH) // 2
    radius, alpha = 11, 255 if color_keyed else 180
    color = bytes((round(33 * alpha / 255), round(28 * alpha / 255), round(72 * alpha / 255), alpha))
    for y in range(PILL_HEIGHT):
        for x in range(PILL_WIDTH):
            dx = max(radius - x, x - (PILL_WIDTH - radius - 1), 0)
            dy = max(radius - y, y - (PILL_HEIGHT - radius - 1), 0)
            if dx * dx + dy * dy <= radius * radius:
                offset = ((PILL_TOP + y) * width + pill_left + x) * 4
                pixels[offset:offset + 4] = color
    if text_mask is not None:
        if len(text_mask) != TEXT_WIDTH * TEXT_HEIGHT * 4:
            raise ValueError("Invalid input warning text mask")
        for y in range(TEXT_HEIGHT):
            for x in range(TEXT_WIDTH):
                source = (y * TEXT_WIDTH + x) * 4
                coverage = max(text_mask[source:source + 3])
                if not coverage:
                    continue
                offset = ((PILL_TOP + 4 + y) * width + pill_left + 8 + x) * 4
                for channel in range(4):
                    pixels[offset + channel] = coverage + round(pixels[offset + channel] * (255 - coverage) / 255)
    return pixels


class _BitmapHeader(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("width", wintypes.LONG), ("height", wintypes.LONG),
        ("planes", wintypes.WORD), ("bits", wintypes.WORD), ("compression", wintypes.DWORD),
        ("image_size", wintypes.DWORD), ("xppm", wintypes.LONG), ("yppm", wintypes.LONG),
        ("used", wintypes.DWORD), ("important", wintypes.DWORD)]


class _BitmapInfo(ctypes.Structure):
    _fields_ = [("header", _BitmapHeader), ("color", wintypes.DWORD)]


class _Blend(ctypes.Structure):
    _fields_ = [("operation", ctypes.c_ubyte), ("flags", ctypes.c_ubyte),
                ("opacity", ctypes.c_ubyte), ("alpha", ctypes.c_ubyte)]


class NativeWarningSurface:
    """Message-pump-thread owner of the input indicator bitmap."""
    def __init__(self, *, color_keyed=False):
        self.color_keyed = color_keyed
        self._gdi = ctypes.WinDLL("gdi32", use_last_error=True)
        self._user = ctypes.WinDLL("user32", use_last_error=True)
        self._dc = self._bitmap = self._old = None
        self._bits = None
        self._size = None
        self._key = None
        for dll, name, args, result in [
            (self._gdi, "CreateDIBSection", [wintypes.HDC, ctypes.POINTER(_BitmapInfo), wintypes.UINT, ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD], wintypes.HBITMAP),
            (self._gdi, "CreateCompatibleDC", [wintypes.HDC], wintypes.HDC),
            (self._gdi, "SelectObject", [wintypes.HDC, wintypes.HANDLE], wintypes.HANDLE),
            (self._gdi, "DeleteObject", [wintypes.HANDLE], wintypes.BOOL),
            (self._gdi, "DeleteDC", [wintypes.HDC], wintypes.BOOL),
            (self._gdi, "SetBkMode", [wintypes.HDC, ctypes.c_int], ctypes.c_int),
            (self._gdi, "SetTextColor", [wintypes.HDC, wintypes.DWORD], wintypes.DWORD),
            (self._gdi, "GetStockObject", [ctypes.c_int], wintypes.HANDLE),
            (self._gdi, "BitBlt", [wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                   wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.DWORD], wintypes.BOOL),
            (self._user, "DrawTextW", [wintypes.HDC, wintypes.LPCWSTR, ctypes.c_int, ctypes.POINTER(wintypes.RECT), wintypes.UINT], ctypes.c_int),
            (self._user, "UpdateLayeredWindow", [wintypes.HWND, wintypes.HDC, ctypes.POINTER(wintypes.POINT), ctypes.POINTER(wintypes.SIZE), wintypes.HDC, ctypes.POINTER(wintypes.POINT), wintypes.DWORD, ctypes.POINTER(_Blend), wintypes.DWORD], wintypes.BOOL),
        ]:
            function = getattr(dll, name)
            function.argtypes, function.restype = args, result

    def _dib(self, width, height):
        info = _BitmapInfo(_BitmapHeader(40, width, -height, 1, 32, 0, width * height * 4, 0, 0, 0, 0), 0)
        bits = ctypes.c_void_p()
        bitmap = self._gdi.CreateDIBSection(None, ctypes.byref(info), 0, ctypes.byref(bits), None, 0)
        if not bitmap or not bits.value:
            raise ctypes.WinError(ctypes.get_last_error())
        return bitmap, bits

    def _text(self, first, second):
        bitmap, bits = self._dib(TEXT_WIDTH, TEXT_HEIGHT)
        dc = self._gdi.CreateCompatibleDC(None)
        if not dc:
            self._gdi.DeleteObject(bitmap)
            raise ctypes.WinError(ctypes.get_last_error())
        old = self._gdi.SelectObject(dc, bitmap)
        font = self._gdi.SelectObject(dc, self._gdi.GetStockObject(17))  # DEFAULT_GUI_FONT
        try:
            ctypes.memset(bits, 0, TEXT_WIDTH * TEXT_HEIGHT * 4)
            self._gdi.SetBkMode(dc, 1)
            self._gdi.SetTextColor(dc, 0xFFFFFF)
            for y, text in ((0, first), (16, second)):
                rect = wintypes.RECT(0, y, TEXT_WIDTH, y + 16)
                if not self._user.DrawTextW(dc, text, len(text), ctypes.byref(rect), 0x825):
                    raise RuntimeError("Input warning text could not be drawn")
            return ctypes.string_at(bits, TEXT_WIDTH * TEXT_HEIGHT * 4)
        finally:
            self._gdi.SelectObject(dc, font)
            self._gdi.SelectObject(dc, old)
            self._gdi.DeleteObject(bitmap)
            self._gdi.DeleteDC(dc)

    def update(self, hwnd, rect, first, second):
        left, top, right, bottom = rect
        width, height = right - left, bottom - top
        key = (tuple(rect), first, second)
        if self._key == key:
            return
        pixels = overlay_pixels(width, height, self._text(first, second), color_keyed=self.color_keyed, edge=False)
        if self._size != (width, height):
            self.close()
            self._bitmap, self._bits = self._dib(width, height)
            self._dc = self._gdi.CreateCompatibleDC(None)
            if not self._dc:
                raise ctypes.WinError(ctypes.get_last_error())
            self._old = self._gdi.SelectObject(self._dc, self._bitmap)
            self._size = (width, height)
        ctypes.memmove(self._bits, bytes(pixels), len(pixels))
        if self.color_keyed:
            import win32con as c
            import win32gui as g

            g.SetWindowPos(hwnd, c.HWND_TOPMOST, left, top, width, height, c.SWP_NOACTIVATE)
            g.RedrawWindow(hwnd, None, None, c.RDW_INVALIDATE | c.RDW_UPDATENOW)
            self._key = key
            return
        destination, size, source = wintypes.POINT(left, top), wintypes.SIZE(width, height), wintypes.POINT(0, 0)
        blend = _Blend(0, 0, 255, 1)
        if not self._user.UpdateLayeredWindow(hwnd, None, ctypes.byref(destination), ctypes.byref(size),
                self._dc, ctypes.byref(source), 0, ctypes.byref(blend), 2):
            raise ctypes.WinError(ctypes.get_last_error())
        self._key = key

    def paint(self, hwnd):
        import win32con as c
        import win32gui as g

        dc, paint = g.BeginPaint(hwnd)
        try:
            if self._dc:
                width, height = self._size
                if not self._gdi.BitBlt(dc, 0, 0, width, height, self._dc, 0, 0, c.SRCCOPY):
                    raise ctypes.WinError(ctypes.get_last_error())
        finally:
            g.EndPaint(hwnd, paint)

    def close(self):
        if self._dc and self._old:
            self._gdi.SelectObject(self._dc, self._old)
        if self._bitmap:
            self._gdi.DeleteObject(self._bitmap)
        if self._dc:
            self._gdi.DeleteDC(self._dc)
        self._dc = self._bitmap = self._old = self._bits = self._size = self._key = None
