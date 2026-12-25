"""Window discovery shares the runtime's pointer-sized Win32 boundary."""

import logging

from .input_contract import InputFailure
from .native_windows import NativeWindows


class WindowFinder:
    def __init__(self, logger=None):
        self.logger = logger or logging.getLogger(__name__)
        self.native = NativeWindows()

    def get_window_info(self, hwnd):
        try:
            return self.native.window_info(hwnd)
        except InputFailure:
            return None

    def get_window_at_point(self, x, y):
        return self.native.window_at_point(x, y)

    def get_window_under_cursor(self):
        return self.native.window_under_cursor()

    def window_exists(self, hwnd):
        return self.native.window_exists(hwnd)
